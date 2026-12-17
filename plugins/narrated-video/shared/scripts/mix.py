#!/usr/bin/env python3
"""Audio mixing for narrated videos: R128 measure, ducking under the voice, music bed, loudness.

The source sound (an app recording, a slide bed) is measured per piece and set a fixed number of dB
under the voice, rising in the narrator's pauses. The gain is a `volume=...:eval=frame` expression built
from the sentence times, never `sidechaincompress`: that filter cut 0.2-0.5 s off every piece and the
sound drifted up to 2.4 s ahead of the picture. The music bed follows the same timeline as an envelope, and
plays only in the runs of segments marked "music" (music_runs; an older timeline without the flags is one run).
Pure functions build the numbers and filter strings; the ffmpeg calls are separate (ffmpeg/ffprobe on PATH).

Usage: mix.py measure <src> --from S --dur D [--pad 3]
       mix.py gain-expr [--lufs L] --duck 22 --open 3 --pre P --dur D --windows '[[a,b],[a,b,true],...]' [--ramp 0.3]
       mix.py music <video.mp4> <timeline.json> <music> <out.mp4> [--under -14] [--open -3] [--from 0]
                    [--fade-in 1] [--fade-out 2] [--ramp 0.35]
       mix.py loudnorm <in> <out.wav> [--lufs -16]
       mix.py loudness <file>
"""
import argparse
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

VOICE_LUFS = -16.0
# A quiet stretch is not blown up: the source gain never goes above +15 dB.
CAP_DB = 15.0
# A voice-free start or end shorter than this stays ducked: short breaths do not pump the source.
OPEN_MIN = 1.0
RAMP = 0.3
MUSIC_RAMP = 0.35
# The music ducks a little before a sentence and comes back a little after it.
MUSIC_PRE, MUSIC_POST = 0.15, 0.25
ENV_HZ = 1000
# The music bed: 48 kHz stereo 16-bit PCM, the format loudnorm() writes.
BED_HZ = 48000
# Silence reads I = -70 LUFS (the absolute gate) with LRA high 0.0, which is not a level. Under 3 s of audio
# (no 3 s block) LRA low and high both read 0.0 too, so that pair falls back to I.
FLOOR = -60.0
SILENT_I = -69.9


def db_to_lin(db):
    return 10 ** (db / 20)


# ---- pure: gains, windows, expressions, envelope

def gains(level, duck, open, voice_lufs=VOICE_LUFS, cap_db=CAP_DB):
    """Linear (lo, hi) that put a source measured at `level` LUFS `duck` / `open` dB under the voice."""
    if level is None:
        return 1.0, 1.0
    cap = db_to_lin(cap_db)
    at = lambda db: min(cap, db_to_lin(voice_lufs - db - level))
    return at(duck), at(open)


def _item(x):
    if isinstance(x, dict):
        return float(x["a"]), float(x["b"]), bool(x.get("pause"))
    return float(x[0]), float(x[1]), bool(x[2]) if len(x) > 2 else False


def windows(sents_rel, pre, D):
    """Where the source is up, in piece seconds: every pause, a voice-free start/end of >= 1 s.

    `sents_rel` are the voice items relative to the voice start ({"a","b","pause"} or [a, b, pause?]).
    The start and end windows reach past the piece, so the ramp happens inside the voice-free stretch.
    No spoken sentence at all: the whole piece. Breaths between sentences stay ducked (no pumping).
    """
    items = [_item(x) for x in sents_rel]
    spoken = [(a, b) for a, b, p in items if not p]
    if not spoken:
        return [(-1.0, D + 1.0)]
    wins = []
    v0, v1 = pre + spoken[0][0], pre + spoken[-1][1]
    if v0 >= OPEN_MIN:
        wins.append((-1.0, v0))
    if D - v1 >= OPEN_MIN:
        wins.append((v1, D + 1.0))
    wins += [(pre + a, pre + b) for a, b, p in items if p]
    return sorted(wins)


def gain_expr(lo, hi, wins, ramp=RAMP):
    """The ffmpeg `volume` value: `lo` while the voice talks, a smoothstep up to `hi` inside each window.

    `wins` None means the piece has no voice (the source stays at `hi`); an empty list keeps it at `lo`.
    """
    if wins is None:
        return f"{hi:.4f}"
    if not wins:
        return f"{lo:.4f}"
    r = f"{ramp:g}"
    terms = [f"clip(min((t-{a:.3f})/{r},({b:.3f}-t)/{r}),0,1)" for a, b in wins]
    w = terms[0]
    for x in terms[1:]:
        w = f"max({w},{x})"
    return f"'{lo:.4f}+({hi:.4f}-{lo:.4f})*pow({w},2)*(3-2*{w})':eval=frame"


