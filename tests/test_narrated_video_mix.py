#!/usr/bin/env python3
"""Tests for plugins/narrated-video/shared/scripts/mix.py.

No network. Cases that need numpy or ffmpeg skip with a reason when they are missing.

Run:  python3 tests/test_narrated_video_mix.py
"""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "plugins" / "narrated-video" / "shared" / "scripts" / "mix.py"

spec = importlib.util.spec_from_file_location("mix", SCRIPT)
mix = importlib.util.module_from_spec(spec)
sys.modules["mix"] = mix
spec.loader.exec_module(mix)

try:
    import numpy as np
except ImportError:
    np = None
FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
NO_NUMPY = "numpy is not installed; the music envelope needs it"
NO_FFMPEG = "ffmpeg/ffprobe not on PATH"
# A 1 kHz sine at ffmpeg's default amplitude 1/8, mono, reads about -21.1 LUFS.
TONE_LUFS = -21.1


def ff(*args):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *args], check=True)


def tone(path, secs=10.0, gain_db=0.0, hz=1000):
    ff("-f", "lavfi", "-i", f"sine=f={hz}:d={secs}", "-af", f"volume={gain_db}dB", "-ar", "48000", "-ac", "1", str(path))


class GainsTest(unittest.TestCase):
    def test_puts_the_source_under_the_voice(self):
        lo, hi = mix.gains(-30, 22, 3)
        self.assertAlmostEqual(lo, 10 ** ((-16 - 22 + 30) / 20), places=6)
        self.assertAlmostEqual(hi, 10 ** ((-16 - 3 + 30) / 20), places=6)

    def test_never_boosts_more_than_15_db(self):
        lo, hi = mix.gains(-50, 22, 3)
        self.assertAlmostEqual(hi, 10 ** (15 / 20), places=6)
        self.assertAlmostEqual(lo, 10 ** ((-16 - 22 + 50) / 20), places=6)  # +12 dB, under the cap
        self.assertAlmostEqual(mix.gains(-80, 22, 3)[0], 10 ** (15 / 20), places=6)

    def test_no_level_keeps_the_source_as_is(self):
        self.assertEqual(mix.gains(None, 22, 3), (1.0, 1.0))


class WindowsTest(unittest.TestCase):
    def test_pause_is_a_window(self):
        sents = [{"a": 0.0, "b": 2.0}, {"a": 2.0, "b": 4.0, "pause": True}, {"a": 4.0, "b": 6.0}]
        self.assertEqual(mix.windows(sents, 0.3, 6.7), [(2.3, 4.3)])

    def test_voice_free_start_and_end_of_one_second(self):
        sents = [{"a": 0.8, "b": 3.0}]
        self.assertEqual(mix.windows(sents, 0.3, 5.0), [(-1.0, 1.1), (3.3, 6.0)])

    def test_short_start_and_end_stay_ducked(self):
        self.assertEqual(mix.windows([[0.0, 3.0]], 0.3, 3.7), [])

    def test_breaths_between_sentences_stay_ducked(self):
        self.assertEqual(mix.windows([[0.0, 2.0], [2.35, 4.0]], 0.3, 4.7), [])

    def test_no_voice_is_the_whole_piece(self):
        self.assertEqual(mix.windows([], 0.3, 4.0), [(-1.0, 5.0)])
        self.assertEqual(mix.windows([[0.0, 2.0, True]], 0.3, 2.7), [(-1.0, 3.7)])


