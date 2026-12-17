#!/usr/bin/env python3
"""A stub bg-stress server for the narrated-video tests: no model, no network beyond 127.0.0.1.

POST /api/stress {"text", "mark"} answers {"text", "plain", "words", "seconds"}: U+0300 goes after the first vowel
of every Cyrillic word with two or more vowels (idx 0; `idx` picks another vowel, the last one at most); a word that
already carries U+0300/U+0301/+ is kept and comes back with source "given". Other words get the configurable
`source`/`conf`. `ignore_given` answers like the real server did on 2026-10-29 for „сѐ": an input mark is dropped
and the word is stressed as if unmarked (a one-vowel word then comes back with no mark).

    with StressStub() as stub:              # binds 127.0.0.1, port 0 (never a fixed port)
        os.environ["BG_STRESS_URL"] = stub.url
        ...
        stub.requests                       # every POST body, in order
        stub.headers                        # every POST's headers, in order; names case-insensitive
                                            # (urllib sends "X-api-key"), so .get("X-API-Key") works

Knobs (set before or between requests): source, conf, delay (seconds before answering), fail_first (how many
first POSTs answer 503), idx, ignore_given, status (answer every POST with this code and {"error": error}), error,
location (answer every POST with `status` or 302 and this Location header).

    python3 tests/narrated_stress_stub.py   # serves until killed; prints the URL on the first line
"""
from __future__ import annotations

import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GRAVE = "̀"
VOWELS = set("аеиоуъюяѝѐ" "АЕИОУЪЮЯЍЀ")
WORD = re.compile("[Ѐ-ӿ̀́+]+")
MARKS = (GRAVE, "́", "+")


def stub_words(text: str, source: str = "dictionary", conf: float = 1.0, idx: int = 0,
               ignore_given: bool = False) -> tuple[str, list[dict]]:
    """(marked text, words) the stub answers for this text."""
    out, words, pos = [], [], 0
    for m in WORD.finditer(text):
        out.append(text[pos:m.start()])
        word = m.group(0)
        if ignore_given:
            word = word.replace(GRAVE, "").replace("\u0301", "").replace("+", "")
        vowels = [i for i, c in enumerate(word) if c in VOWELS]
        if any(mk in word for mk in MARKS):
            out.append(word)
            words.append({"word": word, "start": m.start(), "end": m.end(), "idx": given_idx(word), "source": "given",
                          "conf": 1.0})
        elif len(vowels) >= 2:
            k = min(idx, len(vowels) - 1)
            i = vowels[k] + 1
            out.append(word[:i] + GRAVE + word[i:])
            words.append({"word": word, "start": m.start(), "end": m.end(), "idx": k, "source": source,
                          "conf": conf})
        else:
            out.append(word)
        pos = m.end()
    out.append(text[pos:])
    return "".join(out), words


def given_idx(word: str) -> int:
    """Index among the word's vowels of the owner-marked one: the vowel before U+0300/U+0301, after a "+"."""
    pos = min(word.index(mk) for mk in MARKS if mk in word)
    before = sum(1 for c in word[:pos] if c in VOWELS)
    return before if word[pos] == "+" else max(before - 1, 0)


def stub_mark(text: str) -> str:
    """The marked text the stub answers for this text."""
    return stub_words(text)[0]


class StressStub:
    def __init__(self, *, source: str = "dictionary", conf: float = 1.0, delay: float = 0.0, fail_first: int = 0,
                 status: int | None = None, error: str = "stub error", location: str | None = None,
                 idx: int = 0, ignore_given: bool = False):
        self.source, self.conf, self.delay = source, conf, delay
        self.idx, self.ignore_given = idx, ignore_given
        self.fail_first, self.status, self.error = fail_first, status, error
        self.location = location
        self.requests: list[dict] = []
        self.headers: list[dict] = []
        self.lock = threading.Lock()
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, code: int, body: dict, location: str | None = None):
                data = json.dumps(body, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                if location:
                    self.send_header("Location", location)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.reply(200, {"model": "stub", "device": "cpu", "dictionary": 0})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                with stub.lock:
                    stub.requests.append(body)
                    stub.headers.append(self.headers)   # HTTPMessage: case-insensitive names
                    fail = stub.fail_first > 0
                    if fail:
                        stub.fail_first -= 1
                if stub.delay:
                    time.sleep(stub.delay)
                if fail:
                    return self.reply(503, {"error": "cold start"})
                if stub.location:
                    return self.reply(stub.status or 302, {"error": "moved"}, stub.location)
                if stub.status is not None:
                    return self.reply(stub.status, {"error": stub.error})
                if self.path != "/api/stress":
                    return self.reply(404, {"error": f"no route {self.path}"})
                text = body.get("text", "")
                marked, words = stub_words(text, stub.source, stub.conf, stub.idx, stub.ignore_given)
                self.reply(200, {"text": marked, "plain": text, "words": words, "seconds": 0.01})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.thread: threading.Thread | None = None

    def start(self) -> "StressStub":
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def __enter__(self) -> "StressStub":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()


if __name__ == "__main__":
    s = StressStub()
    print(s.url, flush=True)
    try:
        s.server.serve_forever()
    except KeyboardInterrupt:
        sys.exit(0)
