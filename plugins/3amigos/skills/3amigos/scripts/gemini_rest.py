"""The REST fallback of the Gemini voter: one generateContent call through Vertex AI (a gcloud
token) or the Gemini API (a key). The key and the token live only in a request header set here;
they never reach a command line, the log or any file under <out>.
"""
import json
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.request

import cost_labels
from capped import run_capped

FEATURE = "3amigos"
TOKEN_CAP = 15
FINISH_REASONS = frozenset((  # the documented enum; any other value is logged as "unknown"
    "FINISH_REASON_UNSPECIFIED", "STOP", "MAX_TOKENS", "SAFETY", "RECITATION", "LANGUAGE", "OTHER",
    "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "MALFORMED_FUNCTION_CALL", "IMAGE_SAFETY",
    "UNEXPECTED_TOOL_CALL", "TOO_MANY_TOOL_CALLS"))
VERTEX_TOKEN_CMDS = (["auth", "application-default", "print-access-token"],
                     ["auth", "print-access-token"])


def read_key(cfg, project_root):
    """The API key: the variable named by key_env, else that one line of key_dotenv, else None."""
    name = cfg.get("key_env") or "GEMINI_API_KEY"
    if os.environ.get(name):
        return os.environ[name]
    path = cfg.get("key_dotenv")
    if not path:
        return None
    if not os.path.isabs(path) and project_root:
        path = os.path.join(project_root, path)
    pat = re.compile(r"\s*(?:export\s+)?" + re.escape(name) + r"\s*=\s*(.*)$")
    try:
        with open(path, errors="replace") as fh:
            for line in fh:
                m = pat.match(line.rstrip("\n"))
                if m:
                    return m.group(1).strip().strip("'\"") or None
    except OSError:
        return None
    return None


def vertex_token(end):
    """(token, why) before the hop end: ADC first, then the gcloud user login. Over its cap is 'deadline'."""
    gcloud = shutil.which("gcloud")
    if not gcloud:
        return None, "auth"
    for args in VERTEX_TOKEN_CMDS:
        left = end - time.monotonic()
        if left <= 0:
            return None, "deadline"
        try:
            res = run_capped([gcloud] + args, min(TOKEN_CAP, left))
        except OSError:
            return None, "auth"
        if res is None:
            return None, "deadline"
        if res[0] == 0 and res[1].strip():
            return res[1].strip(), ""
    return None, "auth"


def credential(st, end):
    """(header name, value, why) for the configured fallback; the token is fetched once per run."""
    if st["fallback"] == "key":
        key = read_key(st["cfg"], st["project_root"])
        return ("x-goog-api-key", key, "") if key else (None, None, "auth")
    if not st.get("token"):
        st["token"], why = vertex_token(end)
        if why:
            return None, None, why
    return "Authorization", f"Bearer {st['token']}", ""


def rest_url(st, model):
    base = os.environ.get("AMIGOS_GEMINI_API_BASE", "").rstrip("/")
    if st["fallback"] == "key":
        return f"{base or 'https://generativelanguage.googleapis.com'}/v1beta/models/{model}:generateContent"
    vertex = st["cfg"].get("vertex") or {}
    loc = vertex.get("location") or "global"
    host = "https://aiplatform.googleapis.com" if loc == "global" else f"https://aiplatform.{loc}.rep.googleapis.com"
    return (f"{base or host}/v1/projects/{vertex.get('project')}/locations/{loc}"
            f"/publishers/google/models/{model}:generateContent")


def rest_body(st):
    """The request; only Vertex gets the cost labels, the Gemini API (a key) has no such field."""
    body = {"contents": [{"role": "user", "parts": [{"text": st["prompt"]}]}],
            "generationConfig": {"thinkingConfig": {"thinkingLevel": st["effort"].upper()}}}
    if st["fallback"] == "vertex":
        body["labels"] = cost_labels.vertex_labels(FEATURE)
    return json.dumps(body).encode()


