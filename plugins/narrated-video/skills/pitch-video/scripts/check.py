#!/usr/bin/env python3
"""The numbers of a built pitch video: is the voice clear over the source, are the pauses heard, does it hold sync.

Usage: check.py <sb.json> [--hear] [--language TAG]

Reads <stem>.timeline.json, .voice.wav, .source.wav, .music.wav (when the timeline has music) and
<stem>.mp4, where <stem> is the storyboard's `out` without .mp4. Prints one line per measure, WARN
lines, then `OK` or `NOT OK: <reasons>`. Exit 0 OK, 1 NOT OK, 2 missing files or tools.

--hear runs shared transcribe.py on every pause of the final file (±0.3 s) and prints what it
heard next to the caption, for a human to compare. Transcription is never a pass/fail rule.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    import numpy as np
except ImportError:  # the pure rules below still import; main() stops with a hint
    np = None

SHARED = Path(__file__).resolve().parents[3] / "shared" / "scripts"
sys.path.insert(0, str(SHARED))
import mix  # noqa: E402  (stdlib only at import: music_runs is the run rule build.py add_music uses)
RATE = 8000             # every level and the cross-correlation work on 8 kHz mono
DUCK_SLACK = 5          # a sentence fails below its segment's duck − 5 dB (17 at the default 22)
TARGET_UNDER = 20       # the median the source measured as clean
PAUSE_FLOOR = 25        # a pause whose source is 25 dB under the voices' median is silent
VOICE_HOLE = 1.0        # s of voice silence outside the expected quiet
JOIN_FADE = 0.1         # s; build.py audio_graph fades every piece's sound out (and in) linearly over min(0.1, D/4)
                        # a bed at L dBFS falls under -60 dB 0.1·10^((-60-L)/20) s before the join: 10 ms at -40,
                        # 29 ms at -49, 63 ms at -56, never more than the fade. A hole that reaches further
                        # into a segment than its join_tol is a real hole in its bed
MUSIC_FADES = (1.0, 2.0)  # s (fadeIn, fadeOut) when the storyboard's music block has none: storyboard.py MUSIC_DEFAULTS,
                         # build.py add_music music.get("fadeIn", 1.0), music.get("fadeOut", 2)
MUSIC_TAIL_DB = 24      # mix.run_mask fades a run's music in and out with a smoothstep; the music, loudnormed to -16 and
                        # mixed at -3/-14 then -1.5 dB (-20.5/-31.5 dBFS), falls under -60 dB where that gain is under
                        # -40/-28.5 dB. The tail of a fade where the gain is under -24 dB (0.15 of the fade, 0.3 s of a
                        # 2 s fadeOut) is the expected silence at a run edge, with 4.5 dB to spare for a quiet passage
VOICE_REF = -16.0       # dB; the pause reference when the video has no sentence (every sentence is -16 LUFS)
AV_TOL = 0.025          # s, sound vs picture
AAC_GAP = 0.05          # s between AAC packets
SYNC_WIN, SYNC_VOICE, SYNC_FROM, SYNC_MAX, SYNC_TOL = 6.0, 2.0, 8.0, 0.25, 0.020
NUMPY_HINT = "check.py needs numpy: pip install numpy (or uv run --with numpy python3 check.py …)"


def mm(t):
    return f"{int(t // 60)}:{t % 60:04.1f}"


def stem_of(sb_path):
    """<stem> = the storyboard's `out` (default <basename>.mp4) without .mp4, against the storyboard dir."""
    sb = Path(sb_path).resolve()
    data = json.loads(sb.read_text(encoding="utf-8"))
    out = data.get("out") or sb.with_suffix(".mp4").name
    return (sb.parent / out).resolve().with_suffix("")


def inputs(stem, tl):
    files = {"voice": Path(f"{stem}.voice.wav"), "source": Path(f"{stem}.source.wav"), "mp4": Path(f"{stem}.mp4")}
    if tl.get("music"):
        files["music"] = Path(f"{stem}.music.wav")
    return files


# ---- intervals

def union(intervals):
    """Sorted, merged copy; the quiet of one segment and the next merge across the join."""
    out = []
    for a, b in sorted((float(a), float(b)) for a, b in intervals if b > a):
        if out and a <= out[-1][1] + 1e-6:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [tuple(x) for x in out]


def overlap(a, b, c, d):
    return max(0.0, min(b, d) - max(a, c))


