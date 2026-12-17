#!/usr/bin/env python3
"""pitch-video check.py: the pure rules (intervals, silences, sync windows, holes, budget) always; the full
check on synthetic voice/source/final files when numpy and ffmpeg are present. No network.

Run:  python3 tests/test_pitch_video_check.py
      uv run --with numpy python3 tests/test_pitch_video_check.py
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "plugins" / "narrated-video" / "skills" / "pitch-video" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import check  # noqa: E402

np = check.np
HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
FULL = np is not None and HAVE_FF
SKIP_FULL = "needs numpy and ffmpeg/ffprobe"
WAV_RATE = 16000


def seg(i, at, d, sents=(), quiet=None, bed="source", duck=22, kind="clip"):
    """A timeline segment; quiet defaults to everything between the sentences."""
    sents = [dict(s) for s in sents]
    if quiet is None:
        quiet, t = [], at
        for s in sents:
            if s.get("pause"):
                continue
            if s["a"] > t:
                quiet.append([t, s["a"]])
            t = s["b"]
        if at + d > t:
            quiet.append([t, at + d])
        quiet += [[s["a"], s["b"]] for s in sents if s.get("pause")]
    return {"i": i, "at": at, "d": d, "kind": kind, "label": kind, "voice": "Charon", "duck": duck, "open": 3,
            "bed": bed, "lvl": None, "sents": sents, "notes": [], "quiet": quiet}


def say(a, b, text="A sentence."):
    return {"a": a, "b": b, "text": text, "cap": None}


def pause(a, b, cap="Listen: the app says it"):
    return {"a": a, "b": b, "pause": True, "text": None, "cap": cap}


def timeline(segments, **top):
    tl = {"version": 1, "fps": 30, "width": 320, "height": 240, "duck": 22, "open": 3,
          "duration": segments[-1]["at"] + segments[-1]["d"], "maxMB": 24, "draft": False, "music": None,
          "segments": segments}
    tl.update(top)
    return tl


def base_segments():
    """24 s: five 3.5 s sentences, one 2 s pause, a 3.15 s voice-free end."""
    return [seg(0, 0.0, 24.0, [say(0.3, 3.8), say(4.15, 7.65), pause(7.65, 9.65), say(9.65, 13.15),
                               say(13.5, 17.0), say(17.35, 20.85)])]


class PureRules(unittest.TestCase):
    def test_union_merges_across_joins(self):
        self.assertEqual(check.union([[3, 4], [0, 1], [1, 2], [2.5, 2.5]]), [(0.0, 2.0), (3.0, 4.0)])

    def test_outside(self):
        self.assertAlmostEqual(check.outside(0, 3, [(0.5, 1.0), (2.0, 5.0)]), 1.5)

    def test_parse_silences_and_an_open_end(self):
        text = ("[silencedetect] silence_start: 1.5\n[silencedetect] silence_end: 3 | silence_duration: 1.5\n"
                "[silencedetect] silence_start: -0.01\n")
        self.assertEqual(check.parse_silences(text, 10.0), [(1.5, 3.0), (0.0, 10.0)])

    def test_sync_windows_prefers_one_from_8_s(self):
        says, _ = check.sentences(timeline(base_segments()))
        self.assertEqual(check.sync_windows(says, 24.0), (9.65, 17.35))

    def test_sync_windows_first_when_none_from_8_s(self):
        says = [(None, say(0.3, 3.3)), (None, say(3.6, 6.6))]
        self.assertEqual(check.sync_windows(says, 9.7), (0.3, None))  # 3.6 starts < 6 s after 0.3

    def test_sync_windows_short_lines_give_none(self):
        says = [(None, say(0.3, 2.1)), (None, say(6.3, 8.1))]
        self.assertEqual(check.sync_windows(says, 12.0), (None, None))

    def test_holes_in_a_narration_only_segment_warn(self):
        tl = timeline(base_segments() + [seg(1, 24.0, 6.0, [say(24.3, 28.3)], bed="none", kind="slide")])
        bad, warn = check.classify_holes(tl, [(23.99, 24.3), (28.3, 30.0)])  # 10 ms = the bed's join fade
        self.assertEqual(bad, [])
        self.assertEqual([w[2] for w in warn], [1, 1])

    def test_holes_over_a_bed_or_with_music_fail(self):
        tl = timeline(base_segments() + [seg(1, 24.0, 6.0, [say(24.3, 28.3)], bed="none", kind="slide")])
        self.assertEqual(check.classify_holes(tl, [(21.0, 22.0), (23.8, 24.3)])[0], [(21.0, 22.0), (23.8, 24.3)])
        # a real hole that reaches 150 ms into the bed is longer than the join fade
        self.assertEqual(check.classify_holes(tl, [(23.85, 24.3)])[0], [(23.85, 24.3)])
        tl["music"] = {"file": "m.wav", "under": -14, "open": -3}
        self.assertEqual(len(check.classify_holes(tl, [(28.3, 30.0)])[0]), 1)

    def test_join_fade_of_a_bed_into_a_silent_clip_is_not_a_hole(self):
        """A slideBed slide, then a clip with no sound; the bed's linear join fade fell under -60 dB 29 ms
        before the cut, so the hole starts in the bed segment. It belongs to the narration-only clip: a WARN."""
        tl = timeline([seg(8, 124.3667, 22.0666, [say(125.0, 140.0)], bed="slideBed", kind="slide"),
                       seg(9, 146.4333, 17.5667, [say(147.0, 160.0)], bed="none", kind="clip")],
                      music={"file": "m.wav", "under": -14, "open": -3})
        tl["segments"][0]["music"] = tl["segments"][1]["music"] = False
        bad, warn = check.classify_holes(tl, [(146.404, 146.744)])
        self.assertEqual(bad, [])
        self.assertEqual([w[2] for w in warn], [9])
        # nearly the whole fade (a bed just over -60 dB) is still the fade
        self.assertEqual(check.classify_holes(tl, [(146.4333 - 0.09, 146.744)])[0], [])
        # 100+ ms of silence before the cut is a hole in the bed
        self.assertEqual(check.classify_holes(tl, [(146.30, 146.744)])[0], [(146.30, 146.744)])

    def test_a_short_bed_segment_fades_over_a_quarter_of_it(self):
        """A 0.2 s bed segment fades over 0.05 s, so 80 ms of silence in it is a hole in its bed."""
        tl = timeline([seg(0, 0.0, 10.0, [say(0.3, 9.0)], bed="none", kind="slide"),
                       seg(1, 10.0, 0.2, bed="source"),
                       seg(2, 10.2, 5.0, [say(10.5, 14.0)], bed="none", kind="slide")])
        self.assertEqual(check.classify_holes(tl, [(10.12, 10.6)])[0], [(10.12, 10.6)])
        self.assertEqual(check.classify_holes(tl, [(10.16, 10.6)])[0], [])  # 40 ms: within its fade

    def test_a_music_run_fade_out_into_a_narration_only_slide_is_not_a_hole(self):
        """A music slide without a bed, then one without music; the run's 2 s fadeOut falls under -60 dB
        about 0.12 s before the run ends, so the silence starts in the music segment. It is the expected fade."""
        tl = timeline([seg(0, 0.0, 10.0, [say(0.3, 7.0)], bed="none", kind="slide"),
                       seg(1, 10.0, 3.0, [say(10.3, 12.7)], bed="none", kind="slide")],
                      music={"file": "m.wav", "under": -14, "open": -3})
        tl["segments"][0]["music"], tl["segments"][1]["music"] = True, False
        bad, warn = check.classify_holes(tl, [(9.884, 10.3)])
        self.assertEqual(bad, [])
        self.assertEqual([w[2] for w in warn], [0])
        self.assertEqual(check.classify_holes(tl, [(9.884, 13.0)])[0], [])
        # a hole that starts well before the faded tail is music that is missing
        self.assertEqual(check.classify_holes(tl, [(9.0, 10.3)])[0], [(9.0, 10.3)])
        self.assertEqual(check.classify_holes(tl, [(7.0, 8.0)])[0], [(7.0, 8.0)])
        # a longer storyboard fadeOut has a longer faded tail
        self.assertEqual(check.classify_holes(tl, [(9.5, 10.3)], (1.0, 6.0))[0], [])
        self.assertEqual(check.classify_holes(tl, [(9.5, 10.3)])[0], [(9.5, 10.3)])
        # the fade in at a run start
        tl["segments"][0]["music"], tl["segments"][1]["music"] = False, True
        self.assertEqual(check.classify_holes(tl, [(7.0, 10.1)])[0], [])
        self.assertEqual(check.classify_holes(tl, [(7.0, 10.5)])[0], [(7.0, 10.5)])

    def test_a_long_fade_tail_spans_a_short_edge_segment(self):
        """The faded tail is in run time; fadeIn 10 over 0.5 s + 19.5 s of music is 1.53 s of it."""
        tl = timeline([seg(0, 0.0, 0.5, bed="none", kind="slide"), seg(1, 0.5, 19.5, bed="none", kind="slide")],
                      music={"file": "m.wav", "under": -14, "open": -3})
        tl["segments"][0]["music"] = tl["segments"][1]["music"] = True
        self.assertEqual(check.classify_holes(tl, [(0.0, 1.0)], (10.0, 2.0))[0], [])
        self.assertEqual(check.classify_holes(tl, [(0.0, 2.0)], (10.0, 2.0))[0], [(0.0, 2.0)])
        tl = timeline([seg(0, 0.0, 19.5, bed="none", kind="slide"), seg(1, 19.5, 0.5, bed="none", kind="slide")],
                      music={"file": "m.wav", "under": -14, "open": -3})
        tl["segments"][0]["music"] = tl["segments"][1]["music"] = True
        self.assertEqual(check.classify_holes(tl, [(19.0, 20.0)], (1.0, 10.0))[0], [])
        self.assertEqual(check.classify_holes(tl, [(18.0, 20.0)], (1.0, 10.0))[0], [(18.0, 20.0)])

    def test_music_fades_come_from_the_storyboard(self):
        with tempfile.TemporaryDirectory() as d:
            sb = Path(d) / "sb.json"
            sb.write_text(json.dumps({"music": {"file": "m.wav", "fadeOut": 4}}), encoding="utf-8")
            self.assertEqual(check.music_fades(sb), (1.0, 4.0))
            sb.write_text(json.dumps({"segments": []}), encoding="utf-8")
            self.assertEqual(check.music_fades(sb), check.MUSIC_FADES)

    def test_music_fades_match_the_storyboard_defaults(self):
        import storyboard
        self.assertEqual((storyboard.MUSIC_DEFAULTS["fadeIn"], storyboard.MUSIC_DEFAULTS["fadeOut"]), check.MUSIC_FADES)

    def test_join_fade_matches_build(self):
        """JOIN_FADE is the fade build.py audio_graph puts at every join; a change there must move it here."""
        src = (SCRIPTS / "build.py").read_text(encoding="utf-8")
        m = re.search(r"f = min\(([\d.]+), D / 4\)", src)
        self.assertIsNotNone(m, "build.py audio_graph no longer has `f = min(<fade>, D / 4)`")
        self.assertEqual(float(m.group(1)), check.JOIN_FADE)

    def test_aac_gaps(self):
        self.assertEqual(check.aac_gaps([(0, 0.021), (0.021, 0.021), (0.2, 0.021), (0.221, 0.021)]), 1)

    def test_size_uses_the_timeline_budget_and_skips_drafts(self):
        rep = check.Report()
        with contextlib.redirect_stdout(io.StringIO()):
            check.check_size({"maxMB": 1}, 2 * 1048576, rep)
            self.assertEqual(len(rep.bad), 1)
            check.check_size({"maxMB": 1, "draft": True}, 2 * 1048576, rep)
        self.assertEqual(len(rep.bad), 1)
        self.assertIn("draft", rep.lines[-1])

    def test_sound_vs_picture(self):
        rep = check.Report()
        with contextlib.redirect_stdout(io.StringIO()):
            check.check_av(10.0, 10.02, 0, rep)
            self.assertEqual(rep.bad, [])
            check.check_av(10.0, 10.03, 0, rep)
        self.assertEqual(len(rep.bad), 1)

    def test_stem_follows_out_relative_to_the_storyboard(self):
        with tempfile.TemporaryDirectory() as d:
            sb = Path(d) / "pitch.json"
            sb.write_text(json.dumps({"segments": []}))
            self.assertEqual(check.stem_of(sb), (Path(d) / "pitch").resolve())
            sb.write_text(json.dumps({"out": "out/final.mp4", "segments": []}))
            self.assertEqual(check.stem_of(sb), (Path(d) / "out" / "final").resolve())

    def test_missing_files_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            sb = Path(d) / "pitch.json"
            sb.write_text(json.dumps({"segments": []}))
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(check.run(sb)[1], 2)
            Path(d, "pitch.timeline.json").write_text(json.dumps(timeline(base_segments())))
            with contextlib.redirect_stderr(err):
                self.assertEqual(check.run(sb)[1], 2)
            self.assertIn("pitch.voice.wav", err.getvalue())

    def test_hear_prints_the_transcript(self):
        done = [subprocess.CompletedProcess([], 0, "", ""),
                subprocess.CompletedProcess([], 0, "pause_76: f0=110 Hz tail=-40 dB | the app says hello\n", "")]
        with tempfile.TemporaryDirectory() as d, mock.patch.object(check.subprocess, "run", side_effect=done) as run:
            self.assertEqual(check.heard(Path(d, "x.mp4"), 7.65, 9.65, "en-US", d), "the app says hello")
        ff, tr = run.call_args_list[0][0][0], run.call_args_list[1][0][0]
        self.assertEqual(ff[ff.index("-ss") + 1], "7.35")
        self.assertEqual(ff[ff.index("-t") + 1], "2.60")
        self.assertEqual(tr[tr.index("--language") + 1], "en-US")

    def test_hear_keeps_a_multi_line_transcript_and_cuts_0_3_s_after_the_pause(self):
        done = [subprocess.CompletedProcess([], 0, "", ""),
                subprocess.CompletedProcess([], 0, "pause_0: f0=110 Hz tail=-40 dB | First sentence.\nSecond sentence.\n", "")]
        with tempfile.TemporaryDirectory() as d, mock.patch.object(check.subprocess, "run", side_effect=done) as run:
            self.assertEqual(check.heard(Path(d, "x.mp4"), 0.0, 2.0, "en-US", d), "First sentence. Second sentence.")
        ff = run.call_args_list[0][0][0]
        self.assertEqual((ff[ff.index("-ss") + 1], ff[ff.index("-t") + 1]), ("0.00", "2.30"))

    @unittest.skipUnless(np is not None, "needs numpy")
    def test_a_silent_pause_fails_when_there_is_no_sentence(self):
        tl = timeline([seg(0, 0.0, 3.0, [pause(0.0, 2.0)], bed="none", kind="still")])
        rep, silent = check.Report(), np.zeros(3 * check.RATE)
        with contextlib.redirect_stdout(io.StringIO()):
            check.check_pauses(tl, silent, silent, rep)
        self.assertTrue(any("move the pause onto the sound" in b for b in rep.bad), rep.bad)
        self.assertIn("vs the voice target", rep.lines[0])

    @unittest.skipUnless(np is not None, "needs numpy")
    def test_a_pause_over_music_only_passes_and_over_nothing_fails(self):
        tl = timeline([seg(0, 0.0, 6.0, [say(0.3, 3.3), pause(3.3, 5.3)], bed="none", kind="still")],
                      music={"file": "m.wav", "under": -14, "open": -3})
        n = 6 * check.RATE
        voice, silent = np.zeros(n), np.zeros(n)
        voice[round(0.3 * check.RATE):round(3.3 * check.RATE)] = noise(round(3.0 * check.RATE), 1)
        music = noise(n, 3) * 10 ** (-3 / 20)
        for bed, bad in ((music, False), (silent, True)):
            rep = check.Report()
            with contextlib.redirect_stdout(io.StringIO()):
                check.check_pauses(tl, voice, silent, rep, music=bed)
            self.assertEqual(any("move the pause" in r for r in rep.bad), bad, rep.lines)
            self.assertIn("source+music", rep.lines[0])


def noise(n, seed):
    return np.random.default_rng(seed).standard_normal(n) * 0.1  # about -20 dBFS


def write_wav(path, x):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(WAV_RATE)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


@unittest.skipUnless(FULL, SKIP_FULL)
class FullCheck(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="pitch-check-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def make(self, tl, *, under=24.0, pause_under=3.0, voice_off=(), source_off=(), shift_ms=0, music=False,
             sb_extra=None):
        """Writes the five files of a build from the timeline: voice noise over every sentence, source noise
        `under` dB below it on every bed segment (`pause_under` in pauses), the final = voice + source as AAC."""
        total = tl["duration"]
        n = round(total * WAV_RATE)
        voice, source = np.zeros(n), np.zeros(n)
        loud, quiet_src = noise(n, 1), noise(n, 2)
        idx = lambda t: min(n, max(0, round(t * WAV_RATE)))  # noqa: E731
        for s in tl["segments"]:
            if s["bed"] != "none":
                i, j = idx(s["at"]), idx(s["at"] + s["d"])
                source[i:j] = quiet_src[i:j] * 10 ** (-under / 20)
            for x in s["sents"]:
                i, j = idx(x["a"]), idx(x["b"])
                if x.get("pause"):
                    if s["bed"] != "none":
                        source[i:j] = quiet_src[i:j] * 10 ** (-pause_under / 20)
                else:
                    voice[i:j] = loud[i:j]
        for a, b in voice_off:
            voice[idx(a):idx(b)] = 0
        for a, b in source_off:
            source[idx(a):idx(b)] = 0
        stem = self.dir / "pitch"
        write_wav(f"{stem}.voice.wav", voice)
        write_wav(f"{stem}.source.wav", source)
        if music:
            write_wav(f"{stem}.music.wav", noise(n, 3) * 0.05)
        Path(f"{stem}.timeline.json").write_text(json.dumps(tl))
        sb = {"out": "pitch.mp4", "maxMB": 24, "segments": [{"clip": "x", "secs": 1}]}
        sb.update(sb_extra or {})
        Path(self.dir, "pitch.json").write_text(json.dumps(sb))
        delay = f"adelay={shift_ms}:all=1," if shift_ms else ""
        r = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=gray:s=320x240:r=30:d={total}",
             "-i", f"{stem}.voice.wav", "-i", f"{stem}.source.wav", "-filter_complex",
             f"[1:a]{delay}aresample=48000[v];[2:a]aresample=48000[s];"
             f"[v][s]amix=inputs=2:normalize=0:duration=longest,atrim=0:{total}[a]",
             "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-t", str(total), f"{stem}.mp4"],
            capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return self.dir / "pitch.json"

    def run_check(self, sb, **kw):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rep, code = check.run(sb, **kw)
        return out.getvalue(), rep, code

    def assert_ok(self, sb):
        text, rep, code = self.run_check(sb)
        self.assertEqual((code, rep.bad), (0, []), text)
        self.assertEqual(text.strip().splitlines()[-1], "OK")
        return text

    def assert_not_ok(self, sb, reason):
        text, rep, code = self.run_check(sb)
        self.assertEqual(code, 1, text)
        self.assertTrue(text.strip().splitlines()[-1].startswith("NOT OK: "), text)
        self.assertTrue(any(reason in b for b in rep.bad), rep.bad)
        return text

    def test_a_clean_build_passes(self):
        text = self.assert_ok(self.make(timeline(base_segments())))
        self.assertRegex(text, r"source under the voice: median 2[34]\.\d dB below")
        self.assertRegex(text, r"sync \(final vs voice\): start [+-]0\.\d ms \(0:09\.7\) · end [+-]0\.\d ms")
        self.assertIn("voice silences > 1 s: 2 (2 in the expected quiet, 0 holes)", text)
        self.assertIn("AAC gaps > 50 ms: 0", text)

    def test_source_10_db_under_fails(self):
        self.assert_not_ok(self.make(timeline(base_segments()), under=10), "source only 10")

    def test_a_segment_duck_of_10_passes_10_db_under(self):
        segs = base_segments()
        segs[0]["duck"] = 10
        self.assert_ok(self.make(timeline(segs), under=10))

    def test_a_1_5_s_voice_hole_fails(self):
        text = self.assert_not_ok(self.make(timeline(base_segments()), voice_off=[(4.5, 6.0)]), "1 voice holes")
        self.assertIn("0:04.5 1.5 s", text)

    def test_a_minus_60_db_hole_fails(self):
        self.assert_not_ok(self.make(timeline(base_segments()), source_off=[(21.5, 22.5)]), "holes in the final sound")

    def test_a_60_ms_shifted_final_fails_sync(self):
        text = self.assert_not_ok(self.make(timeline(base_segments()), shift_ms=60), "drifts")
        self.assertRegex(text, r"start \+(59|60|61)\.\d ms")

    def test_a_pause_without_caption_fails(self):
        segs = base_segments()
        segs[0]["sents"][2]["cap"] = None
        self.assert_not_ok(self.make(timeline(segs)), "without a caption")

    def test_a_pause_on_silence_fails(self):
        self.assert_not_ok(self.make(timeline(base_segments()), pause_under=40), "move the pause onto the sound")

    def test_a_no_say_segment_is_quiet(self):
        self.assert_ok(self.make(timeline(base_segments() + [seg(1, 24.0, 4.0)])))

    def test_a_secs_extended_segment_is_quiet(self):
        self.assert_ok(self.make(timeline(base_segments() + [seg(1, 24.0, 8.0, [say(24.3, 27.3)])])))

    def test_a_narration_only_slide_hole_is_a_warning(self):
        tl = timeline(base_segments() + [seg(1, 24.0, 6.0, [say(24.3, 28.3)], bed="none", kind="slide")])
        text = self.assert_ok(self.make(tl))
        self.assertRegex(text, r"WARN: silence 0:2[48]\.\d–0:\d\d\.\d \(\d\.\d\d s\) in narration-only segment 1")

    def test_the_same_hole_with_a_music_bed_fails(self):
        tl = timeline(base_segments() + [seg(1, 24.0, 6.0, [say(24.3, 28.3)], bed="none", kind="slide")],
                      music={"file": "music/bed.wav", "under": -14, "open": -3})
        text = self.assert_not_ok(self.make(tl, music=True), "holes in the final sound")
        self.assertIn("music under the voice: median", text)

    def test_short_trailer_lines_skip_sync(self):
        tl = timeline([seg(0, 0.0, 12.0, [say(0.3, 2.1), say(6.3, 8.1)])])
        text = self.assert_ok(self.make(tl))
        self.assertIn("sync: SKIPPED (no 6 s window with ≥ 2 s of voice)", text)

    def test_one_sync_window_skips_the_end(self):
        tl = timeline([seg(0, 0.0, 10.0, [say(0.3, 3.3), say(3.65, 6.65)])])
        self.assertIn("· end: SKIPPED", self.assert_ok(self.make(tl)))

    def test_the_budget_is_the_timeline_one(self):
        sb = self.make(timeline(base_segments(), maxMB=0.001), sb_extra={"maxMB": 24})
        self.assert_not_ok(sb, "over the budget")
        tl = json.loads(Path(self.dir, "pitch.timeline.json").read_text())
        tl["draft"] = True
        Path(self.dir, "pitch.timeline.json").write_text(json.dumps(tl))
        self.assertIn("draft: budget skipped", self.assert_ok(sb))

    def test_cli_exit_codes(self):
        sb = self.make(timeline(base_segments()))
        r = subprocess.run([sys.executable, str(SCRIPTS / "check.py"), str(sb)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        Path(self.dir, "pitch.mp4").write_bytes(b"not a video")
        r = subprocess.run([sys.executable, str(SCRIPTS / "check.py"), str(sb)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("cannot decode", r.stderr)
        Path(self.dir, "pitch.source.wav").unlink()
        r = subprocess.run([sys.executable, str(SCRIPTS / "check.py"), str(sb)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)


class MusicPerRow(unittest.TestCase):
    """Each timeline row carries its own music flag; rows without it take the film-wide music."""

    MUSIC = {"file": "m.wav", "under": -14, "open": -3}

    def slide_end(self, music, first_music=False):
        row = seg(1, 24.0, 6.0, [say(24.3, 28.3)], bed="none", kind="slide")
        row["music"] = music
        first = base_segments()[0]
        first["music"] = first_music
        return timeline([first, row], music=self.MUSIC)

    def test_a_hole_in_a_row_without_music_warns_although_the_film_has_music(self):
        bad, warn = check.classify_holes(self.slide_end(False), [(28.3, 30.0)])
        self.assertEqual((bad, [w[2] for w in warn]), ([], [1]))

    def test_a_hole_in_a_music_row_fails(self):
        bad, warn = check.classify_holes(self.slide_end(True), [(28.3, 30.0)])
        self.assertEqual((bad, warn), ([(28.3, 30.0)], []))

    def test_a_stand_in_in_a_music_run_warns(self):
        tl = self.slide_end(True)
        tl["segments"][1]["standIn"] = True  # assemble --stand-in: silent on purpose, the run flag kept
        bad, warn = check.classify_holes(tl, [(28.3, 30.0)])
        self.assertEqual((bad, [w[2] for w in warn]), ([], [1]))

    def test_a_flagged_row_without_film_music_still_counts(self):
        tl = self.slide_end(True)
        tl["music"] = None
        self.assertEqual(check.classify_holes(tl, [(28.3, 30.0)])[0], [(28.3, 30.0)])

    @unittest.skipIf(np is None, "numpy missing")
    def test_check_music_measures_only_the_music_rows(self):
        n = 30 * check.RATE
        voice = np.full(n, 0.1)
        music = np.full(n, 0.01)  # 20 dB under the voice
        music[24 * check.RATE:] = 0.1  # as loud as the voice in the slide: not a music row, not measured
        rep = check.Report()
        with contextlib.redirect_stdout(io.StringIO()):
            check.check_music(self.slide_end(False, first_music=True), voice, music, rep)
        self.assertEqual(len(rep.lines), 1)
        self.assertIn("median 20.0 dB below", rep.lines[0])

    @unittest.skipIf(np is None, "numpy missing")
    def test_check_music_says_nothing_without_music_rows(self):
        tl = self.slide_end(False)
        n = 30 * check.RATE
        rep = check.Report()
        with contextlib.redirect_stdout(io.StringIO()):
            check.check_music(tl, np.full(n, 0.1), np.full(n, 0.01), rep)
        self.assertEqual(rep.lines, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
