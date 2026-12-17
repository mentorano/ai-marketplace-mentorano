#!/usr/bin/env python3
"""bg-stress client for narrated-video: Bulgarian stress marks (GRAVE U+0300) before every TTS request.

Used by tts.py (standalone, tutorial-video) and build.py (pitch-video). Standard library only.

Where the server is (no server URL or secret id lives in this plugin):
  1. $BG_STRESS_URL, key $BG_STRESS_API_KEY (a local server, 127.0.0.1 / localhost / ::1, gets no key);
  2. else the bg-stress plugin's stress.py: $BG_STRESS_CLIENT (a path to it), else the first installed
     bg-stress@* plugin in ${CLAUDE_CONFIG_DIR:-~/.claude}/plugins/installed_plugins.json, else the sibling
     checkout plugins/bg-stress. Its DEFAULT_URL, INFISICAL and LOGIN_HINT constants are read with ast; the
     file is parsed, never imported or run;
  3. else the bgm-stress plugin's stress.py, found and run by stress_clients.py (the public bgmstress model, run
     locally through uv): $BGM_STRESS_CLIENT (a path to it), else the first installed bgm-stress@* plugin, else the
     sibling checkout plugins/bgm-stress. It runs as `<python> stress.py --json` with the text on stdin and answers in the server's shape;
  4. else a hard error that names the fixes.

Local cache: one JSON file per text, <cache_dir>/<sha1>.json, written through <sha1>.<pid>.tmp + os.replace,
so parallel processes need no lock. A cache entry is
  {"version": 1, "mark": "grave", "in": ..., "out": ..., "check": [{"word","source","conf","why"}], "at": ISO UTC,
   "source": "server" | "bgm-stress"}.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import stress_clients
from stress_marks import GRAVE, LETTERS, keep_given, split_marks

MARK = "grave"
STRESS_CACHE_VERSION = 1
LOW_CONF = 0.7
TIMEOUT = 180                      # the first call after a quiet period loads the model (30-60 s)
MAX_CHARS = 50_000
CLIENT_REL = "skills/bg-stress/stress.py"
RETRY_DELAY = 5                    # one retry after this many seconds on a connection error or HTTP 503
CLIENT_NAMES = ("DEFAULT_URL", "INFISICAL", "LOGIN_HINT")
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
INFISICAL_TIMEOUT = 60

ACUTE = "́"
# Same four letters as tts.PRECOMPOSED_GRAVES (not imported: tts.py imports this module).
PRECOMPOSED_GRAVES = {"ѝ": "ѝ", "ѐ": "ѐ",
                      "Ѝ": "Ѝ", "Ѐ": "Ѐ"}
CYRILLIC = re.compile("[Ѐ-ӿ]")

NO_SERVER_KNOWN = ("bg-stress: no server known: set BG_STRESS_URL (and BG_STRESS_API_KEY), "
                   "or install the bgm-stress plugin (the local bgmstress model, needs uv), "
                   "or install the bg-stress plugin, or set BG_STRESS_CLIENT to its stress.py")


class StressError(Exception):
    """str() is the whole message, without the caller's opt-out hint."""


class StressPending(Exception):
    """network=False and the text is not cached."""


def is_bulgarian(tag: str | None) -> bool:
    """Primary language subtag "bg", any case, "_" read as "-": bg, bg-BG, BG_bg."""
    if not isinstance(tag, str):
        return False
    return tag.strip().replace("_", "-").split("-")[0].lower() == "bg"


def has_cyrillic(text: str) -> bool:
    return bool(CYRILLIC.search(text))


def acute_to_grave(text: str) -> str:
    """U+0301 -> U+0300: Gemini TTS ignores ACUTE."""
    return text.replace(ACUTE, GRAVE)


def _split_precomposed(text: str) -> str:
    for c, base in PRECOMPOSED_GRAVES.items():
        text = text.replace(c, base)
    return text


def _normal(text: str) -> str:
    """ACUTE -> GRAVE, precomposed ѝ/ѐ split; idempotent, so callers that already did it land on the same entry."""
    return _split_precomposed(acute_to_grave(text))


def cache_name(text_in: str) -> str:
    """sha1 hex of [STRESS_CACHE_VERSION, MARK, text_in]."""
    blob = json.dumps([STRESS_CACHE_VERSION, MARK, text_in], ensure_ascii=False)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()