def outside(a, b, merged):
    """Seconds of [a, b] not covered by the merged intervals."""
    return (b - a) - sum(overlap(a, b, c, d) for c, d in merged)


def parse_silences(text, total):
    """silencedetect stderr → [(a, b)]; a silence still open at the end of the stream ends at `total`."""
    out, start = [], None
    for m in re.finditer(r"silence_(start|end): (-?[\d.]+)", text):
        t = max(0.0, float(m.group(2)))
        if m.group(1) == "start":
            start = t
        elif start is not None:
            out.append((start, t))
            start = None
    if start is not None and total > start:
        out.append((start, total))
    return out


def sentences(tl):
    """(segment, sentence) pairs of every spoken item; pauses separately."""
    says, pauses = [], []
    for seg in tl["segments"]:
        for s in seg.get("sents") or []:
            (pauses if s.get("pause") else says).append((seg, s))
    return says, pauses


# ---- the rules that need no audio

def sync_windows(says, total):
    """6 s windows starting at a sentence start with ≥ 2 s of sentence time inside, fully in the file.
    → (start window, end window | None), or (None, None) when there is none."""
    spans = [(s["a"], s["b"]) for _, s in says]
    wins = [a for a, _ in spans
            if a + SYNC_WIN <= total and sum(overlap(a, a + SYNC_WIN, c, d) for c, d in spans) >= SYNC_VOICE - 1e-9]
    if not wins:
        return None, None
    first = next((t for t in wins if t >= SYNC_FROM), wins[0])
    last = wins[-1] if wins[-1] >= first + SYNC_WIN else None
    return first, last


def join_tol(seg):
    """s of a hole that a segment's join fade explains: the fade build.py audio_graph puts on it, min(0.1, D/4)."""
    return min(JOIN_FADE, seg["d"] / 4)


def fade_tail(fade):
    """s at the faded end of a smoothstep fade of `fade` s where its gain is under -MUSIC_TAIL_DB dB."""
    g, lo, hi = 10 ** (-MUSIC_TAIL_DB / 20), 0.0, 1.0
    for _ in range(40):  # k^2 (3 - 2k) rises on [0, 1]
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if mid * mid * (3 - 2 * mid) < g else (lo, mid)
    return lo * fade


def music_tails(tl, fades=MUSIC_FADES):
    """Merged [(a, b)] in film seconds of the expected silence where a music run fades in or out: [a, a + head) and
    [b − tail, b) of every run, the fades cut to half the run as mix.run_mask does. A tail may span several rows."""
    fade_in, fade_out = fades
    out = []
    for a, b, _ in mix.music_runs(tl["segments"]):
        half = (b - a) / 2
        out += [(a, a + fade_tail(min(fade_in, half))), (b - fade_tail(min(fade_out, half)), b)]
    return union(out)


def classify_holes(tl, holes, fades=MUSIC_FADES):
    """Final-sound holes → (bad, warn). A hole is only a warning when every segment it lies in has no bed and no
    music (a narration-only slide is valid). A row without its own `music` flag (an older timeline) takes the
    film-wide one: music under the whole video. A stand-in slate counts as no music: it keeps its run's flag,
    but add_music silences it on purpose. A music segment whose share of the hole lies only in the faded tail of
    its run's fade in or out (`fades`: the storyboard's fadeIn, fadeOut) counts as no music for that hole."""
    film = bool(tl.get("music"))
    tails = music_tails(tl, fades) if film else []
    bad, warn = [], []

    def music_in(s, a, b):
        if s.get("standIn") or not s.get("music", film):
            return False
        lo, hi = max(a, s["at"]), min(b, s["at"] + s["d"])
        return hi > lo and outside(lo, hi, tails) > 1e-9

    for a, b in holes:
        segs = [s for s in tl["segments"] if overlap(a, b, s["at"], s["at"] + s["d"]) > join_tol(s)]
        if segs and all(s.get("bed", "none") == "none" and not music_in(s, a, b) for s in segs):
            warn.append((a, b, segs[0]["i"]))
        else:
            bad.append((a, b))
    return bad, warn


def aac_gaps(packets):
    """packets [(pts, dur)] → how many start more than 50 ms after the previous one ended."""
    return sum(1 for p, q in zip(packets, packets[1:]) if q[0] - (p[0] + p[1]) > AAC_GAP)


# ---- audio

def need(tool):
    if not shutil.which(tool):
        print(f"check.py needs {tool} on PATH", file=sys.stderr)
        sys.exit(2)


