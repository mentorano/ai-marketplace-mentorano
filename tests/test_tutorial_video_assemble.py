#!/usr/bin/env python3
"""tutorial-video assembly scripts: the beats.json validator, the recording guard, subtitles,
`texts`, and the subtitle shift of cut_silence. No network; ffmpeg is mocked where it would run.

Run:  python3 tests/test_tutorial_video_assemble.py
"""
from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "plugins" / "narrated-video" / "skills" / "tutorial-video" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import assemble  # noqa: E402
import cut_silence  # noqa: E402
import review_manifest  # noqa: E402  (shared/scripts, put on the path by assemble)
import sheet  # noqa: E402

VALID = {
    "name": "todo-app",
    "language": "en-US",
    "video": {"width": 1920, "height": 1080, "fps": 25},
    "teaser_card": {"title": "Todo App", "subtitle": "in one minute"},
    "chapters": [
        {"id": "intro", "title": "Todo App", "beats": [{"id": "hello", "text": "Welcome."}]},
        {"id": "c1", "title": "1. Adding a task", "subtitle": "The add button",
         "beats": [{"id": "c1t", "text": "First: adding a task."},
                   {"id": "x7", "text": "Press Add. The task appears.", "say": "Press add. The task appears."}]},
        {"id": "c2", "title": "2. Done", "card": False, "caption_top": 236, "caption_left": None,
         "beats": [{"id": "c2a", "text": "Tick the box."}, {"id": "c2b", "text": "It is done."}]},
        {"id": "outro", "title": "Thanks!", "beats": [{"id": "bye", "text": "Thank you."}]},
    ],
    "teaser": [
        {"id": "t1", "text": "Todo App, in one minute."},
        {"id": "t2", "text": "Add a task.", "clip": {"chapter": "c1", "beat": "x7", "shift": 0.5}},
        {"id": "t3", "text": "That is all."},
    ],
}


def valid():
    return copy.deepcopy(VALID)


def errors_of(mutate):
    d = valid()
    mutate(d)
    return assemble.validate_beats(d)


class ValidateBeatsTest(unittest.TestCase):
    def test_accepts_full_example(self):
        self.assertEqual(assemble.validate_beats(valid()), [])

    def test_accepts_minimal(self):
        d = {"name": "a", "chapters": [{"id": "c", "title": "T", "beats": [{"id": "b", "text": "x"}]}]}
        self.assertEqual(assemble.validate_beats(d), [])

    def assertRejected(self, mutate, needle):
        errs = errors_of(mutate)
        self.assertTrue(any(needle in e for e in errs), f"{needle!r} not in {errs}")

    def test_not_an_object(self):
        self.assertTrue(assemble.validate_beats([]))

    def test_name_required(self):
        self.assertRejected(lambda d: d.pop("name"), "name")

    def test_name_with_slash(self):
        self.assertRejected(lambda d: d.update(name="a/b"), "name")

    def test_name_with_dotdot(self):
        self.assertRejected(lambda d: d.update(name=".."), "name")
        self.assertRejected(lambda d: d.update(name="a..b"), "name")

    def test_chapters_required_non_empty(self):
        self.assertRejected(lambda d: d.pop("chapters"), "chapters")
        self.assertRejected(lambda d: d.update(chapters=[]), "chapters")

    def test_chapter_fields(self):
        self.assertRejected(lambda d: d["chapters"][1].pop("id"), "chapters[1]")
        self.assertRejected(lambda d: d["chapters"][1].pop("title"), "title")
        self.assertRejected(lambda d: d["chapters"][1].update(beats=[]), "beats")
        self.assertRejected(lambda d: d["chapters"][1].update(id="../x"), "chapters[1]")
        self.assertRejected(lambda d: d["chapters"][1].update(card="no"), "card")
        self.assertRejected(lambda d: d["chapters"][1].update(caption_top="top"), "caption_top")

    def test_beat_fields(self):
        self.assertRejected(lambda d: d["chapters"][1]["beats"][1].pop("id"), "beats[1]")
        self.assertRejected(lambda d: d["chapters"][1]["beats"][1].update(text=" "), "text")
        self.assertRejected(lambda d: d["chapters"][1]["beats"][1].update(id="a b"), "beats[1]")
        self.assertRejected(lambda d: d["chapters"][1]["beats"][1].update(say=""), "say")

    def test_video_fields(self):
        self.assertRejected(lambda d: d["video"].update(fps=0), "video.fps")
        self.assertRejected(lambda d: d["video"].update(width="1280"), "video.width")
        self.assertRejected(lambda d: d["video"].update(height=721), "video.height")

    def test_chapter_id_teaser_reserved(self):
        self.assertRejected(lambda d: d["chapters"][1].update(id="teaser"), "reserved")

    def test_duplicate_ids(self):
        self.assertRejected(lambda d: d["chapters"][1]["beats"][1].update(id="c2a"), "more than once")
        self.assertRejected(lambda d: d["teaser"][0].update(id="hello"), "more than once")
        self.assertRejected(lambda d: d["chapters"][1]["beats"][1].update(id="c2"), "more than once")

    def test_teaser_needs_card(self):
        self.assertRejected(lambda d: d.pop("teaser_card"), "teaser_card")
        self.assertRejected(lambda d: d["teaser_card"].pop("title"), "teaser_card")

    def test_teaser_one_line(self):
        self.assertRejected(lambda d: d.update(teaser=d["teaser"][:1]), "at least 2")

    def test_teaser_last_chapter_needs_card(self):
        self.assertRejected(lambda d: d["chapters"][-1].update(card=False), "last chapter")

    def test_teaser_middle_needs_clip(self):
        self.assertRejected(lambda d: d["teaser"][1].pop("clip"), "clip")
        self.assertRejected(lambda d: d["teaser"][1]["clip"].update(chapter="nope"), "no chapter")
        self.assertRejected(lambda d: d["teaser"][1]["clip"].update(beat="c2a"), "has no beat")
        self.assertRejected(lambda d: d["teaser"][1]["clip"].update(shift="1"), "shift")

    def test_teaser_clip_must_play_over_a_recording(self):
        self.assertRejected(lambda d: d["teaser"][1]["clip"].update(beat="c1t"), "over a card")
        self.assertRejected(lambda d: d["teaser"][1]["clip"].update(chapter="intro", beat="hello"), "over a card")

    def test_teaser_clip_first_beat_of_cardless_chapter_ok(self):
        self.assertEqual(errors_of(lambda d: d["teaser"][1]["clip"].update(chapter="c2", beat="c2a")), [])

    def test_id_with_trailing_newline(self):
        self.assertRejected(lambda d: d["chapters"][1].update(id="c1\n"), "chapters[1]")
        self.assertRejected(lambda d: d.update(name="a\n"), "name")

    def test_non_string_ids_return_errors(self):
        self.assertRejected(lambda d: d["chapters"][1]["beats"][1].update(id=[]), "beats[1]")
        self.assertRejected(lambda d: d["chapters"][1].update(id={}), "chapters[1]")
        self.assertRejected(lambda d: d["teaser"][1]["clip"].update(chapter=[]), "no chapter")
        self.assertRejected(lambda d: d["teaser"][1]["clip"].update(beat={}), "has no beat")

    def test_teaser_ends_need_no_clip(self):
        self.assertEqual(errors_of(lambda d: d["teaser"][0].update(clip=None)), [])


class WorkDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "beats.json").write_text(json.dumps(VALID), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def timeline(self, cid, beats, complete=True, video=True, end=30.0):
        d = self.root / "raw" / cid
        d.mkdir(parents=True, exist_ok=True)
        if video:
            (d / "video.webm").write_bytes(b"")
        else:
            (d / "video.webm").unlink(missing_ok=True)
        tl = {"video": str(d / "video.webm"), "end": end, "complete": complete, "beats": beats, "errors": []}
        (d / "timeline.json").write_text(json.dumps(tl), encoding="utf-8")

    def record_all(self):
        self.timeline("c1", [{"id": "x7", "t": 1.0, "done": 2.0}])
        self.timeline("c2", [{"id": "c2a", "t": 1.0, "done": 2.0}, {"id": "c2b", "t": 4.0, "done": 5.0}])

    def assertExit2(self, fn, needle):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            fn()
        self.assertEqual(cm.exception.code, 2)
        self.assertIn(needle, err.getvalue())


class CheckRecordingsTest(WorkDir):
    def check(self):
        assemble.check_recordings(valid(), self.root)

    def test_all_recorded_passes(self):
        # The card-only intro/outro have no timeline; c1 has no entry for its card beat c1t.
        self.record_all()
        self.check()

    def test_missing_timeline(self):
        self.timeline("c1", [{"id": "x7", "t": 1.0, "done": 2.0}])
        self.assertExit2(self.check, "c2")

    def test_incomplete(self):
        self.record_all()
        self.timeline("c2", [{"id": "c2a", "t": 1.0, "done": 2.0}, {"id": "c2b", "t": 4.0, "done": 5.0}], complete=False)
        self.assertExit2(self.check, "c2")

    def test_missing_beat(self):
        self.record_all()
        self.timeline("c2", [{"id": "c2b", "t": 4.0, "done": 5.0}])
        self.assertExit2(self.check, "c2a")

    def test_cardless_first_beat_is_required(self):
        self.record_all()
        self.timeline("c2", [{"id": "c2b", "t": 4.0, "done": 5.0}])
        self.assertExit2(self.check, "c2:")

    def test_beat_without_done(self):
        self.record_all()
        self.timeline("c1", [{"id": "x7", "t": 1.0}])
        self.assertExit2(self.check, "c1")

    def test_missing_video(self):
        self.record_all()
        self.timeline("c1", [{"id": "x7", "t": 1.0, "done": 2.0}], video=False)
        self.assertExit2(self.check, "video")

    def test_only_filters_chapters(self):
        self.timeline("c1", [{"id": "x7", "t": 1.0, "done": 2.0}])
        assemble.check_recordings(valid(), self.root, only={"c1"})


class TextsTest(WorkDir):
    def test_writes_txt_and_lists(self):
        long_text = "This line is long enough to be over the forty-five character limit."
        d = valid()
        d["chapters"][2]["beats"][1]["text"] = long_text
        short, long_ = assemble.write_texts(d, self.root)
        txt = self.root / "audio" / "txt"
        self.assertEqual((txt / "x7.txt").read_text(encoding="utf-8"), "Press add. The task appears.")
        self.assertEqual((txt / "c2b.txt").read_text(encoding="utf-8"), long_text)
        self.assertTrue((txt / "t2.txt").exists())
        ids = [b["id"] for c in d["chapters"] for b in c["beats"]] + [b["id"] for b in d["teaser"]]
        self.assertEqual(sorted(p.stem for p in txt.glob("*.txt")), sorted(ids))
        lst_short = (self.root / "audio" / "short.lst").read_text().split()
        lst_long = (self.root / "audio" / "long.lst").read_text().split()
        self.assertEqual(lst_long, ["c2b"])
        self.assertEqual(sorted(lst_short + lst_long), sorted(ids))
        self.assertEqual((lst_short, lst_long), (short, long_))

    def test_boundary_45(self):
        d = {"name": "a", "chapters": [{"id": "c", "title": "T", "beats": [
            {"id": "s", "text": "x" * 45}, {"id": "l", "text": "x" * 46}]}]}
        self.assertEqual(assemble.write_texts(d, self.root), (["s"], ["l"]))

    def test_cli_texts_and_check(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"VIDEO_DIR": str(self.root)}), contextlib.redirect_stdout(out):
            assemble.main(["check"])
            assemble.main(["texts"])
        self.assertIn("ok", out.getvalue())
        self.assertTrue((self.root / "audio" / "txt" / "hello.txt").exists())

    def test_cli_invalid_exits_2(self):
        (self.root / "beats.json").write_text(json.dumps({"name": "../x"}), encoding="utf-8")
        with mock.patch.dict(os.environ, {"VIDEO_DIR": str(self.root)}):
            self.assertExit2(lambda: assemble.main(["check"]), "name")

    def test_video_dir_required(self):
        env = {k: v for k, v in os.environ.items() if k != "VIDEO_DIR"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertExit2(lambda: assemble.main(["check"]), "VIDEO_DIR")


class SubtitlesTest(unittest.TestCase):
    def test_split_by_sentence_timed_by_char_share(self):
        text = {"a": "One two. Three four five six!", "b": "Next."}
        cs = assemble.cues([("a", 1.0), ("b", 10.0)], text, {"a": 3.0, "b": 2.0}.get, base=0.5)
        self.assertEqual([c[2] for c in cs], ["One two.", "Three four five six!", "Next."])
        self.assertAlmostEqual(cs[0][0], 1.5)
        self.assertAlmostEqual(cs[0][1], 1.5 + 3.0 * 8 / 28)
        self.assertAlmostEqual(cs[1][0], cs[0][1])
        self.assertAlmostEqual(cs[1][1], 4.5)
        self.assertEqual(cs[2][:2], (10.5, 12.5))

    def test_wrap_44(self):
        s = " ".join(["word"] * 30)
        for line in assemble.wrap(s).split("\n"):
            self.assertLessEqual(len(line), 44)
        self.assertEqual(assemble.wrap("short line"), "short line")
        self.assertEqual(assemble.wrap("a" * 50), "a" * 50)

    def test_srt_format(self):
        srt = assemble.srt_text([(0.0, 1.2345, "Hi."), (3661.5, 3662.0, "Bye.")])
        self.assertEqual(srt, "1\n00:00:00,000 --> 00:00:01,234\nHi.\n\n2\n01:01:01,500 --> 01:01:02,000\nBye.\n")

    def test_ts_negative_clamps(self):
        self.assertEqual(assemble.ts(-1), "00:00:00,000")


class BuildTest(WorkDir):
    """Runs the main video and teaser with ffmpeg mocked, to check what the commands carry."""

    def setUp(self):
        super().setUp()
        self.record_all()
        self.calls = []

    def fake_run(self, args):
        self.calls.append(args)
        Path(args[-1]).write_bytes(b"")

    def build(self, data, dur=lambda p: 2.0):
        out = io.StringIO()
        with mock.patch.object(assemble, "run", self.fake_run), \
                mock.patch.object(assemble, "dur", dur), contextlib.redirect_stdout(out):
            b = assemble.Build(data, self.root)
            b.main()
            b.teaser()
        return b, out.getvalue()

    def test_size_fps_from_beats_and_loudnorm(self):
        b, out = self.build(valid())
        self.assertEqual((b.w, b.h, b.fps), (1920, 1080, 25))
        flat = [" ".join(map(str, c)) for c in self.calls]
        self.assertTrue(any("scale=1920:1080,fps=25" in c for c in flat))
        self.assertTrue(all("1280" not in c and "fps=30" not in c for c in flat))
        self.assertTrue(any("setpts=PTS+1/25/TB" in c for c in flat))
        self.assertTrue(any("tpad=stop_mode=clone" in c for c in flat))
        finals = [c for c in self.calls if str(c[-1]).startswith(str(self.root / "final"))]
        self.assertEqual([Path(c[-1]).name for c in finals], ["todo-app-demo.mp4", "todo-app-teaser.mp4"])
        for c in finals:
            self.assertTrue(c[c.index("-af") + 1].startswith("loudnorm=I=-16:TP=-1.5:LRA=11,"), c)
            self.assertEqual(c[c.index("-c:v") + 1], "copy")
            self.assertEqual(c[c.index("-ar") + 1], "48000")
        self.assertEqual(out.count("CHAPTER"), 4)
        self.assertIn("1. Adding a task", out)
        self.assertTrue((self.root / "final" / "subtitles.srt").read_text().startswith("1\n"))
        self.assertTrue((self.root / "final" / "todo-app-teaser.srt").exists())

    def test_work_parts_do_not_collide(self):
        d = valid()
        d["chapters"][0]["id"] = "card"
        d["chapters"][1]["id"] = "00"
        d["teaser"][1]["clip"]["chapter"] = "00"
        self.timeline("00", [{"id": "x7", "t": 1.0, "done": 2.0}])
        self.build(d)
        outs = [str(c[-1]) for c in self.calls]
        self.assertEqual(len(outs), len(set(outs)), outs)

    def test_concat_list_escapes_quote(self):
        self.assertEqual(assemble.concat_line("/v/Bob's/a.mp4"), "file '/v/Bob'\\''s/a.mp4'\n")

    def test_teaser_clip_padded_and_bounded(self):
        self.build(valid())
        clip = [c for c in self.calls if "clip0.mov" in str(c[-1])][0]
        self.assertRegex(" ".join(clip), r"fps=25:start_time=0,trim=start_frame=\d+:end_frame=\d+,setpts=PTS-STARTPTS,"
                                         r"tpad=stop_mode=clone:stop=\d+")
        d = valid()
        d["teaser"][1]["clip"]["shift"] = 40.0  # past the 30 s end of the c1 recording
        self.calls = []
        self.assertExit2(lambda: self.build(d), "t2")

    def test_pieces_carry_pcm_and_aac_is_encoded_once(self):
        """AAC on every piece and concat -c copy add encoder padding at each seam, and the audio drifts."""
        self.build(valid())
        aac = [c for c in self.calls if "aac" in c]
        self.assertEqual([Path(c[-1]).name for c in aac], ["todo-app-demo.mp4", "todo-app-teaser.mp4"])
        pieces = [c for c in self.calls if "-filter_complex" in c]
        self.assertTrue(pieces)
        for c in pieces:
            self.assertEqual(c[c.index("-c:a") + 1], "pcm_s16le")
            self.assertEqual(Path(c[-1]).suffix, ".mov")
        for c in self.calls:
            if "concat" in c:
                self.assertEqual(c[c.index("-c") + 1], "copy")

    def test_pieces_cut_to_whole_frames(self):
        """Each piece ends at a frame count and the matching sample count, never at seconds that round up."""
        b, out = self.build(valid())
        rate, fps = assemble.RATE, b.fps
        pieces = [" ".join(map(str, c)) for c in self.calls if "-filter_complex" in c]
        for c in pieces:
            n = [int(x) for x in re.findall(r"trim=end_frame=(\d+),setpts=PTS\+1/", c)]  # the cut before fade-in
            samples = [int(x) for x in re.findall(r"atrim=end_sample=(\d+)", c)]
            self.assertEqual(len(n), 1, c)
            self.assertEqual(samples, [round(n[0] * rate / fps)], c)
            self.assertNotRegex(c, r"atrim=0:|trim=end=[0-9.]+,")
        # card: lead 0.6 + audio 2.0 + tail 1.8 = 4.4 s = 110 frames at 25 fps; first chapter has no recording.
        self.assertRegex(pieces[0], r"trim=end_frame=110,")
        for line in out.splitlines():
            if line.startswith("CHAPTER"):
                length = float(line.split()[2])
                self.assertAlmostEqual(length * fps, round(length * fps), places=1, msg=line)

    def test_retimed_on_frame_grid(self):
        """The recording goes on the fps grid once, before any cut; voice offsets are whole frames, in samples."""
        self.build(valid())
        c2 = " ".join(next(c for c in self.calls if str(c[-1]).endswith("c2/video.mov")))
        self.assertIn("[0:v]fps=25:start_time=0,split=2[s0][s1]", c2)
        # c2a at t=1.0 starts 0.6 s (15 frames) early, at frame 10; c2b at t=4.0 is frame 100.
        self.assertIn("[s0]trim=start_frame=10:end_frame=100,", c2)
        self.assertRegex(c2, r"\[s1\]trim=start_frame=100:end_frame=\d+,")
        delays = [int(x) for x in re.findall(r"adelay=(\d+)S\|", c2)]
        self.assertEqual(len(delays), 2)
        self.assertEqual(delays[0], 15 * 1920)  # 48000 / 25 samples per frame
        self.assertTrue(all(d % 1920 == 0 for d in delays), delays)

    def segments(self, chapter):
        """(start frame, end frame, size) of each segment of the chapter's retimed recording."""
        cmd = " ".join(next(c for c in self.calls if str(c[-1]).endswith(f"{chapter}/video.mov")))
        return [tuple(map(int, m)) for m in re.findall(
            r"\[s\d+\]trim=start_frame=(\d+):end_frame=(\d+),setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop=(\d+)", cmd)]

    def test_last_line_no_freeze_when_recorded_with_this_voice(self):
        """record.cjs runs a line's audio + 0.9 s, then pauses 0.8 s; assemble cuts 0.2 s before the end.
        The last line asked for audio + 2.0 s, so every chapter froze its last 0.5 s without a re-voice."""
        self.timeline("c1", [{"id": "x7", "t": 1.0, "done": 2.0}], end=1.0 + 2.0 + 0.9 + 0.8 + 0.02)
        _, out = self.build(valid())
        (a, e, size), = self.segments("c1")
        self.assertEqual(size, e - a)
        self.assertIn("retimed video.mov freeze total 0.0", out)
        self.assertNotRegex(out, r"freeze total [1-9]|freeze total 0\.[1-9]")

    def test_last_line_freezes_only_for_a_longer_new_voice(self):
        """A re-voice 1 s longer than the voice the chapter was recorded with holds the last frame 1 s."""
        self.timeline("c1", [{"id": "x7", "t": 1.0, "done": 2.0}], end=1.0 + 2.0 + 0.9 + 0.8 + 0.02)
        (self.root / "audio-recorded").mkdir()
        (self.root / "audio-recorded" / "x7.wav").write_bytes(b"")
        lengths = {str(self.root / "audio" / "x7.wav"): 3.0}
        _, out = self.build(valid(), lambda p: lengths.get(str(p), 2.0))
        (a, e, size), = self.segments("c1")
        self.assertIn(size - (e - a), (24, 25))  # 1.0 s at 25 fps, less the 0.02 s the recorder ran over
        self.assertIn("retimed video.mov freeze total 1.0", out)

    def test_inner_line_rounding_adds_no_freeze(self):
        """The next beat starts at audio + 0.9 s; counting need from the beat's own frame keeps rounding out of it.
        At 25 fps t = 25.6 frames and audio + 0.9 s = 72.6 frames: rounded apart they gave 1 frame more than the gap."""
        self.timeline("c2", [{"id": "c2a", "t": 1.024, "done": 2.0}, {"id": "c2b", "t": 1.024 + 2.904, "done": 5.0}])
        self.build(valid(), lambda p: 2.004 if Path(p).stem == "c2a" else 2.0)
        for a, e, size in self.segments("c2"):
            self.assertEqual(size, e - a)

    def moved_timeline(self, cid, beats, local=True):
        """A timeline as record.cjs wrote it in another folder: the absolute "video" names that folder's webm."""
        old = Path(self.old_dir.name) / "raw" / cid
        old.mkdir(parents=True, exist_ok=True)
        (old / "page@old.webm").write_bytes(b"")
        d = self.root / "raw" / cid
        d.mkdir(parents=True, exist_ok=True)
        for f in d.glob("*.webm"):
            f.unlink()
        if local:
            (d / "page@old.webm").write_bytes(b"")
        tl = {"video": str(old / "page@old.webm"), "end": 30.0, "complete": True, "beats": beats, "errors": []}
        (d / "timeline.json").write_text(json.dumps(tl), encoding="utf-8")

    def recordings_read(self):
        return [Path(c[i + 1]) for c in self.calls for i, a in enumerate(c) if a == "-i" and c[i + 1].endswith(".webm")]

    def copied_dir(self, local):
        self.old_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.old_dir.cleanup)
        assemble._far_warned.clear()
        self.moved_timeline("c1", [{"id": "x7", "t": 1.0, "done": 2.0}], local)
        self.moved_timeline("c2", [{"id": "c2a", "t": 1.0, "done": 2.0}, {"id": "c2b", "t": 4.0, "done": 5.0}], local)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            assemble.check_recordings(valid(), self.root)
            self.build(valid())
        return err.getvalue()

    def test_copied_video_dir_reads_its_own_recordings(self):
        """A copied VIDEO_DIR keeps timeline.json with the old folder's absolute path; the webm next to it wins."""
        err = self.copied_dir(local=True)
        got = self.recordings_read()
        self.assertTrue(got)  # c1 and c2 retimed, plus the teaser clip from c1
        root = self.root.resolve()
        for p in got:
            self.assertTrue(p.resolve().is_relative_to(root), p)
        self.assertEqual(err, "")

    def test_moved_recording_falls_back_to_stored_path_with_a_warning(self):
        """Without a webm next to timeline.json the stored path is read, once warned per file."""
        err = self.copied_dir(local=False)
        old = Path(self.old_dir.name).resolve()
        got = self.recordings_read()
        self.assertTrue(got)
        for p in got:
            self.assertTrue(p.resolve().is_relative_to(old), p)
        self.assertEqual(err.count("warning:"), 2, err)  # c1 and c2, each once
        self.assertIn("outside VIDEO_DIR", err)

    def test_frames_never_zero(self):
        b = assemble.Build(valid(), self.root)
        self.assertEqual((b.frames(0.001), b.frames(0.5), b.frames(0.519)), (1, 12, 13))
        vcut, acut = b.cut(25)
        self.assertEqual(vcut, "trim=end_frame=25")
        self.assertTrue(acut.endswith("atrim=end_sample=48000"))

    def test_defaults_when_no_video(self):
        d = valid()
        d.pop("video")
        self.assertEqual(assemble.video_spec(d), (1280, 720, 30))

    def test_ids_not_prefix_bound(self):
        self.build(valid())
        inputs = [c[i + 1] for c in self.calls for i, a in enumerate(c) if a == "-i"]
        audio = {Path(p).stem for p in inputs if p.endswith(".wav")}
        # x7 and c2a do not start with their chapter id's "c1"/"c2" + letter rule, yet are found by id.
        self.assertTrue({"hello", "c1t", "x7", "c2a", "c2b", "bye", "t1", "t2", "t3"} <= audio)
        self.assertIn(str(self.root / "cards" / "intro.png"), inputs)
        self.assertNotIn(str(self.root / "cards" / "c2.png"), inputs)


