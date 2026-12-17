#!/usr/bin/env python3
"""pitch-video build.py: pieces, concat, budget, sheet, .md, find, redo, the TTS scheduler and the
voice/build timelines. No network: TTS is a stub command (env PITCH_VIDEO_TTS_CMD); ffmpeg- and
node-dependent cases skip when the tool is missing.

storyboard.py and mix.py are imported for real when they import; when they cannot (numpy missing), minimal
stand-ins written to their contracts are used.

Run:  python3 tests/test_pitch_video_build.py
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import math
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import textwrap
import unittest
import wave
from types import SimpleNamespace
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "plugins" / "narrated-video" / "skills" / "pitch-video" / "scripts"
SHARED = ROOT / "plugins" / "narrated-video" / "shared" / "scripts"
HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
HAVE_NODE = bool(shutil.which("node"))


def have_playwright():
    """slides.cjs finds Playwright in PLAYWRIGHT_DIR, the cwd (build.py runs it in ours), then next to the scripts."""
    if not HAVE_NODE:
        return False
    paths = [p for p in (os.environ.get("PLAYWRIGHT_DIR"), os.getcwd(), str(SCRIPTS)) if p]
    r = subprocess.run(["node", "-e", "require.resolve('playwright', {paths: JSON.parse(process.argv[1])})",
                        json.dumps(paths)], capture_output=True)
    return r.returncode == 0


HAVE_PLAYWRIGHT = have_playwright()
NEEDS_PLAYWRIGHT = "node or Playwright missing (the stand-in slate is a slides.cjs title)"

STUB_STORYBOARD = r'''
"""Stand-in for storyboard.py (its Python API), used by the build tests only while the real one is absent."""
import copy, glob, hashlib, json, math
from pathlib import Path
STYLE_PITCH = "Native {language} speaker. A presenter."
SEGMENT_KEYS = {"slide", "clip", "scene", "still", "id", "say", "caps", "notes", "secs", "label", "frame", "maxSecs",
                "oneTake", "gap", "pre", "post", "vfade", "duck", "open", "voice", "style", "from", "at", "find", "n",
                "before", "sync", "lead"}
TOP = {"gap": 0.35, "pre": 0.3, "post": 0.4, "vfade": 0.25, "duck": 22, "open": 3, "voice": "Charon",
       "style": STYLE_PITCH, "takes": 0, "language": "en-US", "model": "gemini-3.8-flash-tts", "maxMB": 24,
       "theme": {}, "recs": {}}
def load(path):
    data, _ = load_with_origins(path)
    return data, Path(path).resolve().parent
def load_with_origins(path):
    p = Path(path).resolve(); data = json.loads(p.read_text(encoding="utf-8")); segs = data["segments"]
    if isinstance(segs, list):
        return data, [{"file": p.name, "path": f"segments[{i}]"} for i in range(len(segs))]
    files = {Path(f).name[:-5]: Path(f).as_posix() for f in glob.glob(segs["include"], root_dir=p.parent)}
    order = [x.strip() for x in (p.parent / segs["order"]).read_text(encoding="utf-8").splitlines()]
    ids = [x for x in order if x and not x.startswith("#")]
    data["segments"] = [{"id": i, **json.loads((p.parent / files[i]).read_text(encoding="utf-8"))} for i in ids]
    return data, [{"file": files[i], "path": "segment"} for i in ids]
def missing_ids(segments):
    return [f"segments[{i}] has no id: piece, assemble and status need one on every segment "
            f"(seg-N changes when segments move)" for i, s in enumerate(segments) if not s.get("id")]
def cap_frames(max_secs, fps):
    return math.floor(max_secs * fps + 1e-6)
def over_cap(name, frames, max_secs, fps):
    cap = cap_frames(max_secs, fps)
    return None if frames <= cap else (f"segment {name}: {frames} frames ({frames / fps:.2f} s) over maxSecs "
                                       f"{max_secs:g} ({cap} frames at {fps:g} fps)")
def validate(data, base, media=True):
    return [], []
def _abs(base, p):
    return str(p if Path(p).is_absolute() else (base / p).resolve())
def normalize(data, sb_path):
    sb_path = Path(sb_path); base = sb_path.parent
    n = copy.deepcopy(data)
    for k, v in TOP.items():
        n.setdefault(k, copy.deepcopy(v))
    n.setdefault("out", sb_path.stem + ".mp4")
    n.setdefault("video", {}); n["video"] = {"width": 1920, "height": 1080, "fps": 30, **n["video"]}
    n["recs"] = {k: _abs(base, v) for k, v in n["recs"].items()}
    if n.get("lexicon"): n["lexicon"] = _abs(base, n["lexicon"])
    if n.get("music"): n["music"] = {"under": -14, "open": -3, "from": 0, "fadeOut": 2, "ramp": 0.35,
                                    **n["music"], "file": _abs(base, n["music"]["file"])}
    for s in n["segments"]:
        say = s.get("say"); say = say if isinstance(say, list) else ([say] if say else [])
        items = []
        for x in say:
            if isinstance(x, str): items.append({"kind": "say", "text": x, "speak": x})
            elif "pause" in x: items.append({"kind": "pause", "secs": float(x["pause"])})
            else: items.append({"kind": "say", "text": x["text"], "speak": x.get("tts", x["text"])})
        s["say"] = items
        s["caps"] = [None if c is None else ({"text": c} if isinstance(c, str) else dict(c)) for c in s.get("caps", [])]
        if "still" in s: s["still"] = {"fit": "cover", "bg": "blur", **s["still"], "file": _abs(base, s["still"]["file"])}
        if "scene" in s: s["scene"] = {"query": "", "start": 0, **s["scene"], "html": _abs(base, s["scene"]["html"])}
    return n
def effective(seg, top, key):
    return seg[key] if key in seg else top[key]
def cache_key(*, model, voice, style, spoken, takes, target_f0, temperature, seed, transport, trim, loudnorm):
    return hashlib.sha1(json.dumps([model, voice, style, spoken, takes, target_f0, temperature, seed, transport,
                                    trim, loudnorm], ensure_ascii=False).encode()).hexdigest()[:16]
def layout_voice(items, durations, gap):
    out, a = [], 0.0
    for k, (it, d) in enumerate(zip(items, durations)):
        out.append({"a": a, "b": a + d, "pause": it["kind"] == "pause"}); a += d
        nxt = items[k + 1] if k + 1 < len(items) else None
        if it["kind"] == "say" and nxt and nxt["kind"] == "say": a += gap
    return out
def segment_duration(voice_len, secs, pre, post, fps):
    return math.ceil(round(max(secs or 0, voice_len + pre + post if voice_len else 0) * fps, 6)) / fps
def rec_audio(norm):
    import subprocess
    out = {}
    for name, path in norm["recs"].items():
        if not Path(path).exists():
            out[name] = None
            continue
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                            "-of", "csv=p=0", path], capture_output=True, text=True)
        out[name] = bool(r.stdout.strip())
    return out
def timeline(norm, durations, fps, has_audio=None):
    has_audio = has_audio or {}
    rows, t = [], 0.0
    for i, s in enumerate(norm["segments"]):
        its = s["say"]; ds = [it["secs"] if it["kind"] == "pause" else durations[(i, k)] for k, it in enumerate(its)]
        lay = layout_voice(its, ds, effective(s, norm, "gap")); pre = effective(s, norm, "pre")
        vl = lay[-1]["b"] if lay else 0.0
        d = segment_duration(vl, s.get("secs"), pre, effective(s, norm, "post"), fps)
        sents = [{"a": round(t + pre + x["a"], 4), "b": round(t + pre + x["b"], 4),
                  **({"pause": True} if x["pause"] else {})} for x in lay]
        kind = next(k for k in ("slide", "clip", "scene", "still") if k in s)
        sb = norm.get("slideBed")
        bed = (("none" if has_audio.get(s["clip"]) is False else "source") if kind == "clip"
               else ("slideBed" if sb and has_audio.get(sb["clip"]) is not False else "none"))
        rows.append({"i": i, "at": round(t, 4), "d": d, "sents": sents, "bed": bed}); t += d
    return rows
'''

STUB_MIX = r'''
"""Stand-in for mix.py, used by the build tests only while the real one is absent."""
import re, subprocess
def measure(src, start, dur, pad=3.0):
    o = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-ss", str(max(0, start - pad)), "-t", str(dur + 2 * pad),
                        "-i", str(src), "-vn", "-af", "ebur128", "-f", "null", "-"], capture_output=True, text=True).stderr
    m = re.findall(r"I:\s*(-?[\d.]+) LUFS", o)
    return float(m[-1]) if m and float(m[-1]) > -60 else None
def gains(level, duck, open, voice_lufs=-16, cap_db=15):
    if level is None: return 1.0, 1.0
    g = lambda db: min(10 ** (cap_db / 20), 10 ** ((voice_lufs - db - level) / 20))
    return g(duck), g(open)
def windows(sents_rel, pre, D):
    said = [s for s in sents_rel if not s["pause"]]
    if not said: return [(-1, D + 1)]
    w = []
    v0, v1 = pre + said[0]["a"], pre + said[-1]["b"]
    if v0 >= 1: w.append((-1, v0))
    if D - v1 >= 1: w.append((v1, D + 1))
    w += [(pre + s["a"], pre + s["b"]) for s in sents_rel if s["pause"]]
    return w
def gain_expr(lo, hi, windows, ramp=0.3):
    if not windows: return f"{lo:.4f}"
    w = "max(" * (len(windows) - 1) + ",".join(
        (f"clip(min((t-{a:.3f})/{ramp},({b:.3f}-t)/{ramp}),0,1)" + (")" if k else "")) for k, (a, b) in enumerate(windows))
    return f"'{lo:.4f}+({hi:.4f}-{lo:.4f})*pow({w},2)*(3-2*{w})':eval=frame"
def music_envelope(sents_abs, D, under=-14, open=-3, ramp=0.35, pre=0.15, post=0.25, hz=1000):
    import numpy as np
    t = np.arange(int(round(D * hz))) / hz; d = np.full(t.shape, 1e9)
    for a, b in sents_abs:
        d = np.minimum(d, np.maximum(0, np.maximum((a - pre) - t, t - (b + post))))
    k = np.minimum(1, d / ramp); lo, hi = 10 ** (under / 20), 10 ** (open / 20)
    return (lo + (hi - lo) * k * k * (3 - 2 * k)).astype("float32")
def music_filter(D, fade_out=2):
    f = min(fade_out, D / 2); fade = f",afade=t=out:st={D - f:.4f}:d={f:.4f}" if f > 0 else ""
    return (f"[m]atrim=0:{D:.4f}{fade}[m1];[m1][e]amultiply[me];[x][me]amix=inputs=2:normalize=0:duration=first,"
            "volume=-1.5dB,alimiter=limit=0.84:attack=2:release=60:level=disabled[out]")
'''

TTS_STUB = r'''
import json, math, os, struct, sys, time, wave
a = sys.argv[1:]
inp, out = a[0], a[1]
par = int(a[a.index("--parallel") + 1]) if "--parallel" in a else 3
voice = a[a.index("--voice") + 1]
text = open(inp, encoding="utf-8").read().strip()
log = os.environ["STUB_LOG"]
def ev(x):
    with open(log, "a") as f:
        f.write(json.dumps(x) + "\n")
ev({"open": par, "text": text, "voice": voice, "t": time.time()})
time.sleep(0.25)
n = int(48000 * (0.5 + 0.01 * len(text)))
with wave.open(out, "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(48000)
    w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 220 * i / 48000))) for i in range(n)))
ev({"open": -par, "text": text, "t": time.time()})
'''


def _import_build():
    stubs = Path(tempfile.mkdtemp(prefix="pv-stubs-"))
    sys.path.insert(0, str(SHARED))
    sys.path.insert(1, str(SCRIPTS))
    for name, src in (("storyboard", STUB_STORYBOARD), ("mix", STUB_MIX)):
        try:
            __import__(name)
            print(f"[{name}: real]")
        except ImportError:
            (stubs / f"{name}.py").write_text(textwrap.dedent(src), encoding="utf-8")
            sys.path.append(str(stubs))
            sys.modules.pop(name, None)
            __import__(name)
            print(f"[{name}: stand-in]")
    import build as b
    return b


try:
    build = _import_build()
    IMPORT_ERROR = None
except ImportError as e:  # tts.py or mix.py need something this python lacks
    build, IMPORT_ERROR = None, e


def ffrun(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def probe(path, entries, stream):
    return subprocess.run(["ffprobe", "-v", "error", "-select_streams", stream, "-show_entries", entries,
                           "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout.strip()


def tone_clip(path, secs=3, size="320x240", audio=True, fps=10):
    a = ["-f", "lavfi", "-i", f"sine=f=440:d={secs}:r=48000"] if audio else []
    ffrun("-f", "lavfi", "-i", f"testsrc=d={secs}:s={size}:r={fps}", *a, "-c:v", "libx264", "-pix_fmt", "yuv420p",
          *(["-c:a", "aac"] if audio else []), "-shortest" if audio else "-an", path)


def run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            build.main(argv)
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
    return code, out.getvalue(), err.getvalue()


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
class Pure(unittest.TestCase):
    def test_budget_formula(self):
        self.assertEqual(build.budget_kbit(24, 180), int(24 * 1048576 * 8 * 0.96 / 180 / 1000 - 128))
        self.assertEqual(build.budget_kbit(24, 180), 945)

    def test_draft_size_halves_each_side_even(self):
        self.assertEqual(build.video_size({"video": {"width": 1920, "height": 1080, "fps": 30}}, True), ((960, 540), 30))
        self.assertEqual(build.video_size({"video": {"width": 854, "height": 480, "fps": 25}}, True), ((426, 240), 25))
        self.assertEqual(build.video_size({"video": {"width": 854, "height": 480, "fps": 25}}, False), ((854, 480), 25))

    def test_bed_start_and_loop(self):
        start, looped = build.bed_start(60.0, 5.0, 0.5, 2)
        self.assertFalse(looped)
        self.assertAlmostEqual(start, (0.5 + 2 * 7.3) % (60 - 5 - 0.2))
        start, looped = build.bed_start(1.0, 2.0, 1.5, 0)
        self.assertTrue(looped)
        self.assertAlmostEqual(start, 0.5)

    def test_concat_line_escapes_quotes(self):
        self.assertEqual(build.concat_line("/tmp/editor's/p.mov"), "file '/tmp/editor'\\''s/p.mov'\n")

    def test_auto_frame_is_phone_only_for_a_narrower_source(self):
        out = (1920, 1080)
        self.assertTrue(build.is_phone({}, (390, 844), out))
        self.assertTrue(build.is_phone({"frame": "auto"}, (1080, 1080), out))
        self.assertFalse(build.is_phone({}, (3000, 1000), out))  # a panorama keeps its fit
        self.assertFalse(build.is_phone({}, (1280, 720), out))
        self.assertTrue(build.is_phone({"frame": "phone"}, (1280, 720), out))
        self.assertFalse(build.is_phone({"frame": "full"}, (390, 844), out))

    def test_find_with_sync_prints_one_from(self):
        norm = {"segments": [{"clip": "play", "find": "s.level === 3", "n": 1, "sync": 1},
                             {"clip": "play", "at": 4.0, "sync": 0, "lead": 0.5}]}
        rows = [{"at": 10.0, "sents": [{"a": 10.3, "b": 12.0}, {"a": 12.0, "b": 14.0, "pause": True}]},
                {"at": 20.0, "sents": [{"a": 20.3, "b": 22.0}]}]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            build.place_clips(norm, rows, {0: 9.0})
        lines = out.getvalue().splitlines()
        self.assertEqual(lines, ["segment 0: play from 6.7 s (s.level === 3 #1 at 9.0 s, pause 1 meets the moment 0.3 s in)",
                                 "segment 1: play from 3.2 s (at 4.0 s, sentence 0 meets the moment 0.5 s in)"])
        self.assertEqual([s["_from"] for s in norm["segments"]], [6.7, 3.2])  # 9.0 - (12.0 - 10.0) - 0.3; 4.0 - 0.3 - 0.5

    def test_clean_tmp_keeps_a_live_pid_and_drops_a_dead_or_unreadable_one(self):
        d = Path(tempfile.mkdtemp(prefix="pv-tmp-"))
        self.addCleanup(shutil.rmtree, d, True)
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        live = [d / f"k1.{os.getpid()}.tmp.wav", d / f"k1.{os.getpid()}.tmp.txt"]
        gone = [d / f"k2.{dead.pid}.tmp.wav", d / f"k2.{dead.pid}.tmp.txt", d / "k3.tmp.wav",
                d / "k4.999999999999999999999.tmp.wav", d / "k5.².tmp.wav"]  # too big for a pid; a digit, not ASCII
        for f in live + gone:
            f.write_bytes(b"")
        build.clean_tmp(d)
        self.assertTrue(all(f.exists() for f in live))
        self.assertFalse(any(f.exists() for f in gone))

    def test_claim_prev_reserves_each_name_once(self):
        d = Path(tempfile.mkdtemp(prefix="pv-prev-"))
        self.addCleanup(shutil.rmtree, d, True)
        (d / "k.prev.wav").write_bytes(b"take one")
        # two redo claiming at once: the first name is created on the claim, so the second gets the next one
        first, second = build.claim_prev(d, "k"), build.claim_prev(d, "k")
        self.assertEqual((first.name, second.name), ("k.prev.2.wav", "k.prev.3.wav"))
        self.assertTrue(first.exists() and second.exists())
        self.assertEqual((d / "k.prev.wav").read_bytes(), b"take one")

    def test_find_items(self):
        data = {"segments": [{"slide": {}, "say": "Hello there."},
                             {"clip": "a", "say": ["Hello there.", {"text": "Other"}, {"pause": 1}]}]}
        self.assertEqual(build.find_items(data, "Hello"), [(0, 0, "Hello there."), (1, 0, "Hello there.")])
        self.assertEqual(build.find_items(data, None, (1, 1)), [(1, 1, "Other")])


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
class Pieces(unittest.TestCase):
    FPS, SIZE = 10, (320, 240)

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="pv-pieces-"))
        cls.tone = cls.tmp / "tone.mp4"
        tone_clip(cls.tone)
        cls.silent = cls.tmp / "silent.mp4"
        tone_clip(cls.silent, audio=False)
        cls.png = cls.tmp / "still.png"
        ffrun("-f", "lavfi", "-i", "color=c=blue:s=640x360", "-frames:v", "1", cls.png)
        cls.voice = cls.tmp / "voice.wav"
        ffrun("-f", "lavfi", "-i", "sine=f=300:d=1.2:r=48000", "-ac", "1", cls.voice)
        cls.bed = cls.tmp / "bed.wav"
        ffrun("-f", "lavfi", "-i", "sine=f=500:d=1:r=48000", "-ac", "2", cls.bed)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def piece(self, name, **kw):
        base = dict(fps=self.FPS, size=self.SIZE)
        base.update(kw)
        return build.make_piece(self.tmp / f"{name}.mov", **base)

    def assert_piece(self, path, D):
        frames = int(probe(path, "stream=nb_frames", "v:0"))
        self.assertEqual(frames, round(D * self.FPS))
        pv, pa = float(probe(path, "stream=duration", "v:0")), float(probe(path, "stream=duration", "a:0"))
        self.assertLess(abs(pv - pa), 0.001, f"sound {pa} vs picture {pv}")
        self.assertEqual(probe(path, "stream=codec_name", "a:0"), "pcm_s16le")
        self.assertEqual(probe(path, "stream=sample_rate,channels", "a:0"), "48000,2")

    def test_clip_with_tone_ducked(self):
        p, vo, src = self.piece("clip", D=2.0, kind="clip", picture=self.tone, start=0.5, voice=self.voice, pre=0.3,
                                source="own", gain="0.1", vfade=0.25)
        self.assert_piece(p, 2.0)
        for w in (vo, src):
            with wave.open(str(w)) as f:
                self.assertAlmostEqual(f.getnframes() / f.getframerate(), 2.0, places=3)

    def test_png_and_silent_clip(self):
        p, _, _ = self.piece("still", D=1.5, kind="still", picture=self.png, voice=self.voice, fit="contain")
        self.assert_piece(p, 1.5)
        p, _, _ = self.piece("silent", D=1.0, kind="clip", picture=self.silent, phone=True)
        self.assert_piece(p, 1.0)

    def test_one_frame_piece_with_clamped_fades(self):
        p, _, _ = self.piece("one", D=1 / self.FPS, kind="clip", picture=self.tone, source="own", vfade=0.25)
        self.assert_piece(p, 1 / self.FPS)

    def test_sheet_of_a_one_frame_video(self):
        p, _, _ = self.piece("sheet1", D=1 / self.FPS, kind="clip", picture=self.tone)
        work = self.tmp / "sheet"
        work.mkdir(exist_ok=True)
        build.sheet(p, self.tmp / "one.sheet.jpg", 1 / self.FPS, work, self.FPS)
        self.assertEqual(probe(self.tmp / "one.sheet.jpg", "stream=width,height", "v:0"), f"{4 * 480},{3 * 360}")

    def test_failed_transcription_is_reported(self):
        p, _, _ = self.piece("said", D=1.0, kind="clip", picture=self.tone, source="own")
        stem = self.tmp / "said"
        real = subprocess.run

        def fake(cmd, *a, **kw):
            if any("transcribe.py" in str(c) for c in cmd):
                return subprocess.CompletedProcess(cmd, 1, "", "no credentials")
            return real(cmd, *a, **kw)

        rows = [{"i": 0, "at": 0.0, "d": 1.0, "sents": [{"a": 0.1, "b": 0.8}]}]
        err = io.StringIO()
        with mock.patch.object(build.subprocess, "run", fake), contextlib.redirect_stderr(err):
            ok = build.transcribe(p, rows, {"language": "en-US"}, self.tmp, stem)
        self.assertFalse(ok)
        self.assertIn("no credentials", err.getvalue())
        self.assertIn("transcription failed", Path(f"{stem}.said.txt").read_text())

    def test_panorama_contain_keeps_the_whole_image(self):
        pano = self.tmp / "pano.png"
        # red edges 100 px wide on a 3000x1000 blue image: both edges must survive "contain"
        ffrun("-f", "lavfi", "-i", "color=c=blue:s=3000x1000", "-vf",
              "drawbox=x=0:y=0:w=100:h=1000:c=red:t=fill,drawbox=x=2900:y=0:w=100:h=1000:c=red:t=fill",
              "-frames:v", "1", pano)
        phone = build.is_phone({}, (3000, 1000), self.SIZE)
        p, _, _ = self.piece("pano", D=0.5, kind="still", picture=pano, fit="contain", bg="paper", phone=phone)
        png = self.tmp / "pano_out.png"
        ffrun("-i", p, "-frames:v", "1", png)
        for x in (2, 317):
            px = subprocess.run(["ffmpeg", "-v", "error", "-i", str(png), "-vf", f"crop=1:1:{x}:120", "-f", "rawvideo",
                                 "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
            self.assertGreater(px[0], 150, f"edge at x={x} is not red: {list(px)}")
            self.assertLess(px[2], 100)

    def color(self, video, t):
        b = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(video), "-frames:v", "1", "-vf",
                            "scale=1:1:flags=area", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
        return b.hex()

    def test_full_range_recording_between_slides_keeps_colours(self):
        """A yuvj420p (full range) recording, as a CDP screencast gives, must not darken the pieces after it."""
        work = self.tmp / "range"
        work.mkdir(exist_ok=True)
        slide, rec = work / "slide.png", work / "rec.mp4"
        ffrun("-f", "lavfi", "-i", "color=c=0xf7f6f2:s=320x240", "-frames:v", "1", slide)
        ffrun("-f", "lavfi", "-i", "color=c=0x404040:s=320x240:d=2:r=10", "-f", "lavfi", "-i", "sine=d=2:r=48000",
              "-vf", "scale=out_range=pc,format=yuvj420p", "-c:v", "libx264", "-color_range", "pc", "-c:a", "aac",
              "-shortest", rec)
        self.assertEqual(probe(rec, "stream=pix_fmt", "v:0"), "yuvj420p")
        kw = dict(fps=self.FPS, size=self.SIZE, D=1.0)
        ps = [build.make_piece(work / "p0.mov", kind="slide", picture=slide, **kw),
              build.make_piece(work / "p1.mov", kind="clip", picture=rec, source="own", **kw),
              build.make_piece(work / "p2.mov", kind="slide", picture=slide, **kw)]
        self.assertEqual({probe(p, "stream=pix_fmt", "v:0") for p, _, _ in ps}, {"yuv420p"})
        cat = build.concat_pieces(ps, work, work / "o")
        for draft in (True, False):
            out = work / f"o{int(draft)}.mp4"
            build.encode(cat, out, 3.0, 24, draft, work)
            self.assertEqual([self.color(out, t) for t in (0.5, 1.5, 2.5)], ["f7f6f2", "404040", "f7f6f2"],
                             f"draft={draft}")
            build.sheet(out, work / f"o{int(draft)}.sheet.jpg", 3.0, work, self.FPS)  # the draft sheet failed here

    def managed(self, video, t=0.5):
        """What a colour-managed player shows: the centre 40x40 from the file's own tags to BT.709, as RGB.
        A JPEG carries no primaries: it is sRGB, read as the decoder gives it."""
        w, h = map(int, probe(video, "stream=width,height", "v:0").split(",")[:2])
        jpg = Path(video).suffix == ".jpg"
        to709 = "" if jpg else "colorspace=all=bt709:range=tv:format=yuv420p,scale=in_color_matrix=bt709:in_range=tv,"
        b = subprocess.run(["ffmpeg", "-v", "error", *([] if jpg else ["-ss", str(t)]), "-i", str(video),
                            "-frames:v", "1", "-vf",
                            f"crop=40:40:{w // 2 - 20}:{h // 2 - 20},{to709}scale=1:1:flags=area,format=rgb24",
                            "-f", "rawvideo", "-"], capture_output=True).stdout
        self.assertEqual(len(b), 3, f"no colour-managed reading of {video}")
        return list(b)

    def assert_close(self, got, want, what, tol=3):
        self.assertTrue(all(abs(g - w) <= tol for g, w in zip(got, want)),
                        f"{what}: {bytes(got).hex()} vs {bytes(want).hex()}")

    def test_colour_spaces_are_converted_not_relabelled(self):
        """A saturated BT.709 clip (tagged or untagged HD) and a full-range BT.601 one keep their colour through
        a colour-managed player; relabelling BT.709 as SMPTE 170M turned bf3e7e into b8457c."""
        work = self.tmp / "cs"
        work.mkdir(exist_ok=True)
        tags = "setparams=colorspace={0}:color_primaries={0}:color_trc={0}:range={1}"
        srcs = {
            "b709": ("0xbf3e7e", "1280x720",
                     "out_color_matrix=bt709:out_range=tv,format=yuv420p," + tags.format("bt709", "tv")),
            "u709": ("0xbf3e7e", "1280x720", "out_color_matrix=bt709:out_range=tv,format=yuv420p"),
            "f601": ("0x2f8fd0", "320x240",
                     "out_color_matrix=bt601:out_range=pc,format=yuvj420p," + tags.format("smpte170m", "pc")),
        }
        kw = dict(fps=self.FPS, size=self.SIZE, D=1.0)
        pieces = []
        for name, (c, s, vf) in srcs.items():
            src = work / f"{name}.mp4"
            ffrun("-f", "lavfi", "-i", f"color=c={c}:s={s}:d=1:r=10", "-vf", f"scale={vf}", "-c:v", "libx264",
                  "-crf", "10", src)
            want = self.managed(work / "b709.mp4") if name == "u709" else self.managed(src)
            if name != "f601":
                self.assert_close(want, [0xbf, 0x3e, 0x7e], f"{name} source")
            piece = build.make_piece(work / f"{name}.mov", kind="clip", picture=src, **kw)
            self.assert_close(self.managed(piece[0]), want, f"{name} piece")
            pieces.append((piece, want))
        # a scene as render_scene.cjs writes it: RGB frames to yuv420p with ffmpeg's defaults, untagged, at HD
        png, scene = work / "scene.png", work / "scene.mp4"
        ffrun("-f", "lavfi", "-i", "color=c=0xbf3e7e:s=1280x720", "-frames:v", "1", png)
        ffrun("-loop", "1", "-framerate", "10", "-i", png, "-frames:v", "10", "-c:v", "libx264", "-crf", "10",
              "-pix_fmt", "yuv420p", scene)
        piece = build.make_piece(work / "scene.mov", kind="scene", picture=scene, **kw)
        self.assert_close(self.managed(piece[0]), [0xbf, 0x3e, 0x7e], "scene piece")
        # recordings as record_source.cjs encodes them (cdp: full-range JPEG frames; playwright: a VP8 webm): only
        # the matrix gets a tag, the content is sRGB; a BT.601 gamut guess turned bf3e7e into c43e7f
        jpg, webm = work / "cdp.jpg", work / "pw.webm"
        ffrun("-f", "lavfi", "-i", "color=c=0xbf3e7e:s=1280x720", "-frames:v", "1", "-q:v", "2", jpg)
        recs = {"cdp": ["-loop", "1", "-framerate", "10", "-t", "1", "-i", jpg, "-vf",
                        "scale=trunc(iw/2)*2:trunc(ih/2)*2:in_range=pc:out_range=tv,fps=10,format=yuv420p"]}
        encoders = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
        if " libvpx " in encoders:
            ffrun("-f", "lavfi", "-i", "color=c=0xbf3e7e:s=1280x720:d=1:r=25", "-c:v", "libvpx", "-b:v", "2M", webm)
            recs["playwright"] = ["-i", webm, "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2:out_range=tv,"
                                  "fps=10:start_time=0,tpad=stop_mode=clone:stop_duration=1,format=yuv420p", "-t", "1"]
        for name, args in recs.items():
            rec = work / f"{name}.mp4"
            ffrun(*args, "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", "-color_range", "tv", rec)
            piece = build.make_piece(work / f"{name}.mov", kind="clip", picture=rec, **kw)
            self.assert_close(self.managed(piece[0]), [0xbf, 0x3e, 0x7e], f"{name} recording piece")
        cat = build.concat_pieces([p for p, _ in pieces], work, work / "o")
        out = work / "o.mp4"
        build.encode(cat, out, 3.0, 24, False, work)
        self.assertEqual(probe(out, "stream=color_range,color_space,color_transfer,color_primaries", "v:0"),
                         "tv,bt709,bt709,bt709")
        for k, (_, want) in enumerate(pieces):
            self.assert_close(self.managed(out, k + 0.5), want, f"{list(srcs)[k]} in the encoded file")
        build.sheet(out, work / "o.sheet.jpg", 3.0, work, self.FPS)
        self.assert_close(self.managed(work / "sheet_00.jpg"), pieces[0][1], "b709 in the contact sheet", tol=6)

    def test_short_bed_loops(self):
        start, looped = build.bed_start(1.0, 2.5, 0, 0)
        self.assertTrue(looped)
        p, _, src = self.piece("bed", D=2.5, kind="still", picture=self.png, source=self.bed, source_start=start,
                               loop_source=True, gain="1")
        self.assert_piece(p, 2.5)
        # the looped bed is heard to the end, not padded with silence after its first second
        r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-ss", "1.6", "-i", str(src), "-af", "volumedetect",
                            "-f", "null", "-"], capture_output=True, text=True).stderr
        self.assertNotIn("mean_volume: -91", r)
        self.assertGreater(float(r.split("mean_volume: ")[1].split(" ")[0]), -40)

    def test_concat_duration_is_the_sum(self):
        ps = [self.piece(f"c{k}", D=d, kind="clip", picture=self.tone, source="own") for k, d in enumerate((0.7, 1.3))]
        work = self.tmp / "editor's cat"  # a quote in the folder name must survive the concat manifest
        work.mkdir(exist_ok=True)
        ps = [tuple(Path(shutil.copy(x, work / x.name)) for x in p) for p in ps]
        cat = build.concat_pieces(ps, work, self.tmp / "catout")
        self.assertAlmostEqual(float(probe(cat, "stream=duration", "v:0")), 2.0, delta=0.002)
        with wave.open(str(self.tmp / "catout.voice.wav")) as f:
            self.assertAlmostEqual(f.getnframes() / f.getframerate(), 2.0, places=3)


def write_board(d, data, indent=1):
    p = Path(d) / "sb.json"
    p.write_text(json.dumps(data, indent=indent) + "\n", encoding="utf-8")
    return p


class TTSStubbed(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pv-build-"))
        stub = self.tmp / "tts_stub.py"
        stub.write_text(TTS_STUB, encoding="utf-8")
        self.log = self.tmp / "tts.log"
        self.env = {"PITCH_VIDEO_TTS_CMD": f"{sys.executable} {stub}", "STUB_LOG": str(self.log)}
        self.saved = {k: os.environ.get(k) for k in [*self.env, "GEMINI_API_KEY"]}
        os.environ.update(self.env)
        os.environ.pop("GEMINI_API_KEY", None)

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def events(self):
        if not self.log.exists():
            return []
        return [json.loads(x) for x in self.log.read_text().splitlines()]

    def calls(self):
        return [e for e in self.events() if e["open"] > 0]


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
class Voice(TTSStubbed):
    def test_scheduler_at_most_three_open_and_one_call_per_line(self):
        long = [f"This is the long line number {k}, long enough to get one single take." for k in range(6)]
        short = ["Short one.", "Short two."]
        segs = [{"slide": {"layout": "title", "title": "T"}, "say": long[:3] + [long[0]]},
                {"slide": {"layout": "title", "title": "U"}, "say": long[3:] + short}]
        sb = write_board(self.tmp, {"segments": segs, "video": {"width": 320, "height": 240, "fps": 10}})
        code, out, err = run_main(["voice", str(sb)])
        self.assertEqual(code, 0, err)
        open_now, worst, first_multi, last_single_end = 0, 0, None, 0
        for e in self.events():
            open_now += e["open"]
            worst = max(worst, open_now)
        self.assertLessEqual(worst, 3)
        self.assertEqual(len(self.calls()), 8)  # long[0] twice → one call
        self.assertEqual(sum(1 for c in self.calls() if c["text"] == long[0]), 1)
        evs = self.events()
        singles_end = max(e["t"] for e in evs if e["open"] == -1)
        multi_start = min(e["t"] for e in evs if e["open"] == 3)
        self.assertLessEqual(singles_end, multi_start)
        self.assertTrue((self.tmp / "sb.voice.wav").exists())
        self.assertFalse(list((self.tmp / "tts").glob("*.tmp.*")))

    def test_redo_fix_keeps_indentation(self):
        segs = [{"slide": {"layout": "title", "title": "T"}, "say": ["The first sentence here.", "Another one."]}]
        sb = write_board(self.tmp, {"segments": segs}, indent=4)
        code, out, err = run_main(["voice", str(sb)])
        self.assertEqual(code, 0, err)
        self.assertIn("segment 0: slide · voice Charon · model gemini-3.8-flash-tts", out)
        before = {f.name for f in (self.tmp / "tts").glob("*.wav")}
        self.log.unlink()
        code, out, err = run_main(["redo", str(sb), "--say", "first sentence", "--fix", "The furst sentence here."])
        self.assertEqual(code, 0, err)
        prev = list((self.tmp / "tts").glob("*.prev.wav"))
        self.assertEqual(len(prev), 1)  # the old take, under the key it had before the fix
        self.assertIn(prev[0].name.replace(".prev.wav", ".wav"), before)
        self.assertFalse((self.tmp / "tts" / prev[0].name.replace(".prev.wav", ".wav")).exists())
        text = sb.read_text()
        self.assertIn('\n    "segments"', text)
        self.assertEqual(json.loads(text)["segments"][0]["say"][0],
                         {"text": "The first sentence here.", "tts": "The furst sentence here."})
        self.assertEqual([c["text"] for c in self.calls()], ["The furst sentence here."])
        self.assertFalse((self.tmp / "sb.manifest.json").exists())  # redo writes no manifest; the next build does

    def test_redo_two_matches_lists_at(self):
        segs = [{"slide": {"layout": "title", "title": "T"}, "say": "Same line again."},
                {"slide": {"layout": "title", "title": "U"}, "voice": "Kore", "say": ["Same line again."]}]
        sb = write_board(self.tmp, {"segments": segs})
        code, out, err = run_main(["redo", str(sb), "--say", "Same line"])
        self.assertEqual(code, 2)
        self.assertIn("--at 0:0  Charon  Same line again.", err)
        self.assertIn("--at 1:0  Kore  Same line again.", err)
        self.assertEqual(self.calls(), [])

    def test_redo_all_regenerates_every_distinct_key(self):
        segs = [{"slide": {"layout": "title", "title": "T"}, "say": "Same line again, a longer sentence for one take."},
                {"slide": {"layout": "title", "title": "U"}, "voice": "Kore",
                 "say": ["Same line again, a longer sentence for one take."]},
                {"slide": {"layout": "title", "title": "V"}, "say": "Same line again, a longer sentence for one take."}]
        sb = write_board(self.tmp, {"segments": segs})
        self.assertEqual(run_main(["voice", str(sb)])[0], 0)
        self.assertEqual(len(self.calls()), 2)
        code, out, err = run_main(["redo", str(sb), "--say", "Same line", "--all"])
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(c["voice"] for c in self.calls()), ["Charon", "Charon", "Kore", "Kore"])
        self.assertEqual(len(list((self.tmp / "tts").glob("*.prev.wav"))), 2)

    def test_second_redo_keeps_both_old_takes(self):
        segs = [{"slide": {"layout": "title", "title": "T"}, "say": "The approved line, said once more."}]
        sb = write_board(self.tmp, {"segments": segs})
        self.assertEqual(run_main(["voice", str(sb)])[0], 0)
        tts = self.tmp / "tts"
        (key,) = [f.name[:-4] for f in tts.glob("*.wav")]
        code, out, err = run_main(["redo", str(sb), "--say", "approved line"])
        self.assertEqual(code, 0, err)
        (tts / f"{key}.prev.wav").write_bytes(b"take one")
        code, out, err = run_main(["redo", str(sb), "--say", "approved line"])
        self.assertEqual(code, 0, err)
        self.assertEqual((tts / f"{key}.prev.wav").read_bytes(), b"take one")  # never overwritten
        self.assertTrue((tts / f"{key}.prev.2.wav").exists())
        self.assertIn(f"{key}.prev.2.wav", out)  # the path is printed, as for the first one
        self.assertTrue((tts / f"{key}.wav").exists())

    def test_second_run_on_the_same_board_stops_while_the_first_holds_the_lock(self):
        segs = [{"slide": {"layout": "title", "title": "T"}, "say": "One line."}]
        sb = write_board(self.tmp, {"segments": segs})
        work = self.tmp / "sb_work"
        work.mkdir()
        (work / "theirs.txt").write_text("the other run's piece")
        with open(self.tmp / "sb_work.lock", "a") as f:
            build.fcntl.flock(f, build.fcntl.LOCK_EX | build.fcntl.LOCK_NB)
            for cmd in ("voice", "draft", "build"):
                code, out, err = run_main([cmd, str(sb)])
                self.assertEqual(code, 2, cmd)
                self.assertIn(f"another build.py writes {self.tmp.resolve() / 'sb'}.*", err)
            self.assertTrue((work / "theirs.txt").exists())  # the other run's work dir is untouched
            self.assertEqual(self.calls(), [])
        code, out, err = run_main(["voice", str(sb)])  # the lock is free again
        self.assertEqual(code, 0, err)

    def test_redo_stops_while_a_build_holds_the_lock(self):
        segs = [{"slide": {"layout": "title", "title": "T"}, "say": "One approved line."}]
        sb = write_board(self.tmp, {"segments": segs})
        self.assertEqual(run_main(["voice", str(sb)])[0], 0)
        takes = sorted(f.name for f in (self.tmp / "tts").glob("*.wav"))
        self.log.unlink()
        with open(self.tmp / "sb_work.lock", "a") as f:
            build.fcntl.flock(f, build.fcntl.LOCK_EX | build.fcntl.LOCK_NB)
            code, out, err = run_main(["redo", str(sb), "--say", "approved line", "--fix", "One approoved line."])
        self.assertEqual(code, 2)
        self.assertIn(f"another build.py writes {self.tmp.resolve() / 'sb'}.*", err)
        self.assertEqual(sorted(f.name for f in (self.tmp / "tts").glob("*.wav")), takes)  # no take moved
        self.assertNotIn('"tts"', sb.read_text())  # the storyboard is not rewritten either
        self.assertEqual(self.calls(), [])

    def test_two_boards_in_one_folder_never_write_takes_at_once(self):
        segs = [{"slide": {"layout": "title", "title": "T"}, "say": "One shared line."}]
        write_board(self.tmp, {"out": "a.mp4", "segments": segs})
        other = self.tmp / "other.json"
        other.write_text(json.dumps({"out": "b.mp4", "segments": segs}, indent=1) + "\n", encoding="utf-8")
        tts = self.tmp.resolve() / "tts"
        with build.work_lock(self.tmp.resolve() / "a"), build.tts_lock(tts):  # a.mp4's run is voicing now
            for cmd in ("voice", "draft", "build"):
                code, out, err = run_main([cmd, str(other)])
                self.assertEqual(code, 2, cmd)
                self.assertIn(f"another build.py writes takes in {tts}", err)
            code, out, err = run_main(["redo", str(other), "--say", "shared line", "--fix", "One shaired line."])
            self.assertEqual(code, 2)
            self.assertIn(f"another build.py writes takes in {tts}", err)
            self.assertNotIn('"tts"', other.read_text())  # stopped before the storyboard is rewritten
            self.assertFalse((self.tmp / "b_work").exists())
            self.assertEqual(self.calls(), [])
        code, out, err = run_main(["voice", str(other)])  # both locks are free again
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.calls()), 1)

    def test_lock_files_left_by_an_ended_run_do_not_block(self):
        segs = [{"slide": {"layout": "title", "title": "T"}, "say": "One line."}]
        sb = write_board(self.tmp, {"segments": segs})
        (self.tmp / "tts").mkdir()
        hold = ("import fcntl, sys\nfs = [open(p, 'a') for p in sys.argv[1:]]\n"
                "for f in fs: fcntl.flock(f, fcntl.LOCK_EX)")
        locks = [self.tmp / "sb_work.lock", self.tmp / "tts" / ".lock"]
        subprocess.run([sys.executable, "-c", hold, *map(str, locks)], check=True)  # it locked both, then ended
        code, out, err = run_main(["voice", str(sb)])
        self.assertEqual(code, 0, err)
        self.assertTrue(all(f.exists() for f in locks))  # the files stay; the lock ended with the process

    def test_lock_files_do_not_change_a_scene_hash(self):
        (self.tmp / "scene.html").write_text("<html></html>")
        sc = {"html": str(self.tmp / "scene.html")}
        before = build.scene_hash(sc, 2.0, (320, 240), 30)
        (self.tmp / ".lock").touch()
        (self.tmp / "sb_work.lock").touch()
        self.assertEqual(build.scene_hash(sc, 2.0, (320, 240), 30), before)


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_NODE, "node missing")
class Find(unittest.TestCase):
    def test_find_nth_rising_edge(self):
        tmp = Path(tempfile.mkdtemp(prefix="pv-find-"))
        try:
            log = [{"t": t / 2, "s": {"level": lv}} for t, lv in enumerate([1, 1, 2, 2, 1, 2, 3])]
            (tmp / "play.json").write_text(json.dumps({"log": log}))
            norm = {"recs": {"play": str(tmp / "play.mp4")},
                    "segments": [{"clip": "play", "find": "s.level === 2", "n": 2},
                                 {"clip": "play", "find": "s.level === 2 && p.level === 1"},
                                 {"still": {"file": "x"}}]}
            self.assertEqual(build.resolve_finds(norm), {0: 2.5, 1: 1.0})
            norm["segments"][0]["find"] = "s.nope.deeper"
            with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as cm:
                build.resolve_finds(norm)
            self.assertEqual(cm.exception.code, 2)
            self.assertIn("segment 0", err.getvalue())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def manifest_board():
    """One segment of each kind: a custom id, a tts fix, captions, a pause covered by a note, music with from
    under the title only (music where a segment asks for it)."""
    return {"recs": {"play": "rec/play.mp4"}, "slideBed": {"clip": "play"}, "music": {"file": "m.wav", "from": 3},
            "segments": [
                {"id": "intro", "slide": {"layout": "title", "title": "T"}, "music": True,
                 "say": ["One.", {"pause": 1}, {"text": "Two shown", "tts": "Two spoken"}],
                 "caps": ["Cap A", None, "Cap C"]},
                {"still": {"file": "pic.png"}, "say": ["A still line.", {"pause": 1.0}],
                 "notes": [{"at": 1.0, "d": 2, "text": "Note A"}]},
                {"clip": "play", "say": ["Clip line.", {"pause": 1.0}], "caps": [None, "Over the pause"]},
                {"scene": {"html": "scenes/a.html"}, "say": "Scene line."}]}


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
class TakeKeyAndIndex(TTSStubbed):
    """A precomposed ѝ and и + U+0300 are one sound and one key; every new take adds a line to tts/index.jsonl."""

    PRECOMPOSED = "\u0429\u0435 \u0433\u043e \u0432\u045d\u0434\u044f \u0443\u0442\u0440\u0435."
    COMBINING = "\u0429\u0435 \u0433\u043e \u0432\u0438\u0300\u0434\u044f \u0443\u0442\u0440\u0435."

    def norm(self, segs):
        sb = write_board(self.tmp, {"segments": segs, "language": "bg-BG"})
        return build.storyboard.normalize(json.loads(sb.read_text()), sb)

    def test_precomposed_and_combining_share_one_key(self):
        norm = self.norm([{"id": "a", "slide": {"layout": "title", "title": "T"}, "say": self.PRECOMPOSED},
                          {"id": "b", "slide": {"layout": "title", "title": "U"}, "say": self.COMBINING}])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            jobs, where = build.line_jobs(norm, "vertex")
        self.assertEqual(where[(0, 0)], where[(1, 0)])
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[where[(0, 0)]]["said"], self.COMBINING)
        self.assertNotIn("precomposed grave", out.getvalue())  # the keys only; run_tts logs the sent line

    def test_take_count_boundary_shares_one_key(self):
        short = sys.modules["tts"].SHORT_CHARS  # build.py imported tts from the shared scripts
        pre = "\u0432\u045d " + "a" * (short - 3)
        comb = "\u0432\u0438\u0300 " + "a" * (short - 3)
        self.assertEqual((len(pre), len(comb)), (short, short + 1))
        norm = self.norm([{"slide": {"layout": "title", "title": "T"}, "say": pre},
                          {"slide": {"layout": "title", "title": "U"}, "say": comb}])
        with contextlib.redirect_stdout(io.StringIO()):
            jobs, where = build.line_jobs(norm, "vertex")
        self.assertEqual(where[(0, 0)], where[(1, 0)])
        self.assertEqual(jobs[where[(0, 0)]]["takes"], 1)

    def test_short_i_keeps_its_own_key(self):
        norm = self.norm([{"slide": {"layout": "title", "title": "T"}, "say": "\u043c\u043e\u0439"},
                          {"slide": {"layout": "title", "title": "U"}, "say": "\u043c\u043e\u0438\u0306"}])
        with contextlib.redirect_stdout(io.StringIO()):
            _, where = build.line_jobs(norm, "vertex")
        self.assertNotEqual(where[(0, 0)], where[(1, 0)])

    def index_rows(self):
        return [json.loads(x) for x in (self.tmp / "tts" / "index.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_new_take_appends_one_index_line(self):
        norm = self.norm([{"id": "intro", "slide": {"layout": "title", "title": "T"}, "say": self.PRECOMPOSED}])
        with contextlib.redirect_stdout(io.StringIO()):
            jobs, _ = build.line_jobs(norm, "vertex")
            job = next(iter(jobs.values()))
            tts_dir = self.tmp / "tts"
            tts_dir.mkdir()
            self.assertIsNone(build.run_tts(job, norm, tts_dir, 1, None))
        [row] = self.index_rows()
        self.assertEqual(row["key"], job["key"])
        self.assertEqual(row["segment"], "intro")
        self.assertEqual(row["said"], self.COMBINING)
        self.assertEqual(row["text"], self.PRECOMPOSED)
        self.assertEqual((row["voice"], row["model"]), (job["voice"], norm.get("model", build.MODEL)))
        self.assertEqual((row["seed"], row["temperature"], row["takes"]),
                         (build.SEED, build.TEMPERATURE, job["takes"]))
        secs = build.wav_secs(tts_dir / f"{job['key']}.wav")
        self.assertEqual(row["secs"], round(secs, 3))
        self.assertEqual(row["chars"], len(self.PRECOMPOSED))
        self.assertEqual(row["s_per_char"], round(secs / len(self.PRECOMPOSED), 4))
        self.assertRegex(row["time"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00$")
        self.assertEqual(self.calls()[0]["text"], self.COMBINING)  # build.py sends the text as sent (--prepared)

    def test_index_has_the_kept_seed_and_the_stripped_text(self):
        stub = self.tmp / "tts_stub_kept.py"
        stub.write_text(TTS_STUB + 'print(f"{out}: takes [seed 1: 80 Hz, seed 2: 120 Hz] kept seed 2 post=trim")\n',
                        encoding="utf-8")
        os.environ["PITCH_VIDEO_TTS_CMD"] = f"{sys.executable} {stub}"
        norm = self.norm([{"slide": {"layout": "title", "title": "T"}, "say": "  Hi there.  "}])
        with contextlib.redirect_stdout(io.StringIO()):
            jobs, _ = build.line_jobs(norm, "vertex")
            job = next(iter(jobs.values()))
            tts_dir = self.tmp / "tts"
            tts_dir.mkdir()
            self.assertIsNone(build.run_tts(job, norm, tts_dir, 1, None))
        [row] = self.index_rows()
        self.assertEqual(row["seed"], 2)
        self.assertEqual((row["said"], row["chars"]), ("Hi there.", 9))
        self.assertEqual(row["s_per_char"], round(build.wav_secs(tts_dir / f"{job['key']}.wav") / 9, 4))

    def test_interactions_index_has_null_seed_and_temperature(self):
        norm = self.norm([{"slide": {"layout": "title", "title": "T"}, "say": "One line here."},
                          {"slide": {"layout": "title", "title": "U"}, "say": "Another line."}])
        with contextlib.redirect_stdout(io.StringIO()):
            jobs, _ = build.line_jobs(norm, "interactions")
            tts_dir = self.tmp / "tts"
            tts_dir.mkdir()
            for job in jobs.values():
                self.assertIsNone(build.run_tts(job, norm, tts_dir, 1, "interactions"))
        rows = self.index_rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual([r["segment"] for r in rows], ["seg-0", "seg-1"])
        for r in rows:
            self.assertIsNone(r["seed"])
            self.assertIsNone(r["temperature"])


ONE_TAKE_STUB = r'''
import json, math, os, re, struct, sys, wave
a = sys.argv[1:]
inp, out = a[0], a[1]
takes = int(a[a.index("--takes") + 1]) if "--takes" in a else 0
text = open(inp, encoding="utf-8").read().strip()
with open(os.environ["STUB_LOG"], "a") as f:
    f.write(json.dumps({"open": 1, "text": text, "takes": takes}) + "\n")
mode, rate = os.environ.get("STUB_MODE", ""), 48000
def tone(secs):
    return [int(8000 * math.sin(2 * math.pi * 220 * i / rate)) for i in range(int(rate * secs))]
pcm = []
if mode != "empty":  # empty: a wav with no samples, the cut-off take of the lesson
    for k, s in enumerate(re.split(r"(?<=[.!?])\s+", text)):
        if k and mode != "glued":  # glued: no pause between the sentences
            pcm += [0] * int(rate * 0.45)
        pcm += tone(0.05 if mode == "short" and k == 2 else 0.06 * len(s))
with wave.open(out, "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
    w.writeframes(struct.pack(f"<{len(pcm)}h", *pcm))
'''

REAL_STORYBOARD = (build is not None
                   and Path(getattr(build.storyboard, "__file__", "")).resolve().parent == SCRIPTS.resolve())


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(REAL_STORYBOARD, "oneTake needs the real storyboard.py (its timeline takes the split times)")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
class OneTake(TTSStubbed):
    """oneTake: one request per segment, the take kept whole, split at its pauses into tts/<key>.split.json."""

    SAY = ["First sentence is here.", "The second one is a bit longer than that.", "Third."]

    def setUp(self):
        super().setUp()
        stub = self.tmp / "tts_onetake.py"
        stub.write_text(ONE_TAKE_STUB, encoding="utf-8")
        self.saved["STUB_MODE"] = os.environ.pop("STUB_MODE", None)
        os.environ["PITCH_VIDEO_TTS_CMD"] = f"{sys.executable} {stub}"
        keys = build.storyboard.SEGMENT_KEYS
        if "oneTake" not in keys:  # until the storyboard schema knows the key
            patch = mock.patch.object(build.storyboard, "SEGMENT_KEYS", set(keys) | {"oneTake"})
            patch.start()
            self.addCleanup(patch.stop)

    def board(self, more=(), **top):
        segs = [{"id": "intro", "oneTake": True, "slide": {"layout": "title", "title": "T"}, "say": list(self.SAY)},
                *more]
        return write_board(self.tmp, {"segments": segs, "video": {"width": 320, "height": 240, "fps": 10}, **top})

    def seg_key(self, sb):
        norm = build.storyboard.normalize(json.loads(sb.read_text()), sb)
        with contextlib.redirect_stdout(io.StringIO()):
            jobs, where = build.line_jobs(norm, "vertex")
        return jobs, where

    def joined(self, say=None):
        return " ".join(say or self.SAY)

    def test_one_request_one_key_for_the_segment(self):
        sb = self.board([{"id": "plain", "slide": {"layout": "title", "title": "U"}, "say": self.joined()}])
        jobs, where = self.seg_key(sb)
        self.assertEqual(len({where[(0, k)] for k in range(3)}), 1)
        key = where[(0, 0)]
        self.assertNotEqual(key, where[(1, 0)])  # the same text as one sentence is another request, another key
        self.assertEqual(jobs[key]["speak"], self.joined())
        self.assertEqual(jobs[key]["parts"], self.SAY)
        code, out, err = run_main(["voice", str(sb)])
        self.assertEqual(code, 0, err + out)
        self.assertEqual(sorted(c["text"] for c in self.calls()), [self.joined(), self.joined()])

    def test_take_kept_whole_and_split_feeds_the_timeline(self):
        sb = self.board()
        code, out, err = run_main(["voice", str(sb), "--keep"])
        self.assertEqual(code, 0, err + out)
        (key,) = set(self.seg_key(sb)[1].values())
        tts = self.tmp / "tts"
        self.assertEqual(sorted(f.name for f in tts.glob("*.wav")), [f"{key}.wav"])  # no wav per sentence
        take = tts / f"{key}.wav"
        split = json.loads((tts / f"{key}.split.json").read_text())
        self.assertEqual(split["sha1"], hashlib.sha1(take.read_bytes()).hexdigest())
        spans = [(x["a"], x["b"]) for x in split["sentences"]]
        self.assertEqual(len(spans), 3)
        self.assertEqual(spans[0][0], 0.0)
        self.assertAlmostEqual(spans[-1][1], build.wav_secs(take), places=3)
        for (a, b), want in zip(spans, [0.06 * len(x) for x in self.SAY], strict=True):
            self.assertAlmostEqual(b - a, want, delta=0.03)
        self.assertAlmostEqual(build.wav_secs(self.tmp / "sb_work" / "voice_00.wav"), build.wav_secs(take), places=2)
        row = json.loads((self.tmp / "sb.timeline.json").read_text())["segments"][0]
        self.assertEqual([s["text"] for s in row["sents"]], self.SAY)  # captions, .md, .srt stay per sentence
        for s, (a, b) in zip(row["sents"], spans, strict=True):
            self.assertAlmostEqual(s["a"], row["at"] + 0.3 + a, places=3)
            self.assertAlmostEqual(s["b"], row["at"] + 0.3 + b, places=3)
        self.assertIn("oneTake intro: 3 sentences at", out)

    def test_split_count_mismatch_stops_and_keeps_the_take(self):
        os.environ["STUB_MODE"] = "glued"
        sb = self.board()
        code, out, err = run_main(["voice", str(sb)])
        self.assertEqual(code, 1)
        (key,) = set(self.seg_key(sb)[1].values())
        self.assertIn("segment intro: oneTake split does not fit the text "
                      "(3 sentences need 2 pauses, the take has 0); "
                      f"the take stays at tts/{key}.wav; split the text or drop oneTake", err)
        self.assertTrue((self.tmp / "tts" / f"{key}.wav").exists())
        self.assertFalse((self.tmp / "tts" / f"{key}.split.json").exists())

    def test_split_guard_stops_on_a_sentence_too_short_for_its_text(self):
        os.environ["STUB_MODE"] = "short"
        code, out, err = run_main(["voice", str(self.board())])
        self.assertEqual(code, 1)
        self.assertIn("oneTake split does not fit the text (sentence 3: 0.0", err)
        self.assertIn("for 6 characters)", err)

    def test_empty_take_is_refused_not_cached(self):
        os.environ["STUB_MODE"] = "empty"
        code, out, err = run_main(["voice", str(self.board())])
        self.assertEqual(code, 1)
        self.assertIn("segment intro: the oneTake take is 0.00 s for 72 characters in 3 sentence(s)", err)
        self.assertIn("refused, not cached", err)
        self.assertEqual(list((self.tmp / "tts").glob("*.wav")), [])
        self.assertEqual(list((self.tmp / "tts").glob("*.tmp.*")), [])

    def test_redo_of_one_sentence_redoes_the_whole_segment(self):
        sb = self.board()
        self.assertEqual(run_main(["voice", str(sb)])[0], 0)
        (key,) = set(self.seg_key(sb)[1].values())
        self.log.unlink()
        code, out, err = run_main(["redo", str(sb), "--say", "second one"])
        self.assertEqual(code, 0, err + out)
        self.assertIn("segment intro is oneTake: redo voices the whole segment (3 sentences) in one request", out)
        self.assertEqual([c["text"] for c in self.calls()], [self.joined()])
        tts = self.tmp / "tts"
        self.assertTrue((tts / f"{key}.prev.wav").exists())
        split = json.loads((tts / f"{key}.split.json").read_text())
        self.assertEqual(split["sha1"], hashlib.sha1((tts / f"{key}.wav").read_bytes()).hexdigest())
        self.log.unlink()
        code, out, err = run_main(["redo", str(sb), "--at", "0:2", "--fix", "Thurd."])
        self.assertEqual(code, 0, err + out)
        self.assertEqual([c["text"] for c in self.calls()], [self.joined(self.SAY[:2] + ["Thurd."])])
        self.assertEqual(json.loads(sb.read_text())["segments"][0]["say"][2], {"text": "Third.", "tts": "Thurd."})
        (new_key,) = set(self.seg_key(sb)[1].values())
        self.assertNotEqual(new_key, key)
        self.assertTrue((tts / f"{new_key}.split.json").exists())

    def tone_take(self, path, tones):
        """A take of tones (seconds each) with a 0.45 s pause between two."""
        rate, pcm = 48000, []
        for k, secs in enumerate(tones):
            pcm += [0] * int(rate * 0.45) if k else []
            pcm += [int(8000 * math.sin(2 * math.pi * 220 * i / rate)) for i in range(int(rate * secs))]
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(struct.pack(f"<{len(pcm)}h", *pcm))

    def test_same_text_in_another_grouping_is_another_key(self):
        segs = [{"id": "a", "oneTake": True, "slide": {"layout": "title", "title": "T"},
                 "say": ["First. Second.", "Third."]},
                {"id": "b", "oneTake": True, "slide": {"layout": "title", "title": "U"},
                 "say": ["First.", "Second.", "Third."]}]
        jobs, where = self.seg_key(write_board(self.tmp, {"segments": segs}))
        self.assertNotEqual(where[(0, 0)], where[(1, 0)])  # one key, one grouping, one split
        self.assertEqual([len(jobs[where[(0, 0)]]["chars"]), len(jobs[where[(1, 0)]]["chars"])], [2, 3])

    def test_split_check_counts_the_text_as_sent(self):
        (self.tmp / "lex.json").write_text(json.dumps({"spoken": {"API": "application programming interface"}}))
        sb = write_board(self.tmp, {"lexicon": "lex.json", "segments": [
            {"id": "intro", "oneTake": True, "slide": {"layout": "title", "title": "T"},
             "say": ["API.", "This is a sentence."]}]})
        jobs, where = self.seg_key(sb)
        job = jobs[where[(0, 0)]]
        self.assertEqual(job["chars"], [len("application programming interface."), len("This is a sentence.")])
        tts = self.tmp / "tts"
        self.tone_take(tts / f"{job['key']}.wav", [0.06 * c for c in job["chars"]])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertIsNone(build.ensure_split(job, tts))
        self.assertEqual(len(json.loads((tts / f"{job['key']}.split.json").read_text())["sentences"]), 2)

    def test_cached_short_take_is_refused_not_split(self):
        jobs, where = self.seg_key(self.board())
        job = jobs[where[(0, 0)]]
        tts = self.tmp / "tts"
        self.tone_take(tts / f"{job['key']}.wav", [0.2])  # under the floor of 72 characters, never through run_tts
        why = build.ensure_split(job, tts)
        self.assertIn(f"the oneTake take is 0.20 s for 72 characters in 3 sentence(s), under 2.16 s: refused; "
                      f"tts/{job['key']}.wav is not used", why)
        self.assertFalse((tts / f"{job['key']}.split.json").exists())

    def test_takes_above_one_pick_the_best_whole_segment_take(self):
        sb = self.board(takes=3)
        jobs, where = self.seg_key(sb)
        self.assertEqual(jobs[where[(0, 0)]]["takes"], 3)
        code, out, err = run_main(["voice", str(sb)])
        self.assertEqual(code, 0, err + out)
        self.assertEqual([(c["text"], c["takes"]) for c in self.calls()], [(self.joined(), 3)])


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
class Manifest(unittest.TestCase):
    """manifest_doc() on the rows build_rows() makes; no TTS, no ffmpeg."""

    def setUp(self):
        import review_manifest
        self.rm = review_manifest
        self.tmp = Path(tempfile.mkdtemp(prefix="pv-manifest-")).resolve()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def doc(self, data, draft=False, argv=(), sb_name="sb.json", stem="out/pitch"):
        sb = self.tmp / sb_name
        norm = build.storyboard.normalize(data, sb)
        durations = {(i, k): 1.0 for i, seg in enumerate(norm["segments"])
                     for k, it in enumerate(seg["say"]) if it["kind"] == "say"}
        rows = build.build_rows(norm, durations, 30, {"play": True})
        doc = build.manifest_doc(norm, data, rows, self.tmp / stem, sb, (320, 240), 30, draft, argv)
        return doc, rows

    def test_names_that_read_as_absolute_or_as_an_option(self):
        for stem in ("~pitch", "C:demo"):
            with self.subTest(stem):
                doc, _ = self.doc(manifest_board(), stem=stem)
                self.assertEqual(self.rm.validate(doc), [])
                self.assertEqual(doc["video"], f"./{stem}.mp4")
                self.assertEqual(doc["stems"][0]["path"], f"./{stem}.voice.wav")
        doc, _ = self.doc(manifest_board(), sb_name="-pitch.json")
        self.assertEqual(doc["rebuild"]["commands"],
                         [f'{" ".join(build.rebuild_python())} "$S/build.py" build ./-pitch.json'])
        self.assertEqual(build.parse_args(["build", "./-pitch.json"]).storyboard, "./-pitch.json")

    @staticmethod
    def items(doc, track):
        return {x["id"]: x for t in doc["tracks"] if t["id"] == track for x in t["items"]}

    def test_valid_with_ids_paths_and_rebuild(self):
        doc, rows = self.doc(manifest_board(), argv=["--srt"])
        self.assertEqual(self.rm.validate(doc), [])
        self.assertEqual((doc["skill"], doc["video"], doc["draft"], doc["width"], doc["fps"]),
                         ("pitch-video", "pitch.mp4", False, 320, 30))
        self.assertEqual(doc["duration"], round(sum(r["d"] for r in rows), 3))
        self.assertRegex(doc["built_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z$")
        segs = self.items(doc, "segments")
        self.assertEqual(list(segs), ["intro", "seg-1", "seg-2", "seg-3"])
        self.assertEqual((segs["seg-2"]["a"], segs["seg-2"]["b"]), (round(rows[2]["at"], 3),
                                                                    round(rows[2]["at"] + rows[2]["d"], 3)))
        self.assertEqual(segs["seg-1"]["ref"], {"file": "../sb.json", "path": "segments[1]"})
        self.assertEqual(doc["inputs"], [{"role": "storyboard", "path": "../sb.json"},
                                         {"role": "recording", "path": "../rec/play.mp4"},
                                         {"role": "scene", "path": "../scenes/a.html"}])
        self.assertEqual(doc["rebuild"], {"cwd": "..", "env": {},
                                          "commands": [f'{" ".join(build.rebuild_python())} "$S/build.py" build sb.json --srt']})

    def test_narration_one_item_per_say_item_at_sents_times(self):
        doc, rows = self.doc(manifest_board())
        said = self.items(doc, "narration")
        self.assertEqual(list(said), ["intro.s0", "intro.s2", "seg-1.s0", "seg-2.s0", "seg-3.s0"])
        s2 = rows[0]["sents"][2]
        self.assertEqual((said["intro.s2"]["a"], said["intro.s2"]["b"]), (round(s2["a"], 3), round(s2["b"], 3)))
        self.assertEqual((said["intro.s2"]["text"], said["intro.s2"]["say"]), ("Two shown", "Two spoken"))
        self.assertNotIn("say", said["intro.s0"])
        self.assertEqual((said["intro.s2"]["parent"], said["intro.s2"]["voice"]), ("intro", "Charon"))
        self.assertEqual(said["intro.s2"]["ref"]["path"], "segments[0].say[2]")
        self.assertEqual(said["seg-3.s0"]["ref"]["path"], "segments[3].say")  # say is one string

    def test_captions_end_at_the_next_caption_or_the_segment_end_and_notes(self):
        doc, rows = self.doc(manifest_board())
        caps = self.items(doc, "captions")
        self.assertEqual(sorted(caps), ["intro.c0", "intro.c2", "seg-1.n0", "seg-2.c1"])
        s0 = rows[0]["sents"]
        self.assertEqual((caps["intro.c0"]["a"], caps["intro.c0"]["b"]), (round(s0[0]["a"], 3), round(s0[2]["a"], 3)))
        self.assertEqual(caps["intro.c2"]["b"], round(rows[0]["at"] + rows[0]["d"], 3))
        self.assertEqual(caps["intro.c2"]["ref"]["path"], "segments[0].caps[2]")
        self.assertEqual(caps["seg-2.c1"]["b"], round(rows[2]["at"] + rows[2]["d"], 3))
        note = rows[1]["notes"][0]
        self.assertEqual((caps["seg-1.n0"]["a"], caps["seg-1.n0"]["b"], caps["seg-1.n0"]["text"]),
                         (round(note["a"], 3), round(note["b"], 3), "Note A"))
        self.assertEqual(caps["seg-1.n0"]["ref"]["path"], "segments[1].notes[0]")
        self.assertEqual(rows[1]["sents"][1]["cap"], "Note A")  # the pause shows the note: no caption item of its own

    def test_music_source_and_stems(self):
        doc, rows = self.doc(manifest_board())
        music = self.items(doc, "music")
        self.assertEqual(list(music), ["music"])  # one run: the title
        music = music["music"]
        self.assertEqual((music["a"], music["b"], music["text"]), (0.0, round(rows[0]["d"], 3), "m.wav from 3 s"))
        self.assertEqual(music["ref"], {"file": "../sb.json", "path": "segments[0].music"})
        segs = self.items(doc, "segments")
        self.assertEqual([k for k, x in segs.items() if x.get("music")], ["intro"])
        src = self.items(doc, "source")
        self.assertEqual(list(src), ["intro.src", "seg-1.src", "seg-2.src", "seg-3.src"])
        self.assertEqual(doc["stems"], [{"track": "narration", "path": "pitch.voice.wav"},
                                        {"track": "source", "path": "pitch.source.wav"},
                                        {"track": "music", "path": "pitch.music.wav"}])

    def test_note_past_the_segment_end_gives_no_item(self):
        data = {"segments": [{"still": {"file": "pic.png"}, "secs": 3, "notes": [{"at": 4, "text": "Too late"}]}]}
        doc, rows = self.doc(data)
        self.assertEqual(rows[0]["d"], 3)
        self.assertEqual(self.rm.validate(doc), [])
        self.assertEqual(self.items(doc, "captions"), {})

    def test_without_music_or_bed_no_music_track_stem_or_source(self):
        data = manifest_board()
        del data["music"], data["slideBed"], data["segments"][0]["music"]
        doc, _ = self.doc(data, draft=True)
        self.assertEqual(self.rm.validate(doc), [])
        self.assertTrue(doc["draft"])
        self.assertIn("draft sb.json", doc["rebuild"]["commands"][0])
        self.assertNotIn("music", [t["id"] for t in doc["tracks"]])
        self.assertEqual([s["track"] for s in doc["stems"]], ["narration", "source"])
        self.assertEqual(list(self.items(doc, "source")), ["seg-2.src"])  # only the clip has its own sound


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
class FullBuild(TTSStubbed):
    def test_build_outputs_and_timelines(self):
        tone_clip(self.tmp / "tone.mp4", secs=6)
        tone_clip(self.tmp / "silent.mp4", secs=2, audio=False)
        ffrun("-f", "lavfi", "-i", "color=c=green:s=640x480", "-frames:v", "1", self.tmp / "pic.png")
        data = {"title": "Test pitch", "video": {"width": 320, "height": 240, "fps": 10}, "maxMB": 2,
                "recs": {"tone": "tone.mp4", "silent": "silent.mp4"},
                "segments": [
                    {"still": {"file": "pic.png", "fit": "contain"}, "say": "A still with one sentence over it."},
                    {"clip": "tone", "from": 1.0, "say": ["The clip talks.", {"pause": 1.0}, "And again."]},
                    {"clip": "silent", "secs": 0.8, "vfade": 0}]}
        sb = write_board(self.tmp, data)
        code, out, err = run_main(["voice", str(sb)])
        self.assertEqual(code, 0, err)
        voice_tl = json.loads((self.tmp / "sb.timeline.json").read_text())
        self.assertFalse((self.tmp / "sb.manifest.json").exists())
        (self.tmp / "sb.music.wav").write_bytes(b"from an earlier build")  # never listed: this board has no music
        code, out, err = run_main(["build", str(sb)])
        self.assertEqual(code, 0, err + out)
        tl = json.loads((self.tmp / "sb.timeline.json").read_text())
        import review_manifest
        man = review_manifest.load(self.tmp / "sb.manifest.json")
        self.assertEqual((man["video"], man["draft"], man["width"], man["height"]), ("sb.mp4", False, 320, 240))
        self.assertEqual([s["path"] for s in man["stems"]], ["sb.voice.wav", "sb.source.wav"])
        self.assertTrue(all((self.tmp / s["path"]).exists() for s in man["stems"]))
        self.assertAlmostEqual(man["duration"], tl["duration"], delta=0.001)
        self.assertEqual([t["id"] for t in man["tracks"]], ["segments", "narration", "source"])
        self.assertEqual(sorted(x["id"] for t in man["tracks"] if t["id"] == "source" for x in t["items"]),
                         ["seg-1.src"])

        def times(t):
            return [(s["at"], s["d"], [(x["a"], x["b"]) for x in s["sents"]]) for s in t["segments"]]

        self.assertEqual(times(voice_tl), times(tl))
        mp4 = self.tmp / "sb.mp4"
        self.assertEqual(probe(mp4, "stream=codec_name", "a"), "aac")
        self.assertEqual(probe(mp4, "stream=width,height", "v:0"), "320,240")
        self.assertEqual(len(self.calls()), 3)
        w, h = map(int, probe(self.tmp / "sb.sheet.jpg", "stream=width,height", "v:0").split(","))
        self.assertEqual(w, 4 * 480)
        self.assertEqual(h, 3 * 360)
        md = (self.tmp / "sb.md").read_text()
        self.assertRegex(md, r"(?m)^## 0:00–0:0\d · still — (still )?pic\.png$")
        self.assertIn("**[pause 1 s — no caption!]**", md)
        self.assertRegex(out.strip().splitlines()[-1],
                         r"sb\.mp4 · 0:\d\d \([\d.]+ s\) · [\d.]+ MiB · video \d+ kbit/s · 3 segments$")
        seg = tl["segments"]
        # bed comes from storyboard.timeline(has_audio=rec_audio): a recording without an audio stream is no bed
        self.assertEqual([s["bed"] for s in seg], ["none", "source", "none"])
        self.assertEqual([s["bed"] for s in voice_tl["segments"]], ["none", "source", "source"])  # draft: assumed
        self.assertIsNotNone(seg[1]["lvl"])
        self.assertEqual(tl["maxMB"], 2)
        self.assertFalse((self.tmp / "sb_work").exists())
        # draft of the same board: half size, the same timeline times
        code, out, err = run_main(["draft", str(sb)])
        self.assertEqual(code, 0, err)
        self.assertEqual(probe(mp4, "stream=width,height", "v:0"), "160,120")
        self.assertEqual(times(json.loads((self.tmp / "sb.timeline.json").read_text())), times(tl))
        self.assertEqual(len(self.calls()), 3)  # all from the cache
        man = review_manifest.load(self.tmp / "sb.manifest.json")
        self.assertEqual((man["draft"], man["width"], man["height"]), (True, 160, 120))
        # voice rewrites the voice stem and the timeline without a video: the manifest is stale and goes
        code, out, err = run_main(["voice", str(sb)])
        self.assertEqual(code, 0, err)
        self.assertFalse((self.tmp / "sb.manifest.json").exists())
        self.assertIn("removed the stale sb.manifest.json", out)

    @unittest.skipUnless((SHARED / "mix.py").exists(), "shared mix.py missing")
    def test_music_bed_mixed_before_the_one_aac(self):
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("numpy missing (music envelope)")
        ffrun("-f", "lavfi", "-i", "sine=f=330:d=1.5:r=48000", "-ac", "2", self.tmp / "bed.wav")
        ffrun("-f", "lavfi", "-i", "color=c=red:s=320x240", "-frames:v", "1", self.tmp / "pic.png")
        sb = write_board(self.tmp, {"video": {"width": 320, "height": 240, "fps": 10}, "maxMB": 2,
                                    "music": {"file": "bed.wav"},
                                    "segments": [{"still": {"file": "pic.png"}, "music": True,
                                                  "say": ["Music under this line.", {"pause": 2}, "And this one."]},
                                                 {"still": {"file": "pic.png"}, "secs": 2}]})
        seen = []
        real_env = build.mix.music_envelope

        def spy(items, *a, **kw):
            seen.append(list(items))
            return real_env(items, *a, **kw)

        with mock.patch.object(build.mix, "music_envelope", spy):
            code, out, err = run_main(["build", str(sb)])
        self.assertEqual(code, 0, err + out)
        self.assertEqual(len(seen[0]), 3)  # the pause is in the envelope: the music stays under while the source is up
        self.assertTrue(seen[0][1].get("pause"))
        self.assertIn("looped", out)
        self.assertTrue((self.tmp / "sb.music.wav").exists())
        self.assertEqual(probe(self.tmp / "sb.mp4", "stream=codec_name", "a"), "aac")
        import review_manifest
        man = review_manifest.load(self.tmp / "sb.manifest.json")
        self.assertEqual([s["track"] for s in man["stems"]], ["narration", "source", "music"])
        music = [x for t in man["tracks"] if t["id"] == "music" for x in t["items"]]
        tl = json.loads((self.tmp / "sb.timeline.json").read_text())
        end = round(tl["segments"][0]["d"], 3)
        self.assertEqual([(m["a"], m["b"], m["text"]) for m in music], [(0.0, end, "bed.wav")])
        # the envelope only over the run: the unmarked second segment has no music
        r = subprocess.run(["ffmpeg", "-hide_banner", "-ss", f"{end + 0.3:.3f}", "-t", "1.4",
                            "-i", str(self.tmp / "sb.music.wav"), "-af", "volumedetect", "-f", "null", "-"],
                           capture_output=True, text=True)
        peak = re.search(r"max_volume: (-?[\d.]+|-inf) dB", r.stderr).group(1)
        self.assertTrue(peak == "-inf" or float(peak) < -60, peak)

    def test_failed_build_leaves_no_manifest(self):
        ffrun("-f", "lavfi", "-i", "color=c=blue:s=320x240", "-frames:v", "1", self.tmp / "pic.png")
        sb = write_board(self.tmp, {"video": {"width": 320, "height": 240, "fps": 10}, "maxMB": 2,
                                    "segments": [{"still": {"file": "pic.png"}, "say": "A line to transcribe here."}]})
        self.assertEqual(run_main(["build", str(sb)])[0], 0)
        self.assertTrue((self.tmp / "sb.manifest.json").exists())
        with mock.patch.object(build, "transcribe", lambda *a, **kw: False):
            code, out, err = run_main(["build", str(sb), "--transcribe"])
        self.assertEqual(code, 1)
        self.assertFalse((self.tmp / "sb.manifest.json").exists())  # review.py record refuses a failed rebuild
        self.assertIn("removed the stale sb.manifest.json", out)

    def test_budget_too_small_exits_2(self):
        tone_clip(self.tmp / "tone.mp4", secs=2)
        sb = write_board(self.tmp, {"video": {"width": 320, "height": 240, "fps": 10}, "maxMB": 0.001,
                                    "recs": {"tone": "tone.mp4"}, "segments": [{"clip": "tone", "secs": 1}]})
        code, out, err = run_main(["build", str(sb)])
        self.assertEqual(code, 2)
        self.assertIn("budget too small", err)


HAVE_ORIGINS = build is not None and all(hasattr(build.storyboard, n) for n in
                                          ("load_with_origins", "locate", "missing_ids", "over_cap"))
NEEDS_ORIGINS = "storyboard.load_with_origins/locate/missing_ids/over_cap missing"


def piece_board():
    """Two segments with ids, no node needed: a still with a middle pause, a clip with its own sound."""
    return {"video": {"width": 320, "height": 240, "fps": 10}, "maxMB": 2, "recs": {"tone": "tone.mp4"},
            "segments": [
                {"id": "a", "still": {"file": "pic.png"}, "say": ["First line here.", {"pause": 0.5}, "Second."]},
                {"id": "b", "clip": "tone", "from": 1.0, "say": "The clip talks."}]}


class PiecesBase(TTSStubbed):
    def setUp(self):
        super().setUp()
        tone_clip(self.tmp / "tone.mp4", secs=6)
        ffrun("-f", "lavfi", "-i", "color=c=green:s=640x480", "-frames:v", "1", self.tmp / "pic.png")

    def board(self, data):
        return write_board(self.tmp, data)

    def run_ok(self, argv):
        code, out, err = run_main(argv)
        self.assertEqual(code, 0, err + out)
        return out

    def status(self, sb, *extra):
        out = self.run_ok(["status", str(sb), "--json", *extra])
        return {s["id"]: s for s in json.loads(out)["segments"]}

    def keys(self, sb, *extra):
        return {sid: s["keys"] for sid, s in self.status(sb, *extra).items()}

    def changed(self, before, after, sid):
        return [st for st in ("take", "picture", "mix") if before[sid][st] != after[sid][st]]


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
@unittest.skipUnless(HAVE_ORIGINS, NEEDS_ORIGINS)
class StageKeys(PiecesBase):
    """Change one input of each kind: exactly its stage and the later ones change key (status computes them)."""

    def edit(self, sb, fn):
        data = json.loads(sb.read_text())
        fn(data)
        sb.write_text(json.dumps(data, indent=1) + "\n")

    def test_each_input_changes_its_stage_and_the_later_ones(self):
        data = piece_board()
        data["segments"][0]["caps"] = ["Cap A", None, None]
        sb = self.board(data)
        self.run_ok(["voice", str(sb)])
        k0 = self.keys(sb)
        self.assertTrue(all(v for s in k0.values() for v in s.values()))
        cases = [
            ("caption text", lambda d: d["segments"][0].__setitem__("caps", ["Cap B", None, None]), "a",
             ["picture", "mix"]),
            ("duck", lambda d: d["segments"][1].__setitem__("duck", 18), "b", ["mix"]),
            ("clip from", lambda d: d["segments"][1].__setitem__("from", 1.5), "b", ["picture", "mix"]),
            ("fps", lambda d: d["video"].__setitem__("fps", 12), "a", ["picture", "mix"]),
        ]
        for name, fn, sid, want in cases:
            with self.subTest(name):
                sb.write_text(json.dumps(data, indent=1) + "\n")
                self.edit(sb, fn)
                self.assertEqual(self.changed(k0, self.keys(sb), sid), want)
        sb.write_text(json.dumps(data, indent=1) + "\n")
        self.assertEqual(self.keys(sb), k0)  # back to the same inputs: the same keys

    def test_middle_pause_changes_the_mix_not_the_take(self):
        sb = self.board(piece_board())
        self.run_ok(["voice", str(sb)])
        k0 = self.keys(sb)
        self.edit(sb, lambda d: d["segments"][0]["say"].__setitem__(1, {"pause": 0.8}))
        self.assertEqual(self.changed(k0, self.keys(sb), "a"), ["picture", "mix"])

    def test_redo_without_fix_makes_every_stage_stale(self):
        sb = self.board(piece_board())
        self.run_ok(["voice", str(sb)])
        k0 = self.keys(sb)
        self.run_ok(["redo", str(sb), "--say", "clip talks"])
        # the stub voices one text the same way twice: make the new take sound different, as a real redo does
        take = next(f for f in (self.tmp / "tts").glob("*.wav") if ".prev" not in f.name
                    and f.with_name(f.stem + ".prev.wav").exists())
        ffrun("-i", take, "-af", "volume=0.5", self.tmp / "louder.wav")
        os.replace(self.tmp / "louder.wav", take)
        self.assertEqual(self.changed(k0, self.keys(sb), "b"), ["take", "picture", "mix"])
        self.assertEqual(self.changed(k0, self.keys(sb), "a"), [])

    def test_mix_version_changes_only_the_mix(self):
        sb = self.board(piece_board())
        self.run_ok(["voice", str(sb)])
        k0 = self.keys(sb)
        with mock.patch.object(build, "MIX_VERSION", build.MIX_VERSION + 1):
            self.assertEqual(self.changed(k0, self.keys(sb), "a"), ["mix"])

    def test_transport_change_needs_other_takes(self):
        sb = self.board(piece_board())
        os.environ["GEMINI_API_KEY"] = "test"
        self.run_ok(["voice", str(sb), "--gemini-transport", "interactions"])
        self.assertEqual(self.status(sb, "--gemini-transport", "interactions")["a"]["takes"]["missing"], [])
        other = self.status(sb, "--gemini-transport", "generate")["a"]
        self.assertEqual(len(other["takes"]["missing"]), 2)
        self.assertIsNone(other["keys"]["take"])

    def test_slide_bed_order_changes_the_mix_only(self):
        ffrun("-f", "lavfi", "-i", "sine=f=330:d=30:r=48000", "-f", "lavfi", "-i", "testsrc=d=30:s=160x120:r=10",
              "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", self.tmp / "bed.mp4")
        data = {"video": {"width": 320, "height": 240, "fps": 10}, "recs": {"bed": "bed.mp4"},
                "slideBed": {"clip": "bed"},
                "segments": [{"id": "x", "still": {"file": "pic.png"}, "say": "Line x."},
                             {"id": "y", "still": {"file": "pic.png"}, "say": "Line y."}]}
        sb = self.board(data)
        self.run_ok(["voice", str(sb)])
        k0 = self.keys(sb)
        self.edit(sb, lambda d: d["segments"].reverse())
        self.assertEqual(self.changed(k0, self.keys(sb), "y"), ["mix"])

    def test_a_file_in_a_scene_subfolder_changes_the_picture(self):
        (self.tmp / "scenes" / "img").mkdir(parents=True)
        (self.tmp / "scenes" / "a.html").write_text("<html></html>")
        data = {"video": {"width": 320, "height": 240, "fps": 10},
                "segments": [{"id": "s", "scene": {"html": "scenes/a.html"}, "say": "Scene line."}]}
        sb = self.board(data)
        self.run_ok(["voice", str(sb)])
        k0 = self.keys(sb)
        (self.tmp / "scenes" / "img" / "x.png").write_bytes(b"png")
        self.assertEqual(self.changed(k0, self.keys(sb), "s"), ["picture", "mix"])

    def test_outputs_next_to_a_scene_do_not_change_its_key(self):
        """The example layout: the scene html next to the storyboard, where every output is written too."""
        (self.tmp / "scene.html").write_text("<html></html>")
        data = {"video": {"width": 320, "height": 240, "fps": 10},
                "segments": [{"id": "s", "scene": {"html": "scene.html"}, "say": "Scene line."}]}
        sb = self.board(data)
        self.run_ok(["voice", str(sb)])  # writes tts/, sb.voice.wav, sb.timeline.json, sb.md next to the html
        k0 = self.keys(sb)
        for name in ("sb.mp4", "sb.manifest.json", "sb.review.json", "sb.sheet.jpg", "sb.srt", "sb.said.txt",
                     "sb.source.wav", "sb.music.wav", "sb_work.lock"):
            (self.tmp / name).write_bytes(b"out")
        for folder in ("sb_pieces/s/final", "sb_work", "scenes-out", "sb.review", ".git"):
            (self.tmp / folder).mkdir(parents=True, exist_ok=True)
            (self.tmp / folder / "f").write_bytes(b"out")
        self.assertEqual(self.keys(sb), k0)
        (self.tmp / "helper.js").write_text("// a real input")
        self.assertEqual(self.changed(k0, self.keys(sb), "s"), ["picture", "mix"])

    def test_the_same_board_in_two_checkouts_has_the_same_keys(self):
        data = piece_board()
        data["segments"][0]["caps"] = ["Cap A", None, None]
        sb = self.board(data)
        self.run_ok(["voice", str(sb)])
        k0 = self.keys(sb)
        other = Path(tempfile.mkdtemp(prefix="pv-checkout-"))
        self.addCleanup(shutil.rmtree, other, True)
        shutil.copytree(self.tmp, other / "copy")
        self.assertEqual(self.keys(other / "copy" / "sb.json"), k0)


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
@unittest.skipUnless(HAVE_ORIGINS, NEEDS_ORIGINS)
class PieceCommands(PiecesBase):
    def test_piece_reuses_fresh_stages_and_points_at_whole_generations(self):
        sb = self.board(piece_board())
        out = self.run_ok(["piece", str(sb), "--seg", "a"])
        d = self.tmp / "sb_pieces" / "a" / "final"
        p = json.loads((d / "piece.json").read_text())
        self.assertEqual((p["format"], p["id"], p["mode"]), ("pitch-video-piece", "a", "final"))
        self.assertRegex(p["gen"], r"^[0-9a-f]{16}$")
        self.assertEqual(sorted(f.name for f in (d / p["gen"]).iterdir()),
                         ["lvl.json", "picture.mov", "piece.mov", "source.wav", "voice.wav"])
        self.assertEqual(set(p["inputs"]), {"take", "picture", "mix"})
        self.assertEqual(int(probe(d / p["gen"] / "piece.mov", "stream=nb_frames", "v:0")), p["frames"])
        self.assertRegex(out.strip().splitlines()[-1],
                         r"^a: take new · picture built · mix built · \d+ frames · .*/sb_pieces/a/final/[0-9a-f]{16}/piece\.mov$")
        out = self.run_ok(["piece", str(sb), "--seg", "a"])
        self.assertIn("a: take fresh · picture fresh · mix fresh", out)
        data = piece_board()
        data["segments"][0]["duck"] = 18
        sb.write_text(json.dumps(data, indent=1) + "\n")
        out = self.run_ok(["piece", str(sb), "--seg", "a"])
        self.assertIn("a: take fresh · picture fresh · mix rebuilt (duck 22 → 18)", out)
        q = json.loads((d / "piece.json").read_text())
        self.assertNotEqual(q["gen"], p["gen"])
        self.assertTrue((d / p["gen"] / "piece.mov").exists())  # the old generation stays
        self.assertEqual(q["keys"]["picture"], p["keys"]["picture"])
        sb.write_text(json.dumps(piece_board(), indent=1) + "\n")
        out = self.run_ok(["piece", str(sb), "--seg", "a"])  # back: the first generation is whole, reused
        self.assertIn("picture reused · mix reused", out)
        self.assertEqual(json.loads((d / "piece.json").read_text())["gen"], p["gen"])
        self.run_ok(["piece", str(sb), "--seg", "a", "--force"])
        self.assertEqual(json.loads((d / "piece.json").read_text())["gen"], p["gen"] + ".2")
        self.assertFalse(list(d.glob("*.tmp-*")))

    def test_unknown_id_and_segments_without_id(self):
        sb = self.board(piece_board())
        code, out, err = run_main(["piece", str(sb), "--seg", "aa"])
        self.assertEqual(code, 2)
        self.assertIn("--seg aa: no such segment (ids: a, b)", err)
        data = piece_board()
        del data["segments"][1]["id"]
        sb = self.board(data)
        for argv in (["piece", str(sb), "--seg", "a"], ["assemble", str(sb)], ["status", str(sb)]):
            code, out, err = run_main(argv)
            self.assertEqual(code, 2, argv)
            self.assertIn("segments[1] has no id: piece, assemble and status need one on every segment", err)

    def test_assemble_refuses_stale_and_missing_then_joins_fresh_pieces(self):
        sb = self.board(piece_board())
        self.run_ok(["piece", str(sb), "--seg", "a"])
        data = piece_board()
        data["segments"][0]["duck"] = 18
        sb.write_text(json.dumps(data, indent=1) + "\n")
        code, out, err = run_main(["assemble", str(sb)])
        self.assertEqual(code, 1)
        self.assertIn("piece a stale: mix: duck 22 → 18", err)
        self.assertIn(f"piece b missing: run build.py piece {sb} --seg b", err)
        self.assertIn("assemble stopped: 2 of 2 pieces not fresh; build them or pass --stand-in <id>", err)
        self.assertFalse((self.tmp / "sb.mp4").exists())
        code, out, err = run_main(["assemble", str(sb), "--stand-in", "b"])
        self.assertEqual(code, 2)
        self.assertIn("stand-in b: no length (no secs, no take, no earlier piece)", err)
        self.run_ok(["piece", str(sb), "--stale"])
        st = self.status(sb)
        self.assertEqual({k: v["piece"] for k, v in st.items()}, {"a": "fresh", "b": "fresh"})
        out = self.run_ok(["assemble", str(sb)])
        import review_manifest
        man = review_manifest.load(self.tmp / "sb.manifest.json")
        self.assertEqual(man["tts"], "tts")
        segs = {x["id"]: x for t in man["tracks"] if t["id"] == "segments" for x in t["items"]}
        pa = json.loads((self.tmp / "sb_pieces" / "a" / "final" / "piece.json").read_text())
        self.assertEqual(segs["a"]["piece"]["path"], f"sb_pieces/a/final/{pa['gen']}/piece.mov")
        self.assertEqual(segs["a"]["piece"]["keys"], pa["keys"])
        self.assertEqual([t["item"] for t in segs["a"]["piece"]["takes"]], ["a.s0", "a.s2"])
        self.assertFalse(segs["a"]["piece"]["standIn"])
        self.assertIn("piece", man["rebuild"]["commands"][0])
        self.assertIn("--stale", man["rebuild"]["commands"][0])
        self.assertIn('"$S/build.py" assemble sb.json', man["rebuild"]["commands"][1])
        self.assertAlmostEqual(man["duration"], (pa["frames"] + json.loads(
            (self.tmp / "sb_pieces" / "b" / "final" / "piece.json").read_text())["frames"]) / 10, delta=0.001)
        self.assertTrue((self.tmp / "sb_pieces" / "a" / "final" / pa["gen"] / "piece.mov").exists())
        self.assertFalse((self.tmp / "sb_work").exists())

    @unittest.skipUnless(HAVE_PLAYWRIGHT, NEEDS_PLAYWRIGHT)
    def test_stand_in_is_a_silent_slate_of_the_piece_length(self):
        sb = self.board(piece_board())
        self.run_ok(["piece", str(sb), "--seg", "a", "--seg", "b"])
        data = piece_board()
        data["segments"][1]["say"] = "The clip talks, now longer than before."
        sb.write_text(json.dumps(data, indent=1) + "\n")
        out = self.run_ok(["assemble", str(sb), "--stand-in", "b"])
        self.assertIn("stand-in: b (exists)", out)
        import review_manifest
        man = review_manifest.load(self.tmp / "sb.manifest.json")
        segs = {x["id"]: x for t in man["tracks"] if t["id"] == "segments" for x in t["items"]}
        self.assertEqual(segs["b"]["piece"], {"mode": "final", "standIn": True})
        pb = json.loads((self.tmp / "sb_pieces" / "b" / "final" / "piece.json").read_text())
        self.assertAlmostEqual(segs["b"]["b"] - segs["b"]["a"], pb["frames"] / 10, delta=0.001)
        self.assertFalse(any(x.get("parent") == "b" for t in man["tracks"] if t["id"] == "narration"
                             for x in t["items"]))

    @unittest.skipUnless(HAVE_PLAYWRIGHT, NEEDS_PLAYWRIGHT)
    def test_stand_in_reads_none_of_its_inputs(self):
        (self.tmp / "tone.json").write_text(json.dumps({"log": [{"t": 0, "s": {"level": 1}},
                                                                {"t": 1, "s": {"level": 2}}]}))
        sb = self.board(piece_board())
        self.run_ok(["piece", str(sb), "--seg", "a", "--seg", "b"])
        data = piece_board()
        del data["segments"][1]["from"]
        data["segments"][1]["find"] = "s.level === 3"  # the recording that reaches level 3 is not made yet
        sb.write_text(json.dumps(data, indent=1) + "\n")
        code, out, err = run_main(["assemble", str(sb)])
        self.assertEqual(code, 2)
        self.assertIn('"s.level === 3" (#1) never turns true in tone', err)
        out = self.run_ok(["assemble", str(sb), "--stand-in", "b"])
        self.assertIn("stand-in: b (exists)", out)
        self.assertTrue((self.tmp / "sb.mp4").exists())
        import review_manifest
        man = review_manifest.load(self.tmp / "sb.manifest.json")
        segs = {x["id"]: x for t in man["tracks"] if t["id"] == "segments" for x in t["items"]}
        self.assertEqual(segs["b"]["piece"], {"mode": "final", "standIn": True})

    def test_status_json_shape_and_accepted(self):
        sb = self.board(piece_board())
        self.run_ok(["piece", str(sb), "--seg", "a"])
        pa = json.loads((self.tmp / "sb_pieces" / "a" / "final" / "piece.json").read_text())
        (self.tmp / "sb.review.json").write_text(json.dumps({"accepted": {"a": {"version": 4, "keys": pa["keys"]}}}))
        code, out, err = run_main(["status", str(sb), "--json"])
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        self.assertEqual((doc["mode"], [s["id"] for s in doc["segments"]]), ("final", ["a", "b"]))
        a, b = doc["segments"]
        self.assertEqual(set(a), {"id", "i", "frames", "secs", "maxSecs", "takes", "piece", "stale", "keys",
                                  "accepted"})
        self.assertEqual((a["piece"], a["stale"], a["keys"], a["accepted"]),
                         ("fresh", {}, pa["keys"], {"version": 4, "same": True}))
        self.assertEqual(a["frames"], pa["frames"])
        self.assertEqual((b["piece"], b["accepted"]), ("missing", None))
        self.assertEqual(len(b["takes"]["missing"]), 1)
        code, out, err = run_main(["status", str(sb)])
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"(?m)^00 a  [\d.]+ s  take ok  picture fresh  mix fresh  accepted v4$")
        self.assertRegex(out, r"(?m)^01 b  -- s  take missing 1  picture missing  mix missing$")

    def test_empty_take_counts_as_missing(self):  # an empty wav stopped status with EOFError
        from types import SimpleNamespace
        sb = self.board(piece_board())
        self.run_ok(["voice", str(sb)])
        with contextlib.redirect_stdout(io.StringIO()):
            bd = build.open_board(SimpleNamespace(storyboard=str(sb), gemini_transport=None), False)
        key = bd.where[(1, 0)]
        (bd.tts / f"{key}.wav").write_bytes(b"")
        st = self.status(sb)
        self.assertEqual(st["b"]["takes"]["missing"], [key])
        self.assertEqual(st["a"]["takes"]["missing"], [])

    def test_status_writes_nothing(self):
        sb = self.board(piece_board())
        self.run_ok(["voice", str(sb)])
        before = sorted(p.relative_to(self.tmp) for p in self.tmp.rglob("*"))
        self.status(sb)
        self.assertEqual(sorted(p.relative_to(self.tmp) for p in self.tmp.rglob("*")), before)

    def test_parts_lists_the_current_pieces_for_the_disk_view(self):  # video-review reads it, build.py writes it
        data = piece_board()
        data["segments"][1]["secs"] = 1.5
        sb = self.board(data)
        self.run_ok(["piece", str(sb), "--seg", "a"])
        out = self.run_ok(["parts", str(sb)])
        doc = json.loads((self.tmp / "sb.parts.json").read_text())
        self.assertEqual((doc["format"], doc["version"]), ("narrated-video-parts", 1))
        pa = json.loads((self.tmp / "sb_pieces" / "a" / "final" / "piece.json").read_text())
        a, b = doc["segments"]
        self.assertEqual((a["id"], a["a"], a["b"]), ("a", 0.0, round(pa["frames"] / 10, 3)))
        self.assertEqual(a["piece"]["path"], f"sb_pieces/a/final/{pa['gen']}/piece.mov")
        self.assertEqual(a["piece"]["gen"], pa["gen"])
        self.assertEqual(a["piece"]["stems"]["narration"], f"sb_pieces/a/final/{pa['gen']}/voice.wav")
        self.assertFalse(a["piece"]["standIn"])
        self.assertTrue(a["text"])
        self.assertEqual(b["piece"], {"mode": "final", "standIn": True})
        self.assertEqual((b["a"], b["b"]), (a["b"], round(a["b"] + 1.5, 3)))
        self.assertEqual(doc["total"], b["b"])
        self.assertIn(f"part b: no final piece; listed as a stand-in of 1.5 s (build it: build.py piece {sb} --seg b)", out)
        self.assertRegex(out.strip().splitlines()[-1], r"sb\.parts\.json · 2 parts · [\d.]+ s · 1 stand-in\(s\) · final pieces$")
        data["segments"][0]["duck"] = 18  # a stale piece is still the one on disk: listed, with a note
        sb.write_text(json.dumps(data, indent=1) + "\n")
        out = self.run_ok(["parts", str(sb)])
        self.assertIn("part a: the piece on disk is stale (mix: duck 22 → 18); it is listed as it is", out)
        self.assertEqual(json.loads((self.tmp / "sb.parts.json").read_text())["segments"][0]["piece"]["gen"], pa["gen"])
        sub = self.tmp / "versions"  # the review page reads only under the review video's folder: refuse
        sub.mkdir()
        code, out, err = run_main(["parts", str(sb), "--video", str(sub / "film.v2.mp4")])
        self.assertEqual(code, 2)
        self.assertIn("parts: the pieces of a lie outside", err)
        self.assertFalse((sub / "film.v2.parts.json").exists())
        self.assertFalse(list(self.tmp.glob(".*.tmp")))

    def test_parts_lengths_from_the_piece_and_the_stand_in_rule(self):
        sb = self.board(piece_board())
        out = self.run_ok(["parts", str(sb)])  # nothing voiced, no secs: a stand-in of 0 s, said so
        self.assertIn("listed as a stand-in of 0 s (no secs, no take, no earlier piece: give it secs)", out)
        self.run_ok(["voice", str(sb)])
        self.run_ok(["piece", str(sb), "--seg", "a"])
        pointer = self.tmp / "sb_pieces" / "a" / "final" / "piece.json"
        p = json.loads(pointer.read_text())
        p["fps"] = 5  # a piece built at another rate: its own fps decides its seconds
        pointer.write_text(json.dumps(p))
        self.run_ok(["parts", str(sb)])
        a, b = json.loads((self.tmp / "sb.parts.json").read_text())["segments"]
        self.assertEqual(a["b"], round(p["frames"] / 5, 3))
        self.assertGreater(b["b"] - b["a"], 0)  # no secs and no piece, but its take gives the stand-in length
        self.assertTrue(b["piece"]["standIn"])

    def test_piece_over_max_secs_stops(self):
        data = piece_board()
        data["segments"][1]["maxSecs"] = 0.5
        sb = self.board(data)
        code, out, err = run_main(["piece", str(sb), "--seg", "b"])
        self.assertEqual(code, 1)
        self.assertRegex(err, r"segment b: \d+ frames \([\d.]+ s\) over maxSecs 0.5 \(5 frames at 10 fps\)")


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
@unittest.skipUnless(HAVE_ORIGINS, NEEDS_ORIGINS)
class PieceLocks(PiecesBase):
    def test_a_second_piece_on_one_id_stops_another_id_runs(self):
        sb = self.board(piece_board())
        lock = self.tmp / "sb_pieces" / "a" / "final.lock"
        lock.parent.mkdir(parents=True)
        with open(lock, "a") as f:
            build.fcntl.flock(f, build.fcntl.LOCK_EX | build.fcntl.LOCK_NB)
            code, out, err = run_main(["piece", str(sb), "--seg", "a"])
            self.assertEqual(code, 2)
            self.assertIn("another build.py builds the final piece of a", err)
            code, out, err = run_main(["assemble", str(sb)])
            self.assertEqual(code, 2)
            self.run_ok(["piece", str(sb), "--seg", "b"])

    def test_piece_waits_for_tts_lock(self):
        sb = self.board(piece_board())
        (self.tmp / "tts").mkdir()
        hold = ("import fcntl, sys, time\nf = open(sys.argv[1], 'a')\nfcntl.flock(f, fcntl.LOCK_EX)\n"
                "print('held', flush=True)\ntime.sleep(1.5)")
        p = subprocess.Popen([sys.executable, "-c", hold, str(self.tmp / "tts" / ".lock")], stdout=subprocess.PIPE,
                             text=True)
        self.addCleanup(p.wait)
        self.assertEqual(p.stdout.readline().strip(), "held")
        out = self.run_ok(["piece", str(sb), "--seg", "a"])
        self.assertIn("waiting for tts/.lock (another build.py writes takes)", out)
        self.assertIn("a: take new", out)
        code, out, err = run_main(["voice", str(sb)])  # every other command stays fail-fast: free again now
        self.assertEqual(code, 0, err)


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
@unittest.skipUnless(HAVE_ORIGINS, NEEDS_ORIGINS)
class RedoIncluded(PiecesBase):
    def test_redo_fix_writes_into_the_segment_file_and_an_index_line(self):
        (self.tmp / "segments").mkdir()
        (self.tmp / "segments" / "a.json").write_text(json.dumps(piece_board()["segments"][0], indent=2) + "\n")
        (self.tmp / "segments" / "b.json").write_text(json.dumps(piece_board()["segments"][1], indent=2) + "\n")
        (self.tmp / "order.txt").write_text("# film order\na\nb\n")
        data = piece_board()
        data["segments"] = {"include": "segments/*.json", "order": "order.txt"}
        sb = self.board(data)
        board_before = sb.read_text()
        self.run_ok(["voice", str(sb)])
        out = self.run_ok(["redo", str(sb), "--at", "1:0", "--fix", "The clip tawks."])
        self.assertEqual(sb.read_text(), board_before)  # include and order stay
        b = (self.tmp / "segments" / "b.json").read_text()
        self.assertEqual(json.loads(b)["say"], [{"text": "The clip talks.", "tts": "The clip tawks."}])
        self.assertIn('\n  "', b)  # its own indent
        self.assertIn("in b.json", out)
        lines = [json.loads(x) for x in (self.tmp / "tts" / "index.jsonl").read_text().splitlines()]
        redo = [x for x in lines if x.get("redo")]
        self.assertEqual(len(redo), 1)
        self.assertEqual((redo[0]["segment"], redo[0]["item"]), ("b", 0))
        self.assertNotEqual(redo[0]["key"], redo[0]["replaces"])
        self.assertEqual(redo[0]["prev"], f"{redo[0]['replaces']}.prev.wav")
        self.assertTrue((self.tmp / "tts" / redo[0]["prev"]).exists())

    def test_manifest_refs_name_the_segment_file(self):
        (self.tmp / "segments").mkdir()
        for seg in piece_board()["segments"]:
            (self.tmp / "segments" / f"{seg['id']}.json").write_text(json.dumps(seg, indent=1))
        (self.tmp / "order.txt").write_text("a\nb\n")
        data = piece_board()
        data["segments"] = {"include": "segments/*.json", "order": "order.txt"}
        sb = self.board(data)
        self.run_ok(["piece", str(sb), "--stale"])
        self.run_ok(["assemble", str(sb)])
        import review_manifest
        man = review_manifest.load(self.tmp / "sb.manifest.json")
        items = {x["id"]: x for t in man["tracks"] for x in t["items"]}
        self.assertEqual(items["a"]["ref"], {"file": "segments/a.json", "path": "segment"})
        self.assertEqual(items["a.s2"]["ref"], {"file": "segments/a.json", "path": "segment.say[2]"})
        self.assertEqual(items["b.s0"]["ref"], {"file": "segments/b.json", "path": "segment.say"})


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
class SplitPiece(unittest.TestCase):
    """piece's two steps (make_picture, make_mix) give the piece the one-run make_piece gives."""

    def test_split_equals_one_run(self):
        tmp = Path(tempfile.mkdtemp(prefix="pv-split-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        tone_clip(tmp / "rec.mp4", secs=3)
        ffrun("-f", "lavfi", "-i", "color=c=red@0.5:s=320x240", "-frames:v", "1", tmp / "ov.png")
        ffrun("-f", "lavfi", "-i", "sine=f=300:d=1.2:r=48000", "-ac", "1", tmp / "vo.wav")
        kw = dict(D=2.0, fps=10, size=(320, 240), kind="clip", picture=tmp / "rec.mp4", start=0.5,
                  voice=tmp / "vo.wav", pre=0.3, source="own", gain="0.5", vfade=0.2,
                  overlays=[(tmp / "ov.png", 0.2, 1.5, True)])
        one, _, _ = build.make_piece(tmp / "one.mov", **kw)
        (tmp / "gen").mkdir()
        build.make_picture(tmp / "gen" / "picture.mov", **{k: kw[k] for k in ("fps", *build.PIC_ARGS) if k in kw})
        two = build.make_mix(tmp / "gen", tmp / "gen" / "picture.mov",
                             **{k: kw[k] for k in ("fps", *build.MIX_ARGS) if k in kw})

        def md5(path, what):
            r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", f"0:{what}", "-f", "md5", "-"],
                               capture_output=True, text=True, check=True)
            return r.stdout.strip()

        self.assertEqual(md5(one, "v"), md5(two, "v"))
        self.assertEqual(md5(one, "a"), md5(two, "a"))
        self.assertEqual(probe(one, "stream=nb_frames", "v:0"), probe(two, "stream=nb_frames", "v:0"))
        self.assertEqual(Path(tmp / "one_vo.wav").read_bytes()[44:], (tmp / "gen" / "voice.wav").read_bytes()[44:])


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
@unittest.skipUnless(HAVE_ORIGINS, NEEDS_ORIGINS)
class PiecesReviewFixes(PiecesBase):
    """Fixes from the review of the piece commands."""

    def test_full_size_is_in_the_draft_picture_key(self):
        sb = self.board(piece_board())
        self.run_ok(["voice", str(sb)])
        k0 = self.keys(sb, "--draft")
        data = piece_board()
        data["video"]["width"] = 322  # the draft stays 160×120; overlays and slides render at the full size
        sb.write_text(json.dumps(data, indent=1) + "\n")
        self.assertEqual(self.changed(k0, self.keys(sb, "--draft"), "a"), ["picture", "mix"])

    def test_piece_stale_reports_a_fresh_piece_over_a_lowered_cap(self):
        sb = self.board(piece_board())
        self.run_ok(["piece", str(sb), "--seg", "b"])
        data = piece_board()
        data["segments"][1]["maxSecs"] = 0.5
        sb.write_text(json.dumps(data, indent=1) + "\n")
        code, out, err = run_main(["piece", str(sb), "--stale"])
        self.assertEqual(code, 1)
        self.assertRegex(err, r"error: segment b: \d+ frames \([\d.]+ s\) over maxSecs 0.5")
        self.assertNotIn("is fresh", out)

    def test_reused_generation_keeps_its_own_lvl(self):
        sb = self.board(piece_board())
        d = self.tmp / "sb_pieces" / "b" / "final"
        self.run_ok(["piece", str(sb), "--seg", "b"])
        first = json.loads((d / "piece.json").read_text())
        self.assertIsNotNone(first["lvl"])
        data = piece_board()
        data["segments"][1]["duck"] = 10
        sb.write_text(json.dumps(data, indent=1) + "\n")
        self.run_ok(["piece", str(sb), "--seg", "b"])
        self.assertNotEqual(json.loads((d / "piece.json").read_text())["lvl"], first["lvl"])
        sb.write_text(json.dumps(piece_board(), indent=1) + "\n")
        self.assertIn("picture reused · mix reused", self.run_ok(["piece", str(sb), "--seg", "b"]))
        back = json.loads((d / "piece.json").read_text())
        self.assertEqual((back["gen"], back["lvl"]), (first["gen"], first["lvl"]))

    def test_a_missing_recording_of_another_segment_does_not_stop_piece(self):
        data = piece_board()
        data["recs"]["later"] = "later.mp4"
        data["segments"].append({"id": "c", "clip": "later", "say": "Recorded later."})
        sb = self.board(data)
        self.run_ok(["voice", str(sb)])  # every take is there: c is held up only by its recording
        self.run_ok(["piece", str(sb), "--seg", "a"])
        st = self.status(sb)
        self.assertEqual(st["a"]["piece"], "fresh")
        self.assertIn("unchecked: later.mp4 cannot be read", st["c"]["stale"]["picture"])
        code, out, err = run_main(["piece", str(sb), "--seg", "c"])
        self.assertEqual(code, 2)
        self.assertIn("segment c: later.mp4 cannot be read", err)

    def test_a_stale_onetake_split_of_one_segment_stops_no_other(self):
        data = piece_board()
        data["segments"].append({"id": "c", "still": {"file": "pic.png"}, "oneTake": True,
                                 "say": ["One part here.", "Two part there."]})
        sb = self.board(data)
        norm = build.storyboard.normalize(json.loads(sb.read_text()), sb)
        _, where = build.line_jobs(norm, build.transport_of(None))
        key = where[(2, 0)]
        (self.tmp / "tts").mkdir()
        ffrun("-f", "lavfi", "-i", "sine=f=300:d=2:r=48000", "-ac", "1", self.tmp / "tts" / f"{key}.wav")
        (self.tmp / "tts" / f"{key}.split.json").write_text(json.dumps(
            {"sha1": "0" * 40, "sentences": [{"a": 0.0, "b": 0.9}, {"a": 1.1, "b": 2.0}]}))  # of another take
        self.run_ok(["piece", str(sb), "--seg", "a"])
        st = self.status(sb)
        self.assertEqual(st["c"]["takes"]["missing"], [key])
        self.assertEqual(st["a"]["piece"], "fresh")

    def test_redo_writes_an_index_line_for_every_take_moved(self):
        sb = self.board({"segments": [{"id": "s", "slide": {"layout": "title", "title": "T"},
                                       "say": ["Alpha one.", "Alpha two."]}]})
        self.run_ok(["voice", str(sb)])
        norm = build.storyboard.normalize(json.loads(sb.read_text()), sb)
        _, where = build.line_jobs(norm, build.transport_of(None))
        k1, k2 = where[(0, 0)], where[(0, 1)]
        self.run_ok(["redo", str(sb), "--say", "Alpha one", "--fix", "Alpha two."])  # the new key's take exists
        lines = [json.loads(x) for x in (self.tmp / "tts" / "index.jsonl").read_text().splitlines()]
        redo = [x for x in lines if x.get("redo")]
        self.assertEqual(sorted((x["key"], x["replaces"], x["prev"]) for x in redo),
                         sorted([(k2, k1, f"{k1}.prev.wav"), (k2, k2, f"{k2}.prev.wav")]))

    def test_a_scene_is_rendered_under_a_temporary_name_then_renamed(self):
        html = self.tmp / "scenes" / "a.html"
        html.parent.mkdir()
        html.write_text("<html></html>")
        norm = {"out": "sb.mp4", "segments": [{"scene": {"html": str(html)}}]}
        seen = []

        def fake(cmd, **kw):
            Path(cmd[3]).write_bytes(b"mp4")
            seen.append(Path(cmd[3]))
            return build.SimpleNamespace(returncode=0, stdout="", stderr="")

        with mock.patch.object(build, "need"), mock.patch.object(build.subprocess, "run", fake):
            build.render_scenes(norm, self.tmp, [{"d": 1.0}], (320, 240), 10)
        out = norm["segments"][0]["_scene"]
        self.assertTrue(seen[0].name.endswith(".tmp.mp4"))
        self.assertNotEqual(seen[0], out)
        self.assertTrue(out.exists())
        self.assertFalse(seen[0].exists())

    @unittest.skipUnless(HAVE_PLAYWRIGHT, NEEDS_PLAYWRIGHT)
    @unittest.skipUnless((SHARED / "mix.py").exists(), "shared mix.py missing")
    def test_stand_in_has_no_bed_and_no_music(self):
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("numpy missing (music envelope)")
        ffrun("-f", "lavfi", "-i", "sine=f=330:d=3:r=48000", "-ac", "2", self.tmp / "bed.wav")
        tone_clip(self.tmp / "room.mp4", secs=30)
        data = piece_board()
        data["recs"]["room"] = "room.mp4"
        data["slideBed"] = {"clip": "room"}
        data["music"] = {"file": "bed.wav"}
        for seg in data["segments"]:  # one run over both; the stand-in keeps it and is silent in it
            seg["music"] = True
        data["segments"][1]["secs"] = 3
        sb = self.board(data)
        self.run_ok(["piece", str(sb), "--seg", "a"])
        self.run_ok(["assemble", str(sb), "--stand-in", "b"])
        import review_manifest
        man = review_manifest.load(self.tmp / "sb.manifest.json")
        self.assertNotIn("b.src", [x["id"] for t in man["tracks"] if t["id"] == "source" for x in t["items"]])
        tl = json.loads((self.tmp / "sb.timeline.json").read_text())
        self.assertEqual(tl["segments"][1]["bed"], "none")
        b = next(x for t in man["tracks"] if t["id"] == "segments" for x in t["items"] if x["id"] == "b")
        r = subprocess.run(["ffmpeg", "-hide_banner", "-ss", f"{b['a'] + 0.5:.3f}", "-t", f"{b['b'] - b['a'] - 1:.3f}",
                            "-i", str(self.tmp / "sb.music.wav"), "-af", "volumedetect", "-f", "null", "-"],
                           capture_output=True, text=True)
        peak = re.search(r"max_volume: (-?[\d.]+|-inf) dB", r.stderr).group(1)
        self.assertTrue(peak == "-inf" or float(peak) < -60, peak)


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
class NextStepHints(PiecesBase):
    def test_assemble_missing_piece_hint_carries_draft_only_with_draft(self):
        sb = self.board(piece_board())
        code, out, err = run_main(["assemble", str(sb), "--draft"])
        self.assertEqual(code, 1)
        self.assertIn(f"piece a missing: run build.py piece {sb} --draft --seg a", err)
        self.assertIn(f"piece b missing: run build.py piece {sb} --draft --seg b", err)
        code, out, err = run_main(["assemble", str(sb)])
        self.assertEqual(code, 1)
        self.assertIn(f"piece a missing: run build.py piece {sb} --seg a", err)
        self.assertNotIn("--draft", err)

    def test_redo_hint_names_the_piece_path_and_the_full_build(self):
        sb = self.board(piece_board())
        self.run_ok(["voice", str(sb)])
        out = self.run_ok(["redo", str(sb), "--say", "First line", "--fix", "Furst line here."])
        self.assertIn(f"now: build.py piece {sb} --stale, then build.py assemble {sb} "
                      f"(or build.py build {sb} for a full build)", out)


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
@unittest.skipUnless(HAVE_ORIGINS, NEEDS_ORIGINS)
class PieceOverCapKeepsBuilding(PiecesBase):
    """A target over its maxSecs is reported and skipped, the other targets are built, the run ends 1."""

    CAP = r"error: segment %s: \d+ frames \([\d.]+ s\) over maxSecs 0.5 \(5 frames at 10 fps\)"

    def piece_json(self, sid, mode="final"):
        return self.tmp / "sb_pieces" / sid / mode / "piece.json"

    def over_board(self, over_id):
        data = piece_board()
        data["segments"][{"a": 0, "b": 1}[over_id]]["maxSecs"] = 0.5
        return self.board(data)

    def test_the_fine_target_is_built_and_the_over_one_is_not(self):
        sb = self.over_board("b")
        code, out, err = run_main(["piece", str(sb), "--seg", "a", "--seg", "b"])
        self.assertEqual(code, 1, err + out)
        self.assertRegex(err, self.CAP % "b")
        self.assertNotIn("segment a:", err)
        self.assertTrue(self.piece_json("a").exists())
        self.assertFalse(self.piece_json("b").exists())

    def test_the_over_target_first_in_the_list_does_not_stop_the_next(self):
        sb = self.over_board("a")
        code, out, err = run_main(["piece", str(sb), "--draft", "--seg", "a", "--seg", "b"])
        self.assertEqual(code, 1, err + out)
        self.assertRegex(err, self.CAP % "a")
        self.assertNotIn("segment b:", err)
        self.assertTrue(self.piece_json("b", "draft").exists())
        self.assertFalse(self.piece_json("a", "draft").exists())

    def test_every_target_over_builds_nothing_and_exits_1(self):
        data = piece_board()
        for seg in data["segments"]:
            seg["maxSecs"] = 0.5
        sb = self.board(data)
        code, out, err = run_main(["piece", str(sb), "--seg", "a", "--seg", "b"])
        self.assertEqual(code, 1, err + out)
        self.assertRegex(err, self.CAP % "a")
        self.assertRegex(err, self.CAP % "b")
        self.assertFalse(self.piece_json("a").exists())
        self.assertFalse(self.piece_json("b").exists())

    def test_no_target_over_still_exits_0(self):
        sb = self.board(piece_board())
        self.run_ok(["piece", str(sb), "--seg", "a", "--seg", "b"])
        self.assertTrue(self.piece_json("a").exists())
        self.assertTrue(self.piece_json("b").exists())


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
@unittest.skipUnless(HAVE_ORIGINS, NEEDS_ORIGINS)
class StandInFromTake(PiecesBase):
    """The stand-in length is secs, then the length of the segment's takes (the row status shows), then the
    earlier piece."""

    def test_no_secs_no_take_no_piece_stops_and_names_the_take(self):
        sb = self.board(piece_board())
        code, out, err = run_main(["assemble", str(sb), "--draft", "--stand-in", "b"])
        self.assertEqual(code, 2)
        self.assertIn("stand-in b: no length (no secs, no take, no earlier piece)", err)

    def open_bd(self, sb, draft=True):
        from types import SimpleNamespace
        with contextlib.redirect_stdout(io.StringIO()):
            return build.open_board(SimpleNamespace(storyboard=str(sb), gemini_transport=None), draft)

    def stand_in_stop(self, bd, i):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            build.stand_in_secs(bd, i)
        self.assertEqual(cm.exception.code, 2)
        return err.getvalue()

    def drop_takes(self, bd):
        for f in bd.tts.glob("*.wav"):
            f.unlink()

    def test_secs_comes_before_the_take(self):
        sb = self.board(piece_board())
        self.run_ok(["voice", str(sb)])
        data = piece_board()
        data["segments"][1]["secs"] = 7
        self.board(data)
        self.assertEqual(build.stand_in_secs(self.open_bd(sb), 1), 7.0)

    def test_take_length_is_the_status_length_of_a_segment_with_several_say_lines(self):
        sb = self.board(piece_board())  # a: two sentences and a 0.5 s pause between them
        self.run_ok(["voice", str(sb)])
        st = self.status(sb, "--draft")
        bd = self.open_bd(sb)
        for i, sid in enumerate(("a", "b")):
            self.assertEqual(st[sid]["takes"]["missing"], [])
            self.assertAlmostEqual(build.stand_in_secs(bd, i), st[sid]["secs"], delta=0.001)
        self.assertGreater(st["a"]["secs"], 0.5)

    def test_take_comes_before_the_earlier_piece(self):
        sb = self.board(piece_board())
        self.run_ok(["piece", str(sb), "--seg", "b", "--draft"])
        data = piece_board()
        data["segments"][1]["say"] = "The clip talks, now much longer than it did before the piece was built."
        self.board(data)
        self.run_ok(["voice", str(sb)])  # the new line's take; the piece of the old line stays
        bd = self.open_bd(sb)
        pointer = json.loads((self.tmp / "sb_pieces" / "b" / "draft" / "piece.json").read_text())
        self.assertAlmostEqual(build.stand_in_secs(bd, 1), self.status(sb, "--draft")["b"]["secs"], delta=0.001)
        self.assertNotAlmostEqual(build.stand_in_secs(bd, 1), pointer["frames"] / bd.fps, delta=0.001)

    def test_missing_take_falls_back_to_the_earlier_piece_of_this_mode_then_the_other(self):
        sb = self.board(piece_board())
        self.run_ok(["piece", str(sb), "--seg", "b", "--draft"])
        bd = self.open_bd(sb)
        draft = json.loads((self.tmp / "sb_pieces" / "b" / "draft" / "piece.json").read_text())["frames"]
        self.drop_takes(bd)
        self.assertEqual(build.stand_in_secs(bd, 1), draft / bd.fps)
        self.run_ok(["voice", str(sb)])
        self.run_ok(["piece", str(sb), "--seg", "b"])  # the final piece, now the draft one goes
        shutil.rmtree(self.tmp / "sb_pieces" / "b" / "draft")
        final = json.loads((self.tmp / "sb_pieces" / "b" / "final" / "piece.json").read_text())["frames"]
        self.drop_takes(bd)
        self.assertEqual(build.stand_in_secs(bd, 1), final / bd.fps)

    def test_missing_take_and_no_piece_stops(self):
        sb = self.board(piece_board())
        self.run_ok(["voice", str(sb)])
        bd = self.open_bd(sb)
        self.drop_takes(bd)
        self.assertIn("stand-in b: no length (no secs, no take, no earlier piece)", self.stand_in_stop(bd, 1))

    @unittest.skipUnless(HAVE_PLAYWRIGHT, NEEDS_PLAYWRIGHT)
    def test_stand_in_takes_its_length_from_the_take_without_secs_or_piece(self):
        sb = self.board(piece_board())
        self.run_ok(["voice", str(sb)])  # the takes of both segments are in tts/
        self.run_ok(["piece", str(sb), "--seg", "a", "--draft"])  # b has a take but no piece
        self.assertFalse((self.tmp / "sb_pieces" / "b").exists())
        row = self.status(sb, "--draft")["b"]
        self.assertEqual(row["takes"]["missing"], [])
        self.assertGreater(row["secs"], 0)
        out = self.run_ok(["assemble", str(sb), "--draft", "--stand-in", "b"])
        self.assertIn("stand-in: b (missing)", out)
        import review_manifest
        man = review_manifest.load(self.tmp / "sb.manifest.json")
        segs = {x["id"]: x for t in man["tracks"] if t["id"] == "segments" for x in t["items"]}
        self.assertEqual(segs["b"]["piece"], {"mode": "draft", "standIn": True})
        self.assertAlmostEqual(segs["b"]["b"] - segs["b"]["a"], row["secs"], delta=0.001)


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(REAL_STORYBOARD, "oneTake needs the real storyboard.py (its timeline takes the split times)")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
class StandInFromOneTake(TTSStubbed):
    """A oneTake segment gives its take length only with a valid split of this very take, as in status."""

    def setUp(self):
        super().setUp()
        stub = self.tmp / "tts_onetake.py"
        stub.write_text(ONE_TAKE_STUB, encoding="utf-8")
        self.saved["STUB_MODE"] = os.environ.pop("STUB_MODE", None)
        os.environ["PITCH_VIDEO_TTS_CMD"] = f"{sys.executable} {stub}"
        keys = build.storyboard.SEGMENT_KEYS
        if "oneTake" not in keys:  # until the storyboard schema knows the key
            patch = mock.patch.object(build.storyboard, "SEGMENT_KEYS", set(keys) | {"oneTake"})
            patch.start()
            self.addCleanup(patch.stop)
        self.sb = write_board(self.tmp, {"video": {"width": 320, "height": 240, "fps": 10}, "segments": [
            {"id": "intro", "oneTake": True, "slide": {"layout": "title", "title": "T"},
             "say": ["First sentence is here.", "The second one is a bit longer than that.", "Third."]}]})
        code, out, err = run_main(["voice", str(self.sb)])
        self.assertEqual(code, 0, err + out)

    def open_bd(self):
        from types import SimpleNamespace
        with contextlib.redirect_stdout(io.StringIO()):
            return build.open_board(SimpleNamespace(storyboard=str(self.sb), gemini_transport=None), True)

    def status_row(self):
        code, out, err = run_main(["status", str(self.sb), "--draft", "--json"])
        self.assertEqual(code, 0, err + out)
        return json.loads(out)["segments"][0]

    def stop(self, bd):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            build.stand_in_secs(bd, 0)
        self.assertEqual(cm.exception.code, 2)
        return err.getvalue()

    def test_valid_split_gives_the_take_length(self):
        row = self.status_row()
        self.assertEqual(row["takes"]["missing"], [])
        self.assertGreater(row["secs"], 1.0)
        self.assertAlmostEqual(build.stand_in_secs(self.open_bd(), 0), row["secs"], delta=0.001)

    def test_no_split_is_no_take(self):
        bd = self.open_bd()
        (key,) = set(bd.where.values())
        (bd.tts / f"{key}.split.json").unlink()
        self.assertEqual(self.status_row()["takes"]["missing"], [key])
        self.assertIn("stand-in intro: no length (no secs, no take, no earlier piece)", self.stop(bd))
        self.assertFalse((bd.tts / f"{key}.split.json").exists())  # a stand-in never writes the split

    def test_split_of_another_take_is_no_take(self):
        bd = self.open_bd()
        (key,) = set(bd.where.values())
        split = bd.tts / f"{key}.split.json"
        doc = json.loads(split.read_text())
        doc["sha1"] = "0" * 40
        split.write_text(json.dumps(doc) + "\n")
        self.assertEqual(self.status_row()["takes"]["missing"], [key])
        self.assertIn("no length (no secs, no take, no earlier piece)", self.stop(bd))


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
class GravesNoteWhenSent(TTSStubbed):
    """The precomposed-grave note is printed once per line, only when the line's text goes to TTS; computing
    the keys (status, film_lint, a cached take) prints nothing, and the key stays that of the split text."""

    PRECOMPOSED = "\u0429\u0435 \u0433\u043e \u0432\u045d\u0434\u044f \u0443\u0442\u0440\u0435."
    COMBINING = "\u0429\u0435 \u0433\u043e \u0432\u0438\u0300\u0434\u044f \u0443\u0442\u0440\u0435."

    def norm(self):
        segs = [{"id": "intro", "slide": {"layout": "title", "title": "T"}, "say": ["Plain line.", self.PRECOMPOSED]}]
        sb = write_board(self.tmp, {"segments": segs, "language": "bg-BG"})
        return build.storyboard.normalize(json.loads(sb.read_text()), sb)

    def quiet_jobs(self, norm):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            jobs, where = build.line_jobs(norm, "vertex")
        self.assertNotIn("precomposed grave", out.getvalue() + err.getvalue())
        return jobs, where

    def test_keys_only_print_nothing(self):
        self.quiet_jobs(self.norm())

    def test_key_is_of_the_split_text(self):
        norm = self.norm()
        jobs, where = self.quiet_jobs(norm)
        job = jobs[where[(0, 1)]]
        self.assertEqual(job["said"], self.COMBINING)
        expected = build.storyboard.cache_key(
            model=norm.get("model", build.MODEL), voice=job["voice"], style=job["style"], spoken=self.COMBINING,
            takes=job["takes"], target_f0=None, temperature=build.TEMPERATURE, seed=build.SEED, transport="vertex",
            trim=True, loudnorm=build.LOUDNORM)
        self.assertEqual(job["key"], expected)

    def test_sent_line_logs_once_cached_line_not_at_all(self):
        norm = self.norm()
        jobs, _ = self.quiet_jobs(norm)
        tts_dir = self.tmp / "tts"
        first, again = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(first):
            build.synthesize(jobs, norm, tts_dir, None)
        self.assertEqual(first.getvalue().count("precomposed grave"), 1)
        self.assertIn("segment intro line 1: 1 precomposed grave letter(s) (\u045d\u00d71)", first.getvalue())
        self.assertNotIn("line 0:", first.getvalue())
        with contextlib.redirect_stdout(again):
            build.synthesize(jobs, norm, tts_dir, None)  # every take cached: no text is sent
        self.assertNotIn("precomposed grave", again.getvalue())
        self.assertEqual(len(self.calls()), 2)

    def test_shared_take_names_every_line(self):
        segs = [{"id": "a", "slide": {"layout": "title", "title": "T"}, "say": self.PRECOMPOSED},
                {"id": "b", "slide": {"layout": "title", "title": "U"}, "say": self.PRECOMPOSED}]
        sb = write_board(self.tmp, {"segments": segs, "language": "bg-BG"})
        norm = build.storyboard.normalize(json.loads(sb.read_text()), sb)
        jobs, where = self.quiet_jobs(norm)
        self.assertEqual(len(jobs), 1)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            build.synthesize({where[(1, 0)]: jobs[where[(1, 0)]]}, norm, self.tmp / "tts", None)
        notes = [x for x in out.getvalue().splitlines() if "precomposed grave" in x]
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith("segment a line 0, segment b line 0: 1 precomposed"), notes)

    def test_failed_tts_leaves_only_its_own_note(self):
        stub = self.tmp / "tts_stub_fail.py"
        stub.write_text('import sys\nprint("note: 1 precomposed grave letter(s) (x) sent", file=sys.stderr)\n'
                        'print("HTTP 400", file=sys.stderr)\nsys.exit(1)\n', encoding="utf-8")
        os.environ["PITCH_VIDEO_TTS_CMD"] = f"{sys.executable} {stub}"
        norm = self.norm()
        jobs, where = self.quiet_jobs(norm)
        job = jobs[where[(0, 1)]]
        tts_dir = self.tmp / "tts"
        tts_dir.mkdir()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            error = build.run_tts(job, norm, tts_dir, 1, None)
        self.assertNotIn("precomposed grave", out.getvalue())
        self.assertEqual(error.count("precomposed grave"), 1)
        self.assertFalse((tts_dir / f"{job['key']}.wav").exists())


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
@unittest.skipUnless(HAVE_ORIGINS, NEEDS_ORIGINS)
class GravesNoteCommands(PiecesBase):
    """Through the CLI: status says nothing about the graves; piece notes the line it voices, once."""

    def test_status_quiet_piece_notes_once(self):
        data = piece_board()
        data["segments"][0]["say"][0] = "\u0429\u0435 \u0433\u043e \u0432\u045d\u0434\u044f."
        sb = self.board(data)
        code, out, err = run_main(["status", str(sb)])
        self.assertEqual(code, 0, err + out)
        self.assertNotIn("precomposed grave", out + err)
        out = self.run_ok(["piece", str(sb), "--seg", "a"])
        self.assertEqual(out.count("precomposed grave"), 1)
        self.assertIn("segment a line 0:", out)
        code, out, err = run_main(["piece", str(sb), "--seg", "a"])  # the take exists now
        self.assertEqual(code, 0, err + out)
        self.assertNotIn("precomposed grave", out + err)
        code, out, err = run_main(["status", str(sb)])
        self.assertNotIn("precomposed grave", out + err)