def pcm(path):
    """Any audio or video file → float64 8 kHz mono in [-1, 1]."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(RATE),
                          "-f", "s16le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768


def rms_db(x, a, b):
    i, j = max(0, round(a * RATE)), min(len(x), round(b * RATE))
    if j <= i:
        return -120.0
    return float(10 * np.log10(np.mean(x[i:j] ** 2) + 1e-12))


def loudest_db(x, a, b, win=0.4, step=0.1):
    """The loudest 0.4 s of [a, b] in 0.1 s steps (a short effect under a sentence)."""
    best, t = -120.0, a
    while t + win <= b + 1e-9:
        best = max(best, rms_db(x, t, t + win))
        t += step
    return best if best > -120 else rms_db(x, a, b)


def lag_ms(voice, final, t0):
    """Cross-correlation of the final sound against the voice track over [t0, t0 + 6 s], ±250 ms.
    Positive = the final sound is late."""
    n, L, a = round(SYNC_WIN * RATE), round(SYNC_MAX * RATE), round(t0 * RATE)
    v = voice[a:a + n]
    f = np.zeros(n + 2 * L)
    lo, hi = a - L, a + n + L
    src = final[max(0, lo):min(len(final), hi)]
    f[max(0, -lo):max(0, -lo) + len(src)] = src
    c = np.correlate(f, v, mode="valid")
    return (int(np.argmax(c)) - L) * 1000 / RATE


def silences(path, db, d, total):
    err = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af",
                          f"silencedetect=n={db}dB:d={d}", "-f", "null", "-"], capture_output=True, text=True).stderr
    return parse_silences(err, total)


def probe_duration(path, kind):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", f"{kind}:0", "-show_entries",
                          "stream=duration", "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout.strip()
    try:
        return float(out.splitlines()[0])
    except (ValueError, IndexError):
        return None


def probe_packets(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                          "packet=pts_time,duration_time", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True).stdout
    packets = []
    for line in out.split():
        try:
            p, d = line.split(",")[:2]
            packets.append((float(p), float(d)))
        except ValueError:
            continue
    return packets


def heard(mp4, a, b, language, work):
    """--hear: transcribe.py on [a − 0.3, b + 0.3] of the final file; whatever it prints after `|`."""
    wav = Path(work) / f"pause_{round(a * 10)}.wav"
    start = max(0.0, a - 0.3)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.2f}", "-t", f"{b + 0.3 - start:.2f}",
                    "-i", str(mp4), "-vn", "-ac", "1", "-ar", "24000", str(wav)], check=True)
    r = subprocess.run([sys.executable, str(SHARED / "transcribe.py"), "--language", language, str(wav)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return f"(transcribe failed: {(r.stderr.strip().splitlines() or ['exit ' + str(r.returncode)])[-1]})"
    # one wav per call: the text is everything after the first " | ", and a long answer may span lines
    text = r.stdout.split(" | ", 1)[1] if " | " in r.stdout else ""
    return " ".join(text.split()) or "(nothing)"


# ---- the measures

class Report:
    def __init__(self):
        self.lines, self.bad = [], []

    def say(self, line):
        self.lines.append(line)
        print(line)

    def fail(self, reason):
        self.bad.append(reason)


def check_under(tl, voice, source, rep):
    rows = []
    for seg, s in sentences(tl)[0]:
        if seg.get("bed", "none") == "none":
            continue
        v = rms_db(voice, s["a"], s["b"])
        rows.append((seg, s, v - rms_db(source, s["a"], s["b"]), v - loudest_db(source, s["a"], s["b"])))
    if not rows:
        rep.say("source under the voice: SKIPPED (no sentence over a source or slideBed)")
        return
    med = float(np.median([r[2] for r in rows]))
    worst = min(rows, key=lambda r: r[2] - (r[0].get("duck", tl.get("duck", 22)) - DUCK_SLACK))
    peak = min(rows, key=lambda r: r[3])
    duck = worst[0].get("duck", tl.get("duck", 22))
    rep.say(f"source under the voice: median {med:.1f} dB below (target >= {TARGET_UNDER}), worst {worst[2]:.1f} dB "
            f"at {mm(worst[1]['a'])} (segment {worst[0]['i']}, duck {duck}) · loudest 0.4 s: median "
            f"{float(np.median([r[3] for r in rows])):.1f} dB, worst {peak[3]:.1f} dB at {mm(peak[1]['a'])} "
            f"\"{(peak[1].get('text') or '')[:40]}\"")
    for seg, s, under, _ in rows:
        limit = seg.get("duck", tl.get("duck", 22)) - DUCK_SLACK
        if under < limit:
            rep.fail(f"a sentence with the source only {under:.1f} dB under it at {mm(s['a'])} "
                     f"(segment {seg['i']}, needs >= {limit})")


def check_pauses(tl, voice, source, rep, hear=None, music=None):
    """A pause must have something under it: the source, or the music bed (.music.wav is the music as mixed)."""
    says, pauses = sentences(tl)
    levels = [rms_db(voice, s["a"], s["b"]) for _, s in says]
    v_med = float(np.median(levels)) if levels else VOICE_REF
    ref = "the voices' median" if levels else "the voice target"
    for seg, p in pauses:
        a, b, cap = p["a"], p["b"], p.get("cap")
        g, v = rms_db(source, a, b), rms_db(voice, a, b)
        if music is not None:  # uncorrelated beds: their powers add
            g = float(10 * np.log10(10 ** (g / 10) + 10 ** (rms_db(music, a, b) / 10)))
        rel = f"{g - v_med:.1f} dB vs {ref}"
        tail = f" · heard: \"{hear(a, b)}\"" if hear else ""
        rep.say(f"pause {mm(a)}–{mm(b)} ({b - a:.1f} s) \"{cap or '—'}\": {'source+music' if music is not None else 'source'} {rel} · voice in it "
                f"{'silent' if v < -50 else f'{v:.1f} dB!'}{tail}")
        if g < v_med - PAUSE_FLOOR:
            rep.fail(f"pause at {mm(a)}: the source is almost silent there ({g - v_med:.1f} dB) — move the pause onto the sound or under music")
        if not cap:
            rep.fail(f"pause at {mm(a)} without a caption")


def check_voice_holes(tl, voice_silences, rep):
    quiet = union(q for seg in tl["segments"] for q in seg.get("quiet") or [])
    holes = [(a, b) for a, b in voice_silences if outside(a, b, quiet) >= VOICE_HOLE]
    listed = ": " + ", ".join(f"{mm(a)} {b - a:.1f} s" for a, b in holes) if holes else ""
    rep.say(f"voice silences > 1 s: {len(voice_silences)} ({len(voice_silences) - len(holes)} in the expected quiet, "
            f"{len(holes)} holes{listed})")
    if holes:
        rep.fail(f"{len(holes)} voice holes")


def music_fades(sb_path):
    """(fadeIn, fadeOut) of the storyboard's music block, MUSIC_FADES where it has none."""
    try:
        m = json.loads(Path(sb_path).read_text(encoding="utf-8")).get("music") or {}
        return float(m.get("fadeIn", MUSIC_FADES[0])), float(m.get("fadeOut", MUSIC_FADES[1]))
    except (OSError, ValueError, TypeError, AttributeError):  # storyboard.py validates the block; check.py only reads
        return MUSIC_FADES


