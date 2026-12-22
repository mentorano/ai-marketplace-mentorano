#!/usr/bin/env python3
"""Serve the owner review page on 127.0.0.1 and keep the owner's comments.

Usage: serve.py <review folder> [--port N] [--lan]     (no --port, or 0: a free port)

Serves the folder read-only. POST /comments with {"id", "verdict", "text", "comment_id", "author"}
appends the comment with its time to <folder>/comments.jsonl. `comment_id` is the page's own unique
ID of the comment (8–64 letters, digits or `-`, not used yet, else 400); a POST without it is stored
without it, as the rows written before it existed. `author` is tester or session (say.py), with an
agent's own verdicts; without it the comment is the owner's. `folder`, when sent, must be this
review folder: after a restart the port of a stopped page can belong to another one.
POST /comments with {"event": remove | restore | edit, "ref", "text" (edit)} changes an earlier
comment by appending the change; a change that changes nothing writes nothing. Only the owner's
comments can be edited. GET /comments returns the comments that stand now, each with its `ref` and
`author`.
`id` must be a section of sections.json and `verdict` one of its mode (review: ok, change,
question; accept: Works, Problem, question); a verdict that needs a text (all but ok and Works)
with an empty one is refused (400); a text over MAX_TEXT characters is refused (413), never cut.
--lan: also reachable from the owner's phone on the same local network. The server listens on
every interface; a request from another machine needs the random key of this start, given once
in the LAN link (?k=<key>) and kept in a cookie after that. No network found → loopback only.
On start it writes <folder>/server.json ({"url", "lan_url" (null without --lan or a network),
"port", "pid", "started"}), prints `READY <url>` and, with a LAN address, `LAN <lan url>`.
Standard library only; the file name stays serve.py, so a process check that looks for it
(captain's R14) still finds it.
"""
from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import socket
import sys
import threading
from datetime import datetime
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from review_common import (AGENTS, COMMENTS, EVENTS, OWNER, SECTIONS, SERVER, BadInput, all_comments,
                           apply_change, load_sections, mode_of, needs_text, read_comments,
                           standing_comments, verdicts)

HOST = "127.0.0.1"
ANY = "0.0.0.0"
COOKIE = "review_key"
MAX_TEXT = 20_000
COMMENT_ID = re.compile(r"[A-Za-z0-9-]{8,64}")
# room for MAX_TEXT characters at their longest JSON form (\uXXXX\uXXXX, 12 bytes) plus the rest
MAX_BODY = 12 * MAX_TEXT + 10_000


class Refused(ValueError):
    """A comment or a change the server does not take; the message goes back to the sender."""