class GainExprTest(unittest.TestCase):
    def test_smoothstep_per_frame(self):
        e = mix.gain_expr(0.1, 0.7, [(2.3, 4.3)])
        w = "clip(min((t-2.300)/0.3,(4.300-t)/0.3),0,1)"
        self.assertEqual(e, f"'0.1000+(0.7000-0.1000)*pow({w},2)*(3-2*{w})':eval=frame")
        self.assertNotIn("sidechaincompress", e)

    def test_windows_join_with_max(self):
        e = mix.gain_expr(0.1, 0.7, [(-1, 1.1), (3.3, 6.0)], ramp=0.5)
        self.assertRegex(e, r"^'0\.1000\+\(0\.7000-0\.1000\)\*pow\(max\(clip\(.*/0\.5.*\),2\)\*\(3-2\*max\(")
        self.assertTrue(e.endswith(":eval=frame"))

    def test_no_windows_is_lo_no_voice_is_hi(self):
        self.assertEqual(mix.gain_expr(0.1, 0.7, []), "0.1000")
        self.assertEqual(mix.gain_expr(0.1, 0.7, None), "0.7000")

    def test_cli_prints_the_expression(self):
        out = subprocess.run([sys.executable, str(SCRIPT), "gain-expr", "--lufs", "-30", "--pre", "0.3", "--dur", "6.7",
                              "--windows", "[[0,2],[2,4,true],[4,6]]"], capture_output=True, text=True, check=True).stdout
        lo, hi = mix.gains(-30, 22, 3)
        self.assertEqual(out.strip(), mix.gain_expr(lo, hi, [(2.3, 4.3)]))
        none = subprocess.run([sys.executable, str(SCRIPT), "gain-expr", "--lufs", "-30", "--pre", "0.3", "--dur", "3",
                               "--windows", "[]"], capture_output=True, text=True, check=True).stdout
        self.assertEqual(none.strip(), f"{hi:.4f}")


@unittest.skipIf(np is None, NO_NUMPY)
class MusicEnvelopeTest(unittest.TestCase):
    lo, hi = 10 ** (-14 / 20), 10 ** (-3 / 20)

    def env(self):
        return mix.music_envelope([{"a": 2.0, "b": 4.0}], 8.0)

    def test_under_a_sentence_and_at_its_edges(self):
        e = self.env()
        self.assertEqual(len(e), 8000)
        self.assertEqual(e.dtype, np.float32)
        for t in (2.0, 3.0, 4.0, 1.85, 4.25):
            self.assertAlmostEqual(float(e[round(t * 1000)]), self.lo, places=5, msg=t)

    def test_open_at_the_ramp_and_beyond(self):
        e = self.env()
        for t in (1.5, 4.6, 0.0, 7.9):
            self.assertAlmostEqual(float(e[round(t * 1000)]), self.hi, places=5, msg=t)
        mid = float(e[round((4.25 + 0.175) * 1000)])
        self.assertAlmostEqual(mid, (self.lo + self.hi) / 2, places=4)

    def test_no_sentences_is_open(self):
        self.assertTrue(np.allclose(mix.music_envelope([], 2.0), self.hi))


class MusicFilterTest(unittest.TestCase):
    def test_timeline_sents_include_pauses(self):
        tl = {"segments": [{"sents": [{"a": 0.3, "b": 2.0}, {"a": 2.3, "b": 4.0, "pause": True}]}, {"sents": []}, {}]}
        self.assertEqual(mix.timeline_sents(tl), [(0.3, 2.0), (2.3, 4.0)])

    def test_chain(self):
        f = mix.music_filter(30.0)
        self.assertIn("[1:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,atrim=0:30.000,"
                      "afade=t=out:st=28.000:d=2.000[m]", f)
        self.assertIn("[m][e]amultiply[md]", f)
        self.assertIn("[v][md]amix=inputs=2:normalize=0:duration=first,volume=-1.5dB,"
                      "alimiter=limit=0.84:attack=2:release=60:level=disabled[a]", f)

    def test_fade_out_clamped_to_half(self):
        self.assertIn("afade=t=out:st=1.000:d=1.000", mix.music_filter(2.0, fade_out=2))
        self.assertIn("afade=t=out:st=0.750:d=0.750", mix.music_filter(1.5, fade_out=2))

    def test_fade_out_zero_has_no_afade(self):
        f = mix.music_filter(10.0, fade_out=0)
        self.assertNotIn("afade", f)
        self.assertIn("atrim=0:10.000[m]", f)

    def test_music_out_label(self):
        f = mix.music_filter(10.0, music_out="mw")
        self.assertIn("amultiply[md];[md]asplit=2[mx][mw]", f)
        self.assertIn("[v][mx]amix", f)