def parse_srt(path):
    """(start, end, text) of each cue, the text unwrapped."""
    out = []
    for block in path.read_text(encoding="utf-8").strip().split("\n\n"):
        _, times, *text = block.split("\n")
        a, b = [sum(float(x) * m for x, m in zip(t.replace(",", ".").split(":"), (3600, 60, 1)))
                for t in times.split(" --> ")]
        out.append((a, b, " ".join(text)))
    return out


class ManifestTest(WorkDir):
    """The review manifests carry the times the build computed (3 decimals), not the printed CHAPTER lines."""

    def setUp(self):
        super().setUp()
        self.record_all()

    def fake_run(self, args):
        Path(args[-1]).write_bytes(b"")

    def build(self, data):
        self.chapters, self.pieces = [], []
        chapter, card, clip = assemble.Build.chapter, assemble.Build.card, assemble.Build.clip

        def spy_chapter(b, ch, idx):
            r = chapter(b, ch, idx)
            self.chapters.append((ch["id"], r[1], r[2]))
            return r

        def spy_card(b, *a, **kw):
            self.pieces.append(card(b, *a, **kw))
            return self.pieces[-1]

        def spy_clip(b, *a, **kw):
            self.pieces.append(clip(b, *a, **kw))
            return self.pieces[-1]

        # Distinct audio lengths, so a line placed at the wrong offset or with another line's length shows.
        lengths = {"hello": 1.75, "c1t": 2.3, "x7": 3.1, "c2a": 2.9, "c2b": 1.3, "bye": 2.2, "t1": 1.9, "t2": 2.6, "t3": 1.1}
        self.lengths = lengths
        out = io.StringIO()
        with mock.patch.object(assemble, "run", self.fake_run), \
                mock.patch.object(assemble, "dur", lambda p: lengths.get(Path(p).stem, 2.0)), \
                mock.patch.object(assemble.Build, "chapter", spy_chapter), \
                mock.patch.object(assemble.Build, "card", spy_card), \
                mock.patch.object(assemble.Build, "clip", spy_clip), contextlib.redirect_stdout(out):
            b = assemble.Build(data, self.root)
            b.main()
            self.teaser_from = len(self.pieces)
            if data.get("teaser"):
                b.teaser()
        return b, out.getvalue()

    def load(self, name):
        path = self.root / "final" / name
        review_manifest.load(path)  # validates: ids unique, a < b, times within duration, refs present
        return json.loads(path.read_text(encoding="utf-8"))

    def items(self, doc, tid):
        return next(t for t in doc["tracks"] if t["id"] == tid)["items"]

    def test_demo_times_equal_computed_offsets(self):
        d = valid()
        d["video"]["fps"] = 30  # pieces are whole frames: at 30 fps their lengths need the third decimal
        self.build(d)
        doc = self.load("todo-app-demo.manifest.json")
        self.assertEqual((doc["skill"], doc["video"], doc["width"], doc["height"], doc["fps"]),
                         ("tutorial-video", "todo-app-demo.mp4", 1920, 1080, 30))
        self.assertEqual([t["id"] for t in doc["tracks"]], ["chapters", "narration", "captions"])
        self.assertNotIn("stems", doc)
        want_ch, want_lines, offset = [], [], 0.0
        for cid, d, beats in self.chapters:
            want_ch.append((f"ch:{cid}", round(offset, 3), round(offset + d, 3)))
            want_lines += [(f"{cid}/{bid}", round(offset + t, 3), round(offset + t + self.lengths[bid], 3), f"ch:{cid}")
                           for bid, t in beats]
            offset += d
        self.assertEqual(doc["duration"], round(offset, 3))
        self.assertEqual([(i["id"], i["a"], i["b"]) for i in self.items(doc, "chapters")], want_ch)
        self.assertEqual([(i["id"], i["a"], i["b"], i["parent"]) for i in self.items(doc, "narration")], want_lines)
        # The CHAPTER lines print 2 decimals; the manifest keeps 3, and some starts here need the third.
        self.assertTrue(any(round(b, 2) != b for _, _, b in want_ch), want_ch)

    def test_demo_texts_refs_and_rebuild(self):
        self.build(valid())
        doc = self.load("todo-app-demo.manifest.json")
        ch = self.items(doc, "chapters")
        self.assertEqual([i["text"] for i in ch], ["Todo App", "1. Adding a task", "2. Done", "Thanks!"])
        self.assertEqual(ch[2]["ref"], {"file": "../beats.json", "path": "chapters[2]"})
        lines = {i["id"]: i for i in self.items(doc, "narration")}
        self.assertEqual(lines["c1/x7"]["text"], "Press Add. The task appears.")
        self.assertEqual(lines["c1/x7"]["say"], "Press add. The task appears.")
        self.assertNotIn("say", lines["c1/c1t"])
        self.assertEqual(lines["c1/x7"]["ref"], {"file": "../beats.json", "path": "chapters[1].beats[1]"})
        self.assertEqual(lines["c2/c2a"]["ref"]["path"], "chapters[2].beats[0]")
        refs = [i["ref"]["file"] for t in doc["tracks"] for i in t["items"]]
        self.assertEqual(set(refs), {"../beats.json"})
        self.assertEqual(doc["inputs"], [{"role": "beats", "path": "../beats.json"},
                                         {"role": "chapters", "path": "../chapters.cjs"}])
        self.assertEqual(doc["rebuild"], {"cwd": "..", "env": {"VIDEO_DIR": ".."}, "commands": ['python3 "$S/assemble.py"']})
        self.assertRegex(doc["built_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z$")

    def test_demo_captions_equal_srt_cues(self):
        self.build(valid())
        doc = self.load("todo-app-demo.manifest.json")
        caps = self.items(doc, "captions")
        self.assertEqual(next(t for t in doc["tracks"] if t["id"] == "captions")["timing"], "estimated")
        srt = parse_srt(self.root / "final" / "subtitles.srt")
        self.assertEqual(len(caps), len(srt))
        for c, (a, b, text) in zip(caps, srt):
            self.assertAlmostEqual(c["a"], a, delta=0.001)
            self.assertAlmostEqual(c["b"], b, delta=0.001)
            self.assertEqual(c["text"], text)
        ids = [c["id"] for c in caps]
        self.assertIn("c1/x7.c0", ids)
        self.assertIn("c1/x7.c1", ids)  # "Press Add." and "The task appears." are two cues
        x7 = [c for c in caps if c["id"].startswith("c1/x7.")]
        self.assertEqual({c["ref"]["path"] for c in x7}, {"chapters[1].beats[1]"})

    def test_teaser_parts_and_lines_match_build(self):
        b, _ = self.build(valid())
        doc = self.load("todo-app-teaser.manifest.json")
        self.assertEqual(doc["video"], "todo-app-teaser.mp4")
        self.assertEqual(doc["rebuild"]["commands"], ['python3 "$S/assemble.py" teaser'])
        card1, clip0, card2 = self.pieces[self.teaser_from:]
        starts = [0.0, card1, card1 + clip0]
        self.assertEqual(doc["duration"], round(card1 + clip0 + card2, 3))
        parts = self.items(doc, "parts")
        self.assertEqual(next(t for t in doc["tracks"] if t["id"] == "parts")["label"], "Parts")
        self.assertEqual([(i["id"], i["a"], i["b"], i["text"], i["ref"]["path"]) for i in parts], [
            ("teaser:card1", 0.0, round(card1, 3), "Todo App", "teaser_card"),
            ("teaser:clip0", round(starts[1], 3), round(starts[1] + clip0, 3), "c1/x7", "teaser[1].clip"),
            ("teaser:card2", round(starts[2], 3), round(starts[2] + card2, 3), "Thanks!", "chapters[3]")])
        lines = self.items(doc, "narration")
        offs = [0.5, starts[1] + 0.4, starts[2] + 0.4]
        self.assertEqual([(i["id"], i["a"], i["b"], i["parent"], i["ref"]["path"]) for i in lines], [
            (f"teaser/{bid}", round(o, 3), round(o + self.lengths[bid], 3), pid, f"teaser[{n}]")
            for n, (bid, o, pid) in enumerate(zip(["t1", "t2", "t3"], offs, ["teaser:card1", "teaser:clip0", "teaser:card2"]))])
        caps = self.items(doc, "captions")
        srt = parse_srt(self.root / "final" / "todo-app-teaser.srt")
        self.assertEqual(len(caps), len(srt))
        for c, (a, b_, text) in zip(caps, srt):
            self.assertAlmostEqual(c["a"], a, delta=0.001)
            self.assertAlmostEqual(c["b"], b_, delta=0.001)
            self.assertEqual(c["text"], text)
        self.assertEqual([c["id"] for c in caps], ["teaser/t1.c0", "teaser/t2.c0", "teaser/t3.c0"])

    def test_no_teaser_no_teaser_manifest(self):
        d = valid()
        d.pop("teaser")
        self.build(d)
        self.assertTrue((self.root / "final" / "todo-app-demo.manifest.json").exists())
        self.assertFalse((self.root / "final" / "todo-app-teaser.manifest.json").exists())


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class VfrRetimeTest(WorkDir):
    """Real ffmpeg on a VFR recording whose pixels carry their own frame number (Y = n mod 64 * 4, U = n // 64 * 8).
    A beat in a stretch the page did not repaint must start its voice on the frame the page showed then."""

    def read(self, path, at):
        px = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-ss", f"{at:.4f}", "-frames:v", "1",
                                      "-vf", "crop=8:8:28:28,scale=1:1,format=yuv444p", "-f", "rawvideo", "-"])
        return round(px[1] / 8) * 64 + round(px[0] / 4)

    def test_vfr_beats_on_their_frames(self):
        d = self.root / "raw" / "m"
        d.mkdir(parents=True)
        src = d / "video.mkv"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:r=30:d=7", "-vf",
                        "format=yuv444p,geq=lum='mod(round(T*30)\\,64)*4':cb='floor(round(T*30)/64)*8':cr=128,"
                        "select='not(between(mod(t\\,1)\\,0.2\\,0.9))'", "-fps_mode", "vfr", "-c:v", "ffv1", str(src)],
                       check=True)
        ts = [0.8, 3.1, 4.5]  # 0.8 and 4.5 fall where no frame was painted since 0.167 and 4.167
        tl = {"video": str(src), "end": 6.8, "complete": True,
              "beats": [{"id": f"v{k}", "t": t, "done": t + 0.5} for k, t in enumerate(ts)]}
        (d / "timeline.json").write_text(json.dumps(tl), encoding="utf-8")
        (self.root / "audio").mkdir()
        for k in range(len(ts)):
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=sample_rate=24000:duration=1.3",
                            str(self.root / "audio" / f"v{k}.wav")], check=True)
        data = {"name": "vfr", "video": {"fps": 30}, "chapters": [
            {"id": "m", "title": "M", "card": False, "beats": [{"id": f"v{k}", "text": "x"} for k in range(len(ts))]}]}
        with contextlib.redirect_stdout(io.StringIO()):
            b = assemble.Build(data, self.root)
            length, offs = b.retimed(tl, tl["beats"], b.part("m", "video.mov"))
        piece = self.root / "work" / "m" / "video.mov"
        frames, samples = subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "stream=nb_frames", "-of", "csv=p=0", str(piece)], text=True).split()
        self.assertEqual(int(samples), int(frames) * 1600)
        self.assertEqual(int(frames), round(length * 30))
        pts = [float(x) for x in subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
                                                          "frame=pts_time", "-of", "csv=p=0", str(src)], text=True).split()]
        for (bid, off), t in zip(offs, ts):
            self.assertAlmostEqual(off * 30, round(off * 30), places=6)
            shown = max(p for p in pts if p <= t + 1e-6)
            self.assertEqual(self.read(piece, off - 0.5 / 30), round(shown * 30), bid)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class PublishLengthTest(WorkDir):
    """Real ffmpeg: the published file's audio is as long as its video. loudnorm stamps its last frame as a
    whole 0.1 s block, so a 20.833 s teaser came out with 20.900 s of audio; 210.2 s films hid it."""

    def lengths(self, path):
        out = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration",
                                       "-of", "csv=p=0", str(path)], text=True)
        return {kind: float(d) for kind, d in (line.split(",") for line in out.split())}

    def test_audio_as_long_as_video(self):
        b = assemble.Build({"name": "len", "video": {"fps": 30}, "chapters": []}, self.root)
        piece = b.part("_teaser", "card1.mov")
        n = 625  # 20.833 s, not a multiple of 0.1 s
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=64x64:r=30",
                        "-f", "lavfi", "-i", "sine=f=440:sample_rate=48000:d=30", "-filter_complex",
                        f"[0:v]trim=end_frame={n}[v];[1:a]{b.cut(n)[1]}[a]", "-map", "[v]", "-map", "[a]",
                        *b.enc, str(piece)], check=True)
        out = self.root / "final" / "len-teaser.mp4"
        b.publish([piece], out)
        got = self.lengths(out)
        self.assertAlmostEqual(got["video"], n / 30, places=3)
        self.assertAlmostEqual(got["audio"], got["video"], places=3)