def layout_take(path, layout, blips=(), rate=16000):
    """A mono take from [("say", secs) | ("gap", secs)]: a 220 Hz tone or digital silence; a blip is one loud sample
    at that second, which splits a pause in two for silencedetect (as in the measured real take)."""
    pcm = []
    for kind, secs in layout:
        n = round(rate * secs)
        pcm += [int(8000 * math.sin(2 * math.pi * 220 * i / rate)) for i in range(n)] if kind == "say" else [0] * n
    for t in blips:
        pcm[round(rate * t)] = 4000
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{len(pcm)}h", *pcm))
    return path


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
class OneTakeCalibration(unittest.TestCase):
    """The ONE_TAKE_* constants set from real takes (2026-10-29), one test per edge, and the measured take."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pv-onetake-cal-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_calibrated_values(self):
        self.assertEqual(build.ONE_TAKE_SILENCE, "silencedetect=noise=-35dB:d=0.15")
        self.assertEqual(build.ONE_TAKE_BAND, (0.6, 2.0))
        self.assertEqual(build.ONE_TAKE_MIN_S_PER_CHAR, 0.03)

    # ONE_TAKE_MIN_S_PER_CHAR 0.03: 100 characters in 1 sentence → a floor of 3.00 s
    def floor_job(self):
        return {"segment": "m", "said": "x" * 100, "parts": ["x" * 100]}

    def test_take_just_over_the_s_per_char_floor_is_accepted(self):
        wav = layout_take(self.tmp / "t.wav", [("say", 3.02)])
        self.assertIsNone(build.one_take_refused(self.floor_job(), wav))

    def test_take_just_under_the_s_per_char_floor_is_refused(self):
        wav = layout_take(self.tmp / "t.wav", [("say", 2.98)])
        self.assertEqual(build.one_take_refused(self.floor_job(), wav),
                         "segment m: the oneTake take is 2.98 s for 100 characters in 1 sentence(s), "
                         "under 3.00 s: refused, not cached")

    # ONE_TAKE_SILENCE d=0.15: a pause of 0.18 s is a sentence boundary, one of 0.12 s is not seen
    def test_pause_just_over_d_is_a_cut(self):
        wav = layout_take(self.tmp / "t.wav", [("say", 1.0), ("gap", 0.18), ("say", 1.0)])
        spans, why = build.split_take(wav, build.wav_secs(wav), [16, 16])
        self.assertIsNone(why)
        self.assertEqual(len(spans), 2)
        self.assertAlmostEqual(spans[0][1], 1.0, delta=0.01)
        self.assertAlmostEqual(spans[1][0], 1.18, delta=0.01)

    def test_pause_just_under_d_is_no_cut(self):
        wav = layout_take(self.tmp / "t.wav", [("say", 1.0), ("gap", 0.12), ("say", 1.0)])
        self.assertEqual(build.split_take(wav, build.wav_secs(wav), [16, 16]),
                         (None, "2 sentences need 1 pauses, the take has 0"))

    # ONE_TAKE_BAND (0.6, 2.0) with ONE_TAKE_SLACK 0.25: sentence 1 of 40 characters lasts k s, sentence 2 of
    # 400 characters 26 s, a 0.4 s pause between; the take's rate is (k + 26) / 440, so sentence 1 must last
    # 0.6·40·(k + 26)/440 − 0.25 ≤ k ≤ 2.0·40·(k + 26)/440 + 0.25, that is 1.236 ≤ k ≤ 6.083
    def band(self, k):
        secs = k + 0.4 + 26.0
        with mock.patch.object(build, "take_silences", return_value=[(k, k + 0.4)]):
            return build.split_take(self.tmp / "none.wav", secs, [40, 400])

    def test_sentence_just_over_the_low_band_edge_is_accepted(self):
        spans, why = self.band(1.26)
        self.assertIsNone(why)
        self.assertEqual(spans, [(0.0, 1.26), (1.66, 27.66)])

    def test_sentence_just_under_the_low_band_edge_is_refused(self):  # the old low edge 0.5 let 1.21 s through
        self.assertEqual(self.band(1.21), (None, "sentence 1: 1.21 s for 40 characters"))

    def test_sentence_just_under_the_high_band_edge_is_accepted(self):
        spans, why = self.band(6.05)
        self.assertIsNone(why)
        self.assertEqual(len(spans), 2)

    def test_sentence_just_over_the_high_band_edge_is_refused(self):
        self.assertEqual(self.band(6.12), (None, "sentence 1: 6.12 s for 40 characters"))

    def test_measured_take_is_accepted_and_split_in_three(self):
        """A real take (2026-10-29): 9.58 s, 136 characters (Python len), sentences of 46, 45 and
        45 characters; silencedetect saw the first sentence pause in two pieces (0.24 + 0.29 s, a blip at
        3.448), the second 0.66 s, and comma pauses of 0.24 and 0.17 s inside sentences 1 and 3."""
        wav = layout_take(self.tmp / "measured.wav", [
            ("say", 0.879), ("gap", 0.240), ("say", 2.090), ("gap", 0.529), ("say", 2.801), ("gap", 0.657),
            ("say", 1.230), ("gap", 0.167), ("say", 0.987)], blips=[3.448])
        job = {"segment": "level", "said": "x" * 136, "parts": ["x" * 46, "x" * 45, "x" * 45]}
        self.assertIsNone(build.one_take_refused(job, wav))
        secs = build.wav_secs(wav)
        self.assertAlmostEqual(secs, 9.58, places=3)
        spans, why = build.split_take(wav, secs, [46, 45, 45])
        self.assertIsNone(why)
        want = [(0.0, 3.209), (3.738, 6.539), (7.196, 9.58)]  # the two pieces are one pause, 3.209-3.738
        self.assertEqual(len(spans), 3)
        for (a, b), (wa, wb) in zip(spans, want, strict=True):
            self.assertAlmostEqual(a, wa, delta=0.01)
            self.assertAlmostEqual(b, wb, delta=0.01)


MEASURED_TAKE = [("say", 0.879), ("gap", 0.240), ("say", 2.090), ("gap", 0.529), ("say", 2.801), ("gap", 0.657),
                 ("say", 1.230), ("gap", 0.167), ("say", 0.987)]  # a blip at 3.448


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
class OneTakePauseMerge(unittest.TestCase):
    """silencedetect pieces of one pause are one pause before the split picks the longest."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pv-onetake-merge-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_merge_value(self):
        self.assertEqual(build.ONE_TAKE_MERGE, 0.02)

    def test_measured_pieces_merge_into_one_pause(self):
        wav = layout_take(self.tmp / "measured.wav", MEASURED_TAKE, blips=[3.448])
        pieces = build.take_silences(wav, build.wav_secs(wav))
        near = [(a, b) for a, b in pieces if 3.0 < a < 3.8]
        self.assertEqual(len(near), 2)  # what silencedetect reports: 0.239 + 0.290 s
        merged = build.merge_pauses(pieces)
        self.assertEqual(len(merged), len(pieces) - 1)
        (one,) = [(a, b) for a, b in merged if 3.0 < a < 3.8]
        self.assertAlmostEqual(one[0], 3.209, delta=0.005)
        self.assertAlmostEqual(one[1], 3.738, delta=0.005)

    def test_measured_take_splits_in_three_at_the_whole_pause(self):
        wav = layout_take(self.tmp / "measured.wav", MEASURED_TAKE, blips=[3.448])
        spans, why = build.split_take(wav, build.wav_secs(wav), [46, 45, 45])
        self.assertIsNone(why)
        self.assertEqual(len(spans), 3)
        for (a, b), (wa, wb) in zip(spans, [(0.0, 3.209), (3.738, 6.539), (7.196, 9.58)], strict=True):
            self.assertAlmostEqual(a, wa, delta=0.01)
            self.assertAlmostEqual(b, wb, delta=0.01)

    def test_pieces_just_inside_the_gap_merge(self):
        self.assertEqual(build.merge_pauses([(1.0, 1.2), (1.21, 1.4)]), [(1.0, 1.4)])

    def test_pauses_just_outside_the_gap_do_not_merge(self):
        self.assertEqual(build.merge_pauses([(1.0, 1.2), (1.23, 1.4)]), [(1.0, 1.2), (1.23, 1.4)])

    def test_pauses_far_apart_do_not_merge(self):  # the comma pause and the sentence pause of the measured take
        self.assertEqual(build.merge_pauses([(3.209, 3.738), (0.879, 1.119)]), [(0.879, 1.119), (3.209, 3.738)])

    def test_short_sentence_pause_and_a_pause_in_two_pieces_split_right(self):
        """A 0.20 s sentence pause shorter than a 0.24 s comma pause, and a sentence pause in two pieces: before
        the pause merge the cuts stood on the comma and the 0.29 s piece and a wrong split was accepted; the merge
        joined the pieces and refused (the comma and the whole 0.53 s pause left sentence 2 too short). Since the
        best-fit split the cuts are the combination that fits the text: the whole 0.53 s pause and the 0.20 s
        sentence pause."""
        pauses = [(1.65, 1.89), (3.209, 3.448), (3.448, 3.738), (6.539, 6.739)]
        with mock.patch.object(build, "take_silences", return_value=pauses):
            self.assertEqual(build.split_take(self.tmp / "none.wav", 9.123, [46, 45, 45]),
                             ([(0.0, 3.209), (3.738, 6.539), (6.739, 9.123)], None))


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
class MusicRunsManifest(unittest.TestCase):
    """One music item per run of segments with "music": true; their chapter items carry the flag."""

    def setUp(self):
        import review_manifest
        self.rm = review_manifest
        self.tmp = Path(tempfile.mkdtemp(prefix="pv-music-")).resolve()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_two_runs_give_two_items(self):
        data = manifest_board()
        data["segments"][2]["music"] = True  # intro and seg-2: two runs, seg-1 between them has none
        sb = self.tmp / "sb.json"
        norm = build.storyboard.normalize(data, sb)
        durations = {(i, k): 1.0 for i, seg in enumerate(norm["segments"])
                     for k, it in enumerate(seg["say"]) if it["kind"] == "say"}
        rows = build.build_rows(norm, durations, 30, {"play": True})
        doc = build.manifest_doc(norm, data, rows, self.tmp / "out/pitch", sb, (320, 240), 30, False)
        self.assertEqual(self.rm.validate(doc), [])
        music = [x for t in doc["tracks"] if t["id"] == "music" for x in t["items"]]
        self.assertEqual([m["id"] for m in music], ["music", "music.2"])
        edges = lambda r: (round(r["at"], 3), round(r["at"] + r["d"], 3))  # noqa: E731
        self.assertEqual([(m["a"], m["b"]) for m in music], [edges(rows[0]), edges(rows[2])])
        self.assertEqual([m["ref"]["path"] for m in music], ["segments[0].music", "segments[2].music"])
        self.assertEqual({m["text"] for m in music}, {"m.wav from 3 s"})
        segs = [x for t in doc["tracks"] if t["id"] == "segments" for x in t["items"]]
        self.assertEqual([bool(x.get("music")) for x in segs], [True, False, True, False])
        self.assertIn({"track": "music", "path": "pitch.music.wav"}, doc["stems"])


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
class MusicOldBlockAlone(TTSStubbed):
    """A music block with no segment asking for music stops the build: it would lose its music unseen."""

    def test_old_block_alone_exits_2(self):
        ffrun("-f", "lavfi", "-i", "sine=f=330:d=1.5:r=48000", "-ac", "2", self.tmp / "bed.wav")
        ffrun("-f", "lavfi", "-i", "color=c=red:s=320x240", "-frames:v", "1", self.tmp / "pic.png")
        sb = write_board(self.tmp, {"video": {"width": 320, "height": 240, "fps": 10}, "maxMB": 2,
                                    "music": {"file": "bed.wav"},
                                    "segments": [{"still": {"file": "pic.png"}, "say": "No music asked here."}]})
        code, out, err = run_main(["build", str(sb)])
        self.assertEqual(code, 2, err + out)
        self.assertIn('music: since 0.6.0 the music plays only in segments with "music": true', err + out)
        self.assertFalse((self.tmp / "sb.mp4").exists())


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
@unittest.skipUnless(HAVE_PLAYWRIGHT, NEEDS_PLAYWRIGHT)
@unittest.skipUnless((SHARED / "mix.py").exists(), "shared mix.py missing")
class MusicStandInKeepsItsRun(PiecesBase):
    """A stand-in inside a run neither splits nor restarts it; only its own span is silent."""

    def test_stand_in_inside_a_run(self):
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("numpy missing (music envelope)")
        ffrun("-f", "lavfi", "-i", "sine=f=330:d=20:r=48000", "-ac", "2", self.tmp / "bed.wav")
        data = piece_board()
        data["music"] = {"file": "bed.wav"}
        data["segments"].append({"id": "c", "still": {"file": "pic.png"}, "say": "After the stand-in."})
        for seg in data["segments"]:
            seg["music"] = True
        data["segments"][1]["secs"] = 3
        sb = self.board(data)
        self.run_ok(["piece", str(sb), "--seg", "a"])
        self.run_ok(["piece", str(sb), "--seg", "c"])
        seen = []
        real_bed = build.mix.run_bed

        def spy(src, runs, *a, **kw):
            seen.append(list(runs))
            return real_bed(src, runs, *a, **kw)

        with mock.patch.object(build.mix, "run_bed", spy):
            self.run_ok(["assemble", str(sb), "--stand-in", "b"])
        tl = json.loads((self.tmp / "sb.timeline.json").read_text())
        self.assertEqual([s.get("music") for s in tl["segments"]], [True, True, True])
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(seen[0]), 1)  # one run: the track is not restarted after the stand-in
        a, b, first = seen[0][0]
        self.assertEqual(first, 0)
        self.assertAlmostEqual(a, 0.0, places=3)
        self.assertAlmostEqual(b, tl["duration"], places=3)
        import review_manifest
        man = review_manifest.load(self.tmp / "sb.manifest.json")
        music = [x for t in man["tracks"] if t["id"] == "music" for x in t["items"]]
        self.assertEqual([(m["id"], m["a"], m["b"]) for m in music], [("music", 0.0, man["duration"])])
        seg_b = next(x for t in man["tracks"] if t["id"] == "segments" for x in t["items"] if x["id"] == "b")
        self.assertTrue(seg_b.get("music"))

        def peak(t0, dur):
            r = subprocess.run(["ffmpeg", "-hide_banner", "-ss", f"{t0:.3f}", "-t", f"{dur:.3f}",
                                "-i", str(self.tmp / "sb.music.wav"), "-af", "volumedetect", "-f", "null", "-"],
                               capture_output=True, text=True)
            v = re.search(r"max_volume: (-?[\d.]+|-inf) dB", r.stderr).group(1)
            return -200.0 if v == "-inf" else float(v)

        self.assertLess(peak(seg_b["a"] + 0.5, seg_b["b"] - seg_b["a"] - 1), -60)  # silent over the stand-in
        seg_c = next(x for t in man["tracks"] if t["id"] == "segments" for x in t["items"] if x["id"] == "c")
        self.assertGreater(peak(seg_c["a"] + 0.5, 0.5), -40)  # the run goes on after it