@unittest.skipUnless(FFMPEG, NO_FFMPEG)
class FfmpegTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_measure_a_tone_within_one_lu(self):
        for gain in (0, -12):
            f = self.dir / f"t{gain}.wav"
            tone(f, gain_db=gain)
            got = mix.measure(f, 3.0, 2.0)
            self.assertIsNotNone(got)
            self.assertLess(abs(got - (TONE_LUFS + gain)), 1.0, (gain, got))

    def test_measure_pads_and_clamps_at_zero(self):
        f = self.dir / "t.wav"
        tone(f, secs=4.0)
        m = mix.measure_full(f, 1.0, 1.0)
        self.assertLess(abs(m["used"] - TONE_LUFS), 1.0)
        self.assertLess(abs(m["lufs"] - TONE_LUFS), 1.0)

    def test_under_three_seconds_falls_back_to_integrated(self):
        f = self.dir / "t.wav"
        tone(f, secs=2.0)
        m = mix.measure_full(f, 0.0, 2.0, pad=0)
        self.assertIsNone(m["lra_high"])
        self.assertLess(abs(m["used"] - TONE_LUFS), 1.0)

    def test_silence_is_none(self):
        f = self.dir / "s.wav"
        ff("-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", "4", str(f))
        self.assertEqual(mix.measure_full(f, 0.0, 4.0), {"lufs": None, "lra_high": None, "used": None})

    def test_gain_expr_runs_in_ffmpeg(self):
        src, out = self.dir / "t.wav", self.dir / "g.wav"
        tone(src, secs=10.0)
        ff("-i", str(src), "-af", "volume=" + mix.gain_expr(0.1, 1.0, [(5.0, 11.0)]), str(out))
        self.assertLess(abs(mix.measure(out, 1.0, 2.0, pad=0) - (TONE_LUFS - 20)), 1.0)
        self.assertLess(abs(mix.measure(out, 7.0, 2.0, pad=0) - TONE_LUFS), 1.0)

    def test_music_filter_keeps_the_envelope_gain(self):
        sil, bed, env, out = (self.dir / n for n in ("sil.wav", "bed.wav", "env.f32", "out.wav"))
        ff("-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "4", str(sil))
        ff("-f", "lavfi", "-i", "sine=f=1000:d=4", "-ac", "2", "-ar", "48000", str(bed))
        for db in (-14.0, -3.0):
            env.write_bytes(struct.pack(f"<{4000}f", *[10 ** (db / 20)] * 4000))
            ff("-i", str(sil), "-i", str(bed), "-f", "f32le", "-ar", "1000", "-ac", "1", "-i", str(env),
               "-filter_complex", mix.music_filter(4.0, fade_out=0), "-map", "[a]", str(out))
            gain = mix.loudness(out)["I"] - mix.loudness(bed)["I"]
            self.assertLess(abs(gain - (db - 1.5)), 0.2, (db, gain))

    def test_loudnorm_and_loudness(self):
        src, out = self.dir / "t.wav", self.dir / "n.wav"
        tone(src, secs=8.0, gain_db=-10)
        mix.loudnorm(src, out)
        with wave.open(str(out)) as w:
            self.assertEqual((w.getframerate(), w.getnchannels()), (48000, 2))
        m = mix.loudness(out)
        self.assertEqual(set(m), {"I", "LRA", "TP"})
        self.assertLess(abs(m["I"] + 16), 1.0)
        self.assertLess(m["TP"], -1.0)

    def test_cli_measure_and_loudness_json(self):
        f = self.dir / "t.wav"
        tone(f, secs=6.0)
        r = subprocess.run([sys.executable, str(SCRIPT), "measure", str(f), "--from", "2", "--dur", "2"],
                           capture_output=True, text=True, check=True)
        self.assertEqual(set(json.loads(r.stdout)), {"lufs", "lra_high", "used"})
        r = subprocess.run([sys.executable, str(SCRIPT), "loudness", str(f)], capture_output=True, text=True, check=True)
        self.assertLess(abs(json.loads(r.stdout)["I"] - TONE_LUFS), 1.0)

    @unittest.skipIf(np is None, NO_NUMPY)
    def test_music_bed_on_a_video(self):
        video, music, out, tl = (self.dir / n for n in ("v.mp4", "m.wav", "o.mp4", "t.json"))
        ff("-f", "lavfi", "-i", "color=c=gray:s=320x240:r=30:d=4", "-f", "lavfi", "-i", "sine=f=1000:d=4",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(video))
        tone(music, secs=2.5, hz=440)
        tl.write_text(json.dumps({"segments": [{"sents": [{"a": 1.0, "b": 2.5}]}]}))
        self.assertEqual(mix.main(["music", str(video), str(tl), str(music), str(out)]), 0)
        streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0",
                                  str(out)], capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(sorted(streams), ["aac", "h264"])
        self.assertLess(abs(mix.duration(out) - 4.0), 0.1)


