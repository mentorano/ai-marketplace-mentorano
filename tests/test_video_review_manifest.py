#!/usr/bin/env python3
"""Tests for plugins/narrated-video/shared/scripts/review_manifest.py.

No network, no ffmpeg: the manifest is plain JSON.

Run:  python3 tests/test_video_review_manifest.py
"""
from __future__ import annotations

import copy
import importlib.util
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "plugins" / "narrated-video" / "shared" / "scripts" / "review_manifest.py"

spec = importlib.util.spec_from_file_location("review_manifest", SCRIPT)
rm = importlib.util.module_from_spec(spec)
sys.modules["review_manifest"] = rm
spec.loader.exec_module(rm)


def good():
    """A valid pitch-style manifest with every track kind and stems."""
    ref = lambda path: {"file": "pitch.json", "path": path}  # noqa: E731
    return {
        "format": "narrated-video-manifest",
        "version": 1,
        "skill": "pitch-video",
        "video": "pitch.mp4",
        "duration": 20.0,
        "width": 1920, "height": 1080, "fps": 30,
        "draft": False,
        "built_at": "2026-10-26T07:10:00.123456Z",
        "inputs": [{"role": "storyboard", "path": "pitch.json"}, {"role": "recording", "path": "../rec/app.mp4"}],
        "rebuild": {"cwd": ".", "env": {"VIDEO_DIR": ".."}, "commands": ['python3 "$S/build.py" build pitch.json']},
        "tracks": [
            {"id": "segments", "kind": "chapter", "label": "Segments", "timing": "exact", "items": [
                {"id": "seg-0", "a": 0.0, "b": 10.0, "text": "Intro", "ref": ref("segments[0]")},
                {"id": "intro-b", "a": 10.0, "b": 20.0, "text": "Demo", "ref": ref("segments[1]")},
            ]},
            {"id": "narration", "kind": "narration", "label": "Narration", "timing": "exact", "items": [
                {"id": "seg-0.s0", "a": 0.5, "b": 4.0, "text": "Hello", "say": "Hello there", "voice": "Kore",
                 "parent": "seg-0", "ref": ref("segments[0].say[0]")},
                {"id": "intro-b.s0", "a": 10.5, "b": 19.9, "text": "Look", "parent": "intro-b",
                 "ref": ref("segments[1].say")},
            ]},
            {"id": "captions", "kind": "caption", "label": "Captions", "timing": "exact", "items": [
                {"id": "seg-0.c0", "a": 0.5, "b": 10.0, "text": "Cap", "ref": ref("segments[0].caps[0]")},
            ]},
            {"id": "music", "kind": "music", "label": "Music", "timing": "exact", "items": [
                {"id": "music", "a": 0.0, "b": 20.0, "text": "bed.mp3 from 3 s", "ref": ref("music")},
            ]},
            {"id": "source", "kind": "source", "label": "App sound", "timing": "exact", "items": [
                {"id": "intro-b.src", "a": 10.0, "b": 20.0, "text": "app", "ref": ref("segments[1]")},
            ]},
        ],
        "stems": [
            {"track": "narration", "path": "pitch.voice.wav"},
            {"track": "source", "path": "pitch.source.wav"},
            {"track": "music", "path": "pitch.music.wav"},
        ],
    }


def item(doc, track_id, n=0):
    return next(t for t in doc["tracks"] if t["id"] == track_id)["items"][n]


class ValidateGoodTest(unittest.TestCase):
    def test_the_full_manifest_is_valid(self):
        self.assertEqual(rm.validate(good()), [])

    def test_a_tutorial_shape_without_stems_size_or_draft_is_valid(self):
        doc = good()
        for key in ("stems", "width", "height", "fps", "draft"):
            del doc[key]
        doc["tracks"] = [t for t in doc["tracks"] if t["kind"] in ("chapter", "narration", "caption")]
        doc["tracks"][2]["timing"] = "estimated"
        doc["rebuild"] = {"cwd": "..", "env": {"VIDEO_DIR": ".."}, "commands": ['python3 "$S/assemble.py"']}
        self.assertEqual(rm.validate(doc), [])

    def test_empty_stems_is_no_stems(self):
        doc = good()
        doc["stems"] = []
        self.assertEqual(rm.validate(doc), [])

    def test_unknown_keys_are_allowed(self):
        doc = good()
        doc["extra"] = {"x": 1}
        item(doc, "narration")["extra"] = True
        self.assertEqual(rm.validate(doc), [])

    def test_an_end_within_rounding_of_the_duration_is_valid(self):
        doc = good()
        item(doc, "music")["b"] = 20.0005
        self.assertEqual(rm.validate(doc), [])


