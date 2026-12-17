#!/usr/bin/env python3
"""Tests for plugins/narrated-video/skills/pitch-video/scripts/storyboard.py.

Pure Python: no network, no ffmpeg, no numpy, so both run modes give the same result.

Run:  python3 tests/test_pitch_video_storyboard.py
"""
from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "plugins" / "narrated-video" / "skills" / "pitch-video"
SCRIPT = SKILL / "scripts" / "storyboard.py"
EXAMPLE = SKILL / "examples" / "storyboard.example.json"


def load_module():
    spec = importlib.util.spec_from_file_location("storyboard", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["storyboard"] = module
    spec.loader.exec_module(module)
    return module


sb = load_module()
tts = sys.modules["tts"]


def base():
    """The smallest valid storyboard with one segment of each kind; each bad case changes one thing."""
    return {
        "recs": {"play": "rec/play.mp4"},
        "segments": [
            {"slide": {"layout": "title", "title": "T"}, "say": "A sentence long enough to fill two seconds."},
            {"clip": "play", "say": ["A sentence over the recording, long enough.", {"pause": 1.5}],
             "caps": [None, "What you hear"]},
            {"scene": {"html": "scenes/a.html"}, "say": "A sentence over the scene, long enough here."},
            {"still": {"file": "img/a.jpg"}, "secs": 2},
        ],
    }


def seg(data, i):
    return data["segments"][i]


# (name, mutation, expected substring of one error)
BAD = [
    ("unknown top key", lambda d: d.update(sya="x"), "top.sya: unknown key"),
    ("unknown segment key", lambda d: seg(d, 0).update(sya="x"), "segments[0].sya: unknown key"),
    ("unknown slide key", lambda d: seg(d, 0)["slide"].update(foo=1), "segments[0].slide.foo: unknown key"),
    ("no segments", lambda d: d.pop("segments"), "top.segments: required"),
    ("empty segments", lambda d: d.update(segments=[]), "top.segments: expected a non-empty list"),
    ("out not mp4", lambda d: d.update(out="a.mov"), "top.out"),
    ("title not str", lambda d: d.update(title=3), "top.title"),
    ("language empty", lambda d: d.update(language=""), "top.language"),
    ("model not str", lambda d: d.update(model=1), "top.model"),
    ("voice empty", lambda d: d.update(voice=""), "top.voice"),
    ("style empty", lambda d: d.update(style=""), "top.style"),
    ("takes 13", lambda d: d.update(takes=13), "top.takes"),
    ("takes float", lambda d: d.update(takes=1.5), "top.takes: expected an integer"),
    ("takes bool", lambda d: d.update(takes=True), "top.takes: expected an integer"),
    ("gap 6", lambda d: d.update(gap=6), "top.gap"),
    ("gap bool", lambda d: d.update(gap=True), "top.gap: expected a number"),
    ("pre negative", lambda d: d.update(pre=-0.1), "top.pre"),
    ("post 5.5", lambda d: d.update(post=5.5), "top.post"),
    ("vfade 4", lambda d: d.update(vfade=4), "top.vfade"),
    ("duck 61", lambda d: d.update(duck=61), "top.duck"),
    ("open negative", lambda d: d.update(open=-1), "top.open"),
    ("maxMB 0", lambda d: d.update(maxMB=0), "top.maxMB"),
    ("lexicon missing", lambda d: d.update(lexicon="nope.json"), "top.lexicon: file not found"),
    ("video width 0", lambda d: d.update(video={"width": 0}), "video.width"),
    ("video width odd", lambda d: d.update(video={"width": 1921}), "video.width: 1921 must be even"),
    ("video height odd", lambda d: d.update(video={"height": 1081}), "video.height: 1081 must be even"),
    ("video height 5000", lambda d: d.update(video={"height": 5000}), "video.height"),
    ("video fps 61", lambda d: d.update(video={"fps": 61}), "video.fps"),
    ("video fps float", lambda d: d.update(video={"fps": 29.97}), "video.fps: expected an integer"),
    ("video unknown", lambda d: d.update(video={"depth": 8}), "video.depth: unknown key"),
    ("theme colour", lambda d: d.update(theme={"accent": "not a colour!"}), "theme.accent"),
    ("theme unknown word", lambda d: d.update(theme={"accent": "banana"}), "theme.accent"),
    ("theme bad function", lambda d: d.update(theme={"ink": "rgb(banana)"}), "theme.ink"),
    ("theme two args", lambda d: d.update(theme={"ink": "rgb(1, 2)"}), "theme.ink"),
    ("theme font", lambda d: d.update(theme={"font": 3}), "theme.font"),
    ("theme unknown", lambda d: d.update(theme={"bg": "#fff"}), "theme.bg: unknown key"),
    ("recs bad name", lambda d: d["recs"].update({"-x": "a.mp4"}), "recs.-x"),
    ("recs path", lambda d: d["recs"].update(b=""), "recs.b: expected a path"),
    ("slideBed no clip", lambda d: d.update(slideBed={"at": 1}), "slideBed.clip: required"),
    ("slideBed unknown rec", lambda d: d.update(slideBed={"clip": "nope"}), "slideBed.clip"),
    ("slideBed clip list", lambda d: d.update(slideBed={"clip": []}), "slideBed.clip"),
    ("slideBed clip object", lambda d: d.update(slideBed={"clip": {}}), "slideBed.clip"),
    ("slideBed at negative", lambda d: d.update(slideBed={"clip": "play", "at": -1}), "slideBed.at"),
    ("music no file", lambda d: d.update(music={"under": -10}), "music.file: required"),
    ("music under 1", lambda d: d.update(music={"file": "m.wav", "under": 1}), "music.under"),
    ("music open -61", lambda d: d.update(music={"file": "m.wav", "open": -61}), "music.open"),
    ("music from negative", lambda d: d.update(music={"file": "m.wav", "from": -1}), "music.from"),
    ("music fadeOut 11", lambda d: d.update(music={"file": "m.wav", "fadeOut": 11}), "music.fadeOut"),
    ("music ramp 0.01", lambda d: d.update(music={"file": "m.wav", "ramp": 0.01}), "music.ramp"),
    ("no kind", lambda d: seg(d, 0).pop("slide"), "exactly one of slide, clip, scene, still"),
    ("two kinds", lambda d: seg(d, 0).update(clip="play"), "exactly one of slide, clip, scene, still"),
    ("slide without layout", lambda d: seg(d, 0)["slide"].pop("layout"), "segments[0].slide.layout: required"),
    ("slide without title", lambda d: seg(d, 0)["slide"].pop("title"), "segments[0].slide.title: required"),
    ("slide bad layout", lambda d: seg(d, 0)["slide"].update(layout="grid"), "segments[0].slide.layout"),
    ("points layout no points", lambda d: seg(d, 0)["slide"].update(layout="points"), "slide.points: required"),
    ("steps empty points", lambda d: seg(d, 0)["slide"].update(layout="steps", points=[]), "slide.points: required"),
    ("points not strings", lambda d: seg(d, 0)["slide"].update(points=[1]), "slide.points"),
    ("kicker not str", lambda d: seg(d, 0)["slide"].update(kicker=1), "slide.kicker"),
    ("sub not str", lambda d: seg(d, 0)["slide"].update(sub=1), "slide.sub"),
    ("phone not bool", lambda d: seg(d, 0)["slide"].update(phone=1), "slide.phone"),
    ("img null", lambda d: seg(d, 0)["slide"].update(img=None), "slide.img: expected a path"),
    ("img number", lambda d: seg(d, 0)["slide"].update(img=3), "slide.img: expected a path"),
    ("img unknown rec", lambda d: seg(d, 0)["slide"].update(img="nope@2.5"), "slide.img: 'nope'"),
    ("slide html plus layout", lambda d: seg(d, 0).update(slide={"html": "s.html", "layout": "title"}),
     "segments[0].slide.layout: unknown key"),
    ("clip unknown rec", lambda d: seg(d, 1).update(clip="nope"), "segments[1].clip"),
    ("scene no html", lambda d: seg(d, 2).update(scene={"query": ""}), "segments[2].scene.html: required"),
    ("scene query not str", lambda d: seg(d, 2)["scene"].update(query=1), "scene.query"),
    ("scene start negative", lambda d: seg(d, 2)["scene"].update(start=-1), "scene.start"),
    ("still no file", lambda d: seg(d, 3).update(still={"fit": "cover"}), "segments[3].still.file: required"),
    ("still fit", lambda d: seg(d, 3)["still"].update(fit="fill"), "still.fit"),
    ("still bg", lambda d: seg(d, 3)["still"].update(bg="black"), "still.bg"),
    ("say empty string", lambda d: seg(d, 0).update(say=""), "segments[0].say"),
    ("say empty list", lambda d: seg(d, 0).update(say=[]), "segments[0].say"),
    ("say bare number", lambda d: seg(d, 1).update(say=["A sentence.", 2.2]), "segments[1].say[1]"),
    ("say empty item", lambda d: seg(d, 1).update(say=[""]), "segments[1].say[0]"),
    ("say text empty", lambda d: seg(d, 1).update(say=[{"text": ""}]), "segments[1].say[0].text"),
    ("say tts empty", lambda d: seg(d, 1).update(say=[{"text": "A", "tts": ""}]), "segments[1].say[0].tts"),
    ("say text and pause", lambda d: seg(d, 1).update(say=[{"text": "A", "pause": 1}]), "say[0].text: unknown key"),
    ("say pause 0.05", lambda d: seg(d, 1).update(say=[{"pause": 0.05}], caps=[]), "say[0].pause"),
    ("say pause 31", lambda d: seg(d, 1).update(say=[{"pause": 31}], caps=[]), "say[0].pause"),
    ("caps longer than say", lambda d: seg(d, 1).update(caps=["a", "b", "c"]), "3 captions for 2 say items"),
    ("caps not list", lambda d: seg(d, 1).update(caps="a"), "segments[1].caps: expected a list"),
    ("cap no text", lambda d: seg(d, 1).update(caps=[{"kind": "ok"}]), "caps[0].text: required"),
    ("cap kind", lambda d: seg(d, 1).update(caps=[{"text": "a", "kind": "warn"}]), "caps[0].kind"),
    ("cap pos", lambda d: seg(d, 1).update(caps=[{"text": "a", "pos": "middle"}]), "caps[0].pos"),
    ("cap arrow outside", lambda d: seg(d, 1).update(caps=[{"text": "a", "arrow": [2000, 10]}]), "caps[0].arrow"),
    ("cap from shape", lambda d: seg(d, 1).update(caps=[{"text": "a", "from": [1]}]), "caps[0].from"),
    ("cap unknown", lambda d: seg(d, 1).update(caps=[{"text": "a", "tone": "ok"}]), "caps[0].tone: unknown key"),
    ("notes on slide", lambda d: seg(d, 0).update(notes=[{"at": 1, "text": "x"}]), "segments[0].notes: not on a slide"),
    ("note no text", lambda d: seg(d, 1).update(notes=[{"at": 1}]), "notes[0].text: required"),
    ("note no at", lambda d: seg(d, 1).update(notes=[{"text": "x"}]), "notes[0].at: required"),
    ("note at negative", lambda d: seg(d, 1).update(notes=[{"at": -1, "text": "x"}]), "notes[0].at"),
    ("note at 120%", lambda d: seg(d, 1).update(notes=[{"at": "120%", "text": "x"}]), "notes[0].at"),
    ("note d 0", lambda d: seg(d, 1).update(notes=[{"at": 1, "d": 0, "text": "x"}]), "notes[0].d"),
    ("note tone", lambda d: seg(d, 1).update(notes=[{"at": 1, "text": "x", "tone": "warn"}]), "notes[0].tone"),
    ("note pos", lambda d: seg(d, 1).update(notes=[{"at": 1, "text": "x", "pos": "tl"}]), "notes[0].pos"),
    ("note w 79", lambda d: seg(d, 1).update(notes=[{"at": 1, "text": "x", "w": 79}]), "notes[0].w"),
    ("note w over width", lambda d: seg(d, 1).update(notes=[{"at": 1, "text": "x", "w": 1921}]), "notes[0].w"),
    ("note arrow", lambda d: seg(d, 1).update(notes=[{"at": 1, "text": "x", "arrow": [1, "a"]}]), "notes[0].arrow"),
    ("segment voice empty", lambda d: seg(d, 0).update(voice=""), "segments[0].voice"),
    ("segment style not str", lambda d: seg(d, 0).update(style=1), "segments[0].style"),
    ("segment gap 6", lambda d: seg(d, 0).update(gap=6), "segments[0].gap"),
    ("segment pre negative", lambda d: seg(d, 0).update(pre=-1), "segments[0].pre"),
    ("segment post 6", lambda d: seg(d, 0).update(post=6), "segments[0].post"),
    ("segment vfade 4", lambda d: seg(d, 0).update(vfade=4), "segments[0].vfade"),
    ("segment duck 61", lambda d: seg(d, 0).update(duck=61), "segments[0].duck"),
    ("segment open -1", lambda d: seg(d, 0).update(open=-1), "segments[0].open"),
    ("secs 0", lambda d: seg(d, 3).update(secs=0), "segments[3].secs"),
    ("label not str", lambda d: seg(d, 1).update(label=1), "segments[1].label"),
    ("frame value", lambda d: seg(d, 1).update(frame="wide"), "segments[1].frame"),
    ("from negative", lambda d: seg(d, 1).update({"from": -1}), "segments[1].from"),
    ("at negative", lambda d: seg(d, 1).update(at=-1), "segments[1].at"),
    ("find not str", lambda d: seg(d, 1).update(find=1), "segments[1].find"),
    ("n 0", lambda d: seg(d, 1).update(find="s.x", n=0), "segments[1].n"),
    ("before negative", lambda d: seg(d, 1).update(find="s.x", before=-1), "segments[1].before"),
    ("sync negative", lambda d: seg(d, 1).update(at=3, sync=-1), "segments[1].sync"),
    ("lead negative", lambda d: seg(d, 1).update(at=3, sync=0, lead=-1), "segments[1].lead"),
    ("from and at", lambda d: seg(d, 1).update({"from": 1, "at": 2}), "at most one of from, at, find"),
    ("at and find", lambda d: seg(d, 1).update(at=1, find="s.x"), "at most one of from, at, find"),
    ("sync without at/find", lambda d: seg(d, 1).update(sync=0), "segments[1].sync: needs at or find"),
    ("n without find", lambda d: seg(d, 1).update(n=2), "segments[1].n: only with find"),
    ("before without find", lambda d: seg(d, 1).update(before=1), "segments[1].before: only with find"),
    ("lead without sync", lambda d: seg(d, 1).update(at=1, lead=0.4), "segments[1].lead: only with sync"),
    ("sync out of say", lambda d: seg(d, 1).update(at=1, sync=2), "segments[1].sync: 2 is not an index"),
    ("timing on a still", lambda d: seg(d, 3).update({"from": 1}), "segments[3]: clip timing keys only on a clip"),
    ("frame on a scene", lambda d: seg(d, 2).update(frame="full"), "segments[2].frame: only on a clip or a still"),
    ("label on a slide", lambda d: seg(d, 0).update(label="x"), "segments[0].label: only on a clip"),
    ("no say no secs", lambda d: seg(d, 3).pop("secs"), "segments[3]: a segment with no say needs secs"),
    ("id not str", lambda d: seg(d, 0).update(id=3), "segments[0].id: expected a string"),
    ("id empty", lambda d: seg(d, 0).update(id=""), "segments[0].id: expected a string"),
    ("id with a space", lambda d: seg(d, 0).update(id="the intro"), "segments[0].id: expected a string"),
    ("id with a dot", lambda d: seg(d, 0).update(id="intro.s0"), "segments[0].id: expected a string"),
    ("id seg-<digits>", lambda d: seg(d, 1).update(id="seg-0"), "segments[1].id: 'seg-0' is reserved"),
    ("id music", lambda d: seg(d, 2).update(id="music"), "segments[2].id: 'music' is reserved"),
    ("id duplicate", lambda d: (seg(d, 0).update(id="intro"), seg(d, 2).update(id="intro")),
     "segments[2].id: 'intro' is already the id of segments[0]"),
]


class ValidateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def errors(self, data, media=False):
        return sb.validate(data, self.dir, media=media)[0]

    def test_base_is_valid(self):
        self.assertEqual(sb.validate(base(), self.dir, media=False), ([], []))

    def test_example_validates(self):
        data, folder = sb.load(EXAMPLE)
        errors, warnings = sb.validate(data, folder, media=False)
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])
        kinds = {next(k for k in sb.KINDS if k in s) for s in data["segments"]}
        self.assertEqual(kinds, set(sb.KINDS))
        self.assertGreaterEqual(len({sb.effective(s, data, "voice") for s in data["segments"] if "say" in s}), 2)

    def test_every_bad_case_is_rejected(self):
        for name, mutate, expected in BAD:
            with self.subTest(name):
                data = base()
                mutate(data)
                errors = self.errors(data)
                self.assertTrue(any(expected in e for e in errors), f"{expected!r} not in {errors}")

    def test_good_variants_pass(self):
        good = [
            lambda d: seg(d, 0).update(slide={"html": "slide.html"}),
            lambda d: seg(d, 0)["slide"].update(layout="points", points=["a", "b"], img="play@12.5", phone=True),
            lambda d: seg(d, 0)["slide"].update(img="img/a.png"),
            lambda d: seg(d, 1).update(find="s.level === 2", n=2, before=1, sync=1, lead=0.3),
            lambda d: seg(d, 1).update(at=4.5, sync=0),
            lambda d: seg(d, 1).update({"from": 3}, notes=[{"at": "60%", "d": 3, "text": "x", "pos": [1, 2], "w": 600,
                                                          "arrow": [3, 4], "tone": "ok"}], label="Live", frame="phone"),
            lambda d: seg(d, 1).update(say=[{"text": "Shown", "tts": "Spoken"}, {"pause": 2}], caps=["a"]),
            lambda d: seg(d, 3).update(secs=1 / 30, frame="full"),
            lambda d: d.update(video={"width": 960, "height": 540, "fps": 30}, theme={"accent": "rgb(1, 2, 3)",
                                                                                      "ink": "black"}),
            lambda d: d.update(theme={"accent": "hsl(200deg 50% 40% / 0.5)", "accent2": "color(display-p3 1 0 0)",
                                      "paper": "#FAF8F3", "ink": "oklch(0.7 0.1 200)"}),
            lambda d: (d.update(slideBed={"clip": "play"}, music={"file": "m.wav"}, takes=12, maxMB=0.5),
                       seg(d, 0).update(music=True)),
            lambda d: (seg(d, 0).update(id="intro"), seg(d, 1).update(id="demo_2"), seg(d, 2).update(id="seg-x"),
                       seg(d, 3).update(id="9-end")),
        ]
        for k, mutate in enumerate(good):
            with self.subTest(k):
                data = base()
                mutate(data)
                self.assertEqual(self.errors(data), [])

    def test_underscore_keys_ignored_everywhere(self):
        data = base()
        data["_comment"] = "top"
        seg(data, 0)["_note"] = "segment"
        seg(data, 0)["slide"]["_x"] = 1
        seg(data, 1)["caps"][1] = {"text": "a", "_why": "cap"}
        data["recs"]["_old"] = "rec/old.mp4"
        self.assertEqual(self.errors(data, media=False), [])
        norm = sb.normalize(data, self.dir / "x.json")
        self.assertNotIn("_comment", norm)
        self.assertNotIn("_old", norm["recs"])

    def test_media_false_accepts_missing_media_true_rejects(self):
        data = base()
        data.update(music={"file": "music/bed.wav"})
        seg(data, 0).update(slide={"html": "slides/s.html"}, music=True)
        self.assertEqual(self.errors(data, media=False), [])
        errors = self.errors(data, media=True)
        for where in ("recs.play", "segments[0].slide.html", "segments[2].scene.html", "segments[3].still.file",
                      "music.file"):
            self.assertTrue(any(e.startswith(where + ": file not found") for e in errors), (where, errors))

    def test_media_true_passes_when_files_exist(self):
        for rel in ("rec/play.mp4", "scenes/a.html", "img/a.jpg"):
            (self.dir / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.dir / rel).write_bytes(b"x")
        self.assertEqual(self.errors(base(), media=True), [])

    def test_lexicon_checked_even_without_media(self):
        data = base()
        data["lexicon"] = "lex.json"
        self.assertTrue(any("top.lexicon: file not found" in e for e in self.errors(data, media=False)))
        (self.dir / "lex.json").write_text('{"spoken": {"GIF": "jif"}}', encoding="utf-8")
        self.assertEqual(self.errors(data, media=False), [])
        (self.dir / "lex.json").write_text("[1]", encoding="utf-8")
        self.assertTrue(any(e.startswith("top.lexicon") for e in self.errors(data, media=False)))

    def test_top_not_object(self):
        self.assertEqual(sb.validate([], self.dir)[0], ["top: expected an object"])