def find_client() -> Path | None:
    """$BG_STRESS_CLIENT (that path or nothing), else installed_plugins.json, else the sibling checkout."""
    env = os.environ.get("BG_STRESS_CLIENT", "").strip()
    if env:
        path = Path(env).expanduser()
        return path if path.is_file() else None
    found = stress_clients.installed_plugin_file("bg-stress@", CLIENT_REL)
    if found:
        return found
    sibling = Path(__file__).resolve().parents[3] / "bg-stress" / CLIENT_REL
    return sibling if sibling.is_file() else None


def _constant_ok(name: str, value) -> bool:
    if name == "INFISICAL":
        return isinstance(value, list) and bool(value) and all(isinstance(v, str) for v in value)
    return isinstance(value, str) and bool(value)


def client_constants(path: Path) -> dict:
    """{"DEFAULT_URL", "INFISICAL", "LOGIN_HINT"} read from the module-level assignments with ast; StressError."""
    try:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"), filename=str(path))
    except (OSError, ValueError, SyntaxError):
        tree = None
    found: dict = {}
    for node in tree.body if tree else []:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        for t in targets:
            if isinstance(t, ast.Name) and t.id in CLIENT_NAMES:
                try:
                    found[t.id] = ast.literal_eval(value)
                except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
                    found.pop(t.id, None)
    for name in CLIENT_NAMES:
        if not _constant_ok(name, found.get(name)):
            raise StressError(f"bg-stress: {path}: no {name} constant readable (DEFAULT_URL, INFISICAL, LOGIN_HINT); "
                              "update the bg-stress plugin or set BG_STRESS_URL and BG_STRESS_API_KEY")
    return {name: found[name] for name in CLIENT_NAMES}


def _is_local(url: str) -> bool:
    return urllib.parse.urlparse(url).hostname in LOCAL_HOSTS


_KEY: str | None = None


def _reset_key() -> None:
    """Forget the key read in this process (tests)."""
    global _KEY
    _KEY = None


def _key_from_client(client: Path | None) -> str:
    if client is None:
        raise StressError("bg-stress: no API key: set BG_STRESS_API_KEY (no bg-stress plugin to read the key from)")
    consts = client_constants(client)
    login, command = consts["LOGIN_HINT"], consts["INFISICAL"]
    if shutil.which(command[0]) is None:
        raise StressError(f"bg-stress: no API key and no infisical CLI: install the infisical CLI, then {login}; "
                          "or set BG_STRESS_API_KEY")
    try:
        r = subprocess.run(command, capture_output=True, text=True, timeout=INFISICAL_TIMEOUT,
                           stdin=subprocess.DEVNULL)
        key = r.stdout.strip() if r.returncode == 0 else ""
    except FileNotFoundError:
        raise StressError(f"bg-stress: no API key and no infisical CLI: install the infisical CLI, then {login}; "
                          "or set BG_STRESS_API_KEY") from None
    except (subprocess.TimeoutExpired, OSError):
        key = ""
    if not key:
        raise StressError(f"bg-stress: no API key: set BG_STRESS_API_KEY, or run in a terminal: {login}")
    return key


def settings() -> tuple[str, Callable[[], str] | None]:
    """(base url, lazy key getter; None for a local url). Reads the bg-stress client only for what env lacks."""
    url = os.environ.get("BG_STRESS_URL", "").strip()
    client = None
    if not url:
        client = find_client()
        if client is None:
            raise StressError(NO_SERVER_KNOWN)
        url = client_constants(client)["DEFAULT_URL"]
    url = url.rstrip("/")
    if _is_local(url):
        return url, None

    def key() -> str:
        global _KEY
        if _KEY is None:
            env_key = os.environ.get("BG_STRESS_API_KEY", "").strip()
            _KEY = env_key or _key_from_client(client if client is not None else find_client())
        return _KEY

    return url, key


def _login_hint() -> str | None:
    """The client's LOGIN_HINT for the 401 text, None when no readable client is found."""
    client = find_client()
    if client is None:
        return None
    try:
        return client_constants(client)["LOGIN_HINT"]
    except StressError:
        return None


def _plain(word: str) -> str:
    return word.replace(GRAVE, "").replace(ACUTE, "").replace("+", "").casefold()