class ValidateProblemsTest(unittest.TestCase):
    def problems(self, mutate):
        doc = good()
        mutate(doc)
        return rm.validate(doc)

    def assertProblem(self, mutate, pattern):
        problems = self.problems(mutate)
        self.assertTrue(problems, "expected a problem")
        self.assertTrue(any(re.search(pattern, p) for p in problems), f"{pattern!r} not in {problems}")

    def test_not_an_object(self):
        self.assertEqual(rm.validate([]), ["manifest: must be a JSON object"])

    def test_wrong_format_and_version(self):
        self.assertProblem(lambda d: d.update(format="other"), r"^format:")
        self.assertProblem(lambda d: d.update(version=2), r"^version:")

    def test_missing_top_keys(self):
        for key in ("format", "version", "skill", "video", "duration", "built_at", "inputs", "rebuild", "tracks"):
            with self.subTest(key=key):
                self.assertProblem(lambda d: d.pop(key), rf"^{key}")

    def test_bad_duration_size_fps_draft(self):
        self.assertProblem(lambda d: d.update(duration=0), r"^duration:")
        self.assertProblem(lambda d: d.update(duration=True), r"^duration:")
        self.assertProblem(lambda d: d.update(width=0), r"^width:")
        self.assertProblem(lambda d: d.update(height=10.5), r"^height:")
        self.assertProblem(lambda d: d.update(fps=-1), r"^fps:")
        self.assertProblem(lambda d: d.update(draft="yes"), r"^draft:")

    def test_built_at_needs_utc_and_microseconds(self):
        for bad in ("2026-10-26T07:10:00Z", "2026-10-26T07:10:00.123Z", "2026-10-26T07:10:00.123456+00:00",
                    "2026-10-26 07:10:00.123456Z", "2026-99-99T99:99:99.123456Z", "2026-02-30T07:10:00.123456Z",
                    1700000000):
            with self.subTest(bad=bad):
                self.assertProblem(lambda d: d.update(built_at=bad), r"^built_at:")

    def test_id_repeated_across_two_tracks(self):
        def dup(d):
            item(d, "captions")["id"] = "seg-0.s0"
        problems = self.problems(dup)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("'seg-0.s0' is already used at tracks[1].items[0]", problems[0])

    def test_id_repeated_in_one_track(self):
        self.assertProblem(lambda d: item(d, "segments", 1).update(id="seg-0"), r"already used")

    def test_reserved_music_id_outside_the_music_track(self):
        def clash(d):
            item(d, "music")["id"] = "music-bed"
            item(d, "segments", 1)["id"] = "music"
            item(d, "narration", 1)["parent"] = "music"
            item(d, "source")["id"] = "music.src"
        self.assertProblem(clash, r"'music' is reserved for the music track")

    def test_track_ids_unique(self):
        self.assertProblem(lambda d: d["tracks"][1].update(id="segments"), r"used by another track")

    def test_a_must_be_before_b(self):
        self.assertProblem(lambda d: item(d, "segments").update(a=10.0), r"a must be < b")
        self.assertProblem(lambda d: item(d, "segments").update(a=12.0), r"a must be < b")

    def test_times_within_duration(self):
        self.assertProblem(lambda d: item(d, "segments").update(a=-0.5), r"outside \[0, 20.0\]")
        self.assertProblem(lambda d: item(d, "music").update(b=20.5), r"outside \[0, 20.0\]")

    def test_times_duration_and_fps_must_be_finite(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(bad=bad):
                self.assertProblem(lambda d: item(d, "segments").update(a=bad), r"a and b must be numbers")
                self.assertProblem(lambda d: item(d, "segments").update(b=bad), r"a and b must be numbers")
                self.assertProblem(lambda d: d.update(duration=bad), r"^duration:")
                self.assertProblem(lambda d: d.update(fps=bad), r"^fps:")

    def test_times_must_be_numbers(self):
        self.assertProblem(lambda d: item(d, "segments").update(a="0"), r"a and b must be numbers")
        self.assertProblem(lambda d: item(d, "segments").pop("b"), r"a and b must be numbers")

    def test_ref_required_with_file_and_path(self):
        self.assertProblem(lambda d: item(d, "captions").pop("ref"), r"\.ref: required")
        self.assertProblem(lambda d: item(d, "captions")["ref"].pop("path"), r"\.ref\.path:")
        self.assertProblem(lambda d: item(d, "captions")["ref"].pop("file"), r"\.ref\.file:")

    def test_item_id_text_and_optional_keys(self):
        self.assertProblem(lambda d: item(d, "captions").pop("id"), r"\.id: must be a non-empty string")
        self.assertProblem(lambda d: item(d, "captions").pop("text"), r"\.text: must be a string")
        self.assertProblem(lambda d: item(d, "narration").update(voice=""), r"\.voice: must be")
        self.assertProblem(lambda d: item(d, "narration").update(say=3), r"\.say: must be")

    def test_parent_names_an_item(self):
        self.assertProblem(lambda d: item(d, "narration").update(parent="seg-9"), r"'seg-9' names no item")

    def test_track_kind_label_timing(self):
        self.assertProblem(lambda d: d["tracks"][0].update(kind="scene"), r"tracks\[0\]\.kind:")
        self.assertProblem(lambda d: d["tracks"][0].pop("label"), r"tracks\[0\]\.label:")
        self.assertProblem(lambda d: d["tracks"][0].update(timing="rough"), r"tracks\[0\]\.timing:")

    def test_a_track_with_no_items_is_left_out(self):
        self.assertProblem(lambda d: d["tracks"][2].update(items=[]), r"tracks\[2\]\.items:")
        self.assertProblem(lambda d: d.update(tracks=[]), r"^tracks:")

    def test_all_paths_relative(self):
        cases = {
            r"^video:": lambda d: d.update(video="/abs/pitch.mp4"),
            r"^stems\[0\]\.path:": lambda d: d["stems"][0].update(path="/abs/v.wav"),
            r"^inputs\[0\]\.path:": lambda d: d["inputs"][0].update(path="C:\\work\\pitch.json"),
            r"\.ref\.file:": lambda d: item(d, "captions")["ref"].update(file="/abs/pitch.json"),
            r"^rebuild\.cwd:": lambda d: d["rebuild"].update(cwd="~/videos"),
            r"^rebuild\.env\.VIDEO_DIR:": lambda d: d["rebuild"]["env"].update(VIDEO_DIR="/abs"),
        }
        for pattern, mutate in cases.items():
            with self.subTest(pattern=pattern):
                self.assertProblem(mutate, pattern)

    def test_inputs_shape(self):
        self.assertProblem(lambda d: d["inputs"][0].pop("role"), r"^inputs\[0\]\.role:")
        self.assertProblem(lambda d: d["inputs"].append("x.json"), r"^inputs\[2\]: must be an object")

    def test_rebuild_shape(self):
        self.assertProblem(lambda d: d.update(rebuild=["python3 build.py"]), r"^rebuild: must be an object")
        self.assertProblem(lambda d: d["rebuild"].update(commands=[]), r"^rebuild\.commands:")
        self.assertProblem(lambda d: d["rebuild"].update(commands="python3 build.py"), r"^rebuild\.commands:")
        self.assertProblem(lambda d: d["rebuild"].update(env=None), r"^rebuild\.env:")
        self.assertProblem(lambda d: d["rebuild"]["env"].update(N=1), r"^rebuild\.env\.N:")
        self.assertProblem(lambda d: d["rebuild"].pop("cwd"), r"^rebuild\.cwd:")

    def test_stems_all_or_nothing(self):
        self.assertProblem(lambda d: d["stems"].pop(2), r"music track 'music' has no stem")

    def test_a_silent_stem_without_a_track_is_valid(self):
        # A pitch build of slides only: no segment has a bed, so no source track, but the silent
        # .source.wav stem is still written and listed.
        doc = good()
        doc["tracks"] = [t for t in doc["tracks"] if t["id"] != "source"]
        self.assertEqual(rm.validate(doc), [])

    def test_stem_names_a_sound_track_once(self):
        self.assertProblem(lambda d: d["stems"][0].update(track=[]), r"stems\[0\]\.track: must be a non-empty string")
        self.assertProblem(lambda d: d["stems"][0].update(track={"id": "narration"}), r"stems\[0\]\.track: must be")
        self.assertProblem(lambda d: d["stems"][0].pop("track"), r"stems\[0\]\.track: must be")
        self.assertProblem(lambda d: d["stems"].append({"track": "captions", "path": "x.wav"}),
                           r"'captions' is a caption track")
        self.assertProblem(lambda d: d["stems"].append({"track": "music", "path": "m2.wav"}), r"already has a stem")
        self.assertProblem(lambda d: d.update(stems={"narration": "v.wav"}), r"^stems: must be a list")


class WriteLoadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.path = self.dir / "pitch.manifest.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_round_trip_utf8_indent_2_no_temp_file(self):
        doc = good()
        item(doc, "narration")["text"] = "Grüße — ✓"
        rm.write(self.path, doc)
        raw = self.path.read_text(encoding="utf-8")
        self.assertIn("Grüße — ✓", raw)
        self.assertIn('\n  "format": "narrated-video-manifest"', raw)
        self.assertEqual(rm.load(self.path), doc)
        self.assertEqual(sorted(os.listdir(self.dir)), ["pitch.manifest.json"])

    def test_write_sets_built_at_when_missing_and_keeps_a_given_one(self):
        doc = good()
        del doc["built_at"]
        rm.write(self.path, doc)
        built = rm.load(self.path)["built_at"]
        self.assertRegex(built, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")
        self.assertNotIn("built_at", doc)
        rm.write(self.path, good())
        self.assertEqual(rm.load(self.path)["built_at"], "2026-10-26T07:10:00.123456Z")

    def test_invalid_doc_raises_and_writes_nothing(self):
        doc = good()
        item(doc, "captions")["id"] = "seg-0.s0"
        doc["video"] = "/abs.mp4"
        with self.assertRaises(ValueError) as cm:
            rm.write(self.path, doc)
        self.assertIn("already used", str(cm.exception))
        self.assertIn("video: must be a relative path", str(cm.exception))
        self.assertEqual(os.listdir(self.dir), [])

    def test_invalid_doc_keeps_the_old_file(self):
        rm.write(self.path, good())
        before = self.path.read_bytes()
        doc = good()
        doc["duration"] = -1
        with self.assertRaises(ValueError):
            rm.write(self.path, doc)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(sorted(os.listdir(self.dir)), ["pitch.manifest.json"])

    def test_a_failed_dump_leaves_no_temp_file(self):
        rm.write(self.path, good())
        before = self.path.read_bytes()
        doc = good()
        doc["extra"] = object()  # passes validate (unknown key), fails json.dump
        with self.assertRaises(TypeError):
            rm.write(self.path, doc)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(sorted(os.listdir(self.dir)), ["pitch.manifest.json"])

    def test_load_rejects_invalid_and_broken_json(self):
        doc = good()
        doc["tracks"][0]["items"][0]["b"] = 99
        self.path.write_text(json.dumps(doc), encoding="utf-8")
        with self.assertRaises(ValueError) as cm:
            rm.load(self.path)
        self.assertIn("outside [0, 20.0]", str(cm.exception))
        self.path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(ValueError) as cm:
            rm.load(self.path)
        self.assertIn("not valid JSON", str(cm.exception))


class RebaseTest(unittest.TestCase):
    def paths(self, doc):
        """Every relative path the manifest carries, in a fixed order."""
        out = [doc["video"], doc["rebuild"]["cwd"], *doc["rebuild"]["env"].values()]
        out += [s["path"] for s in doc.get("stems", [])] + [i["path"] for i in doc["inputs"]]
        out += [it["ref"]["file"] for t in doc["tracks"] for it in t["items"]]
        return out

    def test_rebased_paths_resolve_to_the_same_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            src = base / "videos"
            dst = src / "pitch.review" / "versions" / "v1"
            dst.mkdir(parents=True)
            doc = good()
            out = rm.rebase(doc, src, dst)
            self.assertEqual(rm.validate(out), [])
            self.assertEqual(out["video"], "../../../pitch.mp4")
            self.assertEqual(out["rebuild"]["cwd"], "../../..")
            self.assertEqual(out["rebuild"]["env"]["VIDEO_DIR"], "../../../..")
            before = [os.path.normpath(src / p) for p in self.paths(doc)]
            after = [os.path.normpath(dst / p) for p in self.paths(out)]
            self.assertEqual(after, before)
            # Back again gives the original paths.
            self.assertEqual(self.paths(rm.rebase(out, dst, src)), self.paths(doc))

    def test_rebase_returns_a_copy_and_keeps_everything_else(self):
        doc = good()
        snapshot = copy.deepcopy(doc)
        with tempfile.TemporaryDirectory() as tmp:
            out = rm.rebase(doc, tmp, os.path.join(tmp, "sub"))
        self.assertEqual(doc, snapshot)
        self.assertEqual(out["built_at"], doc["built_at"])
        self.assertEqual(out["rebuild"]["commands"], doc["rebuild"]["commands"])
        self.assertEqual(item(out, "narration")["ref"]["path"], "segments[0].say[0]")
        self.assertEqual(out["inputs"][1]["path"], "../../rec/app.mp4")

    def test_same_folder_keeps_the_paths(self):
        doc = good()
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.paths(rm.rebase(doc, tmp, tmp)), self.paths(doc))


G1, G2 = "5d1e" + "0" * 12, "71d4" + "1" * 12
KEYS = {"take": "3c9a0b1d2e3f4a5b", "picture": "b2e0" + "2" * 12, "mix": "71d4" + "3" * 12}


def pieced():
    """good() as `build.py assemble` writes it: a `tts` folder and a piece on each segment item."""
    doc = good()
    doc["tts"] = "../tts"
    item(doc, "segments")["piece"] = {
        "mode": "draft", "gen": G1, "path": f"pitch_pieces/seg-0/draft/{G1}/piece.mov",
        "stems": {"narration": f"pitch_pieces/seg-0/draft/{G1}/voice.wav",
                  "source": f"pitch_pieces/seg-0/draft/{G1}/source.wav"},
        "keys": dict(KEYS), "takes": [{"item": "seg-0.s0", "key": "9f1c0a" + "4" * 10, "sha1": "e4a1" + "5" * 36}],
        "standIn": False}
    item(doc, "segments", 1)["piece"] = {"mode": "draft", "standIn": True}
    return doc


class PieceTest(unittest.TestCase):
    def problems(self, mutate):
        doc = pieced()
        mutate(doc)
        return rm.validate(doc)

    def assertProblem(self, mutate, pattern):
        problems = self.problems(mutate)
        self.assertTrue(any(re.search(pattern, p) for p in problems), f"{pattern!r} not in {problems}")

    def piece(self, doc, n=0):
        return item(doc, "segments", n)["piece"]

    def test_assemble_fields_are_valid_and_old_manifests_stay_valid(self):
        self.assertEqual(rm.validate(pieced()), [])
        self.assertEqual(rm.validate(good()), [])
        self.assertEqual(rm.VERSION, 1)

    def test_tts_is_a_relative_path(self):
        self.assertProblem(lambda d: d.update(tts="/abs/tts"), r"^tts: must be a relative path")
        self.assertProblem(lambda d: d.update(tts=""), r"^tts: must be a non-empty string")

    def test_piece_only_on_chapter_items(self):
        self.assertProblem(lambda d: item(d, "narration").update(piece={"standIn": True}),
                           r"tracks\[1\]\.items\[0\]\.piece: only an item of a chapter track")
        self.assertProblem(lambda d: item(d, "segments").update(piece=[]), r"piece: must be an object")

    def test_paths_relative(self):
        self.assertProblem(lambda d: self.piece(d).update(path="/x/piece.mov"), r"piece\.path: must be a relative")
        self.assertProblem(lambda d: self.piece(d)["stems"].update(narration="C:\\v.wav"),
                           r"piece\.stems\.narration: must be a relative")
        self.assertProblem(lambda d: self.piece(d).update(stems=["a.wav"]), r"piece\.stems: must be an object")

    def test_hex_keys_and_sha1(self):
        self.assertProblem(lambda d: self.piece(d).update(gen="5D1E" + "0" * 12), r"piece\.gen: must be 16")
        for gen in (G1 + ".1", G1 + ".0", G1 + ".02", G1 + ".", G1 + ".x"):
            self.assertProblem(lambda d, g=gen: self.piece(d).update(gen=g), r"piece\.gen: must be 16")
        for gen in (G1 + ".2", G1 + ".10"):
            self.assertEqual(self.problems(lambda d, g=gen: self.piece(d).update(gen=g)), [], gen)
        self.assertProblem(lambda d: self.piece(d)["keys"].update(mix="71d4"), r"piece\.keys\.mix: must be 16")
        self.assertProblem(lambda d: self.piece(d)["keys"].pop("picture"), r"piece\.keys\.picture: must be 16")
        self.assertProblem(lambda d: self.piece(d)["takes"][0].update(key="xyz"), r"takes\[0\]\.key: must be 16")
        self.assertProblem(lambda d: self.piece(d)["takes"][0].update(sha1="e4a1"), r"takes\[0\]\.sha1: must be 40")

    def test_take_item_names_a_narration_item(self):
        self.assertProblem(lambda d: self.piece(d)["takes"][0].update(item="seg-0.s9"),
                           r"takes\[0\]\.item: 'seg-0\.s9' names no narration item")
        self.assertProblem(lambda d: self.piece(d)["takes"][0].update(item="seg-0.c0"), r"names no narration item")
        for bad in ([], {}, None):  # not hashable or not a string: a problem line, not a TypeError
            self.assertProblem(lambda d, b=bad: self.piece(d)["takes"][0].update(item=b), r"names no narration item")

        def narration_first(d):
            d["tracks"].insert(0, d["tracks"].pop(1))
        self.assertEqual(self.problems(narration_first), [])

    def test_stand_in(self):
        self.assertProblem(lambda d: self.piece(d, 1).update(standIn="yes"), r"standIn: must be true or false")
        self.assertProblem(lambda d: self.piece(d, 1).update(gen=G2, path="x.mov"),
                           r"a stand-in has no path, gen")
        self.assertProblem(lambda d: self.piece(d).update(mode="best"), r"piece\.mode: must be one of draft, final")

    def test_unknown_piece_fields_pass(self):
        self.assertEqual(self.problems(lambda d: self.piece(d).update(extra=1)), [])

    def test_rebase_moves_tts_and_piece_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "videos"
            dst = src / "pitch.review" / "versions" / "v1"
            dst.mkdir(parents=True)
            doc = pieced()
            out = rm.rebase(doc, src, dst)
            self.assertEqual(rm.validate(out), [])
            self.assertEqual(out["tts"], "../../../../tts")
            p_in, p_out = self.piece(doc), self.piece(out)
            self.assertEqual(os.path.normpath(dst / p_out["path"]), os.path.normpath(src / p_in["path"]))
            for k in p_in["stems"]:
                self.assertEqual(os.path.normpath(dst / p_out["stems"][k]), os.path.normpath(src / p_in["stems"][k]))
            self.assertEqual((p_out["gen"], p_out["keys"], p_out["takes"]), (p_in["gen"], p_in["keys"], p_in["takes"]))
            self.assertEqual(self.piece(out, 1), {"mode": "draft", "standIn": True})
            self.assertEqual(rm.rebase(out, dst, src), doc)


class MusicRunIds(unittest.TestCase):
    """One music item per run, ids music, music.2 …; the pattern is reserved for the music track."""

    def test_music_2_in_the_music_track_is_valid(self):
        doc = good()
        first = item(doc, "music")
        first["b"] = 8.0
        track = next(t for t in doc["tracks"] if t["id"] == "music")
        track["items"].append(dict(first, id="music.2", a=12.0, b=20.0))
        self.assertEqual(rm.validate(doc), [])

    def test_music_2_outside_the_music_track_is_a_problem(self):
        doc = good()
        item(doc, "segments", 1)["id"] = "music.2"
        problems = rm.validate(doc)
        self.assertTrue(any("'music.2' is reserved for the music track" in p for p in problems), problems)

    def test_ids_that_only_start_with_music_are_free(self):
        doc = good()
        item(doc, "music")["id"] = "music-bed"
        item(doc, "source")["id"] = "music.src"
        self.assertEqual(rm.validate(doc), [])


if __name__ == "__main__":
    unittest.main()