class WarningTests(unittest.TestCase):
    def warnings(self, data):
        errors, warnings = sb.validate(data, Path("."), media=False)
        self.assertEqual(errors, [])
        return warnings

    def test_pause_without_caption_or_note(self):
        data = base()
        seg(data, 1)["caps"] = []
        self.assertTrue(any("segments[1].say[1]: a pause with neither" in w for w in self.warnings(data)))
        seg(data, 1)["notes"] = [{"at": "80%", "text": "Hear it"}]
        self.assertFalse(any("a pause with neither" in w for w in self.warnings(data)))

    def test_note_elsewhere_in_the_segment_does_not_cover_the_pause(self):
        data = base()
        seg(data, 1)["caps"] = []
        seg(data, 1)["notes"] = [{"at": 10, "d": 1, "text": "Later"}]
        self.assertTrue(any("segments[1].say[1]: a pause with neither" in w for w in self.warnings(data)))
        seg(data, 1)["notes"] = [{"at": 3.5, "d": 1, "text": "Over the pause"}]
        self.assertFalse(any("a pause with neither" in w for w in self.warnings(data)))

    def test_pauses_adjacent_across_a_join(self):
        data = base()
        data["segments"].insert(2, {"clip": "play", "say": [{"pause": 1}, "A sentence that is long enough here."],
                                    "caps": ["Heard"]})
        self.assertTrue(any("adjacent across the join with segments[1]" in w for w in self.warnings(data)))

    def test_pauses_back_to_back(self):
        data = base()
        seg(data, 1).update(say=["A sentence that is long enough here.", {"pause": 1}, {"pause": 1}],
                            caps=[None, "a", "b"])
        self.assertTrue(any("two pauses back to back" in w for w in self.warnings(data)))

    def test_short_one_sentence_segment(self):
        data = base()
        seg(data, 0)["say"] = "Hello there."
        self.assertTrue(any("segments[0]: one sentence of about" in w for w in self.warnings(data)))
        seg(data, 0)["say"] = [{"text": "Hi.", "tts": "Hi there, and welcome to a longer spoken line."}]
        self.assertFalse(any("one sentence" in w for w in self.warnings(data)))

    def test_voice_change_inside_a_fading_run(self):
        data = base()
        seg(data, 2)["voice"] = "Kore"
        self.assertTrue(any("segments[2]: voice changes Charon -> Kore" in w for w in self.warnings(data)))
        seg(data, 2)["vfade"] = 0
        self.assertFalse(any("voice changes" in w for w in self.warnings(data)))
        data["vfade"] = 0
        seg(data, 2).pop("vfade")
        self.assertFalse(any("voice changes" in w for w in self.warnings(data)))

    def test_base_has_no_warnings(self):
        self.assertEqual(self.warnings(base()), [])


