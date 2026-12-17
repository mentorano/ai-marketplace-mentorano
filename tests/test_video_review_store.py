#!/usr/bin/env python3
"""Tests for plugins/narrated-video/skills/video-review/scripts/review.py (the review file store and CLI).

Pure Python: no network, no ffmpeg, no numpy.

Run:  python3 tests/test_video_review_store.py
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "plugins" / "narrated-video" / "skills" / "video-review" / "scripts"
SCRIPT = SCRIPTS / "review.py"


def load_module():
    spec = importlib.util.spec_from_file_location("review", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["review"] = module
    spec.loader.exec_module(module)
    return module


rv = load_module()
rm = sys.modules["review_manifest"]


def stamp():
    time.sleep(0.002)  # built_at has microseconds; two builds never share one
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def manifest(built_at=None):
    """A small valid pitch-like manifest in the folder of the video: two tracks, one stem."""
    return {
        "format": "narrated-video-manifest", "version": 1, "skill": "pitch-video", "video": "pitch.mp4",
        "duration": 10.0, "width": 320, "height": 180, "fps": 30, "built_at": built_at or stamp(),
        "inputs": [{"role": "storyboard", "path": "pitch.json"}],
        "rebuild": {"cwd": ".", "env": {}, "commands": ["python3 \"$S/build.py\" build pitch.json"]},
        "tracks": [
            {"id": "segments", "kind": "chapter", "label": "Segments", "timing": "exact",
             "items": [{"id": "seg-0", "a": 0.0, "b": 10.0, "text": "Intro",
                        "ref": {"file": "pitch.json", "path": "segments[0]"}}]},
            {"id": "narration", "kind": "narration", "label": "Narration", "timing": "exact",
             "items": [{"id": "seg-0.s0", "a": 1.0, "b": 4.0, "text": "What the voice says", "parent": "seg-0",
                        "ref": {"file": "pitch.json", "path": "segments[0].say[0]"}}]},
        ],
        "stems": [{"track": "narration", "path": "pitch.voice.wav"}],
    }


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name).resolve()  # macOS: /var is a link to /private/var
        (self.dir / "pitch.json").write_text(json.dumps({"segments": [{"say": "x"}]}), encoding="utf-8")
        self.build(b"video-1", b"voice-1")
        self.review = rv.open_review(self.dir / "pitch.mp4", create=True)

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, video, voice):
        (self.dir / "pitch.mp4").write_bytes(video)
        (self.dir / "pitch.voice.wav").write_bytes(voice)
        rm.write(self.dir / "pitch.manifest.json", manifest())

    def doc(self):
        return json.loads(self.review.read_text(encoding="utf-8"))

    def cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)


class CreateLoad(Base):
    def test_skill_review_created_next_to_manifest(self):
        self.assertEqual(self.review, self.dir / "pitch.review.json")
        d = self.doc()
        self.assertEqual(d["format"], "video-review")
        self.assertEqual(d["subject"], {"type": "skill", "manifest": "pitch.manifest.json"})
        self.assertEqual((d["current_version"], d["pending"], d["next_comment"]), (1, None, 1))
        v = d["versions"][0]
        self.assertEqual((v["n"], v["video"], v["manifest"], v["archived_at"]),
                         (1, "pitch.mp4", "pitch.manifest.json", None))
        self.assertEqual(v["built_at"], rm.load(self.dir / "pitch.manifest.json")["built_at"])

    def test_every_target_kind_finds_the_same_review(self):
        for target in ("pitch.mp4", "pitch.manifest.json", "pitch.review.json", "pitch.json"):
            self.assertEqual(rv.open_review(self.dir / target), self.review, target)

    def test_storyboard_out_and_tutorial_dir(self):
        (self.dir / "sb.json").write_text(json.dumps({"out": "pitch.mp4", "segments": []}), encoding="utf-8")
        self.assertEqual(rv.open_review(self.dir / "sb.json"), self.review)
        vd = self.dir / "tut"
        (vd / "final").mkdir(parents=True)
        (vd / "beats.json").write_text(json.dumps({"name": "demo1"}), encoding="utf-8")
        path, subject = rv.locate(vd)
        self.assertEqual(path, vd / "final" / "demo1-demo.review.json")
        self.assertEqual(subject["manifest"], "demo1-demo.manifest.json")
        self.assertEqual(rv.locate(vd, teaser=True)[0], vd / "final" / "demo1-teaser.review.json")

    def test_external_video(self):
        (self.dir / "clip.mp4").write_bytes(b"x")
        path = rv.open_review(self.dir / "clip.mp4", create=True)
        d = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(d["subject"], {"type": "external", "video": "clip.mp4"})
        c = rv.add_comment(path, 1, {"t": 1.0, "track": "x", "item": "y"}, "hello")
        self.assertNotIn("track", c["anchor"])
        with self.assertRaises(rv.ReviewError):
            rv.archive(path)
        with self.assertRaises(rv.ReviewError):
            rv.record(path)

    def test_external_review_adopts_a_later_manifest(self):
        (self.dir / "clip.mp4").write_bytes(b"old")
        path = rv.open_review(self.dir / "clip.mp4", create=True)
        rv.add_comment(path, 1, {"t": 1.0}, "before the build")
        (self.dir / "clip.mp4").write_bytes(b"new")
        m = manifest()
        m["video"] = "clip.mp4"
        m["stems"] = []
        rm.write(self.dir / "clip.manifest.json", m)
        self.assertEqual(rv.open_review(self.dir / "clip.manifest.json"), path)
        d = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(d["subject"], {"type": "skill", "manifest": "clip.manifest.json"})
        self.assertEqual((d["versions"][0]["manifest"], d["versions"][0]["built_at"]),
                         ("clip.manifest.json", m["built_at"]))
        self.assertEqual([c["text"] for c in d["comments"]], ["before the build"])
        self.assertIsNotNone(rv.version_manifest(path, d, 1))
        rv.archive(path)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["pending"], 2)

    def test_archive_keeps_names_the_validator_reads_as_absolute(self):
        for name in ("~pitch", "C:demo"):
            (self.dir / f"{name}.mp4").write_bytes(b"v")
            (self.dir / f"{name}.voice.wav").write_bytes(b"w")
            m = manifest()
            m["video"] = f"./{name}.mp4"
            m["stems"] = [{"track": "narration", "path": f"./{name}.voice.wav"}]
            rm.write(self.dir / f"{name}.manifest.json", m)
            path = rv.open_review(self.dir / f"{name}.manifest.json", create=True)
            rv.archive(path)
            vdir = rv.data_dir(path) / "versions" / "v1"
            copy = rm.load(vdir / f"{name}.manifest.json")
            self.assertEqual(copy["video"], f"./{name}.mp4", name)
            self.assertEqual((vdir / copy["stems"][0]["path"]).read_bytes(), b"w")

    def test_missing_review_without_create(self):
        (self.dir / "other.mp4").write_bytes(b"x")
        with self.assertRaises(rv.ReviewError):
            rv.open_review(self.dir / "other.mp4")


class Comments(Base):
    def test_crud_and_item_anchor(self):
        c = rv.add_comment(self.review, 1, {"t": 2.0, "track": "narration", "item": "seg-0.s0"}, "too fast")
        self.assertEqual(c["id"], "c1")
        self.assertEqual((c["status"], c["resolution"], c["history"]), ("open", None, []))
        self.assertEqual(c["anchor"]["item_text"], "What the voice says")
        self.assertEqual(c["anchor"]["ref"], {"file": "pitch.json", "path": "segments[0].say[0]"})
        rv.update_comment(self.review, "c1", {"text": "slower", "anchor": {"a": 1.0, "b": 3.0},
                                              "frame": {"shapes": [{"type": "rect", "x": 0, "y": 0, "w": 1, "h": 1}]}})
        c = self.doc()["comments"][0]
        self.assertEqual((c["text"], c["anchor"]["t"], c["anchor"]["a"], c["anchor"]["b"]), ("slower", None, 1.0, 3.0))
        self.assertEqual(c["anchor"]["item"], "seg-0.s0")
        self.assertEqual(len(c["frame"]["shapes"]), 1)
        rv.save_frame(self.review, "c1", b"\x89PNG\r\n\x1a\nfake")
        self.assertEqual(self.doc()["comments"][0]["frame"]["image"], "pitch.review/frames/c1.png")
        rv.delete_comment(self.review, "c1")
        self.assertEqual(self.doc()["comments"], [])
        self.assertFalse((self.dir / "pitch.review" / "frames" / "c1.png").exists())

    def test_bad_input(self):
        for anchor in ({}, {"t": -1}, {"a": 3, "b": 2}, {"t": 1, "a": 0, "b": 2}):
            with self.assertRaises(rv.ReviewError, msg=anchor) as e:
                rv.add_comment(self.review, 1, anchor, "x")
            self.assertEqual(e.exception.code, 400)
        with self.assertRaises(rv.ReviewError):
            rv.add_comment(self.review, 1, {"t": 1, "track": "narration", "item": "nope"}, "x")
        with self.assertRaises(rv.ReviewError):
            rv.add_comment(self.review, 9, {"t": 1}, "x")

    def test_ids_not_reused_after_delete(self):
        rv.add_comment(self.review, 1, {"t": 1}, "a")
        rv.add_comment(self.review, 1, {"t": 2}, "b")
        rv.delete_comment(self.review, "c2")
        self.assertEqual(rv.add_comment(self.review, 1, {"t": 3}, "c")["id"], "c3")
        self.assertEqual(self.doc()["next_comment"], 4)

    def test_status_history_appends(self):
        rv.add_comment(self.review, 1, {"t": 1}, "a")
        with self.assertRaises(rv.ReviewError) as e:
            rv.set_status(self.review, "c1", "addressed", "", "agent")
        self.assertEqual(e.exception.code, 409)
        with self.assertRaises(rv.ReviewError):
            rv.set_status(self.review, "c1", "addressed", "x", "owner")
        rv.set_status(self.review, "c1", "addressed", "first fix", "agent")
        rv.set_status(self.review, "c1", "open", None, "owner")
        rv.set_status(self.review, "c1", "addressed", "second fix", "agent")
        c = self.doc()["comments"][0]
        self.assertEqual([(h["status"], h["by"], h["note"]) for h in c["history"]],
                         [("addressed", "agent", "first fix"), ("open", "owner", None),
                          ("addressed", "agent", "second fix")])
        self.assertEqual(c["resolution"], c["history"][-1])
        self.assertEqual(c["resolution"]["version"], 1)
        with self.assertRaises(rv.ReviewError) as e:
            rv.set_status(self.review, "c1", "closed", None, "owner", version=7)
        self.assertEqual(e.exception.code, 400)

    def test_unknown_keys_kept(self):
        d = self.doc()
        d["extra"] = {"keep": 1}
        rv.write_json(self.review, d)
        rv.add_comment(self.review, 1, {"t": 1}, "a")
        rv.update_comment(self.review, "c1", {"text": "b"})
        self.assertEqual(self.doc()["extra"], {"keep": 1})

    def test_two_processes_lose_nothing(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import review\n"
                "for i in range(25): review.add_comment(sys.argv[2], 1, {'t': i}, 'p' + sys.argv[3])\n")
        procs = [subprocess.Popen([sys.executable, "-c", code, str(SCRIPTS), str(self.review), str(k)])
                 for k in range(2)]
        self.assertEqual([p.wait(timeout=120) for p in procs], [0, 0])
        d = self.doc()
        self.assertEqual(len(d["comments"]), 50)
        self.assertEqual(len({c["id"] for c in d["comments"]}), 50)
        self.assertEqual(d["next_comment"], 51)

    def test_summary(self):
        rv.add_comment(self.review, 1, {"t": 2, "track": "narration", "item": "seg-0.s0"}, "too fast")
        rv.add_comment(self.review, 1, {"a": 5, "b": 6}, "cut this")
        rv.add_comment(self.review, 1, {"t": 7}, "done already")
        rv.set_status(self.review, "c3", "wontfix", "on purpose", "agent")
        rv.save_frame(self.review, "c1", b"\x89PNG\r\n\x1a\nfake")
        r = self.cli("summary", self.dir / "pitch.mp4")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        self.assertIn("2 open comment(s)", out)
        self.assertIn("== pitch.json :: segments[0].say[0]", out)
        self.assertIn("c1  v1  at 2.000 s  narration/seg-0.s0", out)
        self.assertIn("item: What the voice says", out)
        self.assertIn("comment: too fast", out)
        self.assertIn(str((self.dir / "pitch.review" / "frames" / "c1.png").resolve()), out)
        self.assertIn("5.000-6.000 s", out)
        self.assertNotIn("done already", out)

    def test_resolve_cli(self):
        rv.add_comment(self.review, 1, {"t": 1}, "a")
        r = self.cli("resolve", self.review, "c1", "--status", "addressed", "--note", "fixed")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.doc()["comments"][0]["resolution"]["by"], "agent")
        r = self.cli("resolve", self.review, "c9", "--status", "addressed", "--note", "fixed")
        self.assertEqual(r.returncode, 1)


class Versions(Base):
    def test_archive_then_record(self):
        rv.archive(self.review, "before c1")
        d = self.doc()
        v1 = d["versions"][0]
        self.assertEqual(d["pending"], 2)
        self.assertEqual(v1["video"], "pitch.review/versions/v1/pitch.mp4")
        self.assertEqual(v1["manifest"], "pitch.review/versions/v1/pitch.manifest.json")
        self.assertEqual(v1["note"], "before c1")
        self.assertIsNotNone(v1["archived_at"])
        vdir = self.dir / "pitch.review" / "versions" / "v1"
        self.assertEqual((vdir / "pitch.mp4").read_bytes(), b"video-1")
        # The archived manifest: video and stems at the copies, inputs and refs at the live files.
        man = rm.load(vdir / "pitch.manifest.json")
        self.assertEqual(man["video"], "pitch.mp4")
        self.assertEqual((vdir / man["stems"][0]["path"]).read_bytes(), b"voice-1")
        self.assertEqual((vdir / man["inputs"][0]["path"]).resolve(), (self.dir / "pitch.json").resolve())
        ref = man["tracks"][1]["items"][0]["ref"]["file"]
        self.assertEqual((vdir / ref).resolve(), (self.dir / "pitch.json").resolve())
        self.assertEqual((vdir / man["rebuild"]["cwd"]).resolve(), self.dir.resolve())

        self.build(b"video-2", b"voice-2")
        v2 = rv.record(self.review)
        d = self.doc()
        self.assertEqual((d["current_version"], d["pending"]), (2, None))
        self.assertEqual((v2["n"], v2["video"], v2["manifest"]), (2, "pitch.mp4", "pitch.manifest.json"))
        self.assertEqual(v2["built_at"], rm.load(self.dir / "pitch.manifest.json")["built_at"])
        # the old version still plays its own files
        self.assertEqual((vdir / "pitch.mp4").read_bytes(), b"video-1")
        # a comment on v1 still finds its item through the archived manifest, with ref rebased to the review folder
        c = rv.add_comment(self.review, 1, {"t": 2, "track": "narration", "item": "seg-0.s0"}, "old")
        self.assertEqual(c["anchor"]["ref"]["file"], "pitch.json")
        # resolve uses the current version
        self.assertEqual(rv.set_status(self.review, c["id"], "addressed", "x", "agent")["resolution"]["version"], 2)

    def test_archive_same_stem_names_do_not_collide(self):
        (self.dir / "a").mkdir()
        (self.dir / "b").mkdir()
        (self.dir / "a" / "audio.wav").write_bytes(b"voice")
        (self.dir / "b" / "audio.wav").write_bytes(b"music")
        m = manifest()
        m["tracks"].append({"id": "music", "kind": "music", "label": "Music", "timing": "exact",
                            "items": [{"id": "music", "a": 0.0, "b": 10.0, "text": "bed.mp3",
                                       "ref": {"file": "pitch.json", "path": "music"}}]})
        m["stems"] = [{"track": "narration", "path": "a/audio.wav"}, {"track": "music", "path": "b/audio.wav"}]
        rm.write(self.dir / "pitch.manifest.json", m)
        rv.archive(self.review)
        vdir = self.dir / "pitch.review" / "versions" / "v1"
        stems = {s["track"]: (vdir / s["path"]).read_bytes() for s in rm.load(vdir / "pitch.manifest.json")["stems"]}
        self.assertEqual(stems, {"narration": b"voice", "music": b"music"})

    def test_archive_holds_the_lock(self):
        """A second archive waits for the first one instead of sharing its v<N>.tmp folder."""
        with rv.locked(self.review):
            p = subprocess.Popen([sys.executable, str(SCRIPT), "archive", str(self.review)],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            time.sleep(0.5)
            self.assertIsNone(p.poll())
            self.assertFalse((self.dir / "pitch.review" / "versions" / "v1.tmp").exists())
        self.assertEqual(p.wait(timeout=60), 0)
        self.assertEqual(self.doc()["pending"], 2)

    def test_non_finite_numbers_refused(self):
        with self.assertRaises(rv.ReviewError):
            rv.add_comment(self.review, 1, {"t": float("inf")}, "x")
        rv.add_comment(self.review, 1, {"t": 1}, "x")
        with self.assertRaises(rv.ReviewError):
            rv.update_comment(self.review, "c1", {"frame": {"shapes": [{"type": "rect", "x": float("nan")}]}})
        self.assertNotIn("NaN", self.review.read_text(encoding="utf-8"))

    def test_archive_twice_refuses(self):
        rv.archive(self.review)
        before = self.doc()
        with self.assertRaises(rv.ReviewError):
            rv.archive(self.review)
        self.assertEqual(self.doc(), before)

    def test_record_without_archive_refuses(self):
        with self.assertRaises(rv.ReviewError) as e:
            rv.record(self.review)
        self.assertIn("nothing archived", str(e.exception))
        r = self.cli("record", self.review)
        self.assertEqual(r.returncode, 1)

    def test_record_before_new_build_refuses(self):
        rv.archive(self.review)
        with self.assertRaises(rv.ReviewError):
            rv.record(self.review)
        self.assertEqual(self.doc()["pending"], 2)
        (self.dir / "pitch.manifest.json").unlink()  # a failed rebuild left no manifest
        with self.assertRaises(rv.ReviewError):
            rv.record(self.review)
        self.assertEqual(self.doc()["pending"], 2)

    def test_interrupted_archive(self):
        versions = self.dir / "pitch.review" / "versions"
        (versions / "v1.tmp").mkdir(parents=True)
        (versions / "v1.tmp" / "junk").write_text("x")
        rv.archive(self.review)
        self.assertFalse((versions / "v1.tmp").exists())
        self.assertTrue((versions / "v1" / "pitch.mp4").is_file())

    def test_leftover_version_folder_without_pending(self):
        (self.dir / "pitch.review" / "versions" / "v1").mkdir(parents=True)
        before = self.doc()
        r = self.cli("archive", self.review)
        self.assertEqual(r.returncode, 1)
        self.assertIn("remove it by hand", r.stderr)
        self.assertEqual(self.doc(), before)

    def test_archive_without_video_refuses(self):
        (self.dir / "pitch.mp4").unlink()
        with self.assertRaises(rv.ReviewError):
            rv.archive(self.review)
        self.assertIsNone(self.doc()["pending"])
        self.assertFalse((self.dir / "pitch.review" / "versions" / "v1").exists())


def hex16(c):
    return c * 16


def take(sid, key, sha1):
    return {"item": f"{sid}.s0", "key": key, "sha1": sha1 * 40}


def piece(sid, gen, take_key="a", sha1="1", mix="c"):
    """A built draft piece of segment sid (hand-written: build.py assemble writes the real ones)."""
    folder = f"pitch_pieces/{sid}/draft/{gen}"
    return {"mode": "draft", "gen": gen, "path": f"{folder}/piece.mov",
            "stems": {"narration": f"{folder}/voice.wav", "source": f"{folder}/source.wav"},
            "keys": {"take": hex16(take_key), "picture": hex16("b"), "mix": hex16(mix)},
            "takes": [take(sid, hex16(take_key), sha1)], "standIn": False}


def seg_manifest(segments):
    """A manifest whose segments track has one item per (id, piece or None), each with one narration line."""
    doc = manifest()
    chapters, lines = [], []
    for i, (sid, pc) in enumerate(segments):
        ch = {"id": sid, "a": i * 2.0, "b": i * 2.0 + 2.0, "text": sid, "ref": {"file": "pitch.json",
                                                                                 "path": f"segments[{i}]"}}
        if pc is not None:
            ch["piece"] = pc
        chapters.append(ch)
        lines.append({"id": f"{sid}.s0", "a": i * 2.0, "b": i * 2.0 + 1.0, "text": f"line of {sid}",
                      "parent": sid, "ref": {"file": "pitch.json", "path": f"segments[{i}].say[0]"}})
    doc["tracks"] = [{"id": "segments", "kind": "chapter", "label": "Segments", "timing": "exact", "items": chapters},
                     {"id": "narration", "kind": "narration", "label": "Narration", "timing": "exact",
                      "items": lines}]
    doc["tts"] = "tts"
    doc.pop("stems")
    return doc


class Segments(Base):
    """accepted in the review file (accept_segment / unaccept_segment) and review.py diff."""

    G1, G2 = hex16("1"), hex16("2")

    def setUp(self):
        super().setUp()
        self.write_live([("intro", piece("intro", self.G1)), ("slate", {"mode": "draft", "standIn": True})])
        self.point("intro", self.G1)

    def write_live(self, segments):
        rm.write(self.dir / "pitch.manifest.json", seg_manifest(segments))

    def point(self, sid, gen):
        """What build.py piece leaves: the generation folder, then piece.json pointing at it."""
        folder = self.dir / "pitch_pieces" / sid / "draft"
        (folder / gen).mkdir(parents=True, exist_ok=True)
        (folder / gen / "piece.mov").write_bytes(b"mov")
        (folder / "piece.json").write_text(json.dumps({"format": "pitch-video-piece", "version": 1, "id": sid,
                                                       "mode": "draft", "gen": gen, "built_at": stamp(),
                                                       "keys": {}}), encoding="utf-8")

    def code(self, fn, *args):
        with self.assertRaises(rv.ReviewError) as e:
            fn(*args)
        return e.exception.code, str(e.exception)

    def test_accept_writes_the_entry_and_unaccept_removes_it(self):
        entry = rv.accept_segment(self.review, "intro", 1, " voice ok ")
        stored = self.doc()["accepted"]["intro"]
        self.assertEqual(stored, entry)
        man = seg_manifest([("intro", piece("intro", self.G1))])
        p = man["tracks"][0]["items"][0]["piece"]
        self.assertEqual((entry["version"], entry["mode"], entry["gen"], entry["keys"], entry["takes"]),
                         (1, "draft", self.G1, p["keys"], p["takes"]))
        self.assertEqual((entry["by"], entry["note"]), ("owner", "voice ok"))
        self.assertTrue(rm.BUILT_AT.fullmatch(entry["at"]), entry["at"])
        self.assertIsNone(rv.accept_segment(self.review, "intro", 1)["note"])
        self.assertEqual(rv.unaccept_segment(self.review, "intro")["gen"], self.G1)
        self.assertEqual(self.doc()["accepted"], {})
        self.assertEqual(self.code(rv.unaccept_segment, self.review, "intro")[0], 404)

    def test_accept_refuses(self):
        self.point("intro", self.G2)  # a later build.py piece moved the pointer
        self.assertEqual(self.code(rv.accept_segment, self.review, "intro", 1),
                         (409, "the piece of intro changed since v1: reload"))
        (self.dir / "pitch_pieces" / "intro" / "draft" / "piece.json").unlink()
        self.assertEqual(self.code(rv.accept_segment, self.review, "intro", 1)[0], 409)
        self.assertEqual(self.code(rv.accept_segment, self.review, "slate", 1),
                         (409, "a stand-in cannot be accepted"))
        self.assertEqual(self.code(rv.accept_segment, self.review, "nope", 1)[0], 404)
        self.assertEqual(self.code(rv.accept_segment, self.review, "intro", 7)[0], 400)
        self.assertEqual(self.code(rv.accept_segment, self.review, "intro", "1")[0], 400)
        self.assertEqual(self.code(rv.accept_segment, self.review, "intro", 1, 5)[0], 400)
        self.assertNotIn("accepted", self.doc())

    def test_accept_a_forced_generation(self):
        gen = self.G1 + ".2"  # build.py piece --force: <gen>.<n>/ beside <gen>/
        self.write_live([("intro", piece("intro", gen))])
        self.point("intro", gen)
        self.assertEqual(rv.accept_segment(self.review, "intro", 1)["gen"], gen)
        self.point("intro", self.G1)
        self.assertEqual(self.code(rv.accept_segment, self.review, "intro", 1)[0], 409)

    def test_accept_takes_the_review_lock(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import review\n"
                "review.accept_segment(sys.argv[2], 'intro', 1, 'from another process')\n")
        with rv.locked(self.review):
            p = subprocess.Popen([sys.executable, "-c", code, str(SCRIPTS), str(self.review)])
            time.sleep(0.5)
            self.assertIsNone(p.poll())
            self.assertNotIn("accepted", self.doc())
        self.assertEqual(p.wait(timeout=60), 0)
        self.assertEqual(self.doc()["accepted"]["intro"]["note"], "from another process")

    def test_accept_keeps_unknown_keys_and_comments(self):
        d = self.doc()
        d["extra"] = {"keep": 1}
        rv.write_json(self.review, d)
        rv.add_comment(self.review, 1, {"t": 1}, "a")
        rv.accept_segment(self.review, "intro", 1)
        self.assertEqual((self.doc()["extra"], len(self.doc()["comments"])), ({"keep": 1}, 1))

    def two_versions(self):
        """v1: intro, middle, gone; v2: middle, intro (new take, new mix), added. c1 is addressed in v2."""
        self.write_live([("intro", piece("intro", self.G1)), ("middle", piece("middle", hex16("3"), "d", "4")),
                         ("gone", piece("gone", hex16("5"), "e", "5"))])
        rv.add_comment(self.review, 1, {"t": 0.5, "track": "narration", "item": "intro.s0"}, "too fast")
        rv.add_comment(self.review, 1, {"t": 2.5, "track": "segments", "item": "middle"}, "fine already")
        rv.set_status(self.review, "c2", "wontfix", "on purpose", "agent")  # in v1: not in (1, 2]
        rv.archive(self.review, "c1")
        self.write_live([("middle", piece("middle", hex16("3"), "d", "4")),
                         ("intro", piece("intro", hex16("6"), "a", "7", mix="f")),
                         ("added", piece("added", hex16("8"), "9", "8"))])
        rv.record(self.review)
        r = self.cli("resolve", self.review, "c1", "--status", "addressed", "--note", "slower")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_diff_lines(self):
        self.two_versions()
        r = self.cli("diff", self.dir / "pitch.mp4", "v1", "2")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(lines[0], "v1 → v2 · 3 segments · 1 changed · 1 added · 1 removed")
        row = {line.split()[0]: line for line in lines[1:] if line and not line.startswith(" ")}
        self.assertIn("00:00.0  moved 2 → 1, same", row["middle"])
        self.assertIn("00:02.0  moved 1 → 2, changed: take, mix   addresses c1   piece ", row["intro"])
        self.assertIn(str((self.dir / "pitch_pieces" / "intro" / "draft" / hex16("6") / "piece.mov").resolve()),
                      row["intro"])
        self.assertNotIn("addresses", row["middle"])  # c2 was won't-fixed in v1, outside (1, 2]
        take_line = lines[lines.index(row["intro"]) + 1]
        self.assertEqual(take_line.split()[:3], ["take", "intro.s0", str((self.dir / "tts" / f"{hex16('a')}.wav"))])
        self.assertIn("(same key, a new take)", take_line)
        self.assertIn("00:04.0  added", row["added"])
        self.assertIn("—  removed", row["gone"])

        d = json.loads(self.cli("diff", self.review, "1", "2", "--json").stdout)
        self.assertEqual((d["from"], d["to"], d["changed"], d["added"], d["removed"]), (1, 2, 1, 1, 1))
        intro = next(x for x in d["rows"] if x["id"] == "intro")
        self.assertEqual((intro["status"], intro["stages"], intro["addresses"]), ("changed", ["take", "mix"], ["c1"]))
        self.assertEqual((intro["from"], intro["to"]), (1, 2))

    def test_listing_since_the_previous_version(self):
        """GET /api/segments carries `since`: the diff of each segment against the version before."""
        self.assertIsNone(rv.segments_listing(self.review, 1)["segments"][0]["since"])  # v1: nothing before it
        self.two_versions()
        segs = {s["id"]: s["since"] for s in rv.segments_listing(self.review, 2)["segments"]}
        self.assertEqual(segs["intro"], {"version": 1, "status": "changed", "stages": ["take", "mix"]})
        self.assertEqual(segs["middle"], {"version": 1, "status": "same", "stages": []})  # moved, not changed
        self.assertEqual(segs["added"], {"version": 1, "status": "added", "stages": []})
        d = rv.diff(self.review, 1, 2)
        for r in d["rows"]:
            if r["id"] in segs:
                self.assertEqual((segs[r["id"]]["status"], segs[r["id"]]["stages"]), (r["status"], r["stages"]))

    def test_a_music_flag_change_alone_is_changed_music(self):
        """Music is a film layer outside the piece keys; the chapter item's own flag is compared."""
        p = piece("intro", self.G1)
        on = {"id": "intro", "piece": p, "music": True}
        self.assertEqual(rv._segment_change({"id": "intro", "piece": p}, on), ("changed", ["music"]))
        self.assertEqual(rv._segment_change(on, {"id": "intro", "piece": p}), ("changed", ["music"]))
        self.assertEqual(rv._segment_change(on, dict(on)), ("same", []))
        other = piece("intro", hex16("6"), "a", "7", mix="f")
        self.assertEqual(rv._segment_change({"id": "intro", "piece": p}, {"id": "intro", "piece": other, "music": True}),
                         ("changed", ["take", "mix", "music"]))

    def test_listing_since_stand_in_to_piece(self):
        rv.archive(self.review)
        self.write_live([("intro", piece("intro", self.G1)), ("slate", piece("slate", hex16("7")))])
        rv.record(self.review)
        segs = {s["id"]: s["since"] for s in rv.segments_listing(self.review, 2)["segments"]}
        self.assertEqual(segs["slate"], {"version": 1, "status": "stand-in → piece", "stages": []})
        self.assertEqual(segs["intro"]["status"], "same")

    def test_diff_no_keys_stand_in_and_errors(self):
        rv.archive(self.review)
        self.write_live([("intro", piece("intro", self.G1)), ("slate", piece("slate", hex16("7")))])
        rv.record(self.review)
        out = self.cli("diff", self.review, "1", "2").stdout
        self.assertIn("stand-in → piece", out)
        self.assertIn("same", out)
        # a version built by `build` has no pieces
        rv.archive(self.review)
        self.write_live([("intro", None), ("slate", None)])
        rv.record(self.review)
        r = self.cli("diff", self.review, "v2", "v3")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("no keys (built by build)", r.stdout)
        self.assertEqual(self.cli("diff", self.review, "1", "9").returncode, 1)
        self.assertEqual(self.cli("diff", self.review, "one", "2").returncode, 2)
        self.assertEqual(self.cli("diff", self.review, "1").returncode, 2)


if __name__ == "__main__":
    unittest.main()