def post(req, timeout, holder):
    """Daemon-thread body: fills holder with (code, body bytes) or ('error', exception class name)."""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            holder["res"] = (resp.status, resp.read())
    except urllib.error.HTTPError as exc:
        holder["res"] = (exc.code, b"")
    except urllib.error.URLError as exc:  # a connect timeout arrives wrapped in URLError
        holder["res"] = ("error", "timeout" if isinstance(exc.reason, TimeoutError) else "URLError")
    except Exception as exc:  # timeout, refused connection, bad URL: no secret in the class name
        holder["res"] = ("error", type(exc).__name__)


def answer_text(body):
    """The joined candidates[0].content.parts[].text; None when the body has no such shape."""
    try:
        parts = json.loads(body)["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts if isinstance(p, dict))
    except (ValueError, KeyError, IndexError, TypeError):
        return None


def http_why(code):
    if code in (429, 402):
        return "usage-limit"
    if code == 401:
        return "auth"
    if code in (403, 404):
        return "no-access"
    return f"http {code}"


def rest_hop(st, model, budget):
    """One generateContent call. The token call and the HTTP call share one budget; the HTTP call
    runs in a daemon thread that is abandoned at the hop end."""
    end = time.monotonic() + budget
    header, value, why = credential(st, end)
    if why:
        return None, why
    req = urllib.request.Request(rest_url(st, model), data=rest_body(st),
                                 headers={"Content-Type": "application/json", header: value}, method="POST")
    left = end - time.monotonic()
    if left <= 0:
        return None, "deadline"
    holder = {}
    worker = threading.Thread(target=post, args=(req, left, holder), daemon=True)
    worker.start()
    worker.join(max(0, end - time.monotonic()))
    res = holder.get("res")
    if res is None:
        return None, "deadline"
    code, body = res
    if code == "error":
        st["log"](f"{st['fallback']}: {body}")
        return None, "deadline" if "timeout" in body.lower() else "network"
    if code != 200:
        return None, http_why(code)
    st["secret"] = value.split()[-1]  # "Bearer <token>" or the bare key
    return judge_answer(st, model, body)


def judge_answer(st, model, body):
    """(obj, why) of a 200 answer; a failed one is kept raw for the diagnosis."""
    text = answer_text(body)
    obj, why = (None, "bad-json") if text is None else st["validate"](text)
    if why:
        keep_raw_answer(st, model, body)
    return obj, why


def keep_raw_answer(st, model, body):
    """Saves a failed REST answer as <out>/gemini-<model>.raw.json and logs its finishReason, so a
    bad-json or short answer can be told apart (truncated, thinking only, prose). Only the decoded
    answer text and the finish reason are kept, with the credential cut out of the decoded text,
    so no escaped form of it can survive."""
    reason = finish_reason(body)
    kept = {"finishReason": reason, "text": decoded_text(body).replace(st["secret"], "<redacted>")}
    path = os.path.join(st["out_dir"], f"gemini-{model}.raw.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(kept, fh, ensure_ascii=False, indent=1)
    st["log"](f"{st['fallback']} {model}: finishReason {reason}, raw answer in {os.path.basename(path)}")


def decoded_text(body):
    """The answer text; for a body of another shape its JSON decoded and dumped again without
    escapes, else the body as text, so a credential can be cut out of any of them."""
    text = answer_text(body)
    if text is not None:
        return text
    try:
        return json.dumps(json.loads(body), ensure_ascii=False)
    except (ValueError, RecursionError):
        return body.decode("utf-8", "replace")


def finish_reason(body):
    """candidates[0].finishReason of a REST answer when it is a documented value, else 'unknown'."""
    try:
        reason = json.loads(body)["candidates"][0].get("finishReason")
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return "unknown"
    return reason if isinstance(reason, str) and reason in FINISH_REASONS else "unknown"