class NormalizeTests(unittest.TestCase):
    def test_defaults_and_paths(self):
        folder = Path(tempfile.gettempdir()).resolve() / "pv"
        data = base()
        seg(data, 1).update(find="s.x", sync=1)
        norm = sb.normalize(data, folder / "demo.json")
        self.assertEqual(norm["out"], str(folder / "demo.mp4"))
        self.assertEqual(norm["title"], "demo")
        self.assertEqual(norm["voice"], "Charon")
        self.assertEqual(norm["model"], tts.MODEL)
        self.assertEqual(norm["style"], sb.STYLE_PITCH.format(language="en-US"))
        self.assertIn("Native en-US speaker", norm["style"])
        self.assertEqual(norm["video"], {"width": 1920, "height": 1080, "fps": 30})
        self.assertEqual((norm["gap"], norm["pre"], norm["post"], norm["vfade"]), (0.35, 0.3, 0.4, 0.25))
        self.assertEqual((norm["duck"], norm["open"], norm["maxMB"], norm["takes"]), (22, 3, 24, 0))
        self.assertIsNone(norm["lexicon"])
        self.assertIsNone(norm["music"])
        self.assertIsNone(norm["slideBed"])
        self.assertEqual(norm["recs"]["play"], str(folder / "rec" / "play.mp4"))
        s = norm["segments"]
        self.assertEqual([x["kind"] for x in s], ["slide", "clip", "scene", "still"])
        self.assertEqual(s[0]["say"], [{"kind": "say", "text": base()["segments"][0]["say"],
                                        "speak": base()["segments"][0]["say"]}])
        self.assertEqual(s[1]["say"][1], {"kind": "pause", "secs": 1.5})
        self.assertEqual(s[1]["caps"], [None, {"text": "What you hear", "kind": "info", "pos": "bottom",
                                               "arrow": None, "from": None}])
        self.assertEqual((s[1]["n"], s[1]["before"], s[1]["lead"]), (1, 2, 0.3))
        self.assertEqual(s[2]["scene"], {"html": str(folder / "scenes" / "a.html"), "query": "", "start": 0})
        self.assertEqual(s[3]["still"]["fit"], "cover")
        self.assertEqual(s[3]["still"]["bg"], "blur")
        self.assertEqual(s[3]["frame"], "auto")
        self.assertEqual(s[3]["caps"], [])
        self.assertNotIn("gap", s[0])

    def test_segment_id_is_kept(self):
        data = base()
        seg(data, 1).update(id="demo")
        s = sb.normalize(data, Path(tempfile.gettempdir()) / "demo.json")["segments"]
        self.assertEqual(s[1]["id"], "demo")
        self.assertNotIn("id", s[0])

    def test_style_given_is_kept_and_input_not_mutated(self):
        data = base()
        data.update(style="Calm {not a format}", language="de-DE", out="x/y.mp4")
        seg(data, 1)["say"][0] = {"text": "Shown", "tts": "Spoken"}
        before = copy.deepcopy(data)
        norm = sb.normalize(data, Path("/tmp/sb/a.json"))
        self.assertEqual(data, before)
        self.assertEqual(norm["style"], "Calm {not a format}")
        self.assertTrue(norm["out"].endswith("/x/y.mp4"))
        self.assertEqual(norm["segments"][1]["say"][0], {"kind": "say", "text": "Shown", "speak": "Spoken"})

    def test_sync_lead_default_for_a_sentence(self):
        data = base()
        seg(data, 1).update(at=2, sync=0)
        self.assertEqual(sb.normalize(data, Path("/tmp/a.json"))["segments"][1]["lead"], 0.4)

    def test_effective(self):
        self.assertEqual(sb.effective({"gap": 0.45}, {"gap": 0.35}, "gap"), 0.45)
        self.assertEqual(sb.effective({}, {"gap": 0.35}, "gap"), 0.35)


