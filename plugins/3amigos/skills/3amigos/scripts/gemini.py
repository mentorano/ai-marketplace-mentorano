"""The Gemini voter of a 3amigos panel: one answer through a chain of backend hops.

Hops, in order, all inside one deadline: agy with the preferred model, the fallback (Vertex or
an API key) with the preferred model, agy with the second model, the fallback with the second
model. The first answer that passes validate() ends the chain. There is no outer retry: the
chain is the retry, and each hop runs at most once.

A hop gets 60 % of the time left while a later hop is still possible, else all of it. Only a
usage limit on the fallback (HTTP 429 or 402) stops the chain at once. An auth failure on the
fallback drops both fallback hops; a usage limit on agy drops both agy hops.

The fallback hop is in gemini_rest.py, which keeps the API key and the access token out of every
command line, log line and file.
"""
import errno
import json
import os
import shutil
import time

import amigos_config  # sibling modules; panel.py puts this dir on sys.path
from capped import run_capped
from gemini_rest import rest_hop

DEFAULT = amigos_config.DEFAULTS["gemini"]

AGY_PROMPT_LIMIT = 200_000  # bytes, UTF-8: longer prompts do not fit agy's argument
AGY_MODELS_CAP = 15
SHARE = 0.6  # of the time left, for a hop that still has a later hop behind it
AGY_TAIL = "Do not read files."
QUOTA_TEXTS = ("resource_exhausted", "exhausted your capacity", "quota", "usage limit", "rate limit")
NOTE_AGY_LIMIT = "agy usage limit"
NOTE_FB_AUTH = "fallback auth failed"
NOTE_AGY_DOWN = "agy unavailable"


def find_bin(name):
    """Same lookup as panel.find_bin: PATH first, then ~/.<name>/bin and ~/.local/bin."""
    for cand in (shutil.which(name), os.path.expanduser(f"~/.{name}/bin/{name}"),
                 os.path.expanduser(f"~/.local/bin/{name}")):
        if cand and os.path.exists(cand):
            return cand
    return None


class Log:
    """Appends lines to <out>/gemini.log. Written only from the calling thread, never a secret."""

    def __init__(self, path):
        self.path = path
        with open(path, "w"):
            pass

    def __call__(self, text):
        with open(self.path, "a") as fh:
            fh.write(f"{time.strftime('%H:%M:%S')} {text}\n")


# ---------------------------------------------------------------- agy


def agy_models(agy, timeout, log):
    """(ids, why) from `agy models`: one '<id>\\t<display name>' line per model. why is 'deadline'
    past its cap, 'exit <n>' on a failure, else ''."""
    try:
        res = run_capped([agy, "models"], min(AGY_MODELS_CAP, timeout))
    except OSError as exc:
        log(f"agy models: launch error {type(exc).__name__}")
        return [], "missing-binary"
    if res is None or res[0] != 0:
        return [], models_failure(res, log)
    ids = [line.split("\t", 1)[0].strip() for line in res[1].splitlines() if "\t" in line]
    log(f"agy models: {len(ids)} listed")  # no value from agy's output in the log
    return [i for i in ids if i], ""


def models_failure(res, log):
    """Logs a failed `agy models` call and returns its why; of agy's output only the fixed
    "Eligibility check failed" pattern is named."""
    if res is None:
        log("agy models: deadline")
        return "deadline"
    why = f"exit {res[0]}"
    logged_out = "eligibility check failed" in res[2].lower()
    log(f"agy models: {why}" + (", not logged in (Eligibility check failed)" if logged_out else ""))
    return why


def agy_id(ids, model, effort):
    """The listed id for model at effort ('gemini-4-neon-medium'); None when not listed. Never guessed."""
    want = f"{model}-{effort}"
    if want in ids:
        return want
    for i in ids:
        if i.startswith(model) and i.endswith(f"-{effort}"):
            return i
    return None


def envelope(stdout):
    """The agy JSON envelope from stdout (whole text, else the last line that parses)."""
    for text in [stdout.strip()] + list(reversed(stdout.strip().splitlines())):
        try:
            obj = json.loads(text)
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    return {}


def agy_error(stderr):
    """The status and reason of the 'AGY_ERROR: {...}' line on stderr, upper-cased; '' when absent."""
    for line in stderr.splitlines():
        if "AGY_ERROR:" in line:
            try:
                obj = json.loads(line.split("AGY_ERROR:", 1)[1].strip())
            except ValueError:
                return "UNPARSED"
            if isinstance(obj, dict):
                return f"{obj.get('status', '')} {obj.get('reason', '')}".upper()
    return ""