def rows(*spec):
    """Timeline rows from (d, music) pairs, laid end to end."""
    out, at = [], 0.0
    for d, music in spec:
        out.append({"at": at, "d": d, "music": music, "sents": []})
        at += d
    return out


class MusicRunsTest(unittest.TestCase):
    def test_consecutive_marked_rows_are_one_run(self):
        self.assertEqual(mix.music_runs(rows((2, True), (1, True), (2, False), (1, True))),
                         [(0.0, 3.0, 0), (5.0, 6.0, 3)])

    def test_run_in_the_middle(self):
        self.assertEqual(mix.music_runs(rows((1, False), (2, True), (1.5, True), (1, False))), [(1.0, 4.5, 1)])

    def test_no_marked_row_is_no_run(self):
        self.assertEqual(mix.music_runs(rows((1, False), (2, False))), [])

    def test_rows_without_the_flag_are_one_run_over_the_film(self):
        legacy = [{"at": 0.0, "d": 2.0}, {"at": 2.0, "d": 4.0}]
        self.assertEqual(mix.music_runs(legacy), [(0.0, 6.0, 0)])


@unittest.skipIf(np is None, NO_NUMPY)
class RunMaskTest(unittest.TestCase):
    def setUp(self):
        self.m = mix.run_mask([(1.0, 3.0, 0), (5.0, 9.0, 2)], 10.0, fade_in=1.0, fade_out=2.0)

    def at(self, t):
        return float(self.m[int(round(t * mix.ENV_HZ))])

    def test_length_and_type(self):
        self.assertEqual(self.m.dtype, np.float32)
        self.assertEqual(len(self.m), 10 * mix.ENV_HZ)
        self.assertEqual(len(self.m), len(mix.music_envelope([], 10.0)))

    def test_silence_outside_and_between_runs(self):
        for t in (0.0, 0.99, 3.0, 4.0, 4.99, 9.0, 9.999):
            self.assertEqual(self.at(t), 0.0, t)

    def test_full_inside_a_run(self):
        for t in (2.0, 6.0, 7.0):
            self.assertAlmostEqual(self.at(t), 1.0, places=5, msg=t)

    def test_fades_at_both_edges_cut_to_half_the_run(self):
        self.assertAlmostEqual(self.at(1.5), 0.5, places=3)  # fade in 1 s
        self.assertAlmostEqual(self.at(2.5), 0.5, places=3)  # fade out 2 s cut to half the 2 s run
        self.assertAlmostEqual(self.at(5.5), 0.5, places=3)
        self.assertAlmostEqual(self.at(8.0), 0.5, places=3)  # fade out 2 s
        self.assertLess(self.at(5.1), self.at(5.3))
        self.assertGreater(self.at(8.5), self.at(8.8))

    def test_zero_fades_are_a_hard_edge(self):
        m = mix.run_mask([(1.0, 2.0, 0)], 3.0, fade_in=0, fade_out=0)
        self.assertEqual(float(m[999]), 0.0)
        self.assertEqual(float(m[1000]), 1.0)
        self.assertEqual(float(m[1999]), 1.0)
        self.assertEqual(float(m[2000]), 0.0)