class TimingTests(unittest.TestCase):
    def test_gaps_between_sentences(self):
        items = [{"kind": "say"}, {"kind": "say"}, {"kind": "say"}]
        lay = sb.layout_voice(items, [1.0, 2.0, 0.5], 0.35)
        self.assertEqual([(x["a"], x["b"]) for x in lay], [(0, 1.0), (1.35, 3.35), (3.7, 4.2)])
        self.assertFalse(any(x["pause"] for x in lay))

    def test_pause_replaces_the_gap(self):
        items = [{"kind": "say"}, {"kind": "pause", "secs": 2.0}, {"kind": "say"}]
        lay = sb.layout_voice(items, [1.0, None, 1.0], 0.35)
        self.assertEqual([(x["a"], x["b"], x["pause"]) for x in lay], [(0, 1.0, False), (1.0, 3.0, True),
                                                                        (3.0, 4.0, False)])
        lead = sb.layout_voice([{"kind": "pause", "secs": 1.0}, {"kind": "say"}], [0, 2.0], 0.35)
        self.assertEqual(lead[1]["a"], 1.0)

    def test_segment_duration_whole_frames(self):
        self.assertAlmostEqual(sb.segment_duration(1.1 - 0.7, None, 0.3, 0.4, 30), 1.1)
        self.assertEqual(round(sb.segment_duration(1.1, None, 0, 0, 30) * 30), 33)
        d = sb.segment_duration(5.01, None, 0.3, 0.4, 30)
        self.assertAlmostEqual(d * 30, round(d * 30))
        self.assertGreaterEqual(d, 5.71)
        self.assertLess(d, 5.71 + 1 / 30)

    def test_secs_with_and_without_say(self):
        self.assertAlmostEqual(sb.segment_duration(0, 2.0, 0.3, 0.4, 30), 2.0)
        self.assertAlmostEqual(sb.segment_duration(1.0, 5.0, 0.3, 0.4, 30), 5.0)
        self.assertAlmostEqual(sb.segment_duration(5.0, 2.0, 0.3, 0.4, 30), 5.7)

    def test_one_frame_segment(self):
        self.assertEqual(round(sb.segment_duration(0, 1 / 30, 0.3, 0.4, 30) * 30), 1)
        self.assertEqual(sb.segment_duration(0, 1e-9, 0, 0, 30), 1 / 30)
        self.assertEqual(sb.segment_duration(0, None, 0.3, 0.4, 30), 0)

    def timeline_of(self, data):
        norm = sb.normalize(data, Path("/tmp/sb/t.json"))
        durs = {(i, k): 1.0 + 0.25 * k for i, s in enumerate(norm["segments"]) for k, it in enumerate(s["say"])
                if it["kind"] == "say"}
        return norm, sb.timeline(norm, durs, 30)

    def test_timeline_absolute_times_and_invariant(self):
        data = base()
        seg(data, 1).update(notes=[{"at": "50%", "d": 1, "text": "N"}, {"at": 0.5, "text": "M"}], duck=10)
        seg(data, 3)["secs"] = 1 / 30
        norm, rows = self.timeline_of(data)
        start = 0.0
        for row in rows:
            self.assertAlmostEqual(row["at"], start)
            self.assertAlmostEqual(row["d"] * 30, round(row["d"] * 30))
            for s in row["sents"] + row["notes"] + [{"a": a, "b": b} for a, b in row["quiet"]]:
                self.assertLessEqual(row["at"] - 1e-9, s["a"])
                self.assertLessEqual(s["a"], s["b"] + 1e-9)
                self.assertLessEqual(s["b"], row["at"] + row["d"] + 1e-9)
            start += row["d"]
        clip = rows[1]
        self.assertEqual((clip["kind"], clip["bed"], clip["duck"], clip["open"], clip["voice"]),
                         ("clip", "source", 10, 3, "Charon"))
        self.assertIsNone(clip["lvl"])
        self.assertAlmostEqual(clip["sents"][0]["a"], clip["at"] + 0.3)
        self.assertAlmostEqual(clip["sents"][0]["b"], clip["at"] + 1.3)
        self.assertEqual(clip["sents"][1]["pause"], True)
        self.assertIsNone(clip["sents"][1]["text"])
        self.assertEqual(clip["sents"][1]["cap"], "What you hear")
        self.assertAlmostEqual(clip["sents"][1]["b"], clip["at"] + 0.3 + 2.5)
        self.assertAlmostEqual(clip["d"], 3.2)
        voice_len = 2.5
        self.assertAlmostEqual(clip["notes"][0]["a"], clip["at"] + 0.3 + voice_len / 2)
        self.assertAlmostEqual(clip["notes"][0]["b"], clip["notes"][0]["a"] + 1)
        self.assertAlmostEqual(clip["notes"][1]["a"], clip["at"] + 0.5)
        self.assertAlmostEqual(clip["notes"][1]["b"], clip["at"] + clip["d"])
        self.assertEqual(rows[0]["bed"], "none")
        self.assertEqual(round(rows[3]["d"] * 30), 1)
        self.assertEqual(rows[3]["quiet"], [[rows[3]["at"], rows[3]["at"] + rows[3]["d"]]])
        self.assertEqual(rows[3]["sents"], [])

    def test_quiet_intervals(self):
        data = base()
        seg(data, 1)["say"] = ["One sentence that is long.", "Two sentence that is long.", {"pause": 1.0}]
        seg(data, 1)["caps"] = []
        seg(data, 1)["secs"] = 9
        _, rows = self.timeline_of(data)
        r = rows[1]
        at, s = r["at"], r["sents"]
        expected = [[at, at + 0.3], [s[0]["b"], s[1]["a"]], [s[2]["a"], s[2]["b"]], [s[2]["b"], at + 9]]
        self.assertEqual(len(r["quiet"]), len(expected))
        for got, want in zip(r["quiet"], expected, strict=True):
            self.assertAlmostEqual(got[0], want[0])
            self.assertAlmostEqual(got[1], want[1])
        self.assertAlmostEqual(r["d"], 9.0)

    def test_pause_cap_from_an_overlapping_note(self):
        data = base()
        seg(data, 1)["caps"] = []
        seg(data, 1)["notes"] = [{"at": "90%", "text": "The beep"}]
        _, rows = self.timeline_of(data)
        self.assertEqual(rows[1]["sents"][1]["cap"], "The beep")

    def test_slide_bed_and_labels(self):
        data = base()
        data["slideBed"] = {"clip": "play"}
        seg(data, 1)["from"] = 12
        _, rows = self.timeline_of(data)
        self.assertEqual([r["bed"] for r in rows], ["slideBed", "source", "slideBed", "slideBed"])
        self.assertEqual(rows[1]["label"], "play from 12.0 s")

    def test_bed_of_a_recording_without_sound(self):
        data = base()
        data["recs"]["menu"] = "rec/menu.mp4"
        data["slideBed"] = {"clip": "menu"}
        norm = sb.normalize(data, Path("/tmp/sb/t.json"))
        durs = {(i, k): 1.0 for i, s in enumerate(norm["segments"]) for k, it in enumerate(s["say"])
                if it["kind"] == "say"}
        beds = lambda has: [r["bed"] for r in sb.timeline(norm, durs, 30, has_audio=has)]  # noqa: E731
        self.assertEqual(beds(None), ["slideBed", "source", "slideBed", "slideBed"])
        self.assertEqual(beds({"play": None, "menu": None}), ["slideBed", "source", "slideBed", "slideBed"])
        self.assertEqual(beds({"play": False, "menu": True}), ["slideBed", "none", "slideBed", "slideBed"])
        self.assertEqual(beds({"play": True, "menu": False}), ["none", "source", "none", "none"])
        a = sb.timeline(norm, durs, 30)
        b = sb.timeline(norm, durs, 30, has_audio={"play": False, "menu": False})
        self.assertEqual([(r["at"], r["d"], r["sents"]) for r in a], [(r["at"], r["d"], r["sents"]) for r in b])

    def test_one_take_timeline_uses_the_split_times(self):
        data = base()
        seg(data, 0).update(oneTake=True, say=["One.", "Two sentences here."], caps=["C1", "C2"])
        norm = sb.normalize(data, Path("/tmp/sb/t.json"))
        durs = {(i, k): 1.0 for i, s in enumerate(norm["segments"]) for k, it in enumerate(s["say"])
                if it["kind"] == "say"}
        durs.update({(0, 0): (0.0, 0.4), (0, 1): (0.9, 2.0)})  # (a, b) in the one take; no gap is added
        r = sb.timeline(norm, durs, 30)[0]
        at = r["at"]
        self.assertEqual([(s["text"], s["cap"]) for s in r["sents"]], [("One.", "C1"), ("Two sentences here.", "C2")])
        for s, (a, b) in zip(r["sents"], [(0.0, 0.4), (0.9, 2.0)], strict=True):
            self.assertAlmostEqual(s["a"], at + 0.3 + a)
            self.assertAlmostEqual(s["b"], at + 0.3 + b)
        self.assertAlmostEqual(r["d"], 2.7)  # the take's length + pre + post
        self.assertAlmostEqual(r["quiet"][1][0], at + 0.7)  # the pause inside the take stays a voice-free interval
        self.assertAlmostEqual(r["quiet"][1][1], at + 1.2)

    def test_one_take_without_split_times_raises(self):
        data = base()
        seg(data, 0).update(oneTake=True, say=["One.", "Two sentences here."])
        norm = sb.normalize(data, Path("/tmp/sb/t.json"))
        durs = {(i, k): 1.0 for i, s in enumerate(norm["segments"]) for k, it in enumerate(s["say"])
                if it["kind"] == "say"}
        with self.assertRaisesRegex(ValueError, r"segment 0: oneTake needs the split times"):
            sb.timeline(norm, durs, 30)

    def test_invariant_violation_raises(self):
        with self.assertRaises(AssertionError):
            sb.check_row({"i": 0, "at": 0, "d": 1, "sents": [{"a": 0.5, "b": 1.5}], "notes": [], "quiet": []})

    def test_same_timeline_twice(self):
        data = base()
        self.assertEqual(self.timeline_of(data)[1], self.timeline_of(data)[1])