def check_final_holes(tl, holes60, breaths50, rep, fades=MUSIC_FADES):
    bad, warn = classify_holes(tl, holes60, fades)
    rep.say(f"holes in the final sound (-60 dB >= 0.25 s): {len(holes60)} ({len(bad)} over a bed or music, "
            f"{len(warn)} in narration-only segments) · quiet breaths (-50 dB >= 0.3 s): {breaths50}")
    for a, b, i in warn:
        rep.say(f"WARN: silence {mm(a)}–{mm(b)} ({b - a:.2f} s) in narration-only segment {i} — "
                f"a slideBed or music keeps it alive for an audience")
    if bad:
        rep.fail(f"{len(bad)} holes in the final sound ({', '.join(mm(a) for a, _ in bad[:5])})")


def check_av(dv, da, gaps, rep):
    if dv is None or da is None:
        rep.say(f"sound {da} · picture {dv}: a stream is missing")
        rep.fail("the final file lacks a sound or picture stream")
        return
    rep.say(f"sound {da:.3f} s · picture {dv:.3f} s ({(da - dv) * 1000:+.0f} ms) · AAC gaps > 50 ms: {gaps}")
    if abs(da - dv) > AV_TOL:
        rep.fail(f"sound != picture by {(da - dv) * 1000:+.0f} ms")
    if gaps:
        rep.fail(f"{gaps} AAC packet gaps")