# ---- bg-stress before every Bulgarian TTS request (the bg_stress client mocked, no server, no network)

GRAVE = "̀"
BG_A = "Това е парата ни."  # This is our steam.
BG_B = "Говорим тук."  # We talk here.
BG_C = "И трето изречение."  # And a third sentence.
BG_VOWELS = set("аеиоуъюяАЕИОУЪЮЯ")


def fake_mark(text):
    """The stub server's rule: U+0300 after the first vowel of every word with two or more vowels."""
    out = []
    for word in text.split(" "):
        if GRAVE not in word and sum(ch in BG_VOWELS for ch in word) >= 2:
            k = next(n for n, ch in enumerate(word) if ch in BG_VOWELS)
            word = word[:k + 1] + GRAVE + word[k + 1:]
        out.append(word)
    return " ".join(out)


class FakeStresser:
    """Stands in for bg_stress.Stresser: one cache per folder (class-level, so separate instances share it),
    requests counted per text; down=True raises the client's "no server known" StressError on a miss."""

    caches, requests, made, down = {}, [], [], False
    source_name = "bg-stress"

    def __init__(self, cache_dir, *, write=True, network=True):
        self.cache_dir, self.write, self.network = Path(cache_dir), write, network
        self.hits = self.calls = 0
        FakeStresser.made.append(self)

    @classmethod
    def reset(cls):
        cls.caches, cls.requests, cls.made, cls.down = {}, [], [], False

    def stress(self, text_in):
        text_in = build.bg_stress.acute_to_grave(text_in)
        if not build.bg_stress.has_cyrillic(text_in):
            return text_in
        cache = FakeStresser.caches.setdefault(str(self.cache_dir), {})
        if text_in in cache:
            self.hits += 1
            return cache[text_in]
        if not self.network:
            raise build.bg_stress.StressPending(text_in)
        if FakeStresser.down:
            raise build.bg_stress.StressError("bg-stress: no server known: set BG_STRESS_URL (and BG_STRESS_API_KEY), "
                                              "or install the bg-stress plugin, or set BG_STRESS_CLIENT to its "
                                              "stress.py")
        FakeStresser.requests.append(text_in)
        self.calls += 1
        out = fake_mark(text_in)
        if self.write:
            cache[text_in] = out
        return out

    def checks(self, text_in):
        return []