class CacheKeyTests(unittest.TestCase):
    def args(self, **over):
        a = {"model": tts.MODEL, "voice": "Charon", "style": "S", "spoken": "Hello", "takes": 1, "target_f0": None,
             "temperature": None, "seed": None, "transport": "interactions", "trim": True, "loudnorm": -16}
        a.update(over)
        return a

    def test_sixteen_hex_and_stable(self):
        k = sb.cache_key(**self.args())
        self.assertRegex(k, r"^[0-9a-f]{16}$")
        self.assertEqual(k, sb.cache_key(**self.args()))

    def test_every_input_changes_the_key(self):
        k = sb.cache_key(**self.args())
        for over in ({"voice": "Kore"}, {"style": "T"}, {"spoken": "Hullo"}, {"takes": 6}, {"target_f0": 120.0},
                     {"transport": "generate"}, {"model": "m2"}, {"trim": False}, {"loudnorm": 0},
                     {"temperature": 0.3}, {"seed": 1}):
            with self.subTest(over):
                self.assertNotEqual(sb.cache_key(**self.args(**over)), k)

    def test_lexicon_result_changes_the_key(self):
        text = "Open the GIF"
        plain = tts.spoken_text(text, {})
        fixed = tts.spoken_text(text, {"GIF": "jif"})
        self.assertNotEqual(sb.cache_key(**self.args(spoken=plain)), sb.cache_key(**self.args(spoken=fixed)))

    def test_voice_f0_and_effective_takes(self):
        with tempfile.TemporaryDirectory() as d:
            lex = Path(d) / "lex.json"
            lex.write_text(json.dumps({"voice_f0": {"Charon": 110}}), encoding="utf-8")
            _, f0_a = tts.load_lexicon(str(lex))
            lex.write_text(json.dumps({"voice_f0": {"Charon": 115}}), encoding="utf-8")
            _, f0_b = tts.load_lexicon(str(lex))
        short = "Short line."
        takes = tts.take_count(short, 0)
        self.assertGreater(takes, 1)
        ka = sb.cache_key(**self.args(spoken=short, takes=takes, target_f0=f0_a.get("Charon")))
        kb = sb.cache_key(**self.args(spoken=short, takes=takes, target_f0=f0_b.get("Charon")))
        self.assertNotEqual(ka, kb)
        long_one = "A line that is clearly longer than the forty-five character limit."
        self.assertEqual(tts.take_count(long_one, 0), 1)
        self.assertNotEqual(sb.cache_key(**self.args(spoken=long_one, takes=tts.take_count(long_one, 0))),
                            sb.cache_key(**self.args(spoken=long_one, takes=tts.take_count(long_one, 3))))

    def test_voice_not_in_voice_f0_gives_none(self):
        _, f0 = tts.load_lexicon(None)
        self.assertIsNone(f0.get("Charon"))
        k = sb.cache_key(**self.args(takes=6, target_f0=f0.get("Charon")))
        self.assertEqual(k, sb.cache_key(**self.args(takes=6, target_f0=None)))

    def test_caption_change_keeps_the_key(self):
        data = base()
        norm_a = sb.normalize(data, Path("/tmp/a.json"))
        seg(data, 1)["caps"] = ["Other caption", "Another"]
        norm_b = sb.normalize(data, Path("/tmp/a.json"))
        keys = []
        for norm in (norm_a, norm_b):
            item = norm["segments"][1]["say"][0]
            keys.append(sb.cache_key(**self.args(spoken=tts.spoken_text(item["speak"], {}))))
        self.assertEqual(keys[0], keys[1])

    def test_shown_text_change_keeps_the_key_when_tts_is_the_same(self):
        a = sb.normalize({"segments": [{"still": {"file": "a"}, "say": [{"text": "A", "tts": "Spoken"}]}]},
                         Path("/tmp/a.json"))
        b = sb.normalize({"segments": [{"still": {"file": "a"}, "say": [{"text": "B", "tts": "Spoken"}]}]},
                         Path("/tmp/a.json"))
        self.assertEqual(a["segments"][0]["say"][0]["speak"], b["segments"][0]["say"][0]["speak"])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg/ffprobe not installed")