class Handler(SimpleHTTPRequestHandler):
    lock = threading.Lock()

    def __init__(self, *args, folder: Path, quiet: bool, **kwargs):
        self.folder = Path(folder).resolve()
        self.quiet = quiet
        super().__init__(*args, directory=str(folder), **kwargs)

    def log_message(self, format, *args):
        if not self.quiet:
            super().log_message(format, *args)

    def _json(self, code: int, obj) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _own_origins(self) -> set[str]:
        port = self.server.server_address[1]
        hosts = [HOST, "localhost"] + ([self.server.lan_ip] if self.server.lan_ip else [])
        return {f"http://{host}:{port}" for host in hosts}

    def _local_request(self) -> bool:
        """The Host is this server, a browser's Origin, when sent, is this page, and a client
        from another machine (--lan) holds the key of this start."""
        host = self.headers.get("Host", "")
        if f"http://{host}" not in self._own_origins():
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin not in self._own_origins():
            return False
        return self.client_address[0] in self.server.local_clients or self._has_key()

    def _has_key(self) -> bool:
        """The key from the link (?k=, then remembered in a cookie) or from that cookie."""
        if not self.server.token:
            return False
        token = self.server.token.encode()
        # compared as bytes: compare_digest refuses a str that is not ASCII (?k=%D0%AF)
        given = parse_qs(urlsplit(self.path).query).get("k", [""])[0]
        if given and hmac.compare_digest(given.encode(), token):
            self._set_cookie = True
            return True
        for part in self.headers.get("Cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == cookie_name(self.server) and hmac.compare_digest(value.encode(), token):
                return True
        return False

    def translate_path(self, path: str) -> str:
        """The static path, refused (a name that does not exist) when it resolves outside the
        folder, e.g. through a symlink."""
        local = super().translate_path(path)
        real = Path(local).resolve()
        if real != self.folder and self.folder not in real.parents:
            return str(self.folder / ".outside-refused" / "missing")  # → 404
        return local

    def end_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        if getattr(self, "_set_cookie", False):
            self.send_header("Set-Cookie", f"{cookie_name(self.server)}={self.server.token}; "
                                           "Path=/; HttpOnly; SameSite=Strict")
            self._set_cookie = False
        super().end_headers()

    def do_GET(self):
        if not self._local_request():
            return self._json(403, {"error": "local requests only"})
        if self.path.split("?")[0] == "/comments":
            return self._json(200, [public(c) for c in standing_comments(read_comments(self.folder))])
        return super().do_GET()

    def do_HEAD(self):
        if not self._local_request():
            return self._json(403, {"error": "local requests only"})
        return super().do_HEAD()

    def do_POST(self):
        if not self._local_request():
            return self._json(403, {"error": "local requests only"})
        if self.path.split("?")[0] != "/comments":
            return self._json(404, {"error": "not found"})
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._json(400, {"error": "bad Content-Length"})
        if size <= 0 or size > MAX_BODY:
            return self._json(413 if size > MAX_BODY else 400, {"error": "body size"})
        try:
            data = json.loads(self.rfile.read(size).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._json(400, {"error": "bad json"})
        if not isinstance(data, dict):
            return self._json(400, {"error": "an object is needed"})
        text = data.get("text", "")
        if not isinstance(text, str):
            return self._json(400, {"error": "text must be a string"})
        text = text.strip()
        if len(text) > MAX_TEXT:  # refused, not cut: the page keeps the owner's text in its box
            return self._json(413, {"error": f"text over {MAX_TEXT} characters"})
        try:
            # one writer at a time: what a change is checked against is still so when it is written
            with self.lock:
                comment = self._change(data, text) if "event" in data else self._comment(data, text)
        except Refused as error:
            return self._json(400, {"error": str(error)})
        return self._json(200, comment)

    def _comment(self, data: dict, text: str) -> dict:
        """Store a new comment; the comment as GET gives it."""
        if data.get("folder", str(self.folder)) != str(self.folder):
            raise Refused("this port serves another review page")
        author = data.get("author", OWNER)
        if not isinstance(author, str) or author not in (OWNER, *AGENTS):
            raise Refused(f"author must be one of {', '.join(AGENTS)}")
        self._check_comment({**data, "author": author}, text)
        check_comment_id(data)
        comments = all_comments(read_comments(self.folder))
        if "comment_id" in data and any(c["ref"] == data["comment_id"] for c in comments):
            raise Refused("comment_id is already used")
        row = {"ts": now(), "id": data["id"], "verdict": data["verdict"], "text": text}
        if "comment_id" in data:
            row["comment_id"] = data["comment_id"]
        if author != OWNER:
            row["author"] = author
        self._append(row)
        return public(all_comments(read_comments(self.folder))[-1])

    def _change(self, data: dict, text: str) -> dict:
        """Store a change of an earlier comment, unless it changes nothing; the comment after it."""
        event, ref = data["event"], data.get("ref")
        if event not in EVENTS:
            raise Refused(f"event must be one of {', '.join(EVENTS)}")
        comment = next((c for c in all_comments(read_comments(self.folder)) if c["ref"] == ref), None)
        if comment is None:
            raise Refused("unknown comment")
        change = {"ts": now(), "event": event, "ref": ref, "id": comment.get("id")}
        if event == "edit":
            self._check_edit(comment, text)
            change["text"] = text
            changes = text != comment.get("text")
        else:
            changes = bool(comment.get("removed")) == (event == "restore")
        if changes:
            self._append(change)
            apply_change(comment, change)
        return public(comment)

    def _check_edit(self, comment: dict, text: str) -> None:
        if comment.get("removed"):
            raise Refused("the comment is removed")
        if comment["author"] != OWNER:
            raise Refused("only the owner's comments can be edited")
        self._check_comment(comment, text)

    def _append(self, row: dict) -> None:
        """Called with the lock held."""
        line = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
        with open(self.folder / COMMENTS, "ab+") as log:
            log.write(end_of_cut_line(log) + line)  # append mode: the write goes to the end whatever was read

    def _check_comment(self, comment: dict, text: str) -> None:
        """Refused when sections.json, read once now, does not take this comment with this text."""
        sid, verdict, author = comment.get("id"), comment.get("verdict"), comment["author"]
        data = self._sections()
        if data is None or not isinstance(sid, str) or sid not in {s["id"] for s in data["sections"]}:
            raise Refused("unknown section id")
        mode = mode_of(data)
        if verdict not in verdicts(mode, author):
            raise Refused(f"verdict must be one of {', '.join(verdicts(mode, author))}")
        if needs_text(mode, verdict, author) and not text:
            raise Refused(f'"{verdict}" needs a text')

    def _sections(self) -> dict | None:
        # read once at every POST: a rebuilt page needs no restart
        try:
            return load_sections(self.folder / SECTIONS)
        except BadInput:
            return None


def end_of_cut_line(log) -> bytes:
    """A newline when the last line was cut by a crash, so it never swallows the next row."""
    if log.seek(0, os.SEEK_END) == 0:
        return b""
    log.seek(-1, os.SEEK_END)
    return b"" if log.read(1) == b"\n" else b"\n"


def check_comment_id(data: dict) -> None:
    """The page's comment ID may be absent; when present it must fit (null does not)."""
    comment_id = data.get("comment_id")
    if "comment_id" in data and not (isinstance(comment_id, str) and COMMENT_ID.fullmatch(comment_id)):
        raise Refused("comment_id must be 8-64 letters, digits or -")


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def public(comment: dict) -> dict:
    """A comment as the page gets it."""
    return {k: v for k, v in comment.items() if k != "line"}


def cookie_name(server) -> str:
    # a browser shares cookies across ports of one host: one name per server keeps two pages apart
    return f"{COOKIE}_{server.server_address[1]}"


def usable(ip: str) -> bool:
    return not ip.startswith(("127.", "169.254.")) and ip != ANY


def find_lan_ip() -> str | None:
    """This machine's address on its local network: the source address the system picks toward
    a private address (a UDP connect sends no packet); with no route for that (a network with no
    default route), an IPv4 address of this host's name. None when there is no such network."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("10.255.255.255", 1))
            ip = probe.getsockname()[0]
            if usable(ip):
                return ip
        except OSError:
            pass
    try:
        names = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return None
    return next((info[4][0] for info in names if usable(info[4][0])), None)


def make_server(folder: Path, port: int = 0, quiet: bool = False, lan_ip: str | None = None,
                bind: str | None = None) -> ThreadingHTTPServer:
    """Loopback only by default. With `lan_ip`, it listens on every interface (or on `bind`)
    and a client that is not loopback needs `server.token`."""
    folder = Path(folder).resolve()
    if not folder.is_dir():
        raise BadInput(f"{folder}: no such folder")
    handler = partial(Handler, folder=folder, quiet=quiet)
    server = ThreadingHTTPServer((bind or (ANY if lan_ip else HOST), port), handler)
    server.lan_ip = lan_ip
    server.token = secrets.token_urlsafe(16) if lan_ip else None
    server.local_clients = {HOST}
    return server


def lan_url(server: ThreadingHTTPServer) -> str | None:
    if not server.lan_ip:
        return None
    return f"http://{server.lan_ip}:{server.server_address[1]}/index.html?k={server.token}"


def main(argv: list[str]) -> int:
    args = list(argv)
    port = 0
    lan = "--lan" in args
    if lan:
        args.remove("--lan")
    if "--port" in args:
        at = args.index("--port")
        try:
            port = int(args[at + 1])
        except (IndexError, ValueError):
            print("--port needs a number", file=sys.stderr)
            return 2
        del args[at:at + 2]
    if len(args) != 1 or args[0] in ("-h", "--help"):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    folder = Path(args[0]).resolve()
    lan_ip = find_lan_ip() if lan else None
    if lan and not lan_ip:
        print("NO LAN: no local network address found; serving on 127.0.0.1 only", file=sys.stderr)
    try:
        load_sections(folder / SECTIONS)
        server = make_server(folder, port, lan_ip=lan_ip)
    except BadInput as error:
        print(error, file=sys.stderr)
        return 2
    except OSError as error:
        print(f"cannot bind port {port}: {error}", file=sys.stderr)
        return 1
    url = f"http://{HOST}:{server.server_address[1]}/index.html"
    info = {"url": url, "lan_url": lan_url(server), "port": server.server_address[1],
            "pid": os.getpid(), "started": datetime.now().astimezone().isoformat(timespec="seconds")}
    (folder / SERVER).write_text(json.dumps(info, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"READY {url}", flush=True)
    if info["lan_url"]:
        print(f"LAN {info['lan_url']}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