@unittest.skipUnless(FFMPEG, NO_FFMPEG)
@unittest.skipIf(np is None, NO_NUMPY)
class RunBedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        # 1 s of silence, then 1 s of a 440 Hz tone: where a run starts in the track is audible
        self.src = self.dir / "src.wav"
        ff("-f", "lavfi", "-i", "sine=f=440:d=2", "-af", "volume=enable='lt(t,1)':volume=0",
           "-ar", "48000", "-ac", "2", str(self.src))

    def tearDown(self):
        self.tmp.cleanup()

    def bed(self, runs, D, start):
        out = mix.run_bed(self.src, runs, D, start, self.dir / "bed.wav")
        with wave.open(str(out)) as w:
            self.assertEqual((w.getframerate(), w.getnchannels(), w.getsampwidth()), (48000, 2, 2))
            self.assertEqual(w.getnframes(), int(round(D * 48000)))
            return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").reshape(-1, 2).astype(np.float64)

    @staticmethod
    def rms(x, a, b):
        return float(np.sqrt(np.mean(x[int(a * 48000):int(b * 48000)] ** 2)))

    def test_silent_outside_runs_and_between(self):
        x = self.bed([(0.5, 1.5, 0), (2.5, 3.5, 2)], 4.0, 1.0)
        for a, b in ((0.0, 0.5), (1.5, 2.5), (3.5, 4.0)):
            self.assertEqual(self.rms(x, a, b), 0.0, (a, b))
        self.assertGreater(self.rms(x, 0.6, 1.4), 1000)
        self.assertGreater(self.rms(x, 2.6, 3.4), 1000)

    def test_each_run_starts_the_track_at_from(self):
        x = self.bed([(0.0, 0.8, 0), (2.0, 2.8, 1)], 3.0, 0.5)
        self.assertEqual(self.rms(x, 0.0, 0.45), 0.0)  # from 0.5: half a second of the track's silence first
        self.assertGreater(self.rms(x, 0.55, 0.8), 1000)  # then the tone
        np.testing.assert_array_equal(x[96000:96000 + 38400], x[0:38400])  # run 2 is not on the film clock
        y = self.bed([(0.0, 0.8, 0)], 1.0, 1.0)
        self.assertGreater(self.rms(y, 0.0, 0.8), 1000)  # from 1: straight into the tone

    def test_loops_when_the_run_is_longer_than_the_rest_of_the_track(self):
        x = self.bed([(0.0, 3.0, 0)], 3.0, 1.0)
        for a in (0.0, 1.0, 2.0):
            self.assertGreater(self.rms(x, a + 0.1, a + 0.9), 1000, a)

    def test_from_on_an_aac_track_is_sample_exact(self):
        # an input seek on AAC landed 3-21 ms off; the track is decoded from 0 and cut by samples
        m4a = self.dir / "src.m4a"
        ff("-i", str(self.src), "-c:a", "aac", "-b:a", "192k", str(m4a))
        whole = mix.run_bed(m4a, [(0.0, 2.0, 0)], 2.0, 0.0, self.dir / "whole.wav")
        cut = mix.run_bed(m4a, [(0.0, 1.0, 0)], 1.0, 0.7371, self.dir / "cut.wav")
        def frames(path):
            with wave.open(str(path)) as w:
                return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").reshape(-1, 2)
        a, b = frames(whole), frames(cut)
        k = int(round(0.7371 * 48000))
        np.testing.assert_array_equal(b, a[k:k + len(b)])


@unittest.skipUnless(FFMPEG, NO_FFMPEG)
@unittest.skipIf(np is None, NO_NUMPY)
class MixMusicRunsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.video, self.music, self.out, self.tl = (self.dir / n for n in ("v.mp4", "m.wav", "o.mp4", "t.json"))
        ff("-f", "lavfi", "-i", "color=c=gray:s=320x240:r=30:d=6", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
           "-t", "6", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(self.video))
        tone(self.music, secs=2.5, hz=440)

    def tearDown(self):
        self.tmp.cleanup()

    def audio(self, path):
        r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le", "-ac", "1", "-ar", "48000", "-"],
                           capture_output=True, check=True)
        return np.frombuffer(r.stdout, dtype="<i2").astype(np.float64)

    def test_two_runs_music_only_in_the_marked_segments(self):
        self.tl.write_text(json.dumps({"segments": rows((2, True), (2, False), (2, True))}))
        self.assertEqual(mix.main(["music", str(self.video), str(self.tl), str(self.music), str(self.out),
                                   "--fade-in", "0.5", "--fade-out", "0.5"]), 0)
        x = self.audio(self.out)
        rms = lambda a, b: float(np.sqrt(np.mean(x[int(a * 48000):int(b * 48000)] ** 2)))  # noqa: E731
        self.assertGreater(rms(0.6, 1.4), 1000)
        self.assertLess(rms(2.6, 3.4), 30)
        self.assertGreater(rms(4.6, 5.4), 1000)
        self.assertLess(abs(mix.duration(self.out) - 6.0), 0.1)

    def test_no_marked_segment_is_an_error(self):
        self.tl.write_text(json.dumps({"segments": rows((3, False), (3, False))}))
        self.assertEqual(mix.main(["music", str(self.video), str(self.tl), str(self.music), str(self.out)]), 1)
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