def check_sync(tl, voice, final, rep):
    total = min(len(voice), len(final)) / RATE
    first, last = sync_windows(sentences(tl)[0], total)
    if first is None:
        rep.say("sync: SKIPPED (no 6 s window with ≥ 2 s of voice)")
        return
    lags = [lag_ms(voice, final, first)] + ([lag_ms(voice, final, last)] if last is not None else [])
    end = f"end {lags[1]:+.1f} ms ({mm(last)})" if last is not None else "end: SKIPPED"
    rep.say(f"sync (final vs voice): start {lags[0]:+.1f} ms ({mm(first)}) · {end}")
    if any(abs(x) > SYNC_TOL * 1000 for x in lags):
        rep.fail("the sound drifts against the voice track (" + ", ".join(f"{x:+.1f} ms" for x in lags) + ")")


def check_size(tl, size_bytes, rep):
    mib = size_bytes / 1048576
    if tl.get("draft"):
        rep.say(f"size {mib:.1f} MiB (draft: budget skipped)")
        return
    cap = tl.get("maxMB", 24)
    rep.say(f"size {mib:.1f} MiB (budget {cap} MiB)")
    if mib > cap:
        rep.fail(f"over the budget: {mib:.1f} > {cap} MiB")


def check_music(tl, voice, music, rep):
    """The voice over the music, measured only in the segments that have music (rows without the flag: all)."""
    rows = [rms_db(voice, s["a"], s["b"]) - rms_db(music, s["a"], s["b"])
            for seg, s in sentences(tl)[0] if seg.get("music", True)]
    if rows:
        under = tl["music"].get("under", -14)
        rep.say(f"music under the voice: median {float(np.median(rows)):.1f} dB below (target {-under:g})")


def run(sb_path, hear=False, language=None):
    """All measures → (report, exit code)."""
    rep = Report()
    try:
        stem = stem_of(sb_path)
    except (OSError, ValueError) as e:
        print(f"cannot read the storyboard: {e}", file=sys.stderr)
        return rep, 2
    tl_path = Path(f"{stem}.timeline.json")
    if not tl_path.is_file():
        print(f"missing: {tl_path} (run build.py first)", file=sys.stderr)
        return rep, 2
    tl = json.loads(tl_path.read_text(encoding="utf-8"))
    files = inputs(stem, tl)
    missing = [str(p) for p in files.values() if not p.is_file()]
    if missing:
        print("missing: " + ", ".join(missing), file=sys.stderr)
        return rep, 2
    if np is None:
        print(NUMPY_HINT, file=sys.stderr)
        return rep, 2
    for tool in ("ffmpeg", "ffprobe"):
        need(tool)
    if language is None:
        language = json.loads(Path(sb_path).read_text(encoding="utf-8")).get("language") or "en-US"

    try:
        voice, source, final = (pcm(files[k]) for k in ("voice", "source", "mp4"))
        music = pcm(files["music"]) if "music" in files else None
    except subprocess.CalledProcessError as e:
        print(f"cannot decode {e.cmd[4]}: {e.stderr.decode(errors='replace').strip()[-300:]}", file=sys.stderr)
        return rep, 2
    total = len(final) / RATE
    check_under(tl, voice, source, rep)
    with tempfile.TemporaryDirectory(prefix="pitch-check-") as work:
        hearer = (lambda a, b: heard(files["mp4"], a, b, language, work)) if hear else None
        check_pauses(tl, voice, source, rep, hearer, music)
    check_voice_holes(tl, silences(files["voice"], -35, 1, len(voice) / RATE), rep)
    check_final_holes(tl, silences(files["mp4"], -60, 0.25, total), len(silences(files["mp4"], -50, 0.3, total)), rep,
                      music_fades(sb_path))
    check_av(probe_duration(files["mp4"], "v"), probe_duration(files["mp4"], "a"), aac_gaps(probe_packets(files["mp4"])), rep)
    check_sync(tl, voice, final, rep)
    check_size(tl, files["mp4"].stat().st_size, rep)
    if music is not None:
        check_music(tl, voice, music, rep)
    rep.say(f"NOT OK: {' · '.join(rep.bad)}" if rep.bad else "OK")
    return rep, 1 if rep.bad else 0


def main(argv=None):
    p = argparse.ArgumentParser(description="The numeric check of a built pitch video.")
    p.add_argument("storyboard")
    p.add_argument("--hear", action="store_true", help="transcribe every pause and print it next to its caption")
    p.add_argument("--language", default=None, help="for --hear (default: the storyboard's language)")
    a = p.parse_args(argv)
    sys.exit(run(a.storyboard, a.hear, a.language)[1])


if __name__ == "__main__":
    main()