def agy_why(rc, env, stderr, log):
    """Classifies a failed agy call: (why, logged_out). An unknown model counts as a skipped hop and
    the chain goes on; not logged in makes agy unusable for this vote. Both keep 'exit <n>'."""
    err = agy_error(stderr)
    text = " ".join([err, str(env.get("error", "")), str(env.get("finished_reason", "")), stderr]).lower()
    # The log gets fixed pattern names only, never a value taken from agy's output.
    if "deadline_exceeded" in text or "print_timeout" in text:
        log("agy: print timeout")
        return "deadline", False
    if any(q in text for q in QUOTA_TEXTS):
        log("agy: usage limit")
        return "usage-limit", False
    if "invalid model selection" in text:
        log("agy: invalid model selection, the model is not in agy, hop counted as skipped")
    elif "eligibility check failed" in text:
        log("agy: not logged in (Eligibility check failed), agy hops dropped")
        return f"exit {rc}", True
    else:
        log(f"agy: failed, exit {rc}")
    return f"exit {rc}", False


def agy_hop(st, model_id, budget):
    """One agy call in the voter's empty work dir. Returns (obj, why)."""
    secs = max(1, int(budget))
    cmd = [st["agy"], "-p", st["agy_prompt"], "--model", model_id, "--sandbox",
           "--print-timeout", f"{secs}s", "--output-format", "json"]
    try:
        res = run_capped(cmd, budget, cwd=st["work"])
    except OSError as exc:
        if exc.errno == errno.E2BIG:  # the prompt is over this platform's argument limit
            st["log"]("agy: prompt over the argument limit (E2BIG), agy hops dropped")
            st["agy_ok"] = False
            return None, "no-backend"
        st["log"](f"agy: launch error {type(exc).__name__}")
        return None, "missing-binary"
    if res is None:
        return None, "deadline"
    rc, out, err = res
    env = envelope(out)
    if rc == 0 and env.get("status") == "SUCCESS":
        return st["validate"](str(env.get("response") or ""))
    why, logged_out = agy_why(rc, env, err, st["log"])
    if logged_out:
        st["agy_ok"] = False
        st["agy_out"] = True
    return None, why


# ---------------------------------------------------------------- the chain


def hops(st):
    """The four hops in order: (backend kind, model)."""
    return [("agy", st["model"]), ("fallback", st["model"]),
            ("agy", st["model2"]), ("fallback", st["model2"])]


def eligible(st, hop):
    kind, model = hop
    if kind == "agy":
        return st["agy_ok"] and bool(agy_id(st["agy_ids"], model, st["effort"]))
    return st["fb_ok"]


def budget_for(st, i, left):
    later = any(eligible(st, h) for h in hops(st)[i + 1:])
    return left * SHARE if later else left


def run_hop(st, hop, budget):
    """Runs one hop. Returns (obj, why, backend name)."""
    kind, model = hop
    if kind == "agy":
        obj, why = agy_hop(st, agy_id(st["agy_ids"], model, st["effort"]), budget)
        return obj, why, "agy"
    obj, why = rest_hop(st, model, budget)
    return obj, why, st["fallback"]


def after_failure(st, kind, why):
    """Updates the chain state after a failed hop. Returns True when the chain must stop."""
    if kind == "fallback" and why == "usage-limit":
        return True
    if kind == "fallback" and why == "auth":
        st["fb_ok"], st["fb_auth"] = False, True
    if kind == "agy" and why == "usage-limit":
        st["agy_ok"], st["agy_limit"] = False, True
    return False


def walk(st, end):
    """Walks the hops. Returns (obj, why, backend, model); obj None when no hop answered."""
    why, last = "", ""
    for i, hop in enumerate(hops(st)):
        if not eligible(st, hop):
            continue
        left = end - time.monotonic()
        if left <= 0:
            return None, "deadline", "", ""
        budget = budget_for(st, i, left)
        obj, why, backend = run_hop(st, hop, budget)
        st["log"](f"hop {i + 1} {backend} {hop[1]} budget {budget:.0f}s -> {why or 'ok'}")
        if obj is not None and not why:
            return obj, "", backend, hop[1]
        if after_failure(st, hop[0], why):
            return None, why, "", ""
        last = "agy" if hop[0] == "agy" and st["agy_out"] else ""
    return None, why, last, ""  # backend agy only after agy "Eligibility check failed" (AR9)