def music_envelope(sents_abs, D, under=-14.0, open=-3.0, ramp=MUSIC_RAMP, pre=MUSIC_PRE, post=MUSIC_POST,
                   hz=ENV_HZ):
    """Per-sample music gain: `under` dB inside [a-pre, b+post] of every item, smoothstep to `open` `ramp` s away."""
    import numpy as np
    n = int(math.ceil(D * hz))
    t = np.arange(n, dtype=np.float64) / hz
    d = np.full(n, np.inf)
    for x in sents_abs:
        a, b, _ = _item(x)
        d = np.minimum(d, np.maximum(np.maximum((a - pre) - t, t - (b + post)), 0.0))
    k = np.minimum(1.0, d / ramp)
    lo, hi = db_to_lin(under), db_to_lin(open)
    return (lo + (hi - lo) * k * k * (3 - 2 * k)).astype(np.float32)


def music_runs(segments):
    """[(a, b, first row index)] of every run of consecutive timeline rows with "music" true, in film seconds.

    A run does not stop at a join inside it. Rows without any "music" field (an older timeline) are one run over
    the whole film, [(0, D, 0)]; rows that carry the field and are all false give []."""
    rows = list(segments)
    if not any("music" in r for r in rows):
        end = max((float(r.get("at", 0)) + float(r.get("d", 0)) for r in rows), default=0.0)
        return [(0.0, end, 0)]
    runs, cur = [], None
    for i, r in enumerate(rows):
        if r.get("music"):
            a, b = float(r["at"]), float(r["at"]) + float(r["d"])
            cur = [cur[0], b, cur[2]] if cur else [a, b, i]
        elif cur:
            runs.append(tuple(cur))
            cur = None
    if cur:
        runs.append(tuple(cur))
    return runs


def run_mask(runs, D, fade_in, fade_out, hz=ENV_HZ):
    """Per-sample 0..1 over [0, D): 1 inside each run, a smoothstep up over `fade_in` s from its start and down over
    `fade_out` s to its end (each cut to half the run), 0 outside every run. float32, as long as music_envelope."""
    import numpy as np
    n = int(math.ceil(D * hz))
    t = np.arange(n, dtype=np.float64) / hz
    mask = np.zeros(n, dtype=np.float64)
    for a, b, _ in runs:
        half = (b - a) / 2
        if half <= 0:
            continue
        fi, fo = min(fade_in, half), min(fade_out, half)
        up = np.clip((t - a) / fi, 0.0, 1.0) if fi > 0 else (t >= a).astype(np.float64)
        down = np.clip((b - t) / fo, 0.0, 1.0) if fo > 0 else (t < b).astype(np.float64)
        k = np.minimum(up, down) * ((t >= a) & (t < b))
        mask = np.maximum(mask, k * k * (3 - 2 * k))
    return mask.astype(np.float32)