class RecAudioTests(unittest.TestCase):
    def test_probe_finds_the_audio_stream(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            base_cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=0.5"]
            subprocess.run(base_cmd + ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(d / "mute.mp4")], check=True)
            subprocess.run(base_cmd + ["-f", "lavfi", "-i", "sine=f=440:d=0.5", "-shortest", "-c:v", "libx264",
                                       "-pix_fmt", "yuv420p", "-c:a", "aac", str(d / "loud.mp4")], check=True)
            norm = sb.normalize({"recs": {"mute": "mute.mp4", "loud": "loud.mp4", "gone": "gone.mp4"},
                                 "segments": [{"clip": "mute", "secs": 1}]}, d / "sb.json")
            self.assertEqual(sb.rec_audio(norm), {"mute": False, "loud": True, "gone": None})


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)

    def test_example_ok_without_media(self):
        r = self.run_cli(str(EXAMPLE), "--no-media")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout.strip(), r"^OK 6 segments, \d+ sentences$")

    def test_errors_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bad.json"
            p.write_text(json.dumps({"segments": [{"still": {"file": "a.jpg"}, "sya": "x"}]}), encoding="utf-8")
            r = self.run_cli(str(p), "--no-media")
            self.assertEqual(r.returncode, 2)
            self.assertIn("segments[0].sya: unknown key", r.stderr)
            p.write_text("{not json", encoding="utf-8")
            self.assertEqual(self.run_cli(str(p)).returncode, 2)

    def test_media_checked_by_default(self):
        r = self.run_cli(str(EXAMPLE))
        self.assertEqual(r.returncode, 2)
        self.assertIn("file not found", r.stderr)