class SheetTest(WorkDir):
    def test_frame_past_video_end_fails(self):
        self.timeline("c1", [{"id": "x7", "t": 1.0, "done": 2.0}, {"id": "late", "t": 29.0, "done": 30.0}])
        for i in ("x7", "late"):
            (self.root / "audio").mkdir(exist_ok=True)
            (self.root / "audio" / f"{i}.wav").write_bytes(b"")

        def fake_run(args, check=True):
            if "-ss" in args and float(args[args.index("-ss") + 1]) < 29.0:  # ffmpeg writes nothing past the end
                Path(args[-1]).write_bytes(b"")
            if "tile" in " ".join(args):
                Path(args[-1]).write_bytes(b"")

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"VIDEO_DIR": str(self.root)}), \
                mock.patch.object(sheet.subprocess, "run", fake_run), mock.patch.object(sheet, "dur", lambda p: 2.0), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            sheet.main(["c1"])
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("sheet.png 2", out.getvalue())
        self.assertIn("late at 29.60s", err.getvalue())
        self.assertIn("late at 30.80s", err.getvalue())

    def test_copied_video_dir_reads_its_own_recording(self):
        """timeline.json names the old folder's webm; the sheet reads the one next to it."""
        old_dir = tempfile.TemporaryDirectory()
        self.addCleanup(old_dir.cleanup)
        old = Path(old_dir.name) / "page@old.webm"
        old.write_bytes(b"")
        d = self.root / "raw" / "c1"
        d.mkdir(parents=True)
        (d / "page@old.webm").write_bytes(b"")
        tl = {"video": str(old), "end": 30.0, "complete": True, "beats": [{"id": "x7", "t": 1.0, "done": 2.0}]}
        (d / "timeline.json").write_text(json.dumps(tl), encoding="utf-8")
        (self.root / "audio").mkdir()
        (self.root / "audio" / "x7.wav").write_bytes(b"")
        inputs = []

        def fake_run(args, check=True):
            inputs.append(args[args.index("-i") + 1])
            Path(args[-1]).write_bytes(b"")

        with mock.patch.dict(os.environ, {"VIDEO_DIR": str(self.root)}), \
                mock.patch.object(sheet.subprocess, "run", fake_run), mock.patch.object(sheet, "dur", lambda p: 2.0), \
                contextlib.redirect_stdout(io.StringIO()):
            sheet.main(["c1"])
        webm = [Path(p) for p in inputs if p.endswith(".webm")]
        self.assertEqual(len(webm), 2)
        for p in webm:
            self.assertEqual(p.resolve(), (d / "page@old.webm").resolve())

    def test_all_frames_present_exits_0(self):
        f = self.root / "a.png"
        f.write_bytes(b"")
        self.assertEqual(sheet.split_frames([(f, "x", 1.0)]), ([f], []))