def run_bed(src, runs, D, start, out):
    """A 48 kHz stereo PCM wav of length D: silent outside the runs, each run plays `src` from `start` s, looped
    when the rest of the track is shorter than the run. Every run starts the track afresh (not on the film clock).

    The track is decoded from its start and `start` is cut off by sample count: an input seek (`-ss` before `-i`) on
    AAC landed 160-1024 samples (3-21 ms) off, depending on the seek point, and moved every beat with it."""
    import numpy as np
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(src), "-vn",
                        "-f", "s16le", "-ac", "2", "-ar", str(BED_HZ), "-"], capture_output=True)
    if r.returncode:
        raise RuntimeError(f"ffmpeg decode of {src} failed: {r.stderr.decode(errors='replace').strip()[-400:]}")
    track = np.frombuffer(r.stdout, dtype="<i2").reshape(-1, 2)[max(0, int(round(start * BED_HZ))):]
    n = int(round(D * BED_HZ))
    bed = np.zeros((n, 2), dtype="<i2")
    for a, b, _ in runs:
        i0, i1 = max(0, int(round(a * BED_HZ))), min(n, int(round(b * BED_HZ)))
        if i1 <= i0:
            continue
        if not len(track):
            raise ValueError(f"music {src}: nothing left after from {start:g} s")
        # slice copies, no index array: peak memory stays the track plus the bed
        for p in range(i0, i1, len(track)):
            k = min(len(track), i1 - p)
            bed[p:p + k] = track[:k]
    with wave.open(str(out), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(BED_HZ)
        w.writeframes(bed.tobytes())
    return Path(out)


def timeline_sents(timeline):
    """Every voice item of a timeline (pauses too: the music ducks while the source is up)."""
    return [(s["a"], s["b"]) for g in timeline.get("segments", []) for s in g.get("sents") or []]


def music_filter(D, fade_out=2.0, video="0:a", music="1:a", env="2:a", out="a", music_out=None):
    """filter_complex: music times the envelope, mixed onto the video's sound, -1.5 dB and a limiter.

    The music is trimmed to D and fades out over min(fade_out, D/2); `music_out` also emits the music as mixed.
    The envelope is a gain, so it is copied to both channels with `pan`: the default mono-to-stereo upmix
    lowers it by 3.01 dB (the music came out at -17/-6 dB instead of -14/-3).
    """
    f = min(fade_out, D / 2)
    st = f"{D - f:.3f}" if f > 0 else None
    fade = f",afade=t=out:st={st}:d={f:.3f}" if st else ""
    fmt = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
    md = "[md]" if not music_out else "[md];[md]asplit=2[mx][" + music_out + "]"
    mx = "[md]" if not music_out else "[mx]"
    return (f"[{music}]{fmt},atrim=0:{D:.3f}{fade}[m];"
            f"[{env}]aresample=48000,aformat=sample_fmts=fltp,pan=stereo|c0=c0|c1=c0[e];[m][e]amultiply{md};"
            f"[{video}]aformat=sample_fmts=fltp:channel_layouts=stereo[v];"
            f"[v]{mx}amix=inputs=2:normalize=0:duration=first,volume=-1.5dB,"
            f"alimiter=limit=0.84:attack=2:release=60:level=disabled[{out}]")


# ---- ffmpeg

NUM = r"(-?(?:\d+(?:\.\d+)?|inf))"


def _num(pattern, text):
    m = re.search(pattern + r"\s*" + NUM, text)
    if not m:
        return None
    v = float(m.group(1))
    return v if math.isfinite(v) else None


def _ebur128(args, peak=False):
    """The ebur128 summary of an ffmpeg input: {"I", "LRA", "lra_high", "lra_low", "TP"} (None where not finite)."""
    af = "ebur128=framelog=quiet" + (":peak=true" if peak else "")
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", *args, "-vn", "-af", af, "-f", "null", "-"],
                       capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"ffmpeg ebur128 failed: {r.stderr.strip()[-400:]}")
    s = r.stderr.rsplit("Summary:", 1)[-1]
    return {"I": _num(r"I:", s), "LRA": _num(r"LRA:", s), "lra_high": _num(r"LRA high:", s),
            "lra_low": _num(r"LRA low:", s),
            "TP": _num(r"Peak:", s) if peak else None}


def measure_full(src, start, dur, pad=3.0):
    """ebur128 over [start-pad, start+dur+pad] (clamped at 0): {"lufs", "lra_high", "used"}.

    Padding: a short piece with one loud effect was otherwise measured by that effect alone, and the rest
    fell under -60 dB. `used` is the 95th percentile of the 3 s loudness (LRA high), else I, else None.
    """
    a = max(0.0, start - pad)
    b = start + dur + pad
    m = _ebur128(["-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", str(src)])
    i, high = m["I"], m["lra_high"]
    if high == 0.0 and m["lra_low"] == 0.0:
        high = None
    if i is None or i <= SILENT_I:
        i = high = None
    used = high if high is not None and high > FLOOR else i if i is not None and i > FLOOR else None
    return {"lufs": i, "lra_high": high, "used": used}


def measure(src, start, dur, pad=3.0):
    return measure_full(src, start, dur, pad)["used"]


def loudness(path):
    m = _ebur128(["-i", str(path)], peak=True)
    return {"I": m["I"], "LRA": m["LRA"], "TP": m["TP"]}


def loudnorm(src, out, lufs=VOICE_LUFS):
    """One-pass loudnorm to `lufs`, 48 kHz stereo wav (loudnorm itself runs at 192 kHz)."""
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vn",
                    "-af", f"loudnorm=I={lufs:g}:TP=-1.5:LRA=11,aresample=48000",
                    "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(out)], check=True)


def duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