def doubtful(response: dict) -> list[dict]:
    """[{"word","source","conf","why": "conf"|"dali"}]: homograph/unknown (server) or model (bgm-stress) words with
    conf < LOW_CONF, every „дали" stressed on its first vowel (idx 0, why "dali": the verb is далѝ), and every
    other „дали" stressed (why "conf"): the server also marks the particle далѝ, with conf 1.0 (2026-10-29)."""
    out = []
    words = response.get("words") if isinstance(response, dict) else None
    for w in words if isinstance(words, list) else []:
        if not isinstance(w, dict):
            continue
        word, source, conf = w.get("word"), w.get("source"), w.get("conf")
        dali = isinstance(word, str) and _plain(word) == "дали"
        if dali and w.get("idx") == 0:
            why = "dali"
        elif dali and source != "given":
            why = "conf"               # „далѝ": the server gives it to the particle too, with conf 1.0
        elif source in ("homograph", "unknown", "model") and (conf if isinstance(conf, (int, float)) else 0) < LOW_CONF:
            why = "conf"
        else:
            continue
        out.append({"word": word, "source": source, "conf": conf, "why": why})
    return out


def late_dali(text_in: str, out: str) -> list[dict]:
    """doubtful's „далѝ" checks rebuilt from a cache entry's in/out (its words are not stored): every „дали" of out
    stressed off its first vowel and not marked in text_in. source/conf are what the server gave every „дали" it
    stressed (homograph, 1.0; 2026-10-29)."""
    plain, given = split_marks(text_in)
    plain_out, marks = split_marks(out)
    if plain != plain_out:
        return []
    found = []
    for m in LETTERS.finditer(plain):
        span = set(range(m.start(), m.end()))
        if m.group(0).casefold() == "дали" and not span & given and span & marks and m.start() + 1 not in marks:
            found.append({"word": m.group(0), "source": "homograph", "conf": 1.0, "why": "conf"})
    return found


def _server_error(e: urllib.error.HTTPError) -> str:
    try:
        body = json.loads(e.read().decode("utf-8", "replace"))
        msg = body.get("error", "") if isinstance(body, dict) else ""
    except (ValueError, OSError, AttributeError):
        msg = ""
    return str(msg) if msg else (e.reason if isinstance(e.reason, str) else "")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Follow no redirect: urllib would resend X-API-Key to the Location host, any host or plain http."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None                    # the 3xx then surfaces as an HTTPError


_OPENER = urllib.request.build_opener(_NoRedirect)


def _mask(text: str, secret: str | None) -> str:
    """The text with the API key replaced by ***: a secret never reaches a log."""
    return text.replace(secret, "***") if secret else text


def _post(url: str, key: Callable[[], str] | None, text: str) -> dict:
    """POST <url>/api/stress; one retry after RETRY_DELAY on a connection error or HTTP 503; no redirect.
    Every error text has the API key masked."""
    secret = key() if key is not None else None   # looked up before any socket opens; never printed
    try:
        return _post_once(url, secret, text)
    except StressError as e:
        raise StressError(_mask(str(e), secret)) from None


def _post_once(url: str, secret: str | None, text: str) -> dict:
    headers = {"Content-Type": "application/json"}
    if secret is not None:
        headers["X-API-Key"] = secret
    data = json.dumps({"text": text, "mark": MARK}, ensure_ascii=False).encode("utf-8")
    endpoint = f"{url}/api/stress"
    for attempt in (1, 2):
        req = urllib.request.Request(endpoint, data=data, headers=headers, method="POST")
        try:
            with _OPENER.open(req, timeout=TIMEOUT) as r:
                answer = json.loads(r.read().decode("utf-8"))
            if not isinstance(answer, dict) or not isinstance(answer.get("text"), str):
                raise StressError(f"bg-stress: HTTP 200 from {endpoint}: the answer has no text")
            return answer
        except urllib.error.HTTPError as e:
            if e.code == 503 and attempt == 1:
                time.sleep(RETRY_DELAY)
                continue
            if e.code == 401:
                login = _login_hint()
                fix = f"run {login}" if login else "set BG_STRESS_API_KEY"
                raise StressError(f"bg-stress: HTTP 401 from {endpoint}: the API key is wrong or old; {fix}") from None
            if 300 <= e.code < 400:
                where = e.headers.get("Location", "?") if e.headers else "?"
                raise StressError(f"bg-stress: HTTP {e.code} from {endpoint}: redirect to {where}; set BG_STRESS_URL "
                                  "to the final address") from None
            raise StressError(f"bg-stress: HTTP {e.code} from {endpoint}: {_server_error(e)}") from None
        except ValueError:
            raise StressError(f"bg-stress: HTTP 200 from {endpoint}: the answer is not JSON") from None
        except (urllib.error.URLError, OSError) as e:
            if attempt == 1:
                time.sleep(RETRY_DELAY)
                continue
            reason = e.reason if isinstance(e, urllib.error.URLError) else e
            raise StressError(f"bg-stress: no server at {url} ({reason}): the server did not answer, try again in a "
                              "minute; or set BG_STRESS_URL to a local bg-stress server") from None
    raise AssertionError("unreachable")