class IncludeTests(unittest.TestCase):
    """segments = {"include": glob, "order": file}: one segment per file, in the order file's order."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "segments").mkdir()
        self.sb_path = self.dir / "story.json"
        self.write_board({"include": "segments/*.json", "order": "order.txt"})
        self.write_seg("intro", {"slide": {"layout": "title", "title": "T"},
                                 "say": "A sentence that is long enough to fill two seconds."})
        self.write_seg("demo", {"still": {"file": "img/a.jpg"}, "secs": 2})
        self.write_order("# film order\nintro\n\ndemo\n")

    def tearDown(self):
        self.tmp.cleanup()

    def write_board(self, segments):
        self.sb_path.write_text(json.dumps({"voice": "Charon", "segments": segments}), encoding="utf-8")

    def write_seg(self, name, obj):
        (self.dir / "segments" / f"{name}.json").write_text(json.dumps(obj), encoding="utf-8")

    def write_order(self, text):
        (self.dir / "order.txt").write_text(text, encoding="utf-8")

    def load_errors(self):
        with self.assertRaises(ValueError) as cm:
            sb.load(self.sb_path)
        return str(cm.exception).splitlines()

    def test_expanded_in_order_with_ids(self):
        data, folder = sb.load(self.sb_path)
        self.assertEqual(folder, self.dir.resolve())
        self.assertEqual([s["id"] for s in data["segments"]], ["intro", "demo"])
        self.assertEqual(list(data["segments"][0])[0], "id")
        self.assertEqual(data["voice"], "Charon")
        self.assertEqual(sb.validate(data, folder, media=False), ([], []))
        norm = sb.normalize(data, self.sb_path)
        self.assertEqual([s["kind"] for s in norm["segments"]], ["slide", "still"])

    def test_order_decides_not_the_file_names(self):
        self.write_order("demo\nintro\n")
        data, _ = sb.load(self.sb_path)
        self.assertEqual([s["id"] for s in data["segments"]], ["demo", "intro"])

    def test_matching_id_key_is_accepted(self):
        self.write_seg("intro", {"id": "intro", "still": {"file": "a.jpg"}, "secs": 1})
        data, _ = sb.load(self.sb_path)
        self.assertEqual(data["segments"][0]["id"], "intro")

    def test_every_error_in_one_run(self):
        self.write_seg("outro", {"still": {"file": "a.jpg"}, "secs": 1})
        self.write_seg("x", {"id": "y", "still": {"file": "a.jpg"}, "secs": 1})
        self.write_seg("broken", {})
        (self.dir / "segments" / "broken.json").write_text("{not json", encoding="utf-8")
        self.write_order("intro\ndemo\nx\nbroken\nintro\n\nmissing\n")
        errors = self.load_errors()
        for expected in ('order.txt:7: "missing" has no file segments/missing.json',
                         "segments/outro.json: not listed in order.txt",
                         'order.txt:5: "intro" is listed twice (first at line 1)',
                         'segments/x.json: id "y" differs from the file name'):
            self.assertIn(expected, errors)
        self.assertTrue(any(e.startswith("segments/broken.json: ") for e in errors), errors)
        self.assertEqual(len(errors), 5, errors)

    def test_unlisted_file_is_checked_too(self):
        self.write_seg("outro", {"id": "wrong", "still": {"file": "a.jpg"}, "secs": 1})
        self.assertEqual(sorted(self.load_errors()), ['segments/outro.json: id "wrong" differs from the file name',
                                                      "segments/outro.json: not listed in order.txt"])

    def test_include_matches_no_file(self):
        self.write_board({"include": "parts/*.json", "order": "order.txt"})
        self.assertEqual(self.load_errors(), ["segments.include: matches no file",
                                              'order.txt:2: "intro" has no file parts/intro.json',
                                              'order.txt:4: "demo" has no file parts/demo.json'])

    def test_reserved_and_bad_file_names(self):
        self.write_seg("seg-3", {"still": {"file": "a.jpg"}, "secs": 1})
        self.write_seg("music", {"still": {"file": "a.jpg"}, "secs": 1})
        self.write_seg("a b", {"still": {"file": "a.jpg"}, "secs": 1})
        self.write_order("intro\ndemo\nseg-3\nmusic\na b\n")
        errors = self.load_errors()
        self.assertIn('segments/seg-3.json: id "seg-3" is reserved (seg-<digits> and music name the manifest\'s '
                      'own items)', errors)
        self.assertTrue(any(e.startswith('segments/music.json: id "music" is reserved') for e in errors), errors)
        self.assertTrue(any(e.startswith('segments/a b.json: id "a b" from the file name') for e in errors), errors)

    def test_not_an_object_and_not_json_files(self):
        (self.dir / "segments" / "demo.json").write_text("[1]", encoding="utf-8")
        self.write_board({"include": "segments/*", "order": "order.txt"})
        (self.dir / "segments" / "notes.txt").write_text("x", encoding="utf-8")
        errors = self.load_errors()
        self.assertIn("segments/demo.json: expected one segment object", errors)
        self.assertIn("segments/notes.txt: not a .json file", errors)

    def test_same_id_in_two_folders(self):
        (self.dir / "segments" / "more").mkdir()
        (self.dir / "segments" / "more" / "intro.json").write_text("{}", encoding="utf-8")
        self.write_board({"include": "segments/**/*.json", "order": "order.txt"})
        self.assertIn('segments/more/intro.json: id "intro" is also the file segments/intro.json', self.load_errors())

    def test_bad_include_object(self):
        self.write_board({"include": "segments/*.json", "sort": "name", "_note": "ignored"})
        self.assertEqual(self.load_errors(), ["segments.sort: unknown key", "segments.order: required"])
        self.write_board({"include": "", "order": 3})
        self.assertEqual(self.load_errors(), ["segments.include: expected a non-empty string",
                                              "segments.order: expected a non-empty string"])
        self.write_board({"include": str(self.dir / "segments" / "*.json"), "order": "order.txt"})
        self.assertEqual(self.load_errors(), ["segments.include: expected a glob relative to the storyboard folder"])

    def test_order_file_missing(self):
        (self.dir / "order.txt").unlink()
        errors = self.load_errors()
        self.assertTrue(any(e.startswith("segments.order: cannot read order.txt") for e in errors), errors)
        self.assertIn("segments/intro.json: not listed in order.txt", errors)

    def test_cli_lists_every_error_and_exits_2(self):
        self.write_order("intro\nintro\n")
        r = subprocess.run([sys.executable, str(SCRIPT), str(self.sb_path), "--no-media"], capture_output=True,
                           text=True)
        self.assertEqual(r.returncode, 2)
        lines = r.stderr.splitlines()
        self.assertIn('error: order.txt:2: "intro" is listed twice (first at line 1)', lines)
        self.assertIn("error: segments/demo.json: not listed in order.txt", lines)

    def test_cli_names_the_file_of_a_segment_error(self):
        self.write_seg("demo", {"still": {"file": "img/a.jpg"}, "secs": 2, "sya": "x"})
        r = subprocess.run([sys.executable, str(SCRIPT), str(self.sb_path), "--no-media"], capture_output=True,
                           text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("error: segments/demo.json: segment.sya: unknown key", r.stderr.splitlines())
        self.write_seg("demo", {"still": {"file": "img/a.jpg"}, "secs": 2})
        r = subprocess.run([sys.executable, str(SCRIPT), str(self.sb_path), "--no-media"], capture_output=True,
                           text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "OK 2 segments, 1 sentences")


class OriginTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_list_storyboard_unchanged(self):
        data, folder = sb.load(EXAMPLE)
        self.assertEqual(data, json.loads(EXAMPLE.read_text(encoding="utf-8")))
        self.assertEqual(folder, EXAMPLE.resolve().parent)
        same, origins = sb.load_with_origins(EXAMPLE)
        self.assertEqual(same, data)
        self.assertEqual(origins, [{"file": EXAMPLE.name, "path": f"segments[{i}]"}
                                   for i in range(len(data["segments"]))])

    def test_included_origins_aligned(self):
        (self.dir / "parts").mkdir()
        for name in ("b", "a"):
            (self.dir / "parts" / f"{name}.json").write_text(json.dumps({"still": {"file": "x.jpg"}, "secs": 1}),
                                                             encoding="utf-8")
        (self.dir / "film.order").write_text("b\na\n", encoding="utf-8")
        p = self.dir / "sb.json"
        p.write_text(json.dumps({"segments": {"include": "parts/*.json", "order": "film.order"}}), encoding="utf-8")
        data, origins = sb.load_with_origins(p)
        self.assertEqual([s["id"] for s in data["segments"]], ["b", "a"])
        self.assertEqual(origins, [{"file": "parts/b.json", "path": "segment"},
                                   {"file": "parts/a.json", "path": "segment"}])

    def test_locate(self):
        origins = [{"file": "sb.json", "path": "segments[0]"}, {"file": "parts/a.json", "path": "segment"}]
        self.assertEqual(sb.locate(["segments[0].say: x", "segments[1].say[2]: y", "segments[1]: z", "top.v: w",
                                    "segments[7]: far"], origins),
                         ["segments[0].say: x", "parts/a.json: segment.say[2]: y", "parts/a.json: segment: z",
                          "top.v: w", "segments[7]: far"])

    def test_bad_segments_value_left_to_validate(self):
        p = self.dir / "sb.json"
        p.write_text(json.dumps({"segments": "x"}), encoding="utf-8")
        data, origins = sb.load_with_origins(p)
        self.assertEqual(origins, [])
        self.assertIn("top.segments: expected a non-empty list", sb.validate(data, self.dir, media=False)[0])


class SegmentKeyTests(unittest.TestCase):
    """maxSecs and oneTake (the oneTake build is not here, only its schema)."""

    def errors(self, data):
        return sb.validate(data, Path("."), media=False)[0]

    def test_good(self):
        data = base()
        seg(data, 0).update(maxSecs=12, oneTake=True)
        seg(data, 1).update(maxSecs=8.5, oneTake=False)
        self.assertEqual(sb.validate(data, Path("."), media=False), ([], []))

    def test_bad(self):
        cases = [
            (lambda d: seg(d, 0).update(maxSecs=0), "segments[0].maxSecs: 0 out of range (> 0)"),
            (lambda d: seg(d, 0).update(maxSecs="12"), "segments[0].maxSecs: expected a number"),
            (lambda d: seg(d, 0).update(maxSecs=True), "segments[0].maxSecs: expected a number"),
            (lambda d: seg(d, 0).update(oneTake=1), "segments[0].oneTake: expected true or false"),
            (lambda d: seg(d, 1).update(oneTake=True),
             "segments[1].oneTake: a oneTake segment holds no pause (say[1])"),
        ]
        for mutate, expected in cases:
            with self.subTest(expected):
                data = base()
                mutate(data)
                self.assertIn(expected, self.errors(data))

    def test_secs_over_max_secs_is_a_warning(self):
        data = base()
        seg(data, 3).update(secs=3, maxSecs=2.5)
        errors, warnings = sb.validate(data, Path("."), media=False)
        self.assertEqual(errors, [])
        self.assertIn("segments[3]: secs 3 over maxSecs 2.5", warnings)
        seg(data, 3)["maxSecs"] = 3
        self.assertEqual(sb.validate(data, Path("."), media=False), ([], []))

    def test_cap_frames_and_message(self):
        self.assertEqual(sb.cap_frames(12, 30), 360)
        self.assertEqual(sb.cap_frames(0.1, 30), 3)  # float noise either side of a whole frame count
        self.assertEqual(sb.cap_frames(7 / 30, 30), 7)
        self.assertIsNone(sb.over_cap("intro", 360, 12, 30))
        self.assertEqual(sb.over_cap("intro", 412, 12, 30),
                         "segment intro: 412 frames (13.73 s) over maxSecs 12 (360 frames at 30 fps)")

    def test_missing_ids(self):
        segs = [{"id": "intro"}, {"still": {}}, {"id": "outro"}, {"id": ""}]
        self.assertEqual(sb.missing_ids(segs), [
            "segments[1] has no id: piece, assemble and status need one on every segment (seg-N changes when "
            "segments move)",
            "segments[3] has no id: piece, assemble and status need one on every segment (seg-N changes when "
            "segments move)"])
        self.assertEqual(sb.missing_ids([{"id": "a"}]), [])


MUSIC_UNMARKED = ('music: since 0.6.0 the music plays only in segments with "music": true; add it to the segments '
                  'that should have music, or remove the block')


class SegmentMusicTests(unittest.TestCase):
    """Music plays only in the segments marked "music": true; the top-level block names the file."""

    def validate(self, data):
        return sb.validate(data, Path("."), media=False)

    def test_marked_segments_with_the_block_pass(self):
        data = base()
        data["music"] = {"file": "m.wav", "fadeIn": 0}
        seg(data, 0)["music"] = True
        seg(data, 1)["music"] = False
        seg(data, 3)["music"] = True
        self.assertEqual(self.validate(data), ([], []))

    def test_no_music_anywhere_is_valid(self):
        self.assertEqual(self.validate(base()), ([], []))

    def test_old_block_alone_is_an_error(self):
        for marks in ({}, {0: False, 2: False}):
            with self.subTest(marks):
                data = base()
                data["music"] = {"file": "m.wav"}
                for i, v in marks.items():
                    seg(data, i)["music"] = v
                self.assertEqual(self.validate(data)[0], [MUSIC_UNMARKED])

    def test_marked_segment_without_the_block(self):
        data = base()
        seg(data, 1)["music"] = True
        seg(data, 2)["music"] = True
        self.assertEqual(self.validate(data)[0], ["segments[1].music: needs the top-level music block with the file",
                                                  "segments[2].music: needs the top-level music block with the file"])

    def test_music_must_be_a_bool(self):
        for bad in (1, "true", None, {"file": "m.wav"}):
            with self.subTest(bad):
                data = base()
                data["music"] = {"file": "m.wav"}
                seg(data, 0)["music"] = True
                seg(data, 1)["music"] = bad
                self.assertEqual(self.validate(data)[0], ["segments[1].music: expected true or false"])

    def test_fade_in_range(self):
        for value, ok in ((0, True), (1.5, True), (10, True), (-0.1, False), (10.5, False), ("1", False)):
            with self.subTest(value):
                data = base()
                data["music"] = {"file": "m.wav", "fadeIn": value}
                seg(data, 0)["music"] = True
                errors = self.validate(data)[0]
                self.assertEqual(errors == [], ok, errors)
                if not ok:
                    self.assertTrue(errors[0].startswith("music.fadeIn: "), errors)

    def test_normalize_fills_fade_in(self):
        data = base()
        data["music"] = {"file": "m.wav"}
        seg(data, 0)["music"] = True
        norm = sb.normalize(data, Path("/tmp/sb/t.json"))
        self.assertEqual(norm["music"]["fadeIn"], 1.0)
        self.assertEqual(norm["music"]["fadeOut"], 2)
        data["music"]["fadeIn"] = 0.5
        self.assertEqual(sb.normalize(data, Path("/tmp/sb/t.json"))["music"]["fadeIn"], 0.5)

    def test_timeline_row_music_flag(self):
        data = base()
        data["music"] = {"file": "m.wav"}
        seg(data, 0)["music"] = True
        seg(data, 2)["music"] = True
        seg(data, 3)["music"] = False
        norm = sb.normalize(data, Path("/tmp/sb/t.json"))
        durs = {(i, k): 1.0 for i, s in enumerate(norm["segments"]) for k, it in enumerate(s["say"])
                if it["kind"] == "say"}
        rows = sb.timeline(norm, durs, 30)
        self.assertEqual([r["music"] for r in rows], [True, False, True, False])

    def test_cli_old_block_alone_exits_2_with_the_migration_text(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "old.json"
            data = base()
            data["music"] = {"file": "m.wav"}
            p.write_text(json.dumps(data), encoding="utf-8")
            r = subprocess.run([sys.executable, str(SCRIPT), str(p), "--no-media"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 2, r.stdout)
            self.assertIn(MUSIC_UNMARKED, r.stderr)
            seg(data, 0)["music"] = True
            p.write_text(json.dumps(data), encoding="utf-8")
            r = subprocess.run([sys.executable, str(SCRIPT), str(p), "--no-media"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)


class StressKeyTests(unittest.TestCase):
    """Top-level "stress" (bool, default true) on a Bulgarian storyboard."""

    def bg(self, **top):
        data = base()
        data["language"] = "bg-BG"
        seg(data, 0)["say"] = "\u0422\u043e\u0432\u0430 \u0435 \u043f\u0430\u0440\u0430\u0442\u0430 \u043d\u0438."
        data.update(top)
        return data

    def test_true_and_false_are_valid(self):
        for v in (True, False):
            with self.subTest(v):
                errors, _ = sb.validate(self.bg(stress=v), Path("."), media=False)
                self.assertEqual(errors, [])

    def test_not_a_bool_is_an_error(self):
        for v in ("false", 0, None, 1):
            with self.subTest(v):
                errors, _ = sb.validate(self.bg(stress=v), Path("."), media=False)
                self.assertIn("top.stress: expected true or false", errors)

    def test_normalize_defaults_to_true_and_keeps_false(self):
        folder = Path(tempfile.gettempdir()).resolve() / "pv"
        self.assertIs(sb.normalize(self.bg(), folder / "demo.json")["stress"], True)
        self.assertIs(sb.normalize(self.bg(stress=False), folder / "demo.json")["stress"], False)
        self.assertIs(sb.normalize(base(), folder / "demo.json")["stress"], True)  # en-US: no effect, same default


if __name__ == "__main__":
    unittest.main()