def mix_music(video, timeline, music, out, under=-14.0, open=-3.0, start=0.0, fade_out=2.0, ramp=MUSIC_RAMP,
              fade_in=1.0):
    """A music bed under a finished mp4, only in the timeline's music runs: video copied, AAC 128k encoded once more.

    A timeline without the rows' "music" flags (an older one) is one run over the whole video."""
    D = duration(video)
    tl = json.loads(Path(timeline).read_text(encoding="utf-8"))
    rows = tl.get("segments", [])
    if any("music" in r for r in rows):
        runs = [(a, min(b, D), i) for a, b, i in music_runs(rows) if a < D]
    else:
        runs = [(0.0, D, 0)]
    if not runs:
        raise ValueError(f'{timeline}: no segment has "music": true, nothing to mix')
    env = music_envelope(timeline_sents(tl), D, under, open, ramp) * run_mask(runs, D, fade_in, fade_out)
    with tempfile.TemporaryDirectory(prefix="mix-") as tmp:
        norm, bed, ef = Path(tmp) / "music.wav", Path(tmp) / "bed.wav", Path(tmp) / "env.f32"
        loudnorm(music, norm)
        run_bed(norm, runs, D, start, bed)
        ef.write_bytes(env.astype("float32").tobytes())
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(video), "-i", str(bed),
                        "-f", "f32le", "-ar", str(ENV_HZ), "-ac", "1", "-i", str(ef),
                        "-filter_complex", music_filter(D, 0),
                        "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
                        "-movflags", "+faststart", str(out)], check=True)
    return D


# ---- CLI

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("measure")
    m.add_argument("src")
    m.add_argument("--from", dest="start", type=float, required=True)
    m.add_argument("--dur", type=float, required=True)
    m.add_argument("--pad", type=float, default=3.0)
    g = sub.add_parser("gain-expr")
    g.add_argument("--lufs", type=float, default=None)
    g.add_argument("--duck", type=float, default=22.0)
    g.add_argument("--open", type=float, default=3.0)
    g.add_argument("--pre", type=float, required=True)
    g.add_argument("--dur", type=float, required=True)
    g.add_argument("--windows", required=True, help="voice items relative to the voice start: [[a,b],[a,b,true]=pause]")
    g.add_argument("--ramp", type=float, default=RAMP)
    mu = sub.add_parser("music")
    for a in ("video", "timeline", "music", "out"):
        mu.add_argument(a)
    mu.add_argument("--under", type=float, default=-14.0)
    mu.add_argument("--open", type=float, default=-3.0)
    mu.add_argument("--from", dest="start", type=float, default=0.0)
    mu.add_argument("--fade-in", type=float, default=1.0)
    mu.add_argument("--fade-out", type=float, default=2.0)
    mu.add_argument("--ramp", type=float, default=MUSIC_RAMP)
    ln = sub.add_parser("loudnorm")
    ln.add_argument("src")
    ln.add_argument("out")
    ln.add_argument("--lufs", type=float, default=VOICE_LUFS)
    ld = sub.add_parser("loudness")
    ld.add_argument("file")
    a = p.parse_args(argv)

    if a.cmd == "gain-expr":
        items = json.loads(a.windows)
        lo, hi = gains(a.lufs, a.duck, a.open)
        spoken = any(not _item(x)[2] for x in items)
        print(gain_expr(lo, hi, windows(items, a.pre, a.dur) if spoken else None, a.ramp))
        return 0
    missing = [t for t in ("ffmpeg", "ffprobe") if not shutil.which(t)]
    if missing:
        print(f"mix.py: {' and '.join(missing)} not found on PATH (install ffmpeg)", file=sys.stderr)
        return 2
    try:
        if a.cmd == "measure":
            print(json.dumps(measure_full(a.src, a.start, a.dur, a.pad)))
        elif a.cmd == "loudness":
            print(json.dumps(loudness(a.file)))
        elif a.cmd == "loudnorm":
            loudnorm(a.src, a.out, a.lufs)
            print(a.out)
        elif a.cmd == "music":
            try:
                import numpy  # noqa: F401
            except ImportError:
                print("mix.py music: numpy is needed (pip install numpy)", file=sys.stderr)
                return 2
            D = mix_music(a.video, a.timeline, a.music, a.out, a.under, a.open, a.start, a.fade_out, a.ramp,
                          a.fade_in)
            print(f"{a.out} · {D:.1f} s · music {a.under:g} dB under the voice, {a.open:g} dB in the open")
    except (RuntimeError, subprocess.CalledProcessError, OSError, ValueError, KeyError) as e:
        print(f"mix.py {a.cmd}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