ARGV_STUB = r"""
import json, math, os, struct, sys, wave
a = sys.argv[1:]
text = open(a[0], encoding="utf-8").read().strip()
with open(os.environ["STUB_LOG"], "a") as f:
    f.write(json.dumps({"open": 1, "text": text, "argv": a}) + "\n")
with wave.open(a[1], "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(48000)
    w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 220 * i / 48000)))
                           for i in range(24000)))
"""


class StressMocked(TTSStubbed):
    def setUp(self):
        super().setUp()
        FakeStresser.reset()
        patch = mock.patch.object(build.bg_stress, "Stresser", FakeStresser)
        patch.start()
        self.addCleanup(patch.stop)

    def bg_norm(self, segs, **top):
        sb = write_board(self.tmp, {"segments": segs, "language": "bg-BG", **top})
        return build.storyboard.normalize(json.loads(sb.read_text()), sb), sb

    def ns(self, **kw):
        return SimpleNamespace(**{"no_stress": False, "gemini_transport": None, **kw})

    def jobs_of(self, norm, stresser):
        with contextlib.redirect_stdout(io.StringIO()):
            return build.line_jobs(norm, "vertex", stresser)

    def key_of_text(self, norm, job, spoken):
        return build.storyboard.cache_key(
            model=norm.get("model", build.MODEL), voice=job["voice"], style=job["style"], spoken=spoken,
            takes=job["takes"], target_f0=None, temperature=build.TEMPERATURE, seed=build.SEED, transport="vertex",
            trim=True, loudnorm=build.LOUDNORM)


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
class StressKeys(StressMocked):
    """take_job: the key is of the stressed text; en-US and the opt-out keep the 0.5.0 keys, loudly."""

    def test_bulgarian_line_is_stressed_before_the_key(self):
        norm, _ = self.bg_norm([{"id": "a", "slide": {"layout": "title", "title": "T"}, "say": BG_A}])
        s = build.stress_of(norm, self.tmp, self.ns())
        self.assertIsInstance(s, FakeStresser)
        self.assertEqual(s.cache_dir, self.tmp / "tts" / "stress")
        jobs, where = self.jobs_of(norm, s)
        job = jobs[where[(0, 0)]]
        self.assertEqual(job["said"], fake_mark(BG_A))
        self.assertIn(GRAVE, job["said"])
        self.assertEqual(job["stress"], "on")
        self.assertEqual(job["key"], self.key_of_text(norm, job, fake_mark(BG_A)))
        off, _ = self.jobs_of(norm, None)
        self.assertNotEqual(set(off), set(jobs))  # the 0.5.0 take had no marks: a new key, voiced again
        self.assertEqual(FakeStresser.requests, [BG_A])

    def test_en_us_is_untouched(self):
        sb = write_board(self.tmp, {"segments": [{"slide": {"layout": "title", "title": "T"}, "say": "Plain line."}]})
        norm = build.storyboard.normalize(json.loads(sb.read_text()), sb)
        self.assertIsNone(build.stress_of(norm, self.tmp, self.ns()))
        jobs, where = self.jobs_of(norm, None)
        job = jobs[where[(0, 0)]]
        self.assertEqual(job["key"], self.key_of_text(norm, job, "Plain line."))
        self.assertEqual(job["stress"], "off")
        self.assertEqual(FakeStresser.made, [])

    def test_opt_out_gives_the_keys_of_the_unmarked_text_loudly(self):
        acute = BG_A.replace("парата", "па́рата")
        segs = [{"id": "a", "slide": {"layout": "title", "title": "T"}, "say": [BG_A, acute]}]
        for name, top, flag in (("storyboard", {"stress": False}, False), ("flag", {}, True)):
            with self.subTest(name):
                norm, _ = self.bg_norm(segs, **top)
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    s = build.stress_of(norm, self.tmp, self.ns(no_stress=flag))
                self.assertIsNone(s)
                why = "--no-stress" if flag else '"stress": false'
                self.assertIn(f"WARNING: stress marks are OFF ({why}): 2 Bulgarian line(s) go to the voice without "
                              "automatic stress marks", err.getvalue())
                jobs, where = self.jobs_of(norm, s)
                for k, text in enumerate((BG_A, acute)):
                    job = jobs[where[(0, k)]]
                    self.assertEqual(job["said"], text)  # no ACUTE→GRAVE either
                    self.assertEqual(job["key"], self.key_of_text(norm, job, build.sent_text(text, {})[0]))
                    self.assertEqual(job["stress"], "off")
        self.assertEqual(FakeStresser.made, [])

    def test_storyboard_true_is_the_default(self):
        norm, _ = self.bg_norm([{"slide": {"layout": "title", "title": "T"}, "say": BG_A}], stress=True)
        self.assertIsInstance(build.stress_of(norm, self.tmp, self.ns()), FakeStresser)

    def test_rebuild_args_carry_no_stress(self):
        self.assertIn("--no-stress", build.rebuild_args(self.ns(no_stress=True, mb=None)))
        self.assertNotIn("--no-stress", build.rebuild_args(self.ns(mb=None)))
        self.assertTrue(build.parse_args(["piece", "sb.json", "--seg", "a", "--no-stress"]).no_stress)
        self.assertTrue(build.parse_args(["status", "sb.json", "--no-stress"]).no_stress)

    def test_cache_only_miss_is_pending_with_the_unstressed_key(self):
        norm, _ = self.bg_norm([{"id": "a", "slide": {"layout": "title", "title": "T"}, "say": BG_A}])
        s = build.stress_of(norm, self.tmp, self.ns(), network=False, write=False)
        jobs, where = self.jobs_of(norm, s)
        job = jobs[where[(0, 0)]]
        self.assertEqual(job["stress"], "pending")
        self.assertEqual(job["said"], BG_A)
        self.assertEqual(FakeStresser.requests, [])

    def test_pending_line_never_shares_a_key_with_a_stressed_one(self):
        marked = fake_mark(BG_A)
        FakeStresser.caches[str(self.tmp / "tts" / "stress")] = {BG_A: marked}  # only the unmarked line is cached
        norm, _ = self.bg_norm([{"id": "a", "slide": {"layout": "title", "title": "T"}, "say": [BG_A, marked]}])
        jobs, where = self.jobs_of(norm, build.stress_of(norm, self.tmp, self.ns(), network=False, write=False))
        self.assertEqual(jobs[where[(0, 0)]]["stress"], "on")
        self.assertEqual(jobs[where[(0, 1)]]["stress"], "pending")  # typed by hand, not stressed yet
        self.assertNotEqual(where[(0, 0)], where[(0, 1)])
        self.assertEqual(jobs[where[(0, 1)]]["said"], marked)

    def test_server_down_is_a_hard_error_with_the_opt_out(self):
        FakeStresser.down = True
        norm, _ = self.bg_norm([{"id": "a", "slide": {"layout": "title", "title": "T"}, "say": BG_A}])
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            self.jobs_of(norm, build.stress_of(norm, self.tmp, self.ns()))
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("bg-stress: no server known", err.getvalue())
        self.assertIn(build.OPT_OUT_HINT, err.getvalue())
        self.assertEqual(build.OPT_OUT_HINT,
                         'or build without stress marks: --no-stress, or "stress": false in the storyboard')

    def test_one_take_stresses_each_sentence(self):
        keys = build.storyboard.SEGMENT_KEYS
        if "oneTake" not in keys:
            patch = mock.patch.object(build.storyboard, "SEGMENT_KEYS", set(keys) | {"oneTake"})
            patch.start()
            self.addCleanup(patch.stop)
        say = [BG_A, BG_B, BG_C]
        norm, _ = self.bg_norm([{"id": "a", "oneTake": True, "slide": {"layout": "title", "title": "T"}, "say": say}])
        jobs, where = self.jobs_of(norm, build.stress_of(norm, self.tmp, self.ns()))
        job = jobs[where[(0, 0)]]
        self.assertEqual(FakeStresser.requests, say)  # one request per sentence
        self.assertEqual(job["said"], " ".join(fake_mark(x) for x in say))
        self.assertEqual(job["chars"], [len(x) for x in say])  # before stress
        self.assertEqual(job["key"], self.key_of_text(norm, job, ["oneTake", job["said"],
                                                                  [fake_mark(x) for x in say]]))


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
class StressSent(StressMocked):
    """run_tts sends the stressed text with --prepared --takes N; the guard never voices a pending line."""

    def test_tmp_txt_holds_the_stressed_text_and_prepared_is_passed(self):
        stub = self.tmp / "argv_stub.py"
        stub.write_text(ARGV_STUB, encoding="utf-8")
        os.environ["PITCH_VIDEO_TTS_CMD"] = f"{sys.executable} {stub}"
        norm, _ = self.bg_norm([{"id": "a", "slide": {"layout": "title", "title": "T"}, "say": BG_A}])
        jobs, where = self.jobs_of(norm, build.stress_of(norm, self.tmp, self.ns()))
        with contextlib.redirect_stdout(io.StringIO()):
            build.synthesize(jobs, norm, self.tmp / "tts", None)
        (call,) = self.calls()
        self.assertEqual(call["text"], fake_mark(BG_A))
        argv = call["argv"]
        self.assertIn("--prepared", argv)
        self.assertEqual(argv[argv.index("--takes") + 1], str(jobs[where[(0, 0)]]["takes"]))
        self.assertEqual(argv[argv.index("--language") + 1], "bg-BG")

    def test_guard_refuses_a_pending_job(self):
        norm, _ = self.bg_norm([{"id": "a", "slide": {"layout": "title", "title": "T"}, "say": BG_A}])
        jobs, where = self.jobs_of(norm, build.stress_of(norm, self.tmp, self.ns(), network=False, write=False))
        tts_dir = self.tmp / "tts"
        tts_dir.mkdir()
        (tts_dir / f"{where[(0, 0)]}.wav").write_bytes(b"")  # an old take on disk is not used either
        for name, call in (("synthesize", lambda: build.synthesize(jobs, norm, tts_dir, None)),
                           ("run_tts", lambda: build.run_tts(jobs[where[(0, 0)]], norm, tts_dir, 1, None))):
            with self.subTest(name):
                err = io.StringIO()
                with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
                    call()
                self.assertEqual(cm.exception.code, 2)
                self.assertIn("stress pending for segment a line 0: not voiced without stress marks", err.getvalue())
        self.assertEqual(self.calls(), [])


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
class StressCommands(StressMocked):
    """voice and redo stress every Bulgarian line before TTS; server down stops before any TTS process."""

    def board(self, **top):
        segs = [{"id": "a", "slide": {"layout": "title", "title": "T"}, "say": [BG_A, BG_B]},
                {"id": "b", "slide": {"layout": "title", "title": "U"}, "say": "English too."}]
        return write_board(self.tmp, {"segments": segs, "language": "bg-BG",
                                      "video": {"width": 320, "height": 240, "fps": 10}, **top}, indent=1)

    def test_voice_sends_stressed_text(self):
        sb = self.board()
        code, out, err = run_main(["voice", str(sb)])
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(c["text"] for c in self.calls()), sorted([fake_mark(BG_A), fake_mark(BG_B),
                                                                          "English too."]))
        self.assertEqual(sorted(FakeStresser.requests), sorted([BG_A, BG_B]))
        self.assertIn("stress: 0 line(s) from cache, 2 from bg-stress", out)
        self.log.unlink()
        code, out, err = run_main(["voice", str(sb)])  # cached stress, cached takes: no request, no TTS
        self.assertEqual(code, 0, err)
        self.assertEqual(self.calls(), [])
        self.assertEqual(len(FakeStresser.requests), 2)

    def test_voice_no_stress_sends_the_050_text(self):
        sb = self.board()
        code, out, err = run_main(["voice", str(sb), "--no-stress"])
        self.assertEqual(code, 0, err)
        self.assertIn("WARNING: stress marks are OFF (--no-stress)", err)
        self.assertEqual(sorted(c["text"] for c in self.calls()), sorted([BG_A, BG_B, "English too."]))
        self.assertEqual(FakeStresser.made, [])

    def test_server_down_stops_before_any_tts(self):
        FakeStresser.down = True
        code, out, err = run_main(["voice", str(self.board())])
        self.assertEqual(code, 2)
        self.assertIn("bg-stress: no server known", err)
        self.assertIn(build.OPT_OUT_HINT, err)
        self.assertEqual(self.calls(), [])

    def test_redo_fix_stresses_the_new_text_caption_unchanged(self):
        sb = self.board()
        self.assertEqual(run_main(["voice", str(sb)])[0], 0)
        self.log.unlink()
        fix = BG_A.replace("парата", "пара̀та")
        code, out, err = run_main(["redo", str(sb), "--at", "0:0", "--fix", fix])
        self.assertEqual(code, 0, err)
        self.assertEqual([c["text"] for c in self.calls()], [fake_mark(fix)])  # the owner's mark kept, others added
        self.assertEqual(json.loads(sb.read_text())["segments"][0]["say"][0], {"text": BG_A, "tts": fix})


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
@unittest.skipUnless(HAVE_ORIGINS, NEEDS_ORIGINS)
class StressPieces(PiecesBase):
    """Piece and assemble stress the whole board online; status reads the stress cache only (pending)."""

    def setUp(self):
        super().setUp()
        FakeStresser.reset()
        patch = mock.patch.object(build.bg_stress, "Stresser", FakeStresser)
        patch.start()
        self.addCleanup(patch.stop)

    def bg_board(self):
        data = piece_board()
        data["language"] = "bg-BG"
        data["segments"][0]["say"] = [BG_A, {"pause": 0.5}, BG_B]
        data["segments"][1]["say"] = BG_C
        return self.board(data)

    def test_status_is_offline_and_pending(self):
        sb = self.bg_board()
        st = self.status(sb)
        self.assertEqual(FakeStresser.requests, [])
        self.assertTrue(FakeStresser.made and all(not s.network and not s.write for s in FakeStresser.made))
        self.assertFalse((self.tmp / "tts" / "stress").exists())
        for sid in ("a", "b"):
            self.assertTrue(st[sid]["takes"]["missing"])
            self.assertIn(f"stress pending (run build.py piece --seg {sid})", st[sid]["stale"]["take"])
        out = self.run_ok(["status", str(sb)])  # the text output says why the take is missing
        for sid in ("a", "b"):
            self.assertIn(f"take: stress pending (run build.py piece --seg {sid})", out)

    def test_piece_stale_with_an_empty_cache_stresses_before_voicing(self):
        sb = self.bg_board()
        self.run_ok(["piece", str(sb), "--stale", "--draft"])
        self.assertEqual(sorted(FakeStresser.requests), sorted([BG_A, BG_B, BG_C]))
        texts = [c["text"] for c in self.calls()]
        self.assertEqual(sorted(texts), sorted(fake_mark(x) for x in (BG_A, BG_B, BG_C)))
        self.assertTrue(all(GRAVE in t for t in texts))
        st = self.status(sb, "--draft")
        self.assertEqual({sid: s["piece"] for sid, s in st.items()}, {"a": "fresh", "b": "fresh"})

    def test_piece_seg_stresses_the_whole_board(self):
        sb = self.bg_board()
        self.run_ok(["piece", str(sb), "--seg", "a", "--draft"])
        self.assertEqual(sorted(FakeStresser.requests), sorted([BG_A, BG_B, BG_C]))  # b's line too, voiced not
        self.assertEqual(sorted(c["text"] for c in self.calls()), sorted([fake_mark(BG_A), fake_mark(BG_B)]))
        self.run_ok(["piece", str(sb), "--seg", "a", "--draft"])
        self.assertEqual(len(FakeStresser.requests), 3)  # a rerun: cache hits only

    def test_assemble_no_stress_manifest_commands_keep_it(self):
        sb = self.bg_board()
        self.run_ok(["piece", str(sb), "--stale", "--no-stress"])
        self.run_ok(["assemble", str(sb), "--no-stress"])
        import review_manifest
        commands = review_manifest.load(self.tmp / "sb.manifest.json")["rebuild"]["commands"]
        self.assertIn("piece", commands[0])
        self.assertIn("--no-stress", commands[0])
        self.assertIn("--no-stress", commands[1])
        self.assertEqual(FakeStresser.made, [])

    def test_assemble_stresses_the_stand_in_lines_too(self):
        sb = self.bg_board()
        code, out, err = run_main(["assemble", str(sb), "--draft", "--stand-in", "b"])
        self.assertNotEqual(code, 0, err)  # no piece, no stand-in length: assemble stops, but after the keys
        self.assertEqual(sorted(FakeStresser.requests), sorted([BG_A, BG_B, BG_C]))  # b's line although a stand-in
        self.assertEqual(self.calls(), [])


