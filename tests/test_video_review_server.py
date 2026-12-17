#!/usr/bin/env python3
"""Tests for plugins/narrated-video/skills/video-review/scripts/serve.py (the local review server).

Starts the server on a free 127.0.0.1 port in a thread, with a dummy app/ in a temp folder. No ffmpeg needed
(session.media is null without ffprobe), no network beyond 127.0.0.1.

Run:  python3 tests/test_video_review_server.py
"""
from __future__ import annotations

import hashlib
import http.client
import importlib.util
import json
import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "plugins" / "narrated-video" / "skills" / "video-review" / "scripts"
sys.path.insert(0, str(SCRIPTS))


def load_module():
    spec = importlib.util.spec_from_file_location("serve", SCRIPTS / "serve.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["serve"] = module
    spec.loader.exec_module(module)
    return module


serve = load_module()
rm = sys.modules["review_manifest"]

VIDEO = bytes(range(256)) * 4
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def manifest():
    return {
        "format": "narrated-video-manifest", "version": 1, "skill": "pitch-video", "video": "pitch.mp4",
        "duration": 10.0, "width": 320, "height": 180, "fps": 30,
        "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "inputs": [{"role": "storyboard", "path": "pitch.json"}],
        "rebuild": {"cwd": ".", "env": {}, "commands": ["python3 \"$S/build.py\" build pitch.json"]},
        "tracks": [{"id": "narration", "kind": "narration", "label": "Narration", "timing": "exact",
                    "items": [{"id": "seg-0.s0", "a": 1.0, "b": 4.0, "text": "What the voice says",
                               "ref": {"file": "pitch.json", "path": "segments[0].say[0]"}}]}],
    }


class ServerBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.dir = root / "video"
        self.dir.mkdir()
        (self.dir / "pitch.json").write_text("{}", encoding="utf-8")
        (self.dir / "pitch.mp4").write_bytes(VIDEO)
        rm.write(self.dir / "pitch.manifest.json", manifest())
        (root / "secret.txt").write_text("no")
        self.app = root / "app"
        self.app.mkdir()
        (self.app / "index.html").write_text("<!doctype html><title>review</title>", encoding="utf-8")
        (self.app / "lib.js").write_text("export const x = 1;\n", encoding="utf-8")
        self.server = serve.make_server(self.dir / "pitch.mp4", port=0, app_dir=self.app, quiet=True)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def request(self, method, path, body=None, headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", host or f"127.0.0.1:{self.port}")
            data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
            hdrs = dict(headers or {})
            if isinstance(body, (dict, list)):
                hdrs.setdefault("Content-Type", "application/json")
            if data is not None:
                hdrs["Content-Length"] = str(len(data))
            for k, v in hdrs.items():
                conn.putheader(k, v)
            conn.endheaders(data)
            res = conn.getresponse()
            raw = res.read()
            return res.status, dict(res.getheaders()), raw
        finally:
            conn.close()

    def json(self, method, path, body=None, headers=None):
        status, _, raw = self.request(method, path, body, headers)
        return status, (json.loads(raw) if raw else None)


class ServerTest(ServerBase):
    def test_review_file_created_and_session(self):
        self.assertTrue((self.dir / "pitch.review.json").is_file())
        status, s = self.json("GET", "/api/session")
        self.assertEqual(status, 200)
        self.assertEqual(s["subject"], {"type": "skill", "manifest": "pitch.manifest.json"})
        self.assertEqual(s["manifest"]["video"], "pitch.mp4")
        self.assertEqual(s["versions"][0]["n"], 1)
        self.assertEqual(s["review"]["current_version"], 1)
        self.assertIn("media", s)
        if s["media"] is not None:
            self.assertEqual(set(s["media"]), {"fps", "width", "height", "duration"})
        status, m = self.json("GET", "/api/manifest?version=1")
        self.assertEqual((status, m["skill"]), (200, "pitch-video"))
        self.assertEqual(self.json("GET", "/api/manifest?version=5")[0], 404)
        self.assertEqual(self.json("GET", "/api/manifest")[0], 400)

    def test_static_app(self):
        status, headers, raw = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"<title>review</title>", raw)
        self.assertTrue(headers["Content-Type"].startswith("text/html"))
        status, headers, _ = self.request("GET", "/app/lib.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers["Content-Type"])
        self.assertEqual(self.request("GET", "/app/../secret.txt")[0], 403)
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_comment_crud_status_and_frame(self):
        status, c = self.json("POST", "/api/comments",
                              {"version": 1, "anchor": {"t": 2.0, "track": "narration", "item": "seg-0.s0"},
                               "text": "too fast"})
        self.assertEqual(status, 201)
        self.assertEqual((c["id"], c["status"]), ("c1", "open"))
        self.assertEqual(c["anchor"]["item_text"], "What the voice says")
        self.assertEqual(c["anchor"]["ref"], {"file": "pitch.json", "path": "segments[0].say[0]"})

        status, c = self.json("PATCH", "/api/comments/c1", {"text": "slower", "anchor": {"t": 2.5}})
        self.assertEqual((status, c["text"], c["anchor"]["t"]), (200, "slower", 2.5))
        status, c = self.json("PATCH", "/api/comments/c1", {"frame": {"shapes": [{"type": "rect", "x": 0.1,
                                                                                 "y": 0.1, "w": 0.2, "h": 0.2}]}})
        self.assertEqual((status, len(c["frame"]["shapes"])), (200, 1))

        # status changes: a missing note for wontfix is a 409, an unknown version a 400
        self.assertEqual(self.json("PATCH", "/api/comments/c1", {"status": "wontfix", "version": 1})[0], 409)
        self.assertEqual(self.json("PATCH", "/api/comments/c1",
                                   {"status": "closed", "note": "ok", "version": 99})[0], 400)
        self.assertEqual(self.json("PATCH", "/api/comments/c1", {"status": "addressed", "note": "x"})[0], 400)
        status, c = self.json("PATCH", "/api/comments/c1", {"status": "wontfix", "note": "on purpose", "version": 1})
        self.assertEqual(status, 200)
        self.assertEqual(c["resolution"]["by"], "owner")
        self.assertEqual(c["resolution"]["version"], 1)
        status, c = self.json("PATCH", "/api/comments/c1", {"status": "open", "version": 1})
        self.assertEqual([h["status"] for h in c["history"]], ["wontfix", "open"])

        status, _, raw = self.request("POST", "/api/frames/c1", PNG, {"Content-Type": "image/png"})
        self.assertEqual(status, 200, raw)
        frame = self.dir / "pitch.review" / "frames" / "c1.png"
        self.assertEqual(frame.read_bytes(), PNG)
        self.assertEqual(json.loads(raw)["frame"]["image"], "pitch.review/frames/c1.png")
        status, headers, raw = self.request("GET", "/media/pitch.review/frames/c1.png")
        self.assertEqual((status, headers["Content-Type"], raw), (200, "image/png", PNG))

        self.assertEqual(self.json("DELETE", "/api/comments/c1")[0], 200)
        self.assertFalse(frame.exists())
        self.assertEqual(self.json("DELETE", "/api/comments/c1")[0], 404)
        status, c = self.json("POST", "/api/comments", {"version": 1, "anchor": {"a": 1, "b": 2}, "text": "next"})
        self.assertEqual(c["id"], "c2")
        stored = json.loads((self.dir / "pitch.review.json").read_text(encoding="utf-8"))
        self.assertEqual([x["id"] for x in stored["comments"]], ["c2"])

    def test_bad_bodies(self):
        self.assertEqual(self.json("POST", "/api/comments", {"version": 1, "anchor": {}, "text": "x"})[0], 400)
        self.assertEqual(self.json("POST", "/api/comments", {"version": 3, "anchor": {"t": 1}, "text": "x"})[0], 400)
        self.assertEqual(self.request("POST", "/api/comments", b"{nope", {"Content-Type": "application/json"})[0],
                         400)
        self.assertEqual(self.request("POST", "/api/frames/c1", PNG, {"Content-Type": "image/png"})[0], 404)
        self.assertEqual(self.json("PATCH", "/api/comments/c7", {"text": "x"})[0], 404)

    def test_non_finite_and_negative_length(self):
        raw = b'{"version": 1, "anchor": {"t": 1e309}, "text": "x"}'
        self.assertEqual(self.request("POST", "/api/comments", raw, {"Content-Type": "application/json"})[0], 400)
        status, _, _ = self.request("POST", "/api/comments", None,
                                    {"Content-Type": "application/json", "Content-Length": "-1"})
        self.assertEqual(status, 400)
        self.assertEqual(self.json("GET", "/api/session")[0], 200)

    def test_status_on_an_old_version(self):
        status, c = self.json("POST", "/api/comments", {"version": 1, "anchor": {"t": 1}, "text": "x"})
        rp = self.dir / "pitch.review.json"
        serve.review.archive(rp)
        rm.write(self.dir / "pitch.manifest.json", manifest())
        serve.review.record(rp)
        self.assertEqual(self.json("GET", "/api/session")[1]["review"]["current_version"], 2)
        status, c = self.json("PATCH", "/api/comments/c1", {"status": "closed", "version": 1})
        self.assertEqual(status, 200)
        self.assertEqual((c["resolution"]["version"], c["history"][-1]["version"]), (1, 1))
        status, c = self.json("PATCH", "/api/comments/c1", {"status": "open", "version": 2})
        self.assertEqual(c["resolution"]["version"], 2)

    def test_range_206(self):
        status, headers, raw = self.request("GET", "/media/pitch.mp4", headers={"Range": "bytes=10-19"})
        self.assertEqual(status, 206)
        self.assertEqual(raw, VIDEO[10:20])
        self.assertEqual(headers["Content-Range"], f"bytes 10-19/{len(VIDEO)}")
        self.assertEqual(headers["Content-Type"], "video/mp4")
        status, _, raw = self.request("GET", "/media/pitch.mp4", headers={"Range": "bytes=1000-"})
        self.assertEqual((status, raw), (206, VIDEO[1000:]))
        status, _, raw = self.request("GET", "/media/pitch.mp4", headers={"Range": "bytes=-5"})
        self.assertEqual((status, raw), (206, VIDEO[-5:]))
        status, headers, raw = self.request("GET", "/media/pitch.mp4")
        self.assertEqual((status, raw, headers["Accept-Ranges"]), (200, VIDEO, "bytes"))
        self.assertEqual(self.request("GET", "/media/pitch.mp4", headers={"Range": "bytes=5000-"})[0], 416)

    def test_head_sends_the_get_headers_without_a_body(self):
        # a publish checks the live video with HEAD; it answered 501 before
        status, headers, raw = self.request("HEAD", "/media/pitch.mp4")
        self.assertEqual((status, raw), (200, b""))
        self.assertEqual(headers["Content-Length"], str(len(VIDEO)))
        status, headers, raw = self.request("HEAD", "/media/pitch.mp4", headers={"Range": "bytes=10-19"})
        self.assertEqual((status, raw, headers["Content-Range"]), (206, b"", f"bytes 10-19/{len(VIDEO)}"))
        self.assertEqual(self.request("HEAD", "/media/missing.mp4")[:3:2], (404, b""))
        status, headers, raw = self.request("HEAD", "/api/session")
        self.assertEqual((status, raw), (200, b""))
        self.assertGreater(int(headers["Content-Length"]), 0)

    def test_head_then_get_on_one_connection_sends_the_body(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("HEAD", "/media/pitch.mp4", headers={"Host": f"127.0.0.1:{self.port}"})
            first = conn.getresponse()
            first.read()
            conn.request("GET", "/media/pitch.mp4", headers={"Host": f"127.0.0.1:{self.port}"})
            second = conn.getresponse()
            self.assertEqual((second.status, second.read()), (200, VIDEO))
        finally:
            conn.close()

    def test_path_traversal_403(self):
        for path in ("/media/../secret.txt", "/media/%2e%2e/secret.txt", "/media/..%2fsecret.txt"):
            self.assertEqual(self.request("GET", path)[0], 403, path)
        self.assertEqual(self.request("GET", "/media/missing.mp4")[0], 404)

    def test_bad_host_403(self):
        for host in ("evil.example:80", f"evil.example:{self.port}", "127.0.0.1:1"):
            status, _, _ = self.request("GET", "/api/session", host=host)
            self.assertEqual(status, 403, host)
        self.assertEqual(self.request("GET", "/api/session", host=f"localhost:{self.port}")[0], 200)

    def test_foreign_origin_403(self):
        body = {"version": 1, "anchor": {"t": 1}, "text": "x"}
        self.assertEqual(self.json("POST", "/api/comments", body, {"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.json("POST", "/api/comments", body, {"Origin": "null"})[0], 403)
        self.assertEqual(self.json("POST", "/api/comments", body,
                                   {"Origin": f"http://localhost:{self.port}"})[0], 201)

    def test_text_plain_post_415(self):
        status, _, _ = self.request("POST", "/api/comments", json.dumps({"version": 1, "anchor": {"t": 1},
                                                                          "text": "x"}).encode(),
                                    {"Content-Type": "text/plain"})
        self.assertEqual(status, 415)
        self.assertEqual(self.request("POST", "/api/frames/c1", PNG, {"Content-Type": "application/json"})[0], 415)
        stored = json.loads((self.dir / "pitch.review.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["comments"], [])

    def test_app_dir_next_to_script(self):
        self.assertEqual(serve.APP_DIR, SCRIPTS.parent / "app")


K0, K1, K2, KX = "0" * 16, "1a" * 8, "2" * 16, "f" * 16  # K1 has letters: its upper case is another name
G1, G2 = "a1" * 8, "b2" * 8


def piece_manifest(take_key):
    """manifest() as build.py assemble writes it: `tts` outside the review folder, a built piece and a stand-in."""
    doc = manifest()
    folder = f"pitch_pieces/seg-0/draft/{G1}"
    doc["tts"] = "../tts"
    doc["tracks"].insert(0, {"id": "segments", "kind": "chapter", "label": "Segments", "timing": "exact", "items": [
        {"id": "seg-0", "a": 0.0, "b": 5.0, "text": "Intro", "ref": {"file": "pitch.json", "path": "segments[0]"},
         "piece": {"mode": "draft", "gen": G1, "path": f"{folder}/piece.mov",
                   "stems": {"narration": f"{folder}/voice.wav", "source": f"{folder}/source.wav"},
                   "keys": {"take": "3" * 16, "picture": "4" * 16, "mix": "5" * 16},
                   "takes": [{"item": "seg-0.s0", "key": take_key, "sha1": "e" * 40}], "standIn": False}},
        {"id": "slate", "a": 5.0, "b": 10.0, "text": "Later", "ref": {"file": "pitch.json", "path": "segments[1]"},
         "piece": {"mode": "draft", "standIn": True}}]})
    return doc


class SegmentServerTest(ServerBase):
    """GET /api/segments, GET /takes/<n>/<name>, POST/DELETE /api/segments/<id>/accept."""

    def setUp(self):
        super().setUp()
        root = Path(self.tmp.name)
        self.tts = root / "tts"
        self.tts.mkdir()
        for name, data, mtime in ((f"{K1}.wav", b"take-1", 3000), (f"{K1}.prev.wav", b"", 2500),
                                  (f"{K1}.prev.1.wav", b"take-1-prev", 2000), (f"{K0}.wav", b"take-0", 1000),
                                  (f"{KX}.wav", b"not listed", 1000), ("notes.txt", b"x", 1000)):
            (self.tts / name).write_bytes(data)
            os.utime(self.tts / name, (mtime, mtime))
        lines = [{"key": K0, "segment": "seg-0", "text": "Old words", "voice": "Kore", "seed": 1, "secs": 1.0},
                 {"key": K1, "segment": "seg-0", "text": "New words", "voice": "Kore", "seed": 7, "secs": 1.2},
                 {"redo": True, "key": K1, "replaces": K0, "prev": f"{K0}.prev.wav", "segment": "seg-0", "item": 0}]
        (self.tts / "index.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines) + '{"key": "torn',
                                              encoding="utf-8")
        self.mode = self.dir / "pitch_pieces" / "seg-0" / "draft"
        (self.mode / G1).mkdir(parents=True)
        (self.mode / G1 / "piece.mov").write_bytes(b"mov")
        self.point(G1)
        rm.write(self.dir / "pitch.manifest.json", piece_manifest(K1))

    def point(self, gen):
        (self.mode / "piece.json").write_text(json.dumps({"format": "pitch-video-piece", "version": 1, "id": "seg-0",
                                                          "mode": "draft", "gen": gen, "keys": {"take": "3" * 16},
                                                          "built_at": "2026-10-29T10:00:00.000000Z"}),
                                              encoding="utf-8")

    def files(self):
        return sorted((str(p.relative_to(p.parents[1])), p.stat().st_size, p.stat().st_mtime)
                      for folder in (self.tts, self.dir / "pitch_pieces") for p in folder.rglob("*") if p.is_file())

    def segments(self, n=1):
        status, data = self.json("GET", f"/api/segments?version={n}")
        self.assertEqual(status, 200, data)
        return {s["id"]: s for s in data["segments"]}, data

    def test_listing(self):
        before = self.files()
        segs, data = self.segments()
        self.assertEqual((data["version"], data["tts"]), (1, "../tts"))
        seg = segs["seg-0"]
        self.assertEqual((seg["track"], seg["a"], seg["b"], seg["piece"]["gen"]), ("segments", 0.0, 5.0, G1))
        self.assertEqual(seg["disk"], {"gen": G1, "keys": {"take": "3" * 16},
                                       "built_at": "2026-10-29T10:00:00.000000Z"})
        self.assertEqual((seg["live"], seg["playable"], seg["accepted"], seg["acceptedSame"]),
                         (True, True, None, False))
        t = seg["takes"][0]
        self.assertEqual((t["item"], t["key"], t["a"]["name"], t["a"]["size"]), ("seg-0.s0", K1, f"{K1}.wav", 6))
        self.assertEqual(t["a"]["mtime"], 3000)
        # B: its own .prev files (the empty claim skipped), then the key it replaced, newest first
        self.assertEqual([(b["name"], b["key"]) for b in t["b"]], [(f"{K1}.prev.1.wav", K1), (f"{K0}.wav", K0)])
        self.assertEqual(data["index"][K1]["text"], "New words")  # the take line, not the later redo line
        self.assertEqual(data["index"][K0]["seed"], 1)
        self.assertEqual((t["index"]["text"], seg["index"][K0]["text"]), ("New words", "Old words"))  # page reads these
        self.assertIsNone(t["slice"])  # a take of its own: no split, the page plays the whole take
        slate = segs["slate"]
        self.assertEqual((slate["live"], slate["playable"], slate["takes"], slate["disk"]), (False, False, [], None))
        self.assertEqual(self.files(), before)  # the server wrote nothing into tts/ or the pieces
        self.assertFalse((self.tts / ".lock").exists())

    def test_listing_states(self):
        self.point(G2)
        self.assertFalse(self.segments()[0]["seg-0"]["live"])
        (self.mode / G1 / "piece.mov").unlink()
        (self.mode / G1).rmdir()
        self.assertFalse(self.segments()[0]["seg-0"]["playable"])
        self.assertEqual(self.json("GET", "/api/segments")[0], 400)
        self.assertEqual(self.json("GET", "/api/segments?version=x")[0], 400)
        self.assertEqual(self.json("GET", "/api/segments?version=9")[0], 404)
        rm.write(self.dir / "pitch.manifest.json", manifest())  # built by `build`: no pieces
        self.assertEqual(self.segments()[1]["segments"], [])
        (self.dir / "pitch.manifest.json").unlink()
        self.assertEqual(self.json("GET", "/api/segments?version=1")[0], 404)

    def test_one_take_slices(self):
        """A oneTake segment: three sentences share tts/<K1>.wav; each take gets its own span from the split."""
        doc = piece_manifest(K1)
        doc["tracks"][1]["items"] += [  # seg-0.s2 is a pause: no take, no sentence of the split
            {"id": f"seg-0.s{k}", "a": a, "b": b, "text": f"Sentence {k}",
             "ref": {"file": "pitch.json", "path": f"segments[0].say[{k}]"}}
            for k, a, b in ((1, 4.1, 4.5), (3, 4.6, 4.9))]
        doc["tracks"][0]["items"][0]["piece"]["takes"] = [  # out of order on purpose: the item number orders them
            {"item": f"seg-0.s{k}", "key": K1, "sha1": "e" * 40} for k in (3, 0, 1)]
        rm.write(self.dir / "pitch.manifest.json", doc)
        spans = [{"a": 0.0, "b": 3.448}, {"a": 3.738, "b": 6.539}, {"a": 7.196, "b": 9.58}]
        split = self.tts / f"{K1}.split.json"
        split.write_text(json.dumps({"sha1": hashlib.sha1(b"take-1").hexdigest(), "sentences": spans}),
                         encoding="utf-8")
        before = self.files()
        takes = self.segments()[0]["seg-0"]["takes"]
        self.assertEqual({t["item"]: t["slice"] for t in takes},
                         {"seg-0.s0": spans[0], "seg-0.s1": spans[1], "seg-0.s3": spans[2]})
        self.assertEqual({t["a"]["name"] for t in takes}, {f"{K1}.wav"})  # one file, three slices of it
        self.assertEqual([[b["name"] for b in t["b"]] for t in takes],
                         [[f"{K1}.prev.1.wav", f"{K0}.wav"]] * 3)  # B: the earlier takes, whole, as before
        self.assertEqual(self.files(), before)
        # a split of another take (the take was redone), a count that differs, or a torn file: no slice
        for text in (json.dumps({"sha1": "0" * 40, "sentences": spans}),
                     json.dumps({"sha1": hashlib.sha1(b"take-1").hexdigest(), "sentences": spans[:2]}),
                     '{"sha1": '):
            split.write_text(text, encoding="utf-8")
            self.assertEqual([t["slice"] for t in self.segments()[0]["seg-0"]["takes"]], [None] * 3)

    def test_takes_route(self):
        status, headers, raw = self.request("GET", f"/takes/1/{K1}.wav")
        self.assertEqual((status, headers["Content-Type"], raw), (200, "audio/wav", b"take-1"))
        self.assertEqual(self.request("GET", f"/takes/1/{K1}.prev.1.wav")[2], b"take-1-prev")
        self.assertEqual(self.request("GET", f"/takes/1/{K0}.wav")[2], b"take-0")  # found through `replaces`
        status, _, raw = self.request("GET", f"/takes/1/{K1}.wav", headers={"Range": "bytes=0-3"})
        self.assertEqual((status, raw), (206, b"take"))
        for path in (f"/takes/1/{KX}.wav", "/takes/1/notes.txt", "/takes/1/index.jsonl", f"/takes/1/{K1}.WAV",
                     f"/takes/1/{K1.upper()}.wav", f"/takes/1/..%2f{K1}.wav", "/takes/1/../video/pitch.mp4",
                     "/takes/1/..", f"/takes/1/{K1}.prev.x.wav", f"/takes/9/{K1}.wav", f"/takes/x/{K1}.wav",
                     f"/takes/1/{K2}.wav"):
            self.assertEqual(self.request("GET", path)[0], 404, path)
        self.assertEqual(self.request("GET", f"/media/../tts/{K1}.wav")[0], 403)  # /media/ cannot reach tts/

    def test_takes_of_another_version(self):
        rp = self.dir / "pitch.review.json"
        serve.review.archive(rp)
        (self.tts / f"{K2}.wav").write_bytes(b"take-2")
        rm.write(self.dir / "pitch.manifest.json", piece_manifest(K2))
        serve.review.record(rp)
        self.assertEqual(self.request("GET", f"/takes/2/{K2}.wav")[2], b"take-2")
        self.assertEqual(self.request("GET", f"/takes/2/{K1}.wav")[0], 404)
        self.assertEqual(self.request("GET", f"/takes/1/{K2}.wav")[0], 404)
        self.assertEqual(self.request("GET", f"/takes/1/{K1}.wav")[2], b"take-1")  # the archived v1, rebased tts

    def test_accept_and_undo(self):
        status, entry = self.json("POST", "/api/segments/seg-0/accept", {"version": 1, "note": "voice ok"})
        self.assertEqual(status, 200, entry)
        self.assertEqual((entry["gen"], entry["by"], entry["note"], entry["version"]), (G1, "owner", "voice ok", 1))
        seg = self.segments()[0]["seg-0"]
        self.assertEqual((seg["accepted"]["gen"], seg["acceptedSame"]), (G1, True))
        stored = json.loads((self.dir / "pitch.review.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["accepted"]["seg-0"], entry)
        status, data = self.json("DELETE", "/api/segments/seg-0/accept")
        self.assertEqual((status, data), (200, {"unaccepted": "seg-0"}))
        self.assertIsNone(self.segments()[0]["seg-0"]["accepted"])
        self.assertEqual(self.json("DELETE", "/api/segments/seg-0/accept")[0], 404)

    def test_accept_refusals(self):
        self.assertEqual(self.json("POST", "/api/segments/slate/accept", {"version": 1}),
                         (409, {"error": "a stand-in cannot be accepted"}))
        self.point(G2)
        self.assertEqual(self.json("POST", "/api/segments/seg-0/accept", {"version": 1}),
                         (409, {"error": "the piece of seg-0 changed since v1: reload"}))
        self.point(G1)
        for body in ({}, {"version": "1"}, {"version": True}, {"version": 1, "note": 3}, {"version": 1, "x": 1},
                     {"version": 9}):
            self.assertEqual(self.json("POST", "/api/segments/seg-0/accept", body)[0], 400, body)
        self.assertEqual(self.request("POST", "/api/segments/seg-0/accept", b"[1]",
                                      {"Content-Type": "application/json"})[0], 400)
        self.assertEqual(self.json("POST", "/api/segments/nope/accept", {"version": 1})[0], 404)
        self.assertEqual(self.json("POST", "/api/segments/seg.0/accept", {"version": 1})[0], 404)
        self.assertEqual(self.request("POST", "/api/segments/seg-0/accept", b'{"version": 1}',
                                      {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.json("POST", "/api/segments/seg-0/accept", {"version": 1},
                                   {"Origin": "http://evil.example"})[0], 403)
        stored = json.loads((self.dir / "pitch.review.json").read_text(encoding="utf-8"))
        self.assertNotIn("accepted", stored)

    def test_music_slice(self):
        """`music`: the film's music stem and the segment's interval for a segment of a music run."""
        doc = piece_manifest(K1)
        doc["tracks"][0]["items"][0]["music"] = True  # seg-0 is in a run; the slate is not
        doc["tracks"].append({"id": "music", "kind": "music", "label": "Music", "timing": "exact", "items": [
            {"id": "music", "a": 0.0, "b": 5.0, "text": "bed.mp3", "ref": {"file": "pitch.json", "path": "segments[0].music"}},
            {"id": "music.2", "a": 7.0, "b": 10.0, "text": "bed.mp3", "ref": {"file": "pitch.json", "path": "segments[1].music"}}]})
        doc["stems"] = [{"track": "narration", "path": "pitch.voice.wav"}, {"track": "music", "path": "pitch.music.wav"}]
        rm.write(self.dir / "pitch.manifest.json", doc)
        segs = self.segments()[0]
        self.assertEqual(segs["seg-0"]["music"], {"path": "pitch.music.wav", "a": 0.0, "b": 5.0})
        self.assertIsNone(segs["slate"]["music"])

    def test_no_music(self):
        segs = self.segments()[0]  # no music track, no stem: no slice even for a flagged segment
        self.assertIsNone(segs["seg-0"]["music"])
        doc = piece_manifest(K1)
        doc["tracks"][0]["items"][0]["music"] = True
        rm.write(self.dir / "pitch.manifest.json", doc)
        self.assertIsNone(self.segments()[0]["seg-0"]["music"])


if __name__ == "__main__":
    unittest.main()