class CutSilenceTest(unittest.TestCase):
    def test_help_without_video_dir(self):
        env = {k: v for k, v in os.environ.items() if k != "VIDEO_DIR"}
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(out), \
                self.assertRaises(SystemExit) as cm:
            cut_silence.main(["--help"])
        self.assertEqual(cm.exception.code, 0)
        self.assertIn("--keep-before", out.getvalue())

    def test_shift_srt(self):
        srt = ("1\n00:00:01,000 --> 00:00:02,000\nA\n\n"
               "2\n00:00:12,000 --> 00:00:13,500\nB\n\n"
               "3\n00:00:05,000 --> 00:00:30,000\nC\n")
        cuts = [(4.0, 10.0), (20.0, 25.0)]
        out = cut_silence.shift_srt(srt, cuts)
        self.assertIn("00:00:01,000 --> 00:00:02,000", out)
        self.assertIn("00:00:06,000 --> 00:00:07,500", out)
        self.assertIn("00:00:04,000 --> 00:00:19,000", out)

    def test_silences_and_cuts(self):
        events = [("start", "-0.01"), ("end", "8.0"), ("start", "20.0"), ("end", "23.0"), ("start", "40.0")]
        spans = cut_silence.silences(events)
        self.assertEqual(spans, [(0.0, 8.0), (20.0, 23.0)])
        self.assertEqual(cut_silence.cuts_from(spans, 6.0, 2.5, 2.0), [(2.5, 6.0)])
        self.assertEqual(cut_silence.kept([(2.5, 6.0)], 50.0), [(0.0, 2.5), (6.0, 50.0)])

    def test_paths_under_video_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.realpath(tmp)
            self.assertEqual(cut_silence.under(root, "final/a.mp4"), os.path.join(root, "final", "a.mp4"))
            self.assertEqual(cut_silence.under(root, os.path.join(root, "b.srt")), os.path.join(root, "b.srt"))
            for bad in ("../a.mp4", "/elsewhere/a.mp4"):
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
                    cut_silence.under(root, bad)
                self.assertEqual(cm.exception.code, 2)

    def test_concat_list_escapes_quote(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "in.mp4")
            dst_dir = os.path.join(tmp, "Bob's")
            os.mkdir(dst_dir)
            seen = []

            def fake_run(args, **kw):
                if "concat" in args:
                    seen.append(Path(args[args.index("-i") + 1]).read_text(encoding="utf-8"))
                return mock.Mock(stdout="")

            with mock.patch.object(cut_silence, "probe", side_effect=["30/1", "10.0"]), \
                    mock.patch.object(cut_silence.subprocess, "run", fake_run):
                cut_silence.render(src, os.path.join(dst_dir, "out.mp4"), [])
            self.assertIn("Bob'\\''s", seen[0])

    def test_video_dir_required(self):
        env = {k: v for k, v in os.environ.items() if k != "VIDEO_DIR"}
        with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as cm:
            cut_silence.main(["a.mp4", "a.srt", "b.mp4", "b.srt"])
        self.assertEqual(cm.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