# The merged pauses of a real take (17.139 s; sentences of 63, 62 and 56
# characters), measured with take_silences + merge_pauses; the longest, 15.474-15.997, is inside sentence 3
BEST_FIT_SECS = 17.139
BEST_FIT_PAUSES = [(1.134, 1.389), (3.425, 3.849), (5.472, 5.924), (7.392, 7.567), (8.729, 9.035), (11.387, 11.79),
              (12.086, 12.301), (12.652, 13.0), (14.68, 14.88), (15.474, 15.997)]


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
class OneTakeBestFit(unittest.TestCase):
    """The cuts are the pauses whose sentences fit the text, not the n - 1 longest ones."""

    def split(self, pauses, secs, chars):
        with mock.patch.object(build, "take_silences", return_value=pauses):
            return build.split_take(Path("none.wav"), secs, chars)

    def test_values(self):
        self.assertEqual(build.ONE_TAKE_FIT_TIE, 0.17)
        self.assertEqual(build.ONE_TAKE_MAX_PAUSES, 12)

    def test_longest_pause_inside_a_sentence_is_passed_over(self):
        spans, why = self.split(BEST_FIT_PAUSES, BEST_FIT_SECS, [63, 62, 56])
        self.assertIsNone(why)
        self.assertEqual(spans, [(0.0, 5.472), (5.924, 11.387), (11.79, 17.139)])
        self.assertNotIn(15.474, [b for _, b in spans])  # the old pick: sentence 3 of 1.14 s

    def test_nothing_fits_is_refused_with_the_longest_pauses_reason(self):
        # 3 sentences of 40 characters in 10 s, both pauses in the first second: no combination fits
        self.assertEqual(self.split([(0.3, 0.5), (0.7, 0.9)], 10.0, [40, 40, 40]),
                         (None, "sentence 1: 0.30 s for 40 characters"))

    def test_too_few_pauses_message_is_unchanged(self):
        self.assertEqual(self.split([(3.0, 3.4)], 10.0, [40, 40, 40]),
                         (None, "3 sentences need 2 pauses, the take has 1"))

    def test_normal_take_still_cuts_at_the_long_sentence_pauses(self):
        # sentence pauses of 0.5 s at the boundaries, a 0.2 s comma pause inside sentence 2
        pauses = [(3.0, 3.5), (4.8, 5.0), (6.5, 7.0)]
        spans, why = self.split(pauses, 10.0, [45, 45, 45])
        self.assertIsNone(why)
        self.assertEqual(spans, [(0.0, 3.0), (3.5, 6.5), (7.0, 10.0)])

    def test_close_fits_go_to_the_longer_pause(self):
        # one cut, 2 sentences of 50 characters: a 0.2 s pause at 4.9 fits a hair better than the 0.6 s one at
        # 5.3, but within ONE_TAKE_FIT_TIE, so the longer pause wins
        spans, why = self.split([(4.9, 5.1), (5.3, 5.9)], 10.0, [50, 50])
        self.assertIsNone(why)
        self.assertEqual(spans, [(0.0, 5.3), (5.9, 10.0)])

    def test_a_clearly_better_fit_beats_a_longer_pause(self):
        # both pass the guard; the 0.6 s pause at 3.6 leaves 3.6 s against 5.8 s for equal texts (ln 0.27 off,
        # past ONE_TAKE_FIT_TIE), the 0.3 s one at 4.85 fits exactly
        spans, why = self.split([(3.6, 4.2), (4.85, 5.15)], 10.0, [50, 50])
        self.assertIsNone(why)
        self.assertEqual(spans, [(0.0, 4.85), (5.15, 10.0)])

    def test_candidates_are_capped_to_the_longest(self):
        # 20 short pauses and two long ones: only the 12 longest are tried, and the long ones are among them
        short = [(0.2 + 0.4 * k, 0.3 + 0.4 * k) for k in range(20)
                 if not (2.85 < 0.2 + 0.4 * k < 3.55 or 6.35 < 0.2 + 0.4 * k < 7.05)]  # none touches a long one
        pauses = sorted(short + [(3.0, 3.5), (6.5, 7.0)])
        with mock.patch.object(build.itertools, "combinations", wraps=build.itertools.combinations) as comb:
            spans, why = self.split(pauses, 10.0, [45, 45, 45])
        self.assertEqual(len(comb.call_args.args[0]), 12)
        self.assertIsNone(why)
        self.assertEqual(spans, [(0.0, 3.0), (3.5, 6.5), (7.0, 10.0)])

    def test_more_sentences_than_the_cap_still_split(self):
        # 14 sentences of 30 characters, 1 s each with 0.3 s pauses: 13 cuts, more than ONE_TAKE_MAX_PAUSES
        pauses = [(1.3 * k + 1.0, 1.3 * k + 1.3) for k in range(13)]
        spans, why = self.split(pauses, 1.3 * 13 + 1.0, [30] * 14)
        self.assertIsNone(why)
        self.assertEqual(len(spans), 14)


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
class StressOptOutPassesNoStress(StressMocked):
    """run_tts passes --no-stress with --prepared on the Bulgarian opt-out, so tts.py's guard voices it."""

    def argv_of(self, norm, a):
        stub = self.tmp / "argv_stub.py"
        stub.write_text(ARGV_STUB, encoding="utf-8")
        os.environ["PITCH_VIDEO_TTS_CMD"] = f"{sys.executable} {stub}"
        with contextlib.redirect_stderr(io.StringIO()):
            jobs, _ = self.jobs_of(norm, build.stress_of(norm, self.tmp, a))
        with contextlib.redirect_stdout(io.StringIO()):
            build.synthesize(jobs, norm, self.tmp / "tts", None)
        (call,) = self.calls()
        return call["argv"]

    def test_no_stress_flag_is_passed(self):
        norm, _ = self.bg_norm([{"id": "a", "slide": {"layout": "title", "title": "T"}, "say": BG_A}])
        argv = self.argv_of(norm, self.ns(no_stress=True))
        self.assertIn("--prepared", argv)
        self.assertIn("--no-stress", argv)

    def test_stress_false_passes_no_stress(self):
        norm, _ = self.bg_norm([{"id": "a", "slide": {"layout": "title", "title": "T"}, "say": BG_A}], stress=False)
        self.assertIn("--no-stress", self.argv_of(norm, self.ns()))

    def test_stress_on_passes_no_no_stress(self):
        norm, _ = self.bg_norm([{"id": "a", "slide": {"layout": "title", "title": "T"}, "say": BG_A}])
        self.assertNotIn("--no-stress", self.argv_of(norm, self.ns()))