def pick_source() -> tuple[str, object]:
    """("server", (url, key getter)) when a bg-stress server is known, else ("bgm-stress", client path); StressError
    with NO_SERVER_KNOWN when neither is there."""
    if os.environ.get("BG_STRESS_URL", "").strip() or find_client() is not None:
        return "server", settings()
    bgm = stress_clients.find_bgm_client()
    if bgm is None:
        raise StressError(NO_SERVER_KNOWN)
    return "bgm-stress", bgm


class Stresser:
    """Stresses one text at a time: cache first, the server on a miss (network=True), entry written (write=True).

    hits: texts answered from the cache (disk or this process); calls: texts fetched from the server."""

    def __init__(self, cache_dir: Path | None, *, write: bool = True, network: bool = True):
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None
        self.write = write
        self.network = network
        self.hits = 0
        self.calls = 0
        self._memo: dict[str, dict] = {}
        self._source: tuple[str, object] | None = None

    @property
    def source_name(self) -> str:
        """bgm-stress when the local model answered this process's misses, else bg-stress."""
        return "bgm-stress" if self._source is not None and self._source[0] == "bgm-stress" else "bg-stress"

    def _path(self, text_in: str) -> Path | None:
        return self.cache_dir / f"{cache_name(text_in)}.json" if self.cache_dir is not None else None

    def _entry(self, text_in: str) -> dict | None:
        if text_in in self._memo:
            return self._memo[text_in]
        path = self._path(text_in)
        if path is None:
            return None
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not (isinstance(entry, dict) and entry.get("version") == STRESS_CACHE_VERSION
                and entry.get("mark") == MARK and entry.get("in") == text_in
                and isinstance(entry.get("out"), str) and isinstance(entry.get("check"), list)):
            return None
        self._memo[text_in] = entry
        return entry

    def _store(self, entry: dict) -> None:
        path = self._path(entry["in"])
        if path is None or not self.write:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.stem}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(entry, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, path)

    def stress(self, text_in: str) -> str:
        """The text with GRAVE marks; cached or fetched. StressError / StressPending.

        ACUTE -> GRAVE and the precomposed ѝ/ѐ split are applied first (idempotent); a text without a Cyrillic
        letter comes back as is, with no request and no entry."""
        text_in = _normal(text_in)
        if not has_cyrillic(text_in):
            return text_in
        entry = self._entry(text_in)
        if entry is not None:
            self.hits += 1
            return keep_given(text_in, entry["out"])   # also for an entry written before keep_given
        if not self.network:
            raise StressPending(text_in)
        if len(text_in) > MAX_CHARS:
            raise StressError(f"bg-stress: a line of {len(text_in)} characters is over the server limit of "
                              f"{MAX_CHARS}; split it")
        kind, answer = self._fetch(text_in)
        out = keep_given(text_in, _split_precomposed(answer["text"]))
        entry = {"version": STRESS_CACHE_VERSION, "mark": MARK, "in": text_in, "out": out,
                 "check": doubtful(answer),
                 "at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                 "source": kind}
        self.calls += 1
        self._memo[text_in] = entry
        self._store(entry)
        return out

    def _fetch(self, text_in: str) -> tuple[str, dict]:
        """(source kind, its answer {"text", "words"}) for one uncached text; StressError."""
        if self._source is None:
            self._source = pick_source()
        kind, where = self._source
        if kind == "server":
            url, key = where
            return kind, _post(url, key, text_in)
        try:
            return kind, stress_clients.run_bgm(where, text_in)
        except stress_clients.BgmError as e:
            raise StressError(str(e)) from None

    def checks(self, text_in: str) -> list[dict]:
        """The cache entry's check words, [] when there is no entry; plus late_dali for an entry written before the
        „далѝ" rule of doubtful."""
        entry = self._entry(_normal(text_in))
        if not entry:
            return []
        stored = list(entry["check"])
        if any(isinstance(c, dict) and c.get("why") == "conf" and _plain(str(c.get("word", ""))) == "дали"
               for c in stored):
            return stored
        return stored + late_dali(entry["in"], entry["out"])
