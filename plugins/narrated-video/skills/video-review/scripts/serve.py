#!/usr/bin/env python3
"""The local review page of one video: the static UI from app/, the review file API and the media files.

Usage:
  serve.py <target> [--teaser] [--port 8765] [--no-open]

<target> as for review.py. Binds 127.0.0.1 only; a taken port → the next 10 ports, then exit 2. Creates the
review file on the first start. app/ is found next to this script's folder, never in the current directory.

Guards (each a 403): a Host other than 127.0.0.1:<port> or localhost:<port>; on POST/PATCH/DELETE an
Origin that is present and not that same address. A body with another Content-Type than the endpoint's
(application/json, or image/png for frames) → 415. No CORS headers.

Segment review (a pitch video built by `build.py assemble`): GET /api/segments?version=n lists the pieces,
GET /takes/<n>/<name> plays one take of version n's take folder (listed keys only), POST and DELETE
/api/segments/<id>/accept set and remove the owner's accept. The server reads pieces and takes only: it
never writes into the take or piece folders and takes no build lock.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import re
import shutil
import subprocess
import sys
import webbrowser
from fractions import Fraction
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import review  # noqa: E402
from review import ReviewError  # noqa: E402

APP_DIR = HERE.parent / "app"
HOST = "127.0.0.1"
PORT_TRIES = 11
MAX_JSON = 1 << 20
MAX_PNG = 20 << 20
CHUNK = 1 << 16
COMMENT = re.compile(r"/api/comments/(c\d+)")
FRAME = re.compile(r"/api/frames/(c\d+)")
ACCEPT = re.compile(r"/api/segments/([A-Za-z0-9_-]+)/accept")
TAKES = re.compile(r"/takes/([0-9]+)/([^/]*)")
TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime",
         ".wav": "audio/wav", ".m4a": "audio/mp4", ".mp3": "audio/mpeg", ".png": "image/png",
         ".jpg": "image/jpeg", ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".json": "application/json", ".svg": "image/svg+xml"}


def content_type(path):
    return TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def under(root, rel_path):
    """root/rel_path when it stays inside root (after resolving .. and links), else None."""
    root = root.resolve()
    path = (root / rel_path).resolve()
    return path if path == root or path.is_relative_to(root) else None


_PROBED = {}  # (path, mtime) -> probe result, so a session reload does not run ffprobe again


def probe(video):
    """{fps, width, height, duration} of the first video stream from ffprobe, or None."""
    cache = _PROBED
    if not shutil.which("ffprobe") or not video.is_file():
        return None
    key = (str(video), video.stat().st_mtime)
    if key not in cache:
        cache[key] = None
        try:
            out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                  "stream=width,height,r_frame_rate:format=duration", "-of", "json", str(video)],
                                 capture_output=True, text=True, timeout=20, check=True).stdout
            data = json.loads(out)
            s = data["streams"][0]
            cache[key] = {"fps": round(float(Fraction(s["r_frame_rate"])), 3), "width": int(s["width"]),
                          "height": int(s["height"]), "duration": round(float(data["format"]["duration"]), 3)}
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, ZeroDivisionError):
            pass
    return cache[key]


class Handler(BaseHTTPRequestHandler):
    server_version = "video-review"

    # ------------------------------------------------------------ plumbing

    def log_message(self, fmt, *args):
        if not self.server.quiet:
            super().log_message(fmt, *args)

    def send_json(self, code, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not getattr(self, "head_only", False):
            self.wfile.write(body)

    def error(self, code, msg):
        self.drain()
        self.send_json(code, {"error": msg})

    def drain(self):
        """Reads an unread request body before an error answer: closing on unread bytes can reset the
        connection before the client reads the answer. A body over the frame limit is left (413)."""
        if getattr(self, "body_read", False):
            return
        self.body_read = True
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return
        if 0 < length <= MAX_PNG:
            self.rfile.read(length)

    def allowed(self):
        port = self.server.server_address[1]
        return {f"127.0.0.1:{port}", f"localhost:{port}"}

    def guard(self, mutation):
        """Sends the 403 and returns False when the Host (or, on a mutation, the Origin) is foreign."""
        if self.headers.get("Host") not in self.allowed():
            self.error(403, "forbidden host")
            return False
        origin = self.headers.get("Origin")
        if mutation and origin is not None and origin not in {f"http://{h}" for h in self.allowed()}:
            self.error(403, "forbidden origin")
            return False
        return True

    def body(self, ctype, limit):
        """The request body when its Content-Type is `ctype` and it fits `limit`; raises ReviewError."""
        got = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if got != ctype:
            raise ReviewError(f"expected Content-Type {ctype}", 415)
        try:
            length = int(self.headers.get("Content-Length") or "")
        except ValueError:
            raise ReviewError("Content-Length required", 400)
        if length < 0:
            raise ReviewError("Content-Length must not be negative", 400)
        if length > limit:
            raise ReviewError(f"body over {limit} bytes", 413)
        self.body_read = True
        data = self.rfile.read(length)
        if len(data) != length:
            raise ReviewError("body shorter than its Content-Length", 400)
        return data

    def json_body(self):
        try:
            data = json.loads(self.body("application/json", MAX_JSON).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ReviewError("body: invalid JSON", 400)
        if not isinstance(data, dict):
            raise ReviewError("body: expected a JSON object", 400)
        return data

    def handle_api(self, method):
        if not self.guard(mutation=method != "GET"):
            return
        try:
            self.route(method, urlsplit(self.path))
        except ReviewError as e:
            self.error(e.code, str(e))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa: BLE001 - the page gets a JSON error instead of a dropped connection
            self.error(500, f"{type(e).__name__}: {e}")

    def do_GET(self):  # noqa: N802
        self.handle_api("GET")

    def do_HEAD(self):  # noqa: N802
        # The headers a GET would send, no body: a publish checks the live video with HEAD (it answered 501 before).
        self.head_only = True   # (one handler serves every request of a keep-alive connection: reset it after)
        try:
            self.handle_api("GET")
        finally:
            self.head_only = False

    def do_POST(self):  # noqa: N802
        self.handle_api("POST")

    def do_PATCH(self):  # noqa: N802
        self.handle_api("PATCH")

    def do_DELETE(self):  # noqa: N802
        self.handle_api("DELETE")

    # ------------------------------------------------------------ routes

    def route(self, method, url):
        path, rp = url.path, self.server.review_path
        if method == "GET":
            if path == "/" or path == "/index.html":
                return self.send_file(self.server.app_dir, "index.html", static=True)
            if path.startswith("/app/"):
                return self.send_file(self.server.app_dir, unquote(path[len("/app/"):]), static=True)
            if path.startswith("/media/"):
                return self.send_file(rp.parent, unquote(path[len("/media/"):]))
            if path == "/api/session":
                return self.send_json(200, self.session())
            if path == "/api/manifest":
                return self.send_json(200, self.manifest(parse_qs(url.query)))
            if path == "/api/segments":
                return self.send_json(200, review.segments_listing(rp, self.version_query(parse_qs(url.query))))
            m = TAKES.fullmatch(path)
            if m:
                return self.send_file(*review.take_path(rp, int(m.group(1)), m.group(2)))
        elif method == "POST":
            if path == "/api/comments":
                data = self.json_body()
                version = data.get("version")
                if not isinstance(version, int) or isinstance(version, bool):
                    raise ReviewError("version: expected an integer", 400)
                return self.send_json(201, review.add_comment(rp, version, data.get("anchor"), data.get("text")))
            m = FRAME.fullmatch(path)
            if m:
                png = self.body("image/png", MAX_PNG)
                if not png.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise ReviewError("body: not a PNG", 400)
                return self.send_json(200, review.save_frame(rp, m.group(1), png))
            m = ACCEPT.fullmatch(path)
            if m:
                data = self.json_body()
                extra = set(data) - {"version", "note"}
                if extra:
                    raise ReviewError(f"body: unknown {', '.join(sorted(extra))}; expected {{version, note?}}", 400)
                entry = review.accept_segment(rp, m.group(1), data.get("version"), data.get("note"))
                return self.send_json(200, entry)
        elif method == "PATCH":
            m = COMMENT.fullmatch(path)
            if m:
                return self.send_json(200, self.patch(m.group(1), self.json_body()))
        elif method == "DELETE":
            m = COMMENT.fullmatch(path)
            if m:
                # No body is needed; a Content-Type, when sent, must still be JSON.
                if self.headers.get("Content-Type") is not None:
                    self.json_body()
                review.delete_comment(rp, m.group(1))
                return self.send_json(200, {"deleted": m.group(1)})
            m = ACCEPT.fullmatch(path)
            if m:
                if self.headers.get("Content-Type") is not None:
                    self.json_body()
                review.unaccept_segment(rp, m.group(1))
                return self.send_json(200, {"unaccepted": m.group(1)})
        raise ReviewError(f"no route {method} {path}", 404)

    def session(self):
        rp = self.server.review_path
        doc = review.load(rp)
        n = doc["current_version"]
        video = rp.parent / review.find_version(doc, n)["video"]
        return {"review": doc, "manifest": review.version_manifest(rp, doc, n), "versions": doc["versions"],
                "subject": doc["subject"], "media": probe(video)}

    @staticmethod
    def version_query(query):
        try:
            return int(query["version"][0])
        except (KeyError, IndexError, ValueError):
            raise ReviewError("version: expected ?version=<n>", 400)

    def manifest(self, query):
        n = self.version_query(query)
        rp = self.server.review_path
        doc = review.load(rp)
        man = review.version_manifest(rp, doc, n)
        if man is None:
            raise ReviewError(f"version {n} has no readable manifest", 404)
        return man

    def patch(self, cid, data):
        rp = self.server.review_path
        if "status" in data:
            extra = set(data) - {"status", "note", "version"}
            if extra:
                raise ReviewError("a status change carries only status, note and version", 400)
            if "version" not in data:
                raise ReviewError("version: required for a status change (the version shown)", 400)
            version = data.get("version")
            if not isinstance(version, int) or isinstance(version, bool):
                raise ReviewError("version: expected an integer", 400)
            return review.set_status(rp, cid, data["status"], data.get("note"), "owner", version)
        return review.update_comment(rp, cid, data)

    # ------------------------------------------------------------ files

    def send_file(self, root, rel_path, static=False):
        path = under(root, rel_path)
        if path is None:
            raise ReviewError("path outside the served folder", 403)
        if not path.is_file():
            raise ReviewError("app/ is missing" if static and not root.is_dir() else f"not found: {rel_path}", 404)
        size = path.stat().st_size
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        if rng:
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", rng.strip())
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
                else:
                    start = max(0, size - int(m.group(2)))
            if not m or not (m.group(1) or m.group(2)) or start >= size or start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        length = end - start + 1 if size else 0
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", content_type(path))
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-cache")
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if getattr(self, "head_only", False):
            return
        with path.open("rb") as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(CHUNK, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, review_path, app_dir, quiet):
        self.review_path, self.app_dir, self.quiet = review_path, app_dir, quiet
        super().__init__(address, Handler)


def make_server(target, port=8765, app_dir=None, teaser=False, quiet=False):
    """Creates the review file when missing and binds the first free port of port..port+10 on 127.0.0.1.

    Port 0 binds any free port (the tests use it). Raises ReviewError on a bad target, OSError when no
    port is free."""
    review_path = review.open_review(target, teaser, create=True)
    app = Path(app_dir) if app_dir else APP_DIR
    last = None
    for p in ([0] if port == 0 else range(port, port + PORT_TRIES)):
        try:
            return Server((HOST, p), review_path, app, quiet)
        except OSError as e:
            last = e
    raise OSError(f"ports {port}-{port + PORT_TRIES - 1} on {HOST} are all taken ({last}); pass --port")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("target")
    ap.add_argument("--teaser", action="store_true", help="a tutorial VIDEO_DIR target: the teaser manifest")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true", help="do not open the browser")
    args = ap.parse_args(argv)
    try:
        server = make_server(args.target, args.port, teaser=args.teaser)
    except (ReviewError, OSError) as e:
        print(str(e), file=sys.stderr)
        return 2
    url = f"http://{HOST}:{server.server_address[1]}/"
    print(f"video-review: {url}  (review file {server.review_path}; Ctrl+C stops)", flush=True)
    if not args.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