class PhoneFrameLandscape(unittest.TestCase):
    """A phone lying down (844×390, wider than 16:9) and the phone composition."""
    OUT = (1920, 1080)

    def test_auto_letterboxes_a_landscape_phone_on_black(self):
        self.assertFalse(build.is_phone({"frame": "auto"}, (844, 390), self.OUT))
        chain = build.picture_chain("clip", 4.0, self.OUT, False)
        self.assertIn("pad=1920:1080", chain)
        self.assertNotIn("boxblur", chain)

    def test_phone_fits_a_wider_source_by_width_over_the_blur(self):
        self.assertTrue(build.is_phone({"frame": "phone"}, (844, 390), self.OUT))
        chain = build.picture_chain("clip", 4.0, self.OUT, True)
        # decrease: the whole picture fits inside (full width here, full height for an upright one); no crop, no pad
        self.assertIn("[fg0]scale=1920:1080:force_original_aspect_ratio=decrease:flags=lanczos", chain)
        self.assertIn("boxblur=20:2,colorchannelmixer=rr=0.7", chain)
        self.assertNotIn(",pad=", chain)

    def test_auto_takes_an_upright_phone(self):
        self.assertTrue(build.is_phone({"frame": "auto"}, (390, 844), self.OUT))


class RebuildPythonTest(unittest.TestCase):
    """A rebuild command names an interpreter that still exists after the build."""

    UV_TMP = "/Users/x/.cache/uv/builds-v0/.tmp9oikxm/bin/python3"

    def command(self, executable, auth=False, sb="pitch.json", argv=("--stale",)):
        with mock.patch.object(build.sys, "executable", executable), \
                mock.patch.object(build, "module_found", lambda name: auth and name == "google.auth"):
            return build.build_command("piece", f"/v/{sb}", list(argv))

    def test_a_uv_run_with_env_becomes_the_uv_form(self):
        self.assertEqual(self.command(self.UV_TMP),
                         'uv run --no-project --with numpy python3 "$S/build.py" piece pitch.json --stale')

    def test_the_cached_uv_envs_too(self):
        for part in ("archive-v0/abc", "environments-v2/pitch-1f2e"):
            with self.subTest(part):
                self.assertTrue(self.command(f"/c/uv/{part}/bin/python3").startswith("uv run --no-project --with numpy python3 "))

    def test_google_auth_of_the_build_comes_along(self):
        self.assertEqual(self.command(self.UV_TMP, auth=True, sb="-p.json", argv=("--mb", "9", "--srt")),
                         "uv run --no-project --with numpy --with 'google-auth[requests]' python3 \"$S/build.py\" piece ./-p.json "
                         "--mb 9 --srt")

    def test_a_venv_or_system_python_stays(self):
        for exe in ("/w/.venv/bin/python", "/usr/bin/python3", "/my dir/py"):
            with self.subTest(exe):
                self.assertEqual(self.command(exe, auth=True),
                                 f'{shlex.quote(exe)} "$S/build.py" piece pitch.json --stale')

    def test_module_found(self):
        self.assertTrue(build.module_found("json"))
        self.assertFalse(build.module_found("no_such_pkg.sub"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