def setup(prompt_path, out_dir, gemini_cfg, validate, no_agy, project_root):
    """The chain state: config, flags and what agy and the fallback can still do."""
    with open(prompt_path, errors="replace") as fh:
        prompt = fh.read()
    fallback = gemini_cfg.get("fallback") or "none"
    vertex_ok = fallback != "vertex" or bool((gemini_cfg.get("vertex") or {}).get("project"))
    agy_prompt = prompt.rstrip() + "\n\n" + AGY_TAIL
    return {
        "cfg": gemini_cfg, "validate": validate, "project_root": project_root, "out_dir": out_dir,
        "log": Log(os.path.join(out_dir, "gemini.log")), "prompt": prompt, "agy_prompt": agy_prompt,
        "model": gemini_cfg.get("model") or DEFAULT["model"],
        "model2": gemini_cfg.get("model_fallback") or DEFAULT["model_fallback"],
        "effort": gemini_cfg.get("effort") or DEFAULT["effort"], "fallback": fallback,
        "agy_wanted": bool(gemini_cfg.get("agy", True)) and not no_agy,
        "agy_small": len(agy_prompt.encode("utf-8")) <= AGY_PROMPT_LIMIT,
        "fb_ok": fallback in ("vertex", "key") and vertex_ok,
        "agy": None, "agy_ids": [], "agy_ok": False, "fb_auth": False, "agy_limit": False,
        "agy_out": False, "models_why": "",
    }


def open_agy(st, out_dir, end):
    """Finds agy and lists its models when the agy hops are wanted. Returns False when its binary is missing."""
    if not st["agy_wanted"]:
        return True
    if not st["agy_small"]:
        st["log"]("agy: prompt over the argument limit, agy hops skipped")
        return True
    st["agy"] = find_bin("agy")
    if not st["agy"]:
        st["log"]("agy: binary not found")
        return False
    st["work"] = work_dir(out_dir)
    st["agy_ids"], st["models_why"] = agy_models(st["agy"], end - time.monotonic(), st["log"])
    st["agy_ok"] = True
    return True


def work_dir(out_dir):
    """An empty directory of the voter's own, so its cwd shows no other voter's files."""
    work = os.path.join(out_dir, "work-gemini")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    return work


def status(st, obj, why, backend, model, out_dir):
    """The status line; writes <out>/gemini.json on ok, as for Codex answers."""
    line = {"voter": "gemini", "status": "missing", "why": why, "file": "",
            "backend": backend if obj is None else "", "model": "", "note": note(st, obj is not None)}
    if obj is None:
        if st["fb_auth"] and why != "usage-limit":
            line["why"] = "auth"
        return line
    path = os.path.join(out_dir, "gemini.json")
    with open(path, "w") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)
    line.update(status="ok", why="", file=path, backend=backend, model=model)
    return line


def note(st, answered):
    """One note for the caller: an agy usage limit first, then a failed fallback login behind an
    answer, then agy being unavailable (its model list failed, or it is not logged in)."""
    if st["agy_limit"]:
        return NOTE_AGY_LIMIT
    if answered and st["fb_auth"]:
        return NOTE_FB_AUTH
    if st["models_why"] or st["agy_out"]:
        return NOTE_AGY_DOWN
    return ""


def no_hop_why(st, binary_found):
    """('', '') when some hop is possible, else (why, backend): the failed `agy models` call
    (backend agy), 'missing-binary' or 'no-backend'."""
    if any(eligible(st, h) for h in hops(st)):
        return "", ""
    if st["models_why"]:
        return st["models_why"], "agy"
    return ("missing-binary" if not binary_found else "no-backend"), ""


def run_gemini(prompt_path, out_dir, deadline_s, gemini_cfg, validate, no_agy=False, project_root=None):
    """One Gemini answer through the backend chain; returns the status line dict."""
    end = time.monotonic() + deadline_s
    try:
        os.remove(os.path.join(out_dir, "gemini.json"))
    except FileNotFoundError:
        pass
    st = setup(prompt_path, out_dir, gemini_cfg, validate, no_agy, project_root)
    found = open_agy(st, out_dir, end)
    why, backend = no_hop_why(st, found)
    if why:
        st["log"](f"no hop possible: {why}")
        return status(st, None, why, backend, "", out_dir)
    obj, why, backend, model = walk(st, end)
    return status(st, obj, why, backend, model, out_dir)
