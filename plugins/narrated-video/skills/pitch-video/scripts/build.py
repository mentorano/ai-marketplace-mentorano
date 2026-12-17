#!/usr/bin/env python3
"""Builds a narrated pitch video from a storyboard: voice first, then the picture fitted to it.

Usage:
  build.py voice <sb.json> [--gemini-transport T]            TTS (cached) → .voice.wav, .timeline.json, .md
  build.py draft <sb.json> [--keep] [--gemini-transport T]   half size, ultrafast, one AAC encode, no budget
  build.py build <sb.json> [--mb N] [--transcribe] [--srt] [--keep] [--gemini-transport T]
  build.py redo  <sb.json> (--say "<part of a sentence>" | --at <seg>:<item>) [--all] [--fix "<what TTS reads>"]
  build.py frame <video> <sec> <out.png>
  build.py piece    <sb.json> (--seg <id> … | --stale) [--draft] [--force] [--gemini-transport T]
  build.py assemble <sb.json> [--draft] [--mb N] [--stand-in <id> …] [--transcribe] [--srt] [--keep]
  build.py status   <sb.json> [--draft] [--json]

draft, build and assemble also write <stem>.manifest.json, the review manifest video-review reads (a build that
exits 1 removes it instead); voice deletes a stale one, redo and frame write none.

piece keeps one piece per segment in <stem>_pieces/<id>/<draft|final>/: generations named by the picture and mix
keys, and piece.json pointing at the current one with the readable inputs of each stage key (take, picture, mix).
assemble joins only fresh pieces; status says per segment what is fresh, stale (and why) or missing. All three
need an id on every segment.

Exit codes: 0 OK; 1 built but over budget, a piece check failed, a segment over its maxSecs (piece, assemble),
assemble found a stale or missing piece, or a TTS request, a oneTake split or an ffmpeg step failed (then nothing
may be built); 2 bad storyboard, usage, missing tool, or another build.py holds a lock.

Every piece keeps PCM sound and whole frames; AAC is encoded once, at the end: AAC at every join added
about 25 ms each and drifted 0.44 s over 2:20 in the source of these numbers.

Test hook: env PITCH_VIDEO_TTS_CMD replaces "python3 tts.py" (split like a shell line, then the same
arguments). It exists for the tests only.
"""
import argparse
import concurrent.futures
import contextlib
import copy
import fcntl
import hashlib
import importlib.util
import io
import itertools
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import wave
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
SHARED = Path(__file__).resolve().parents[3] / "shared" / "scripts"
sys.path.insert(0, str(SHARED))
if str(HERE) not in sys.path:
    sys.path.insert(1, str(HERE))
import bg_stress  # noqa: E402
import mix  # noqa: E402
import review_manifest  # noqa: E402
import storyboard  # noqa: E402
from tts import (MODEL, SEED, TEMPERATURE, VOICE_F0, combining_graves, graves_note,  # noqa: E402,F401
                 load_lexicon, sent_text, spoken_text, take_count)

DEFAULT_TRANSPORT = "interactions"  # tts.py's default for --gemini-transport
OPT_OUT_HINT = 'or build without stress marks: --no-stress, or "stress": false in the storyboard'
LOUDNORM = -16.0  # every sentence; the source is ducked against this level
MAX_OPEN = 3  # TTS requests open at once over all tts.py processes: more drew 429
LABEL_SECS = 4.5
NOTE_FADE = 0.2
BED_STEP = 7.3  # each slide takes another stretch of the bed, so the same sound does not repeat
VOICE_FADES = "afade=t=in:d=0.012,areverse,afade=t=in:d=0.03,areverse"  # trimmed TTS starts on a non-zero sample
# oneTake (one request per segment, split at its pauses): d, the low BAND edge and MIN_S_PER_CHAR are measured
# (2026-10-29, real Vertex takes); -35 dB, the high edge, SLACK and MIN_SENTENCE are still assumptions
# d: shortest sentence pause 0.29 s (a fragment); 0.15 = 0.29 × 0.5 margin, 2026-10-29; commas (0.24) rank lower
ONE_TAKE_SILENCE = "silencedetect=noise=-35dB:d=0.15"  # a sentence boundary is a pause of at least 0.15 s
# lo: sentences measured 0.84-1.18 × the take's s/char; 0.6 = 0.84 × 0.72 margin, 2026-10-29. hi 2.0 unmeasured;
# 2.0 × plus SLACK decides: title pace 0.125 s/char is 2.0 × a 0.0635 take, 2.4 × a 0.0528 one, where only a
# short sentence passes on SLACK (10 chars: 1.25 s ≤ 2.0 × 0.528 + 0.25 = 1.31 s; 20 chars: 2.50 > 2.36, refused)
ONE_TAKE_BAND = (0.6, 2.0)  # a sentence's s/char within this factor of the take's own mean ...
ONE_TAKE_SLACK = 0.25  # ... give or take this many seconds, so a one-word sentence is not judged by its rate alone
ONE_TAKE_MIN_SENTENCE = 0.15  # seconds: a shorter sentence is a wrong split (an empty piece), never used
# fragments of one pause: measured gap 0.0002 s (3.4476-3.4478); 0.02 s = 100 × margin, far under the shortest speech
# between two pauses (0.88 s), 2026-10-29
ONE_TAKE_MERGE = 0.02  # seconds: two silences closer than this are one pause
# fastest take measured 0.0528 s/char; 0.03 = 0.0528 × 0.57 margin for a faster voice or style, 2026-10-29
ONE_TAKE_MIN_S_PER_CHAR = 0.03  # a take shorter than this per character is cut off or empty: refused
# the cuts are the n - 1 pauses whose sentences fit the text best, not the longest ones. Fit = the worst
# |ln(sentence s/char ÷ take s/char)|; sentences measured 0.84-1.18 × the take's rate spread ±0.17 in ln, so
# fits closer than that are noise and the longer pauses win among them (an assumption, 2026-10-29)
ONE_TAKE_FIT_TIE = 0.17
ONE_TAKE_MAX_PAUSES = 12  # candidates: only the 12 longest inner pauses (C(12, k) ≤ 924 combinations), an assumption
FIND_JS = r"""
const q = JSON.parse(require("fs").readFileSync(0, "utf8"));
const out = q.map(x => {
  const f = new Function("s", "p", "try { return !!(" + x.expr + ") } catch { return false }");
  const log = x.log; let n = 0;
  for (let k = 0; k < log.length; k++) {
    const s = log[k].s, p = k > 0 ? log[k - 1].s : null, pp = k > 1 ? log[k - 2].s : null;
    if (f(s, p) && !(p != null && f(p, pp)) && ++n === x.n) return log[k].t;
  }
  return null;
});
process.stdout.write(JSON.stringify(out));
"""


def die(msg, code=2):
    print(msg, file=sys.stderr)
    sys.exit(code)


def need(*tools):
    for t in tools:
        if not shutil.which(t):
            die(f"{t} is not on PATH")


def ff(args):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-v", "error", "-y", *map(str, args)],
                       capture_output=True, text=True)
    if r.returncode:
        die(f"ffmpeg failed: {' '.join(map(str, args))[:400]}\n{r.stderr[-1500:]}", 1)


def probe(path, entries, stream=None):
    cmd = ["ffprobe", "-v", "error"] + (["-select_streams", stream] if stream else [])
    cmd += ["-show_entries", entries, "-of", "csv=p=0", str(path)]
    return subprocess.run(cmd, capture_output=True, text=True).stdout.strip()


def duration(path, stream=None):
    out = probe(path, "stream=duration" if stream else "format=duration", stream)
    try:
        return float(out.splitlines()[0])
    except (ValueError, IndexError):
        return 0.0


def has_audio(path):
    return bool(probe(path, "stream=index", "a"))


def frame_size(path):
    w, h = probe(path, "stream=width,height", "v:0").split(",")[:2]
    return int(w), int(h)


TAGS_709 = "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709"
# tags the colorspace filter can convert from; any other value (unknown, HDR) is treated as missing
CS_SPACES = ("bt709", "smpte170m", "bt470bg", "smpte240m", "fcc", "bt2020nc")
CS_PRIMARIES = ("bt709", "bt470m", "bt470bg", "smpte170m", "smpte240m", "film", "bt2020", "smpte428", "smpte431",
                "smpte432", "jedec-p22")
CS_TRCS = ("bt709", "gamma22", "gamma28", "smpte170m", "smpte240m", "linear", "iec61966-2-1", "iec61966-2-4",
           "bt2020-10", "bt2020-12")


def colour_in(path, matrix=None):
    """Filters that bring a YUV video to BT.709 limited range, the one colour space of every piece.

    Tags are kept. A missing matrix is `matrix` when the source's is known, else follows the height (BT.709
    from 720 lines up, BT.601 below); missing primaries and trc are BT.709's, as every source here is screen or
    browser content, sRGB whatever matrix carried it: a screencast tagged only bt470bg went through a BT.601
    gamut conversion and bf3e7e came out c43e7f. A missing range follows the pixel format. setparams only
    fills the gaps; colorspace converts. An RGB video gives "": scale reads it as sRGB."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-of", "json", "-show_entries",
                        "stream=pix_fmt,height,color_space,color_primaries,color_transfer,color_range", str(path)],
                       capture_output=True, text=True)
    st = (json.loads(r.stdout or "{}").get("streams") or [{}])[0]
    pix = st.get("pix_fmt", "")
    if not pix.startswith("yuv"):
        return ""
    space = st.get("color_space")
    if space not in CS_SPACES:
        space = matrix or ("bt709" if int(st.get("height") or 0) >= 720 else "smpte170m")
    prim = st.get("color_primaries")
    prim = prim if prim in CS_PRIMARIES else "bt709"
    trc = st.get("color_transfer")
    trc = trc if trc in CS_TRCS else "bt709"
    rng = st.get("color_range")
    rng = rng if rng in ("tv", "pc") else ("pc" if pix.startswith("yuvj") else "tv")
    return (f"setparams=colorspace={space}:color_primaries={prim}:color_trc={trc}:range={rng},"
            f"colorspace=all=bt709:range=tv:format=yuv420p,")


def wav_secs(path):
    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()


def mmss(t):
    return f"{int(t // 60)}:{int(t % 60):02d}"


def f3(x):
    return f"{x:.4f}"


# ---- the storyboard

def kind_of(seg):
    return next(k for k in ("slide", "clip", "scene", "still") if k in seg)


def load_board(path, media):
    norm, base, stem, _, _ = load_board_origins(path, media)
    return norm, base, stem


def load_board_origins(path, media):
    """(norm, base, stem, data, origins): the storyboard with included segments expanded, validated; an error
    in an included segment names its file."""
    try:
        data, origins = storyboard.load_with_origins(path)
    except ValueError as e:  # the include form's problems, one per line
        die("\n".join(f"error: {x}" for x in str(e).splitlines()))
    base = Path(path).resolve().parent
    errors, warnings = storyboard.validate(data, base, media=media)
    for w in storyboard.locate(warnings, origins):
        print(f"warning: {w}")
    if errors:
        die("\n".join(f"error: {e}" for e in storyboard.locate(errors, origins)))
    sb_path = Path(path).resolve()
    norm = storyboard.normalize(copy.deepcopy(data), sb_path)
    # slides.cjs resolves relative job paths against the jobs file: keep all absolute
    return norm, base, stem_of(norm, base), data, origins


def stem_of(norm, base):
    stem = Path(norm["out"])
    return (stem if stem.is_absolute() else Path(base).resolve() / stem).with_suffix("")


def eff(seg, norm, key):
    return storyboard.effective(seg, norm, key)


def style_of(seg, norm):
    return str(eff(seg, norm, "style")).replace("{language}", norm.get("language", "en-US"))


def items_of(seg):
    return seg.get("say") or []


# ---- voice: cache keys, the scheduler, the per-segment voice wav

def transport_of(choice):
    """The cache key's transport: tts.py sends the Gemini transport only with an API key, else Vertex."""
    return (choice or DEFAULT_TRANSPORT) if os.environ.get("GEMINI_API_KEY") else "vertex"


def stress_of(norm, base, a, *, network=True, write=True):
    """The stress client of a Bulgarian storyboard, its cache in <storyboard folder>/tts/stress/; None for
    another language or when opted out (--no-stress, "stress": false), then the loud warning, once per run.
    network=False: cache only, a miss makes the line "pending" (status, film_lint)."""
    if not bg_stress.is_bulgarian(norm.get("language")):
        return None
    flag = getattr(a, "no_stress", False)
    if flag or norm.get("stress", True) is False:
        n = sum(1 for seg in norm["segments"] for it in items_of(seg)
                if it["kind"] == "say" and bg_stress.has_cyrillic(it["speak"]))
        why = "--no-stress" if flag else '"stress": false'
        print(f"WARNING: stress marks are OFF ({why}): {n} Bulgarian line(s) go to the voice without automatic stress marks, "
              "homographs will be misread; pieces made with stress on become stale", file=sys.stderr)
        return None
    return bg_stress.Stresser(Path(base) / "tts" / "stress", write=write, network=network)


def line_jobs(norm, transport, stresser=None):
    """Every sentence → its cache key; equal lines share one job, so one file has one writer.

    A oneTake segment is one job for all its sentences: one request, one take tts/<key>.wav, and every one of its
    (i, k) maps to that key; the job's "parts" are the sentences' texts and "chars" their lengths as sent (the split
    check). stresser (stress_of): every Bulgarian sentence is stressed before its key; None = the keys of the unmarked text."""
    lexicon = load_lexicon(norm.get("lexicon"))
    hits, calls = (stresser.hits, stresser.calls) if stresser else (0, 0)
    jobs, where = {}, {}
    for i, seg in enumerate(norm["segments"]):
        says = [(k, it) for k, it in enumerate(items_of(seg)) if it["kind"] == "say"]
        if seg.get("oneTake") and says:
            parts = [it["speak"].strip() for _, it in says]
            groups = [(" ".join(parts), " ".join(it["text"].strip() for _, it in says), [k for k, _ in says],
                       f"segment {seg_id(seg, i)}", parts)]
        else:
            groups = [(it["speak"], it["text"], [k], f"segment {seg_id(seg, i)} line {k}", None) for k, it in says]
        for speak, text, ks, label, parts in groups:
            job = take_job(norm, seg, i, speak, text, label, parts, lexicon, transport, stresser)
            for k in ks:
                where[(i, k)] = job["key"]
            first = jobs.setdefault(job["key"], job)
            if first is not job and job["graves"]:  # equal lines share one take: its grave note names each line
                first["labels"].append(label)
                first["graves"] = first["graves"] or job["graves"]
    if stresser and stresser.network and stresser.hits + stresser.calls > hits + calls:
        n = sum(j["checks"] for j in jobs.values())
        print(f"stress: {stresser.hits - hits} line(s) from cache, {stresser.calls - calls} from {stresser.source_name}, "
              f"{n} word(s) to check (film_lint lists them)")
    return jobs, where


def stress_line(stresser, text, label):
    """(text as sent, number of check words): text (after the lexicon and the grave split) stressed by bg-stress,
    ACUTE read as GRAVE; the check words are printed only when the server answered now."""
    text_in = bg_stress.acute_to_grave(text)
    calls = stresser.calls
    out = combining_graves(stresser.stress(text_in))[0]
    checks = stresser.checks(text_in)
    if stresser.calls > calls:
        for c in checks:
            if c.get("why") == "dali":
                print(f"stress check: {label}: дали marked да\u0300ли; if it is the verb, mark дали\u0300 in the "
                      "spoken text")
            else:
                print(f"stress check: {label}: {c['word']} ({c['source']}, conf {c['conf']})")
    return out, len(checks)


def take_job(norm, seg, i, speak, text, label, parts, lexicon, transport, stresser=None):
    """One TTS request and its cache key; parts is None for a sentence, the sentences of a oneTake segment.
    stresser: the key is of the stressed text (lexicon, grave split, ACUTE→GRAVE, bg-stress); a cache-only
    stresser that misses makes the job "pending", keyed on the unstressed text, and its take counts as missing."""
    spoken, voice_f0 = lexicon
    voice, style = eff(seg, norm, "voice"), style_of(seg, norm)
    # tts.py counts takes before the lexicon and after the grave split, as here
    takes = take_count(combining_graves(speak)[0], int(norm.get("takes", 0)))
    interactions = transport == "interactions"
    # the key is of the text tts.py sends: a precomposed ѝ and и + U+0300 are one sound, one key
    # the grave note waits for run_tts: only a line actually sent to TTS logs it, not one whose key is computed
    said, graves = sent_text(speak, spoken)
    model = norm.get("model", MODEL)
    temperature, seed = (None, None) if interactions else (TEMPERATURE, SEED)
    # oneTake: the sentences as sent are in the key too, so one key has one grouping and one split
    sent_parts = [sent_text(x, spoken)[0].strip() for x in parts] if parts else None
    chars = [len(x) for x in sent_parts] if parts else None  # before stress
    state, checks = "off", 0
    if stresser is not None:
        state = "on"
        try:
            if parts:  # one request per sentence, joined with one space
                done = [stress_line(stresser, x, label) for x in sent_parts]
                sent_parts, checks = [x for x, _ in done], sum(n for _, n in done)
                said = " ".join(sent_parts)
            else:
                said, checks = stress_line(stresser, said, label)
        except bg_stress.StressPending:
            state = "pending"
            if parts:
                sent_parts = [bg_stress.acute_to_grave(x) for x in sent_parts]
                said = " ".join(sent_parts)
            else:
                said = bg_stress.acute_to_grave(said)
        except bg_stress.StressError as e:
            die(f"{e}; {OPT_OUT_HINT}", 2)
    spoken_key = ["oneTake", said, sent_parts] if parts else said
    if state == "pending":  # of the unstressed text, tagged: never the key of a real take, so never shared with one
        spoken_key = ["pending", spoken_key]
    key = storyboard.cache_key(
        model=model, voice=voice, style=style, spoken=spoken_key, takes=takes,
        target_f0=voice_f0.get(voice) if takes > 1 else None,
        temperature=temperature, seed=seed, transport=transport, trim=True, loudnorm=LOUDNORM)
    job = {"key": key, "speak": speak, "voice": voice, "style": style, "takes": takes, "text": text, "said": said,
           "model": model, "temperature": temperature, "seed": seed, "segment": seg_id(seg, i),
           "labels": [label] if graves else [], "graves": graves, "stress": state, "checks": checks,
           "label": label}
    if parts:  # chars: of each sentence as sent (after the lexicon, before stress), what the split check measures
        job.update(oneTake=True, parts=parts, chars=chars)
    return job


def tts_cmd():
    hook = os.environ.get("PITCH_VIDEO_TTS_CMD")
    return shlex.split(hook) if hook else [sys.executable, str(SHARED / "tts.py")]


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, OverflowError):  # no such process, or a number no pid can be
        return False
    except PermissionError:  # alive, only another user's
        return True
    return True


def clean_tmp(tts_dir):
    """Drops the leftovers of dead runs only: <key>.<pid>.tmp.* of a live process is its TTS in flight."""
    for f in list(tts_dir.glob("*.tmp.wav")) + list(tts_dir.glob("*.tmp.txt")):
        pid = f.name.split(".")[-3]
        if pid.isascii() and pid.isdigit() and int(pid) > 0 and pid_alive(int(pid)):  # "²".isdigit() too
            continue
        f.unlink(missing_ok=True)


def run_tts(job, norm, tts_dir, parallel, transport_flag):
    """tts.py writes <key>.<pid>.tmp.wav; only exit 0 renames it onto the cache file."""
    refuse_pending([job])
    key, pid = job["key"], os.getpid()
    txt, tmp = tts_dir / f"{key}.{pid}.tmp.txt", tts_dir / f"{key}.{pid}.tmp.wav"
    txt.write_text(job["said"] + "\n", encoding="utf-8")  # the text as sent: tts.py --prepared adds nothing
    cmd = tts_cmd() + [str(txt), str(tmp), "--voice", job["voice"], "--style", job["style"],
                       "--language", norm.get("language", "en-US"), "--model", norm.get("model", MODEL),
                       "--prepared", "--takes", str(job["takes"]), "--trim", "--loudnorm", str(int(LOUDNORM)),
                       "--parallel", str(parallel)]
    if norm.get("lexicon"):
        cmd += ["--lexicon", str(norm["lexicon"])]
    if job.get("stress") == "off" and bg_stress.is_bulgarian(norm.get("language")):
        cmd.append("--no-stress")  # the opt-out: tts.py --prepared refuses an unstressed Bulgarian line without it
    if transport_flag:
        cmd += ["--gemini-transport", transport_flag]
    t = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True)
    txt.unlink(missing_ok=True)
    if r.returncode or not tmp.exists():
        tmp.unlink(missing_ok=True)
        return f"TTS failed for “{job['text']}”: {(r.stderr or r.stdout).strip()[-600:]}"
    if job.get("labels"):  # exit 0: the text was sent; tts.py's own note stays in its captured stderr
        print(f"{', '.join(job['labels'])}: {graves_note(job['graves'])}")
    refused = one_take_refused(job, tmp) if job.get("oneTake") else None
    if refused:  # an empty or cut-off take never becomes <key>.wav, so no build uses it
        tmp.unlink(missing_ok=True)
        return refused
    os.replace(tmp, tts_dir / f"{key}.wav")
    secs = wav_secs(tts_dir / f"{key}.wav")
    index_take(tts_dir, job, secs, kept_seed(job, r.stdout))
    print(f"voice {key}: {secs:.1f} s ({time.time() - t:.0f} s) {job['text'][:50]}")
    return None


def refuse_pending(jobs):
    """Never voice, nor use the old take of, a Bulgarian line that is not stressed yet."""
    for j in jobs:
        if j.get("stress") == "pending":
            die(f"stress pending for {j['label']}: not voiced without stress marks (internal error: a voicing "
                "command must open the board online)", 2)


def kept_seed(job, out):
    """The seed of the take tts.py kept, from its "kept seed N" log; one take keeps the first seed, and
    interactions (job seed None) send none."""
    m = re.search(r"\bkept seed (-?\d+)\b", out or "")
    return int(m.group(1)) if m and job["seed"] is not None else job["seed"]


def index_take(tts_dir, job, secs, seed):
    """Appends one JSON line per new take to tts/index.jsonl, so a take can be found by more than its hash.

    One O_APPEND write per line keeps lines whole when runs on storyboards that share tts/ append at once.
    said and chars are of the stripped text, as tts.py reads its input file; chars is before the lexicon, as
    tts.py's s/char; seed is the kept take's; seed and temperature are null on interactions."""
    chars = len(job["speak"].strip())
    row = {"key": job["key"], "segment": job.get("segment"), "text": job["text"], "said": job["said"].strip(),
           "voice": job["voice"], "model": job["model"], "seed": seed, "takes": job["takes"],
           "temperature": job["temperature"],
           "secs": round(secs, 3), "chars": chars, "s_per_char": round(secs / chars, 4) if chars else None,
           "time": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    append_index(tts_dir, row)


def append_index(tts_dir, row):
    """One line of tts/index.jsonl in one O_APPEND write, so lines stay whole when runs append at once."""
    line = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
    try:
        fd = os.open(tts_dir / "index.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
    except OSError as e:  # the take is in place; a missing index line must not fail the build
        print(f"warning: tts/index.jsonl not written for {row['key']}: {e}", file=sys.stderr)


def one_take_refused(job, path, then="refused, not cached"):
    """Why a oneTake take is not used (empty, unreadable or too short for its text as sent), or None."""
    chars, n = len(job["said"].strip()), len(job["parts"])
    try:
        secs = wav_secs(path)
    except (wave.Error, EOFError, OSError, ZeroDivisionError) as e:
        return f"segment {job['segment']}: the oneTake take is not a readable wav ({e}): {then}"
    floor = max(ONE_TAKE_MIN_SENTENCE * n, ONE_TAKE_MIN_S_PER_CHAR * chars)
    if secs < floor:
        return (f"segment {job['segment']}: the oneTake take is {secs:.2f} s for {chars} characters in {n} "
                f"sentence(s), under {floor:.2f} s: {then}")
    return None


def split_sha1(path):
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()


def take_silences(path, secs):
    """[(start, end)] of the pauses silencedetect finds in a take; a pause that runs to the end ends at secs."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", ONE_TAKE_SILENCE,
                        "-f", "null", "-"], capture_output=True, text=True)
    if r.returncode:
        die(f"ffmpeg silencedetect failed on {path}:\n{r.stderr[-1500:]}", 1)
    starts = [float(x) for x in re.findall(r"silence_start: (-?[0-9.e+-]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: (-?[0-9.e+-]+)", r.stderr)]
    return [(max(0.0, a), min(secs, ends[k] if k < len(ends) else secs)) for k, a in enumerate(starts)]


def merge_pauses(silences):
    """[(start, end)] with every run of silences less than ONE_TAKE_MERGE apart joined into one pause: silencedetect
    can report one pause in pieces (a single loud sample in it), and a piece alone may rank under a comma pause."""
    out = []
    for a, b in sorted(silences):
        if out and a - out[-1][1] < ONE_TAKE_MERGE:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def split_take(path, secs, chars):
    """The sentences' (a, b) in take time, cut at the len(chars) - 1 inner pauses that fit the text best, or
    (None, why).

    The pieces of one pause are merged first (merge_pauses). Every combination of n - 1 of the ONE_TAKE_MAX_PAUSES
    longest inner pauses is tried; one passes when each sentence lasts at least ONE_TAKE_MIN_SENTENCE and its seconds
    per character sit in ONE_TAKE_BAND (± ONE_TAKE_SLACK) around the take's own. Of the passing ones the best fit
    wins (one_take_fit), and among fits within ONE_TAKE_FIT_TIE of it the longest pauses. A guard, not a proof: a
    pause inside a sentence can still win. When none passes, why is that of the n - 1 longest pauses."""
    n = len(chars)
    if n == 1:
        return one_take_fit([], secs, chars)[:2]
    pauses = merge_pauses(take_silences(path, secs))
    inner = [(a, b) for a, b in pauses if a > 0.01 and b < secs - 0.01 and b > a]
    if len(inner) < n - 1:
        return None, f"{n} sentences need {n - 1} pauses, the take has {len(inner)}"
    longest = sorted(inner, key=lambda x: x[1] - x[0], reverse=True)[:max(ONE_TAKE_MAX_PAUSES, n - 1)]
    fits = []
    for cuts in itertools.combinations(sorted(longest), n - 1):
        spans, why, worst = one_take_fit(cuts, secs, chars)
        if not why:
            fits.append((worst, -sum(b - a for a, b in cuts), spans))
    if not fits:
        return None, one_take_fit(sorted(longest[:n - 1]), secs, chars)[1]
    best = min(worst for worst, _, _ in fits)
    near = [f for f in fits if f[0] <= best + ONE_TAKE_FIT_TIE]  # fits this close are noise: the longest pauses win
    return min(near, key=lambda f: (f[1], f[0]))[2], None


def one_take_fit(cuts, secs, chars):
    """(spans, why, worst) for the sentences between the sorted cuts: why is None when every sentence passes the
    ONE_TAKE_* guard; worst is the largest |ln(d ÷ the take's rate × its characters)| over the sentences."""
    spans, a = [], 0.0
    for start, end in cuts:
        spans.append((a, start))
        a = end
    spans.append((a, secs))
    rate = sum(b - a for a, b in spans) / max(1, sum(chars))
    lo, hi = ONE_TAKE_BAND
    worst = 0.0
    for k, ((a, b), c) in enumerate(zip(spans, chars, strict=True)):
        d, want = b - a, rate * c
        if d < ONE_TAKE_MIN_SENTENCE or not (lo * want - ONE_TAKE_SLACK <= d <= hi * want + ONE_TAKE_SLACK):
            return None, f"sentence {k + 1}: {d:.2f} s for {c} characters", None
        worst = max(worst, abs(math.log(d / want)) if want > 0 else 0.0)
    return [(round(a, 3), round(b, 3)) for a, b in spans], None, worst


def ensure_split(job, tts_dir):
    """Writes tts/<key>.split.json = {"sha1": <take sha1>, "sentences": [{"a", "b"}, …]} for a oneTake take
    unless a split of this very take is there; the take is never cut. Returns the stop message, or None."""
    key = job["key"]
    take, split = tts_dir / f"{key}.wav", tts_dir / f"{key}.split.json"
    refused = one_take_refused(job, take, f"refused; tts/{key}.wav is not used: redo the segment")
    if refused:  # a cached take that never went through run_tts (put there by hand or by another tool)
        return refused
    sha = split_sha1(take)
    try:
        old = json.loads(split.read_text(encoding="utf-8"))
        if old.get("sha1") == sha and len(old.get("sentences") or []) == len(job["parts"]):
            return None
    except (OSError, ValueError, AttributeError):  # missing, unreadable or not an object: split again
        pass
    spans, why = split_take(take, wav_secs(take), job["chars"])
    if why:
        return (f"segment {job['segment']}: oneTake split does not fit the text ({why}); the take stays at "
                f"tts/{key}.wav; split the text or drop oneTake")
    doc = {"sha1": sha, "sentences": [{"a": a, "b": b} for a, b in spans]}
    tmp = tts_dir / f"{key}.split.{os.getpid()}.tmp.txt"  # clean_tmp drops it if this run dies before the rename
    tmp.write_text(json.dumps(doc) + "\n", encoding="utf-8")
    os.replace(tmp, split)
    print(f"oneTake {job['segment']}: {len(spans)} sentences at " + ", ".join(f"{a:.2f}–{b:.2f}" for a, b in spans))
    return None


def synthesize(jobs, norm, tts_dir, transport_flag):
    """Σ parallel ≤ 3: single-take lines run 3 processes at --parallel 1, then multi-take lines one
    process at a time at --parallel 3 (the tutorial's order). Then every oneTake take, new or cached, gets its
    split; a split that does not fit stops the run."""
    refuse_pending(jobs.values())  # before any TTS process, also for a pending line whose old take is on disk
    tts_dir.mkdir(parents=True, exist_ok=True)
    clean_tmp(tts_dir)
    todo = [j for j in jobs.values() if not (tts_dir / f"{j['key']}.wav").exists()]
    singles = [j for j in todo if j["takes"] == 1]
    multis = [j for j in todo if j["takes"] > 1]
    errors = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_OPEN) as pool:
        errors += [e for e in pool.map(lambda j: run_tts(j, norm, tts_dir, 1, transport_flag), singles) if e]
    for j in multis:
        e = run_tts(j, norm, tts_dir, MAX_OPEN, transport_flag)
        if e:
            errors.append(e)
    if errors:
        die("\n".join(errors), 1)
    errors = [e for e in (ensure_split(j, tts_dir) for j in jobs.values() if j.get("oneTake")) if e]
    if errors:
        die("\n".join(errors), 1)


def durations_of(where, tts_dir):
    """(i, k) → the sentence's wav seconds; for a oneTake segment its (a, b) in the take, from tts/<key>.split.json
    (synthesize writes it). The k-th of a segment's items under one key is that split's k-th sentence."""
    out, splits = {}, {}
    for (i, k), key in where.items():
        if key not in splits:
            splits[key] = read_split(key, tts_dir)
        spans = splits[key]
        if spans is None:
            out[(i, k)] = wav_secs(tts_dir / f"{key}.wav")
            continue
        mine = sorted(kk for (ii, kk), other in where.items() if ii == i and other == key)
        if len(mine) != len(spans):
            die(f"tts/{key}.split.json has {len(spans)} sentences, segment {i} has {len(mine)}: run build.py voice")
        out[(i, k)] = spans[mine.index(k)]
    return out


def read_split(key, tts_dir):
    """The split's [(a, b)] when tts/<key>.split.json exists (a oneTake take), else None; a split of another take
    stops the run instead of timing the captions to the wrong sound."""
    split = tts_dir / f"{key}.split.json"
    if not split.exists():
        return None
    try:
        doc = json.loads(split.read_text(encoding="utf-8"))
        spans = [(float(x["a"]), float(x["b"])) for x in doc["sentences"]]
    except (OSError, ValueError, KeyError, TypeError) as e:
        die(f"{split}: not a split file ({e}): run build.py voice")
    if doc.get("sha1") != split_sha1(tts_dir / f"{key}.wav"):
        die(f"{split} is stale: its take changed; run build.py voice to split it again")
    return spans


def segment_voice(seg, i, where, tts_dir, gap, work):
    """Sentences with 12/30 ms edge fades, a gap between two sentences, a pause in place of the gap.

    A oneTake segment's voice is its one take, whole: no cut, no gap, the edge fades only at its two ends."""
    its = items_of(seg)
    if not any(it["kind"] == "say" for it in its):
        return None
    if seg.get("oneTake"):
        key = where[(i, next(k for k, it in enumerate(its) if it["kind"] == "say"))]
        out = work / f"voice_{i:02d}.wav"
        ff(["-i", tts_dir / f"{key}.wav", "-af", f"aresample=48000,aformat=channel_layouts=mono,{VOICE_FADES}",
            "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", out])
        return out
    ins, chains = [], []
    for k, it in enumerate(its):
        if it["kind"] == "pause":
            ins += ["-f", "lavfi", "-t", f3(it["secs"]), "-i", "anullsrc=r=48000:cl=mono"]
            chains.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=mono[s{k}]")
            continue
        ins += ["-i", tts_dir / f"{where[(i, k)]}.wav"]
        nxt = its[k + 1] if k + 1 < len(its) else None
        pad = f",apad=pad_dur={gap}" if nxt and nxt["kind"] == "say" else ""
        chains.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=mono,{VOICE_FADES}{pad}[s{k}]")
    out = work / f"voice_{i:02d}.wav"
    graph = ";".join(chains) + ";" + "".join(f"[s{k}]" for k in range(len(its))) + f"concat=n={len(its)}:v=0:a=1[o]"
    ff([*ins, "-filter_complex", graph, "-map", "[o]", "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", out])
    return out


# ---- find / sync

def resolve_finds(norm):
    """Validation: every find of the storyboard in one node child process, on the probe logs."""
    asks = [(i, s) for i, s in enumerate(norm["segments"]) if "clip" in s and s.get("find")]
    if not asks:
        return {}
    need("node")
    q = []
    for i, s in asks:
        meta = Path(norm["recs"][s["clip"]]).with_suffix(".json")
        try:
            log = json.loads(meta.read_text(encoding="utf-8")).get("log", [])
        except (OSError, ValueError) as e:
            die(f"segment {i}: probe log {meta}: {e}")
        q.append({"expr": s["find"], "n": int(s.get("n") or 1), "log": log})
    r = subprocess.run(["node", "-e", FIND_JS], input=json.dumps(q), capture_output=True, text=True)
    if r.returncode:
        die(f"find: node failed: {r.stderr.strip()[-600:]}")
    hits = {}
    for (i, s), t in zip(asks, json.loads(r.stdout)):
        if t is None:
            die(f"segment {i}: \"{s['find']}\" (#{s.get('n') or 1}) never turns true in {s['clip']}")
        hits[i] = float(t)
    return hits


def place_clips(norm, rows, hits):
    """from: by hand, or the found moment minus before, or so the moment comes lead s into item sync."""
    for i, seg in enumerate(norm["segments"]):
        if "clip" not in seg:
            continue
        hit = hits.get(i, seg.get("at"))
        start = float(seg.get("from") or 0)
        why = []
        if i in hits:
            before = seg.get("before")
            start = max(0.0, round(hit - (2.0 if before is None else before), 2))
            why.append(f"{seg['find']} #{seg.get('n') or 1} at {hit} s")
        elif hit is not None:
            why.append(f"at {hit} s")
        if seg.get("sync") is not None and hit is not None:
            k, row = int(seg["sync"]), rows[i]
            sent = row["sents"][k]
            lead = seg.get("lead")
            lead = (0.3 if sent.get("pause") else 0.4) if lead is None else lead
            start = max(0.0, round(hit - (sent["a"] - row["at"]) - lead, 2))
            why.append(f"{'pause' if sent.get('pause') else 'sentence'} {k} meets the moment {lead} s in")
        if why:  # one line, with the from that is used
            print(f"segment {i}: {seg['clip']} from {start} s ({', '.join(why)})")
        seg["_from"] = start


# ---- the timeline

def note_windows(seg, voice_len, pre, D):
    out = []
    for n in seg.get("notes") or []:
        at = n["at"]
        at = pre + voice_len * float(at[:-1]) / 100 if isinstance(at, str) else float(at)
        at = min(max(0.0, at), D)
        to = min(D, at + (n.get("d") or D))
        out.append((at, to, n))
    return out


def seg_label(seg, kind):
    if kind == "slide":
        sl = seg["slide"]
        return sl.get("title") or Path(sl.get("html", "slide")).name
    if kind == "clip":
        lab = f"{seg['clip']} from {seg.get('_from', seg.get('from') or 0)} s"
        return lab + (f" ({seg['label']})" if seg.get("label") else "")
    if kind == "scene":
        return Path(seg["scene"]["html"]).name
    return Path(seg["still"]["file"]).name


def build_rows(norm, durations, fps, has_audio=None):
    """storyboard.timeline() is the timing model and owns bed; build adds what only it knows.

    has_audio: storyboard.rec_audio(norm) for draft/build; None for the voice draft (every clip counts as sound)."""
    rows = storyboard.timeline(norm, durations, fps, has_audio=has_audio)
    for i, (seg, row) in enumerate(zip(norm["segments"], rows)):
        kind = kind_of(seg)
        at, D, pre = row["at"], row["d"], eff(seg, norm, "pre")
        sents = row.get("sents") or []
        caps = seg.get("caps") or []
        for k, (it, s) in enumerate(zip(items_of(seg), sents)):
            s.setdefault("text", it.get("text") if it["kind"] == "say" else None)
            cap = caps[k] if k < len(caps) else None
            if s.get("cap") is None:
                s["cap"] = cap["text"] if cap else None
            if it["kind"] == "pause":
                s["pause"] = True
        said = [s for s in sents if not s.get("pause")]
        voice_len = (max(s["b"] for s in sents) - at - pre) if sents else 0.0
        notes = note_windows(seg, voice_len, pre, D) if kind != "slide" else []
        row.setdefault("notes", [{"a": round(at + a, 3), "b": round(at + b, 3), "text": n["text"]}
                                 for a, b, n in notes])
        for s in sents:
            if s.get("pause") and not s.get("cap"):
                s["cap"] = next((n["text"] for n in row["notes"] if n["a"] < s["b"] and n["b"] > s["a"]), None)
        if "quiet" not in row:
            q, t = [], at
            for s in sorted(said, key=lambda x: x["a"]):
                if s["a"] > t:
                    q.append([round(t, 3), round(s["a"], 3)])
                t = max(t, s["b"])
            if at + D > t:
                q.append([round(t, 3), round(at + D, 3)])
            row["quiet"] = q
        row.update({"i": i, "kind": kind, "voice": eff(seg, norm, "voice"),
                    "duck": eff(seg, norm, "duck"), "open": eff(seg, norm, "open")})
        row.setdefault("label", seg_label(seg, kind))
        row.setdefault("lvl", None)
    return rows


def write_timeline(stem, norm, rows, fps, size, max_mb, draft):
    music = norm.get("music")
    doc = {"version": 1, "fps": fps, "width": size[0], "height": size[1],
           "duck": norm.get("duck", 22), "open": norm.get("open", 3),
           "duration": round(sum(r["d"] for r in rows), 4), "maxMB": max_mb, "draft": draft,
           "music": {"file": music["file"], "under": music.get("under", -14), "open": music.get("open", -3)}
           if music else None,
           "segments": rows}
    Path(f"{stem}.timeline.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def write_md(stem, norm, rows, total, mb=None):
    head = f"# {norm.get('title') or stem.name} ({mmss(total)}{f', {mb:.1f} MiB' if mb is not None else ''})"
    lines = [head, "", f"Voice: {norm.get('voice')} ({norm.get('model', MODEL)}). File: {stem.name}.mp4", ""]
    for seg, r in zip(norm["segments"], rows):
        lines.append(f"## {mmss(r['at'])}–{mmss(r['at'] + r['d'])} · {r['kind']} — {r['label']}")
        lines.append("")
        parts = []
        for it, s in zip(items_of(seg), r.get("sents") or []):
            if it["kind"] == "pause":
                parts.append(f"**[pause {it['secs']:g} s — {s.get('cap') or 'no caption!'}]**")
            else:
                parts.append(it["text"] + (f" *[{s['cap']}]*" if s.get("cap") else ""))
        if parts:
            lines += [" ".join(parts), ""]
    Path(f"{stem}.md").write_text("\n".join(lines), encoding="utf-8")


# ---- overlays and scenes

def segment_jobs(norm, base, work, i, seg):
    """One segment's slides.cjs jobs, and the recording stills they need first: (jobs, [(rec, at, jpg)]).
    Sets the segment's _png, _caps, _notes and _label to the job outputs; writes nothing."""
    jobs, grabs = [], []
    kind = kind_of(seg)
    if kind == "slide":
        sl = dict(seg["slide"])
        if "html" in sl:
            seg["_png"] = work / f"slide_{i}.png"
            jobs.append({"kind": "slide-html", "out": str(seg["_png"]), "html": str(sl["html"])})
        else:
            img, m = None, re.match(r"^([A-Za-z0-9][A-Za-z0-9_-]*)@([\d.]+)$", str(sl.get("img") or ""))
            if m and m.group(1) in norm["recs"]:
                img = work / f"still_{i}.jpg"
                grabs.append((norm["recs"][m.group(1)], m.group(2), img))
            elif sl.get("img"):
                img = Path(sl["img"]) if Path(sl["img"]).is_absolute() else base / sl["img"]
            seg["_png"] = work / f"slide_{i}.png"
            job = {"kind": "slide", "out": str(seg["_png"]), "slide": sl}
            if img:
                job["img"] = Path(img).resolve().as_uri()
            jobs.append(job)
    seg["_caps"] = []
    for k, cap in enumerate(seg.get("caps") or []):
        if cap and k < len(items_of(seg)):
            png = work / f"cap_{i}_{k}.png"
            jobs.append({"kind": "cap", "out": str(png), "cap": {a: b for a, b in cap.items() if b is not None}})
            seg["_caps"].append((k, png))
    seg["_notes"] = []
    if kind != "slide":
        for k, n in enumerate(seg.get("notes") or []):
            png = work / f"note_{i}_{k}.png"
            jobs.append({"kind": "note", "out": str(png), "note": n})
            seg["_notes"].append(png)
    seg.pop("_label", None)
    if kind == "clip" and seg.get("label") and not seg["_caps"]:
        seg["_label"] = work / f"label_{i}.png"
        jobs.append({"kind": "label", "out": str(seg["_label"]), "text": seg["label"]})
    return jobs, grabs


def overlay_jobs(norm, base, work, size, only=None):
    """One slides.cjs run: slides, captions, notes and labels as PNGs at full output size.
    only: the segment indexes to render (piece); None for every segment."""
    jobs = []
    for i, seg in enumerate(norm["segments"]):
        if only is not None and i not in only:
            continue
        js, grabs = segment_jobs(norm, base, work, i, seg)
        for rec, at, jpg in grabs:
            ff(["-ss", at, "-i", rec, "-frames:v", "1", "-q:v", "2", jpg])
        jobs += js
    run_slides(norm, work, size, jobs)


def run_slides(norm, work, size, jobs):
    if not jobs:
        return
    need("node")
    spec = work / "jobs.json"
    spec.write_text(json.dumps({"width": size[0], "height": size[1], "theme": norm.get("theme", {}), "jobs": jobs},
                               ensure_ascii=False, indent=1), encoding="utf-8")
    r = subprocess.run(["node", str(HERE / "slides.cjs"), str(spec)], capture_output=True, text=True)
    if r.returncode:
        die(f"slides.cjs failed: {(r.stderr or r.stdout).strip()[-800:]}", 1)


def is_lock(p):
    """tts/.lock, <stem>_work.lock, <mode>.lock: empty, created by the first run, never part of a scene."""
    return p.name == ".lock" or p.name.endswith(".lock")


OUT_DIRS = ("tts", "scenes-out")
OUT_DIR_ENDS = ("_pieces", "_work", ".review")
OUT_FILES = (".mp4", ".voice.wav", ".source.wav", ".music.wav", ".manifest.json", ".timeline.json", ".md",
             ".sheet.jpg", ".said.txt", ".srt", ".review.json")


def file_sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_hash(folder, stem=None, sha=file_sha1):
    """Every file under folder, recursively, by relative path and content; the tool's own outputs are skipped by
    name (dot files and folders, *.lock, tts/, scenes-out/, *_pieces/, *_work/, *.review/ and the files of the
    out stem), so a scene next to the storyboard does not change with every build. Files outside it are not seen."""
    folder = Path(folder)
    outs = {Path(stem).name + ext for ext in OUT_FILES} if stem else set()
    h = hashlib.sha1()
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in OUT_DIRS
                         and not d.endswith(OUT_DIR_ENDS))
        for name in sorted(files):
            p = Path(root) / name
            if name.startswith(".") or is_lock(p) or name in outs:
                continue
            h.update(p.relative_to(folder).as_posix().encode() + b"\0" + sha(p).encode() + b"\0")
    return h.hexdigest()


def scene_hash(sc, D, size, fps, stem=None):
    html = Path(sc["html"])
    h = hashlib.sha1(html.read_bytes())
    h.update(tree_hash(html.parent, stem).encode())
    h.update(json.dumps([sc.get("query", ""), sc.get("start", 0), round(D, 6), list(size), fps]).encode())
    return h.hexdigest()[:16]


def render_scenes(norm, base, rows, size, fps, only=None):
    for i, (seg, row) in enumerate(zip(norm["segments"], rows)):
        if "scene" not in seg or (only is not None and i not in only):
            continue
        sc, D = seg["scene"], row["d"]
        name = f"{Path(sc['html']).stem}-{scene_hash(sc, D, size, fps, stem_of(norm, base))}.mp4"
        out = base / "scenes-out" / name
        seg["_scene"] = out
        if out.exists():
            continue
        need("node")
        out.parent.mkdir(parents=True, exist_ok=True)
        # rendered under a name of this process, then renamed in: two piece runs on one scene never read a half file
        tmp = out.with_name(f"{out.stem}.{os.getpid()}.tmp.mp4")
        r = subprocess.run(["node", str(HERE / "render_scene.cjs"), str(sc["html"]), str(tmp), "--secs", f3(D),
                            "--start", str(sc.get("start", 0)), "--fps", str(fps), "--width", str(size[0]),
                            "--height", str(size[1]), "--query", sc.get("query", ""),
                            "--out-stem", stem_of(norm, base).name], capture_output=True, text=True)
        if r.returncode or not tmp.exists():
            tmp.unlink(missing_ok=True)
            die(f"render_scene.cjs failed for {sc['html']}: {(r.stderr or r.stdout).strip()[-800:]}", 1)
        os.replace(tmp, out)
        print(r.stdout.strip())


# ---- pieces

def picture_chain(kind, D, size, phone, fit=None, bg=None, paper="#faf8f3", conv=""):
    """[0:v] → [b] at the output size; phone: the whole picture fitted inside (an upright source fills the
    height, a wider one the width) over a blurred, 30 % darker cover copy.

    conv: the colour conversion (colour_in) that runs first on the input."""
    W, H = size
    Ds = f3(D)
    v = f"[0:v]{conv}"
    cut = f"{v}tpad=stop_mode=clone:stop_duration={Ds},trim=0:{Ds},setpts=PTS-STARTPTS"
    if kind == "slide":
        return f"{v}scale={W}:{H},setsar=1[b]"
    head = cut if kind in ("clip", "scene") else f"{v}setsar=1"
    cover = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1"
    if phone or (kind == "still" and fit == "contain" and bg != "paper"):
        dark = ",colorchannelmixer=rr=0.7:gg=0.7:bb=0.7" if phone else ""
        fg = f"scale={W}:{H}:force_original_aspect_ratio=decrease" + (":flags=lanczos" if phone else "")
        return (f"{head},split=2[fg0][bg0];[bg0]{cover},boxblur=20:2{dark}[bg1];[fg0]{fg},setsar=1[fg1];"
                f"[bg1][fg1]overlay=(W-w)/2:(H-h)/2[b]")
    if kind == "still" and fit == "contain":
        return (f"{head},scale={W}:{H}:force_original_aspect_ratio=decrease,"
                f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color={paper}[b]")
    if kind == "still":
        return f"{head},{cover}[b]"
    return (f"{head},scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos,"
            f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1[b]")


def picture_input(kind, picture, start, fps, Ds):
    """Input 0 of a piece's picture: a looped image, a clip from start, or a rendered scene."""
    if kind in ("slide", "still"):
        return ["-loop", "1", "-framerate", fps, "-t", Ds, "-i", picture]
    if kind == "clip":
        return ["-ss", f3(start), "-i", picture]
    return ["-i", picture]


def video_graph(first, *, D, fps, size, kind, picture, overlays=(), phone=False, fit=None, bg=None,
                paper="#faf8f3", vfade=0.0):
    """The picture of one piece: input 0 through picture_chain, the overlays as inputs first, first+1, … → [v].
    Returns (the overlay inputs, the filter parts)."""
    W, H = size
    Ds = f3(D)
    conv = ""
    if kind in ("clip", "scene"):
        # a scene is render_scene.cjs's sRGB frames through ffmpeg's default BT.601 matrix, untagged at any height
        conv = colour_in(picture, "smpte170m" if kind == "scene" else None)
    graph = [picture_chain(kind, D, size, phone, fit, bg, paper, conv)]
    ins, nxt, last = [], first, "b"
    for j, (png, a, b, fade) in enumerate(overlays):
        ins += ["-loop", "1", "-framerate", fps, "-t", Ds, "-i", png]
        a, b = max(0.0, a), min(D, b)
        al = (f"format=rgba,fade=t=in:st={a:.3f}:d={NOTE_FADE}:alpha=1,"
              f"fade=t=out:st={max(a, b - NOTE_FADE):.3f}:d={NOTE_FADE}:alpha=1,") if fade else ""
        # format=auto: the default yuv420 turned an RGB slide into BT.601 YUV before the BT.709 scale below,
        # and the two matrices cost f7f6f2 a step or two
        graph.append(f"[{nxt}:v]{al}scale={W}:{H}[o{j}];[{last}][o{j}]overlay=0:0:format=auto:enable='between(t,{a:.3f},{b:.3f})'[l{j}]")
        last = f"l{j}"
        nxt += 1
    vf = min(vfade, D / 2)
    fade = f"fade=t=in:st=0:d={vf:.4f},fade=t=out:st={D - vf:.4f}:d={vf:.4f}," if vf > 0 else ""
    # one pixel format, range and colour space for every piece: a full-range (yuvj420p) recording next to
    # limited-range pieces made the joined file switch ranges, so everything after it decoded darker. Video
    # comes here already converted to BT.709 (colour_in), RGB slides and images are sRGB, whose primaries
    # are BT.709's: so the tags below are true, not a relabel
    graph.append(f"[{last}]{fade}scale=out_range=tv:out_color_matrix=bt709,format=yuv420p,"
                 f"{TAGS_709}[v]")
    return ins, graph


def audio_inputs(first, Ds, voice=None, source=None, source_start=0.0, loop_source=False, own=None):
    """The voice (or silence) as input first, a separate source file (the bed) after it.
    own: the input that carries the picture's own sound ("0:a"), used when source == "own".
    Returns (inputs, voice index, source input or None, next free index)."""
    ins = ["-i", voice] if voice else ["-f", "lavfi", "-t", Ds, "-i", "anullsrc=r=48000:cl=mono"]
    vi, nxt, si = first, first + 1, None
    if source and source != "own":
        ins += (["-stream_loop", "-1"] if loop_source else []) + ["-ss", f3(source_start), "-i", source]
        si = nxt
        nxt += 1
    src_in = own if source == "own" else (f"{si}:a" if si is not None else None)
    return ins, vi, src_in, nxt


def audio_graph(vi, src_in, *, D, pre=0.0, gain="1"):
    """The voice delayed by pre, the source at its gain, mixed → [a]; the stems → [vw] (voice) and [gw] (source)."""
    Ds = f3(D)
    graph = [f"[{vi}:a]aresample=48000,adelay={round(pre * 1000)}:all=1,apad,atrim=0:{Ds},"
             f"aformat=sample_rates=48000:channel_layouts=stereo,asplit=2[vo][vw]"]
    if src_in:
        graph.append(f"[{src_in}]asetpts=PTS-STARTPTS,aresample=48000,apad,atrim=0:{Ds},"
                     f"aformat=sample_rates=48000:channel_layouts=stereo,volume={gain},asplit=2[ga][gw]")
    else:
        graph.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{Ds},asplit=2[ga][gw]")
    f = min(0.1, D / 4)  # 0.3 s fades at the joins made a 0.2–0.3 s hole; a 1-frame piece needs a positive start
    graph.append(f"[ga][vo]amix=inputs=2:normalize=0:duration=first,"
                 f"afade=t=in:st=0:d={f:.4f},afade=t=out:st={D - f:.4f}:d={f:.4f}[a]")
    return graph


def video_enc(N, fps, draft):
    # -frames:v N, not -t: "-t 6.567" for 197 frames took a 198th; the sound is cut to D by atrim
    return ["-c:v", "libx264", "-preset", "ultrafast" if draft else "medium", "-crf", "28" if draft else "14",
            "-r", fps, "-pix_fmt", "yuv420p", "-color_range", "tv",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-frames:v", N]


MONO_PCM = ["-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le"]


def frames_of(D, fps):
    N = max(1, round(D * fps))
    return N, N / fps


def make_piece(out, *, D, fps, size, kind, picture, start=0.0, voice=None, pre=0.0, source=None,
               source_start=0.0, loop_source=False, gain="1", vfade=0.0, overlays=(), phone=False,
               fit=None, bg=None, paper="#faf8f3", draft=False):
    """One segment → <out>.mov (H.264 + PCM), <out>_vo.wav, <out>_src.wav; exactly round(D·fps) frames.

    overlays: [(png, a, b, fade)] in piece time; fade → 0.2 s alpha in/out (notes).
    source: None, "own" for the picture input's own audio, or a separate file (the bed).
    One ffmpeg run; `piece` makes the same piece in two (make_picture, make_mix) from the same graph builders."""
    N, D = frames_of(D, fps)
    Ds = f3(D)
    ins = picture_input(kind, picture, start, fps, Ds)
    a_ins, vi, src_in, nxt = audio_inputs(1, Ds, voice, source, source_start, loop_source, own="0:a")
    o_ins, vgraph = video_graph(nxt, D=D, fps=fps, size=size, kind=kind, picture=picture, overlays=overlays,
                                phone=phone, fit=fit, bg=bg, paper=paper, vfade=vfade)
    graph = vgraph + audio_graph(vi, src_in, D=D, pre=pre, gain=gain)
    out = Path(out)
    vo, src = out.with_name(out.stem + "_vo.wav"), out.with_name(out.stem + "_src.wav")
    enc = video_enc(N, fps, draft) + ["-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2"]
    ff([*ins, *a_ins, *o_ins, "-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]", *enc, out,
        "-map", "[vw]", *MONO_PCM, vo, "-map", "[gw]", *MONO_PCM, src])
    return out, vo, src


def make_picture(out, *, D, fps, size, kind, picture, start=0.0, overlays=(), phone=False, fit=None, bg=None,
                 paper="#faf8f3", vfade=0.0, draft=False):
    """The picture step of `piece`: make_piece's video graph and encoder, no sound → picture.mov."""
    N, D = frames_of(D, fps)
    ins = picture_input(kind, picture, start, fps, f3(D))
    o_ins, vgraph = video_graph(1, D=D, fps=fps, size=size, kind=kind, picture=picture, overlays=overlays,
                                phone=phone, fit=fit, bg=bg, paper=paper, vfade=vfade)
    ff([*ins, *o_ins, "-filter_complex", ";".join(vgraph), "-map", "[v]", *video_enc(N, fps, draft), "-an", out])
    return Path(out)


def make_mix(folder, picture_mov, *, D, fps, kind=None, picture=None, start=0.0, voice=None, pre=0.0, source=None,
             source_start=0.0, loop_source=False, gain="1"):
    """The mix step of `piece`: make_piece's audio graph → voice.wav, source.wav and the stereo mix, muxed over
    picture.mov with -c:v copy → piece.mov, all in folder."""
    N, D = frames_of(D, fps)
    Ds = f3(D)
    ins, own, first = [], None, 0
    if source == "own":  # the clip's own sound: the clip again, from the same start, for its audio only
        ins += ["-ss", f3(start), "-i", picture]
        own, first = "0:a", 1
    a_ins, vi, src_in, nxt = audio_inputs(first, Ds, voice, source, source_start, loop_source, own=own)
    graph = audio_graph(vi, src_in, D=D, pre=pre, gain=gain)
    folder = Path(folder)
    ff([*ins, *a_ins, "-i", picture_mov, "-filter_complex", ";".join(graph),
        "-map", f"{nxt}:v", "-map", "[a]", "-c:v", "copy", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2",
        folder / "piece.mov",
        "-map", "[vw]", *MONO_PCM, folder / "voice.wav", "-map", "[gw]", *MONO_PCM, folder / "source.wav"])
    return folder / "piece.mov"


def check_piece(i, path):
    pv, pa = duration(path, "v:0"), duration(path, "a:0")
    if abs(pv - pa) > 0.05:
        die(f"segment {i}: sound {pa:.3f} s ≠ picture {pv:.3f} s", 1)
    return pv, pa


def bed_start(bed_dur, D, at, i):
    """(start, looped): another stretch for each segment; a bed shorter than the segment is looped."""
    span = bed_dur - D - 0.2
    if span > 0.1:
        return (at + i * BED_STEP) % span, False
    return at % bed_dur if bed_dur > 0 else 0.0, True


def is_phone(seg, src_size, size):
    frame = seg.get("frame", "auto")
    if frame in ("full", None) or src_size is None:
        return False
    # auto: only a source narrower than the output (an upright phone) goes full height over a blurred copy;
    # a wider one (a panorama, a phone lying down) keeps its fit, so "contain" shows the whole image and a
    # clip is letterboxed on black; "phone" puts a wider source full width over the blurred copy
    return frame == "phone" or src_size[0] / src_size[1] < size[0] / size[1] - 0.08


def ducking(src, start, D, seg, norm, row):
    level = mix.measure(src, start, D)
    lo, hi = mix.gains(level, eff(seg, norm, "duck"), eff(seg, norm, "open"))
    pre = eff(seg, norm, "pre")
    rel = [{"a": s["a"] - row["at"] - pre, "b": s["b"] - row["at"] - pre, "pause": bool(s.get("pause"))}
           for s in row.get("sents") or []]
    expr = mix.gain_expr(lo, hi, mix.windows(rel, pre, D))
    row["lvl"] = {"lufs": level, "lo": round(lo, 4), "hi": round(hi, 4)}
    return expr


def piece_plan(norm, seg, row, i, size, draft, voice=None):
    """make_piece's arguments for one segment, without the ducking gain: (kw, duck, warnings).
    duck: (the sound file, its start) to measure for the gain, or None when the piece has no source sound."""
    bed = norm.get("slideBed")
    bed_src = norm["recs"].get(bed["clip"]) if bed else None
    kind, D, pre = kind_of(seg), row["d"], eff(seg, norm, "pre")
    kw = dict(D=D, size=size, kind=kind, voice=voice, pre=pre, vfade=eff(seg, norm, "vfade"), draft=draft,
              paper=norm.get("theme", {}).get("paper", "#faf8f3"))
    ov, warn, duck = [], [], None
    sents = row.get("sents") or []
    for j, (k, png) in enumerate(seg.get("_caps", [])):
        a = sents[k]["a"] - row["at"]
        nk = seg["_caps"][j + 1][0] if j + 1 < len(seg["_caps"]) else None
        ov.append((png, a, sents[nk]["a"] - row["at"] if nk is not None else D, False))
    voice_len = (max(s["b"] for s in sents) - row["at"] - pre) if sents else 0.0
    for png, (a, b, _n) in zip(seg.get("_notes", []), note_windows(seg, voice_len, pre, D)):
        ov.append((png, a, b, True))
    if seg.get("_label"):
        ov.append((seg["_label"], 0.0, min(D, LABEL_SECS), False))
    kw["overlays"] = ov
    if kind == "clip":
        src = norm["recs"][seg["clip"]]
        start = float(seg.get("_from", seg.get("from") or 0))
        rec_dur = duration(src)
        if start + D > rec_dur + 0.05:
            warn.append(f"warning: segment {i}: {seg['clip']} {start}+{D:.1f} s is past its end ({rec_dur:.1f} s): "
                        f"the last frame holds")
        kw.update(picture=src, start=start, phone=is_phone(seg, frame_size(src), size))
        if has_audio(src):
            kw["source"] = "own"
            duck = (src, start)
    else:
        if kind in ("slide",):
            kw["picture"] = seg.get("_png")
        elif kind == "still":
            st = seg["still"]
            kw.update(picture=st["file"], fit=st.get("fit", "cover"), bg=st.get("bg", "blur"),
                      phone=is_phone(seg, frame_size(st["file"]), size))
        else:
            kw["picture"] = seg.get("_scene")
        if bed_src and has_audio(bed_src):
            at, looped = bed_start(duration(bed_src), D, float(bed.get("at") or 0), i)
            if looped:
                warn.append(f"slideBed shorter than segment {i}: looped")
            kw.update(source=bed_src, source_start=at, loop_source=looped)
            duck = (bed_src, at)
    return kw, duck, warn


def build_pieces(norm, rows, voices, work, size, fps, draft):
    pieces = []
    for i, (seg, row) in enumerate(zip(norm["segments"], rows)):
        kw, duck, warn = piece_plan(norm, seg, row, i, size, draft, voices.get(i))
        for w in warn:
            print(w)
        if duck:
            kw["gain"] = ducking(duck[0], duck[1], row["d"], seg, norm, row)
        piece, vo, src_wav = make_piece(work / f"piece_{i:03d}.mov", fps=fps, **kw)
        check_piece(i, piece)
        pieces.append((piece, vo, src_wav))
    return pieces


def concat_audio(wavs, out):
    ins = [x for w in wavs for x in ("-i", w)]
    graph = "".join(f"[{k}:a]" for k in range(len(wavs))) + f"concat=n={len(wavs)}:v=0:a=1[o]"
    ff([*ins, "-filter_complex", graph, "-map", "[o]", "-c:a", "pcm_s16le", out])


def concat_line(path):
    """One concat-demuxer line; a quote inside the path is closed, escaped and reopened."""
    return "file '" + str(path).replace("'", "'\\''") + "'\n"


def concat_pieces(pieces, work, stem):
    lst = work / "pieces.txt"
    lst.write_text("".join(concat_line(p) for p, _, _ in pieces), encoding="utf-8")
    cat = work / "all.mov"
    ff(["-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", cat])
    concat_audio([v for _, v, _ in pieces], f"{stem}.voice.wav")
    concat_audio([s for _, _, s in pieces], f"{stem}.source.wav")
    return cat


# ---- music bed

def add_music(norm, cat, rows, work, stem):
    """Music only in the runs of segments with "music": true: a bed silent outside the runs, each run from
    `from`; the voice envelope × the runs' fades, stand-ins silenced; mixed onto the PCM before the one AAC encode.
    No run (no segment asks for music): the film as it is, no .music.wav."""
    music = norm["music"]
    total = sum(r["d"] for r in rows)
    runs = mix.music_runs(rows)
    if not runs:
        return cat
    ln = work / "music_ln.wav"
    try:
        mix.loudnorm(music["file"], ln, LOUDNORM)
    except subprocess.CalledProcessError as e:
        die(f"music loudnorm failed for {music['file']}: {e}", 1)
    start = float(music.get("from") or 0)
    if duration(ln) - start < max(b - a for a, b, _ in runs):
        print("music shorter than a music run: looped")
    bed = mix.run_bed(ln, runs, total, start, work / "music_bed.wav")
    ramp = music.get("ramp", 0.35)
    # every voice item, pauses too: the music stays under while the source is up in a pause
    items = [s for row in rows for s in row.get("sents") or []]
    env = mix.music_envelope(items, total, music.get("under", -14), music.get("open", -3), ramp)
    env = env * mix.run_mask(runs, total, music.get("fadeIn", 1.0), music.get("fadeOut", 2))
    env = silence_stand_ins(env, rows, ramp)
    env_f = work / "music_env.f32"
    env_f.write_bytes(env.astype("float32").tobytes())
    out = work / "all_m.mov"
    ff(["-i", cat, "-ss", "0", "-i", bed,
        "-f", "f32le", "-ar", mix.ENV_HZ, "-ac", "1", "-i", env_f,
        "-filter_complex", mix.music_filter(total, 0, music_out="mw"),
        "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "pcm_s16le", "-t", f3(total), out,
        "-map", "[mw]", "-ac", "1", "-c:a", "pcm_s16le", "-t", f3(total), f"{stem}.music.wav"])
    return out


def silence_stand_ins(env, rows, ramp):
    """The music envelope at 0 over every stand-in slate (assemble --stand-in), with the envelope's own ramp as a
    smooth fade on both edges: a stand-in is a silent slate, music included."""
    spans = [(r["at"], r["at"] + r["d"]) for r in rows if r.get("standIn")]
    if not spans:
        return env
    import numpy as np  # mix.music_envelope needs it already
    t = np.arange(len(env)) / mix.ENV_HZ
    for a, b in spans:
        k = np.minimum(1.0, np.maximum(0.0, np.maximum(a - t, t - b)) / max(ramp, 1e-6))
        env = env * (k * k * (3 - 2 * k))
    return env


# ---- encode, sheet, transcript, srt

def budget_kbit(max_mb, total):
    return math.floor(max_mb * 1048576 * 8 * 0.96 / total / 1000 - 128)


def encode(cat, out, total, max_mb, draft, work):
    if draft:
        ff(["-i", cat, "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", out])
        return None
    vk = budget_kbit(max_mb, total)
    if vk < 100:
        die(f"budget too small for {total:.1f} s: {max_mb} MiB gives {vk} kbit/s of video")
    x264 = ["-c:v", "libx264", "-preset", "slow", "-b:v", f"{vk}k", "-maxrate", f"{4 * vk}k", "-bufsize", f"{8 * vk}k",
            "-profile:v", "high", "-pix_fmt", "yuv420p", "-passlogfile", work / "x264pass"]
    ff(["-i", cat, *x264, "-pass", "1", "-an", "-f", "mp4", os.devnull])
    ff(["-i", cat, *x264, "-pass", "2", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", out])
    return vk


def sheet(video, out, total, work, fps):
    """12 frames at (k+0.5)·total/12, clamped to the last frame: a seek past it gives no image, so a video of
    fewer than 12 frames repeats the ones it has. Picked by time, not by select's n, which restarts when the
    decoder changes format mid-file. JPEG is BT.601: the BT.709 pieces need the matrix named, or reds shift."""
    n = max(1, round(total * fps))
    frames = []
    for k in range(12):
        f = work / f"sheet_{k:02d}.jpg"
        idx = min(n - 1, int((k + 0.5) * n / 12))
        ff(["-i", video, "-vf", f"select=gte(t\\,{(idx - 0.5) / fps:.4f}),scale=480:-2:out_range=pc:out_color_matrix=bt601,format=yuvj420p", "-frames:v", "1", "-fps_mode", "passthrough", f])
        if not f.exists() or f.stat().st_size == 0:
            die(f"contact sheet: no frame {idx} in {video}", 1)
        frames.append(f)
    layout = "|".join(f"{'+'.join(['w0'] * (k % 4)) or 0}_{'+'.join(['h0'] * (k // 4)) or 0}" for k in range(12))
    ins = [x for f in frames for x in ("-i", f)]
    ff([*ins, "-filter_complex", "".join(f"[{k}:v]" for k in range(12)) + f"xstack=inputs=12:layout={layout}",
        "-q:v", "3", out])


def transcribe(out, rows, norm, work, stem):
    """Per segment, one file per run: a whole-file pass dropped the lines after a loud stretch."""
    lines, failed = [], []
    for r in rows:
        if not any(not s.get("pause") for s in r.get("sents") or []):
            continue
        w = work / f"said_{r['i']:03d}.wav"
        ff(["-ss", f3(r["at"]), "-t", f3(r["d"]), "-i", out, "-vn", "-ac", "1", "-ar", "16000", w])
        p = subprocess.run([sys.executable, str(SHARED / "transcribe.py"), "--language", norm.get("language", "en-US"),
                            str(w)], capture_output=True, text=True)
        if p.returncode:
            failed.append(f"segment {r['i']}: transcribe.py exit {p.returncode}: {(p.stderr or p.stdout).strip()[-400:]}")
            lines.append(f"[{mmss(r['at'])}] (transcription failed: exit {p.returncode})")
            continue
        text = p.stdout.strip().split(" | ", 1)[-1] if p.stdout.strip() else ""
        lines.append(f"[{mmss(r['at'])}] {text or '(nothing heard)'}")
    Path(f"{stem}.said.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for f in failed:
        print(f"error: {f}", file=sys.stderr)
    return not failed


def srt_time(t):
    ms = round(t * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def write_srt(rows, stem):
    said = [s for r in rows for s in r.get("sents") or [] if not s.get("pause") and s.get("text")]
    Path(f"{stem}.srt").write_text("".join(f"{n}\n{srt_time(s['a'])} --> {srt_time(s['b'])}\n{s['text']}\n\n"
                                           for n, s in enumerate(said, 1)), encoding="utf-8")


# ---- review manifest (<stem>.manifest.json: what video-review shows as lanes)

def local(name):
    """A relative path as the manifest keeps it; ./ in front of one that reads as absolute (~x, C:x)."""
    w = PureWindowsPath(name)
    return f"./{name}" if name.startswith("~") or w.drive or w.is_absolute() else name


def rel(path, folder):
    return local(Path(os.path.relpath(Path(path).resolve(), Path(folder).resolve())).as_posix())


def seg_id(seg, i):
    return seg.get("id") or f"seg-{i}"


def item(iid, a, b, text, ref, duration, **extra):
    """One manifest item, or None when its interval is empty at 3 decimals (nothing to see or comment on)."""
    a, b = round(max(0.0, a), 3), round(min(duration, b), 3)
    if b <= a:
        return None
    return {"id": iid, "a": a, "b": b, "text": text, **{k: v for k, v in extra.items() if v is not None}, "ref": ref}


def say_ref(raw_seg, prefix, k):
    """<prefix>.say[k] when say is a list in the file that holds the segment, <prefix>.say when it is one string;
    prefix is segments[i] in a storyboard's list, segment in an included segment file."""
    return f"{prefix}.say" if isinstance(raw_seg.get("say"), str) else f"{prefix}.say[{k}]"


def segment_items(norm, raw, rows, refs, duration):
    """The segments, narration, captions and source tracks, from the rows the pieces were built from.
    refs[i]: (the file that holds segment i, relative to the manifest; its path in that file)."""
    segs, said, caps, src = [], [], [], []
    for i, (seg, row) in enumerate(zip(norm["segments"], rows)):
        sid, at, end = seg_id(seg, i), row["at"], row["at"] + row["d"]
        sb_ref, prefix = refs[i]
        ref = {"file": sb_ref, "path": prefix}
        its, sents = items_of(seg), row.get("sents") or []
        first = next((it["text"] for it in its if it["kind"] == "say"), "")
        segs.append(item(sid, at, end, row.get("label") or f"{row['kind']}: {first}", ref, duration))
        for k, (it, s) in enumerate(zip(its, sents)):
            if it["kind"] == "say":
                said.append(item(f"{sid}.s{k}", s["a"], s["b"], it["text"],
                                 {"file": sb_ref, "path": say_ref(raw["segments"][i], prefix, k)}, duration,
                                 say=it["speak"] if it["speak"] != it["text"] else None,
                                 voice=eff(seg, norm, "voice"), parent=sid))
        drawn = [k for k, cap in enumerate(seg.get("caps") or []) if cap and k < len(sents)]
        for j, k in enumerate(drawn):  # the overlay interval of build_pieces(): until the next caption or the end
            b = sents[drawn[j + 1]]["a"] if j + 1 < len(drawn) else end
            caps.append(item(f"{sid}.c{k}", sents[k]["a"], b, seg["caps"][k]["text"],
                             {"file": sb_ref, "path": f"{prefix}.caps[{k}]"}, duration, parent=sid))
        if row["kind"] != "slide":
            for k, n in enumerate(row.get("notes") or []):
                caps.append(item(f"{sid}.n{k}", n["a"], n["b"], n["text"],
                                 {"file": sb_ref, "path": f"{prefix}.notes[{k}]"}, duration, parent=sid))
        if row.get("bed", "none") != "none":
            src.append(item(f"{sid}.src", at, end, row["bed"], ref, duration, parent=sid))
    return segs, said, caps, src


def manifest_inputs(norm, sb_path, folder):
    """The storyboard, plus every recording and scene file it uses."""
    out = [{"role": "storyboard", "path": rel(sb_path, folder)}]
    recs = []
    for seg in norm["segments"]:
        if seg["kind"] == "clip":
            recs.append(seg["clip"])
        elif seg["kind"] == "slide":
            m = storyboard.REC_AT.match(str(seg["slide"].get("img") or ""))
            if m and m.group(1) in norm["recs"]:
                recs.append(m.group(1))
    if norm.get("slideBed"):
        recs.append(norm["slideBed"]["clip"])
    for name in dict.fromkeys(recs):
        out.append({"role": "recording", "path": rel(norm["recs"][name], folder)})
    for html in dict.fromkeys(seg["scene"]["html"] for seg in norm["segments"] if seg["kind"] == "scene"):
        out.append({"role": "scene", "path": rel(html, folder)})
    return out


def manifest_doc(norm, raw, rows, stem, sb_path, size, fps, draft, argv=(), origins=None, commands=None):
    """The review manifest of this build; every path relative to the manifest's folder (the folder of stem).
    origins: storyboard.load_with_origins()'s, so a ref names the file that holds the segment (a list storyboard
    when None); commands: the rebuild commands, default the draft or build command of this run."""
    folder = Path(stem).parent
    duration = round(sum(r["d"] for r in rows), 3)
    sb_ref = rel(sb_path, folder)
    if origins:
        refs = [(rel(Path(sb_path).parent / o["file"], folder), o["path"]) for o in origins]
    else:
        refs = [(sb_ref, f"segments[{i}]") for i in range(len(norm["segments"]))]
    segs, said, caps, src = segment_items(norm, raw, rows, refs, duration)
    music = []
    if norm.get("music"):  # one item per run, music, music.2 …; ref = the run's first segment's music key
        m = norm["music"]
        start = float(m.get("from") or 0)
        text = Path(m["file"]).name + (f" from {start:g} s" if start else "")
        for k, (a, b, first) in enumerate(mix.music_runs(rows)):
            music.append(item("music" if k == 0 else f"music.{k + 1}", a, b, text,
                              {"file": refs[first][0], "path": f"{refs[first][1]}.music"}, duration))
        for seg, row in zip(segs, rows):  # the segment view plays the film's music slice under these
            if seg and row.get("music"):
                seg["music"] = True
    tracks = [("segments", "chapter", "Segments", segs), ("narration", "narration", "Narration", said),
              ("captions", "caption", "Captions", caps), ("music", "music", "Music", music),
              ("source", "source", "App sound", src)]
    stems = [("narration", ".voice.wav"), ("source", ".source.wav")] + ([("music", ".music.wav")] if any(music) else [])
    command = build_command("draft" if draft else "build", sb_path, argv)
    return {
        "format": "narrated-video-manifest", "version": 1, "skill": "pitch-video",
        "video": local(f"{Path(stem).name}.mp4"), "duration": duration, "width": size[0], "height": size[1], "fps": fps,
        "draft": draft, "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "inputs": manifest_inputs(norm, sb_path, folder),
        "rebuild": {"cwd": rel(Path(sb_path).parent, folder), "env": {}, "commands": commands or [command]},
        "tracks": [{"id": tid, "kind": kind, "label": label, "timing": "exact", "items": [x for x in its if x]}
                   for tid, kind, label, its in tracks if any(its)],
        "stems": [{"track": t, "path": local(f"{Path(stem).name}{ext}")} for t, ext in stems],
    }


def build_command(cmd, sb_path, argv=()):
    """One rebuild command line: build.py <cmd> <storyboard name> <argv>, run in the storyboard's folder."""
    name = Path(sb_path).name
    name = f"./{name}" if name.startswith("-") else name  # not an option to argparse
    return " ".join([*rebuild_python(), '"$S/build.py"', cmd, shlex.quote(name), *map(shlex.quote, argv)])


UV_CACHE_PART = re.compile(r"^(builds|archive|environments)-v\d+$")  # uv's cache dirs of `uv run --with` envs


def rebuild_python(executable=None):
    """The interpreter words of a rebuild command: the one that ran this build (the TTS and the mix need its
    packages, the skill's venv, $PY), unless it is a `uv run --with` env in uv's cache, which is gone after the
    run: then the uv form of the setup, with the packages this build had."""
    executable = executable or sys.executable
    if not any(UV_CACHE_PART.match(part) for part in Path(executable).parts):
        return [shlex.quote(executable)]
    extra = ["--with", shlex.quote("google-auth[requests]")] if module_found("google.auth") else []
    return ["uv", "run", "--no-project", "--with", "numpy", *extra, "python3"]  # not the project of the folder


def module_found(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):  # a parent package that is missing
        return False


def rebuild_args(a):
    """The build options of this run, so the manifest's rebuild command makes the same video."""
    out = ["--mb", f"{a.mb:g}"] if getattr(a, "mb", None) else []
    out += [f for f, on in (("--transcribe", getattr(a, "transcribe", False)), ("--srt", getattr(a, "srt", False)))
            if on]
    if a.gemini_transport:
        out += ["--gemini-transport", a.gemini_transport]
    if getattr(a, "no_stress", False):  # its keys differ: the rebuild must make the same takes
        out.append("--no-stress")
    return out


# ---- commands

def video_size(norm, draft):
    v = norm.get("video", {})
    w, h, fps = int(v.get("width", 1920)), int(v.get("height", 1080)), int(v.get("fps", 30))
    return ((draft_side(w), draft_side(h)) if draft else (w, h)), fps


def draft_side(v):
    """Half of each side, kept even: 1920×1080 → 960×540, 854×480 → 426×240."""
    return max(2, (v // 2) // 2 * 2)


def voice_stage(norm, base, a, work, has_audio=None):
    jobs, where = line_jobs(norm, transport_of(a.gemini_transport), stress_of(norm, base, a))
    tts_dir = base / "tts"
    synthesize(jobs, norm, tts_dir, a.gemini_transport)
    durations = durations_of(where, tts_dir)
    fps = video_size(norm, False)[1]
    rows = build_rows(norm, durations, fps, has_audio)
    model = norm.get("model", MODEL)
    for seg, r in zip(norm["segments"], rows):
        if items_of(seg):
            print(f"segment {r['i']}: {r['kind']} · voice {eff(seg, norm, 'voice')} · model {model} · "
                  f"{r['at']:.2f}+{r['d']:.2f} s")
    for i, (seg, r) in enumerate(zip(norm["segments"], rows)):
        msg = cap_message(seg, seg_id(seg, i), r, fps)
        if msg:  # voice, draft and build still build it; piece and assemble stop
            print(f"warning: {msg}")
    voices = {}
    for i, seg in enumerate(norm["segments"]):
        v = segment_voice(seg, i, where, tts_dir, eff(seg, norm, "gap"), work)
        if v:
            voices[i] = v
    return rows, voices


def finish_work(work, keep):
    if not keep:
        shutil.rmtree(work, ignore_errors=True)


@contextlib.contextmanager
def take_lock(path, what):
    """An exclusive fcntl lock on path for the command's life; a second holder stops with exit 2, it does not wait.
    The file stays on disk, empty: the lock dies with the process, and deleting the file would let two runs lock
    two different files of one name."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            die(f"another build.py {what}: wait for it to finish ({path} is locked)")
        yield


def work_lock(stem):
    """voice, draft and build share <stem>_work/ and remove it at the end, redo swaps takes under them. Per out
    stem: two storyboards with one out collide here, two with different outs do not."""
    return take_lock(Path(f"{stem}_work.lock"), f"writes {stem}.*")


def tts_lock(tts_dir):
    """Every command that writes takes holds tts/.lock too, taken after the stem lock: storyboards with different
    outs in one folder share tts/, and two runs that voice one key would overwrite each other's take."""
    return take_lock(tts_dir / ".lock", f"writes takes in {tts_dir}")


def cmd_voice(a, held):
    need("ffmpeg", "ffprobe")
    norm, base, stem = load_board(a.storyboard, media=False)
    held.enter_context(work_lock(stem))
    held.enter_context(tts_lock(base / "tts"))
    work = Path(f"{stem}_work")
    work.mkdir(parents=True, exist_ok=True)
    rows, voices = voice_stage(norm, base, a, work)
    ins, chains = [], []
    for k, (seg, r) in enumerate(zip(norm["segments"], rows)):
        Ds, pre = f3(r["d"]), eff(seg, norm, "pre")
        ins += ["-i", voices[k]] if k in voices else ["-f", "lavfi", "-t", Ds, "-i", "anullsrc=r=48000:cl=mono"]
        chains.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=mono,adelay={round(pre * 1000)}:all=1,"
                      f"apad,atrim=0:{Ds}[s{k}]")
    graph = ";".join(chains) + ";" + "".join(f"[s{k}]" for k in range(len(rows))) + f"concat=n={len(rows)}:v=0:a=1[o]"
    stale = Path(f"{stem}.manifest.json")
    if stale.exists():  # its voice stem and times no longer match: the next draft or build writes a new one
        stale.unlink()
        print(f"removed the stale {stale.name}")
    ff([*ins, "-filter_complex", graph, "-map", "[o]", "-ac", "1", "-c:a", "pcm_s16le", f"{stem}.voice.wav"])
    size, fps = video_size(norm, False)
    total = sum(r["d"] for r in rows)
    write_timeline(stem, norm, rows, fps, size, norm.get("maxMB", 24), True)
    write_md(stem, norm, rows, total)
    finish_work(work, a.keep)
    print(f"{stem}.voice.wav · {mmss(total)} ({total:.1f} s) · {len(rows)} segments\n{stem}.timeline.json · {stem}.md")


def cmd_build(a, draft, held):
    need("ffmpeg", "ffprobe")
    norm, base, stem, raw, origins = load_board_origins(a.storyboard, media=True)
    held.enter_context(work_lock(stem))
    held.enter_context(tts_lock(base / "tts"))
    size, fps = video_size(norm, draft)
    max_mb = a.mb if getattr(a, "mb", None) else norm.get("maxMB", 24)
    work = Path(f"{stem}_work")
    work.mkdir(parents=True, exist_ok=True)
    hits = resolve_finds(norm)
    rows, voices = voice_stage(norm, base, a, work, storyboard.rec_audio(norm))
    place_clips(norm, rows, hits)
    for seg, row in zip(norm["segments"], rows):
        if "clip" in seg:
            row["label"] = seg_label(seg, "clip")
    overlay_jobs(norm, base, work, video_size(norm, False)[0])
    render_scenes(norm, base, rows, size, fps)
    pieces = build_pieces(norm, rows, voices, work, size, fps, draft)
    finish_film(a, norm, rows, pieces, stem, size, fps, draft, max_mb, work,
                lambda: manifest_doc(norm, raw, rows, stem, Path(a.storyboard).resolve(), size, fps, draft,
                                     rebuild_args(a), origins))


def finish_film(a, norm, rows, pieces, stem, size, fps, draft, max_mb, work, make_doc):
    """build and assemble after the pieces: concat, music, the one encode, sheet, .md, .timeline.json, the said
    text and .srt when asked, the manifest (make_doc() gives it); exit 1 over the budget or on a failed check."""
    cat = concat_pieces(pieces, work, stem)
    if norm.get("music"):
        cat = add_music(norm, cat, rows, work, stem)
    total = sum(r["d"] for r in rows)
    write_timeline(stem, norm, rows, fps, size, max_mb, draft)
    out = Path(f"{stem}.mp4")
    vk = encode(cat, out, total, max_mb, draft, work)
    mb = out.stat().st_size / 1048576
    sheet(out, f"{stem}.sheet.jpg", total, work, fps)
    write_md(stem, norm, rows, total, mb)
    if getattr(a, "transcribe", False):
        heard = transcribe(out, rows, norm, work, stem)
    else:
        heard = True
    if getattr(a, "srt", False):
        write_srt(rows, stem)
    finish_work(work, a.keep)
    over = not draft and mb > max_mb
    manifest = Path(f"{stem}.manifest.json")
    if over or not heard:  # a failed build gets no manifest, so review.py record refuses it
        if manifest.exists():
            manifest.unlink()
            print(f"removed the stale {manifest.name}: this build failed")
    else:
        try:
            review_manifest.write(manifest, make_doc())
        except ValueError as e:  # the video is fine; only the review page cannot show it
            die(f"{out} is built, but its review manifest is not valid: {e}", 1)
    print(f"{out} · {mmss(total)} ({total:.1f} s) · {mb:.1f} MiB · video {'draft' if draft else f'{vk} kbit/s'} · "
          f"{len(rows)} segments")
    if over:
        print(f"OVER the budget: {mb:.1f} > {max_mb} MiB", file=sys.stderr)
        sys.exit(1)
    if not heard:
        print(f"transcription failed: {stem}.said.txt is incomplete", file=sys.stderr)
        sys.exit(1)


# ---- pieces per segment: piece, assemble, status

PICTURE_VERSION = 1  # raised by hand when a piece's picture changes for the same inputs
MIX_VERSION = 1  # raised by hand when a piece's sound changes for the same inputs
STAGES = ("take", "picture", "mix")
GEN_FILES = ("picture.mov", "piece.mov", "voice.wav", "source.wav")
PIC_ARGS = ("D", "size", "kind", "picture", "start", "overlays", "phone", "fit", "bg", "paper", "vfade", "draft")
MIX_ARGS = ("D", "kind", "picture", "start", "voice", "pre", "source", "source_start", "loop_source", "gain")
TTS_WAIT = "waiting for tts/.lock (another build.py writes takes)"


class Unchecked(Exception):
    """An input of a stage key cannot be read now (a missing recording): status prints the stage unchecked."""


class Hashes:
    """Content sha1 of input files, cached in <stem>_pieces/.sha1.json by (path, size, mtime): a speed-up, never
    part of a key. piece and assemble write the cache; status only reads it."""

    def __init__(self, stem, write):
        self.path = Path(f"{stem}_pieces") / ".sha1.json"
        self.write, self.dirty = write, False
        try:
            self.known = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.known = {}

    def of(self, path):
        p = Path(path)
        try:
            st = p.stat()
            tag = f"{p.resolve()}|{st.st_size}|{st.st_mtime_ns}"
            if tag not in self.known:
                self.known[tag] = file_sha1(p)
                self.dirty = True
        except OSError:
            raise Unchecked(f"{p.name} cannot be read") from None
        return self.known[tag]

    def save(self):
        if not (self.write and self.dirty):
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".sha1.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(self.known, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.path)


def key_of(inputs):
    return hashlib.sha1(json.dumps(inputs, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def cap_message(seg, name, row, fps):
    """The maxSecs message of a segment over its cap, on the measured frames; None when it fits or has none."""
    if seg.get("maxSecs") is None:
        return None
    return storyboard.over_cap(name, round(row["d"] * fps), seg["maxSecs"], fps)


def open_board(a, draft, network=True, write=True):
    """What piece, assemble and status share: the board, its ids, the take keys; stops on a segment without id.
    Media files are not checked here: each command reads only the segments it works on (a missing file there
    stops piece, makes assemble refuse that piece, and status print it unchecked).

    Stress: network=True (piece, assemble) stresses every Bulgarian line of the whole board, cache
    first, bg-stress on a miss, so the keys are final before piece --stale or a stand-in chooses; network=False
    (status, film_lint) reads the stress cache only, a miss is "pending"; write=False writes no cache entry."""
    need("ffmpeg", "ffprobe")
    norm, base, stem, data, origins = load_board_origins(a.storyboard, media=False)
    no_id = storyboard.missing_ids(data["segments"])
    if no_id:
        die("\n".join(no_id))
    size, fps = video_size(norm, draft)
    transport = transport_of(a.gemini_transport)
    stresser = stress_of(norm, base, a, network=network, write=write)
    jobs, where = line_jobs(norm, transport, stresser)
    return SimpleNamespace(norm=norm, base=base, stem=stem, data=data, origins=origins, size=size, fps=fps,
                           full=video_size(norm, False)[0], draft=draft, mode="draft" if draft else "final",
                           transport=transport, flag=a.gemini_transport, tts=base / "tts", jobs=jobs, where=where,
                           ids=[seg["id"] for seg in data["segments"]], sb=a.storyboard)


def index_of(bd, sid, flag):
    if sid not in bd.ids:
        die(f"{flag} {sid}: no such segment (ids: {', '.join(bd.ids)})")
    return bd.ids.index(sid)


def piece_dir(bd, sid, mode=None):
    """<stem>_pieces/<id>/<mode>/: the pointer piece.json and the generations; <mode>.lock next to it."""
    return Path(f"{bd.stem}_pieces") / sid / (mode or bd.mode)


def piece_lock(bd, sid):
    d = piece_dir(bd, sid)
    return take_lock(d.with_name(d.name + ".lock"), f"builds the {bd.mode} piece of {sid}")


@contextlib.contextmanager
def wait_lock(path, note):
    """Like take_lock, but waits for the other holder (piece on tts/.lock: its holders never wait themselves)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(note, flush=True)
            fcntl.flock(f, fcntl.LOCK_EX)
        yield


def read_pointer(d):
    try:
        doc = json.loads((d / "piece.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and doc.get("gen") and isinstance(doc.get("keys"), dict) else None


def read_lvl(gen_dir):
    """The measured source level of a generation (lvl.json in it), None when it has none."""
    try:
        return json.loads((gen_dir / "lvl.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def complete(gen_dir):
    return all((gen_dir / f).is_file() for f in GEN_FILES)


def split_ok(bd, key):
    """A oneTake take's split is there and of this very take (read_split would stop the whole run otherwise)."""
    try:
        doc = json.loads((bd.tts / f"{key}.split.json").read_text(encoding="utf-8"))
        return doc.get("sha1") == split_sha1(bd.tts / f"{key}.wav")
    except (OSError, ValueError, AttributeError):
        return False


def take_readable(path):
    """The take is a wav with a header and at least one sample: an empty or cut-off file is no take."""
    try:
        return wav_secs(path) > 0
    except (OSError, EOFError, wave.Error):
        return False


def missing_takes(bd, i):
    """The take keys of segment i without a usable take; a oneTake take without a split of this take counts as
    missing, so one segment's stale split never stops a command on another segment. An empty or unreadable wav
    counts as missing too, and so does the take of a line not stressed yet (pending: status, film_lint). piece
    (synthesize) and assemble (ensure_split under tts/.lock) write splits; status never does."""
    return sorted({key for (j, _k), key in bd.where.items() if j == i and (
        bd.jobs[key].get("stress") == "pending" or not (
            take_readable(bd.tts / f"{key}.wav") and (not bd.jobs[key].get("oneTake") or split_ok(bd, key))))})


def split_takes(bd, skip):
    """assemble: ensure_split for the oneTake takes of the segments not in skip whose take is there; [errors]."""
    keys = {key for (i, _k), key in bd.where.items() if i not in skip and bd.jobs[key].get("oneTake")
            and (bd.tts / f"{key}.wav").exists()}
    return [e for e in (ensure_split(bd.jobs[key], bd.tts) for key in sorted(keys)) if e]


def board_rows(bd, ready, only):
    """Rows of every segment, and the clip starts of the segments in only & ready. A segment whose takes are
    missing stands as a 1 s silent slate: only its own row is wrong then, and nothing reads it."""
    norm = dict(bd.norm, segments=[seg if i in ready else stand_in_segment(bd.ids[i], 1.0)
                                   for i, seg in enumerate(bd.norm["segments"])])
    have = {ik: key for ik, key in bd.where.items() if ik[0] in ready}
    rows = build_rows(norm, durations_of(have, bd.tts), bd.fps, storyboard.rec_audio(bd.norm))
    pick = ready & only
    sub = dict(bd.norm, segments=[seg if i in pick else {} for i, seg in enumerate(bd.norm["segments"])])
    place_clips(sub, rows, resolve_finds(sub))
    for i in pick:
        if "clip" in bd.norm["segments"][i]:
            rows[i]["label"] = seg_label(bd.norm["segments"][i], "clip")
    return rows


def uri_path(uri):
    return Path(urllib.request.url2pathname(urllib.parse.urlparse(uri).path))


def render_input(job, grabs, hashes, stem):
    """The canonical render input: the slides.cjs job without out, every file by its sha1, an html by its file and
    its folder (recursive), a recording still by the recording's sha1 and the time."""
    j = {k: v for k, v in job.items() if k != "out"}
    grabbed = {Path(jpg).resolve().as_uri(): (rec, at) for rec, at, jpg in grabs}
    if "img" in j:
        if j["img"] in grabbed:
            rec, at = grabbed[j["img"]]
            j["img"] = {"rec": hashes.of(rec), "at": at}
        else:
            j["img"] = hashes.of(uri_path(j["img"]))
    if "html" in j:
        html = Path(j["html"])
        j["html"] = {"file": hashes.of(html), "folder": tree_hash(html.parent, stem, hashes.of)}
    if isinstance(j.get("slide"), dict):  # the slide's own img/html are the paths hashed above
        j["slide"] = {k: v for k, v in j["slide"].items() if k not in ("img", "html")}
    return j


def segment_state(bd, i, row, hashes, work):
    """Segment i's stage inputs and keys, and make_piece's plan for it; raises Unchecked on an unreadable input.
    Keys chain: the picture inputs hold the take key, the mix inputs the picture key, so a change makes its own
    stage and every later one stale."""
    norm, seg = bd.norm, bd.norm["segments"][i]
    its = items_of(seg)
    takes = [{"item": k, "key": bd.where[(i, k)], "sha1": hashes.of(bd.tts / f"{bd.where[(i, k)]}.wav")}
             for k, it in enumerate(its) if it["kind"] == "say"]
    take_in = {"transport": bd.transport, "takes": takes}
    splits = {t["key"]: hashes.of(bd.tts / f"{t['key']}.split.json") for t in takes
              if (bd.tts / f"{t['key']}.split.json").exists()}
    if splits:  # oneTake: the sentence times come from the split file
        take_in["splits"] = splits
    kind = kind_of(seg)
    if kind == "clip":
        source = {"clip": hashes.of(norm["recs"][seg["clip"]]), "from": float(seg.get("_from", seg.get("from") or 0))}
    elif kind == "still":
        source = {"still": hashes.of(seg["still"]["file"])}
    elif kind == "scene":
        sc = seg["scene"]
        html = Path(sc["html"])
        source = {"html": hashes.of(html), "folder": tree_hash(html.parent, bd.stem, hashes.of),
                  "query": sc.get("query", ""), "start": sc.get("start", 0)}
    jobs, grabs = segment_jobs(norm, bd.base, work, i, seg)
    if kind == "slide":
        source = render_input(jobs[0], grabs, hashes, bd.stem)
    bed = norm.get("slideBed")
    if bed and kind != "clip":
        hashes.of(norm["recs"][bed["clip"]])
    kw, duck, warn = piece_plan(norm, seg, row, i, bd.size, bd.draft)
    N, _ = frames_of(row["d"], bd.fps)
    by_out = {j["out"]: j for j in jobs}
    keys = {"take": key_of(take_in)}
    pic_in = {"version": PICTURE_VERSION, "take": keys["take"], "kind": kind, "mode": bd.mode, "frames": N,
              "fps": bd.fps, "size": list(bd.size), "render": list(bd.full), "source": source,
              "frame": seg.get("frame", "auto"),
              "fit": kw.get("fit"), "bg": kw.get("bg"), "paper": kw["paper"], "vfade": kw["vfade"],
              "overlays": [{"render": render_input(by_out[str(png)], grabs, hashes, bd.stem), "a": round(a, 4),
                            "b": round(b, 4), "fade": fade} for png, a, b, fade in kw["overlays"]],
              "theme": norm.get("theme", {})}
    keys["picture"] = key_of(pic_in)
    sha = {t["item"]: t["sha1"] for t in takes}
    src = None
    if kw.get("source") == "own":
        src = {"own": source["clip"], "from": source["from"]}
    elif kw.get("source"):
        src = {"bed": hashes.of(kw["source"]), "start": round(kw["source_start"], 4), "looped": kw["loop_source"]}
    mix_in = {"version": MIX_VERSION, "picture": keys["picture"], "frames": N, "fps": bd.fps,
              "voice": [{"say": bd.where[(i, k)], "sha1": sha[k]} if it["kind"] == "say" else {"pause": it["secs"]}
                        for k, it in enumerate(its)],
              "gap": eff(seg, norm, "gap"), "pre": kw["pre"], "source": src,
              "duck": eff(seg, norm, "duck"), "open": eff(seg, norm, "open")}
    keys["mix"] = key_of(mix_in)
    return {"inputs": {"take": take_in, "picture": pic_in, "mix": mix_in}, "keys": keys, "takes": takes,
            "frames": N, "kw": kw, "duck": duck, "warn": warn}


def short(v):
    if isinstance(v, str) and re.fullmatch(r"[0-9a-f]{16,40}", v):
        return v[:4] + "…"
    if isinstance(v, float):
        return f"{v:g}"
    if v is None:
        return "none"
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)


def why(old, new):
    """The readable stale reasons: the inputs that differ, field by field."""
    out = []
    for k in list(new) + [k for k in old if k not in new]:
        o, n = old.get(k), new.get(k)
        if o == n:
            continue
        if k in STAGES:  # the chained key of the stage before
            out.append(f"{k} changed")
        elif k == "takes" and isinstance(o, list) and isinstance(n, list):
            before = {t["item"]: t for t in o}
            for t in n:
                p = before.pop(t["item"], None)
                if p is None:
                    out.append(f"say[{t['item']}] new")
                elif p["key"] != t["key"]:
                    out.append(f"say[{t['item']}] {short(p['key'])} → {short(t['key'])}")
                elif p["sha1"] != t["sha1"]:
                    out.append(f"say[{t['item']}] another take")
            out += [f"say[{k2}] removed" for k2 in sorted(before)]
        elif isinstance(o, dict) and isinstance(n, dict):
            out += why(o, n)
        elif isinstance(o, (dict, list)) or isinstance(n, (dict, list)):
            out.append(f"{k} changed")
        else:
            out.append(f"{k} {short(o)} → {short(n)}")
    return out


def compare(pointer, st):
    """{stage: [reasons]} of the stages whose key differs from the piece's."""
    out = {}
    for stage in STAGES:
        if (pointer.get("keys") or {}).get(stage) != st["keys"][stage]:
            old = (pointer.get("inputs") or {}).get(stage) or {}
            out[stage] = why(old, st["inputs"][stage]) or ["changed"]
    return out


def survey(bd, hashes, only=None):
    """Per segment: its takes, row, stage keys, piece pointer and state. Writes nothing (status, piece --stale,
    assemble); a segment whose inputs cannot be read is unchecked, never a stop."""
    n = len(bd.ids)
    only = set(range(n)) if only is None else set(only)
    missing = {i: missing_takes(bd, i) for i in range(n)}
    ready = {i for i in range(n) if not missing[i]}
    logs = set()
    for i, seg in enumerate(bd.norm["segments"]):  # resolve_finds stops on a missing probe log: leave those out
        if "clip" in seg and seg.get("find"):
            if Path(bd.norm["recs"][seg["clip"]]).with_suffix(".json").is_file():
                logs.add(i)
        else:
            logs.add(i)
    rows = board_rows(bd, ready, only & logs)
    work = Path(f"{bd.stem}_work")  # job output names only: nothing is rendered here
    out = []
    for i in range(n):
        sid = bd.ids[i]
        pointer = read_pointer(piece_dir(bd, sid))
        s = {"i": i, "id": sid, "missing": missing[i], "row": rows[i] if i in ready else None, "state": None,
             "unchecked": None, "pointer": pointer, "stale": {}}
        if i not in only:
            continue
        if missing[i]:
            s["stale"] = {"take": [f"{len(missing[i])} take(s) missing"]}
            if any(bd.jobs[key].get("stress") == "pending" for key in missing[i]):  # status, film_lint: cache only
                s["stale"]["take"].append(f"stress pending (run build.py piece --seg {sid})")
        elif i not in logs:
            s["unchecked"] = f"probe log of {bd.norm['segments'][i]['clip']} missing"
        else:
            try:
                s["state"] = segment_state(bd, i, rows[i], hashes, work)
            except Unchecked as e:
                s["unchecked"] = str(e)
        if s["state"] and pointer:
            s["stale"] = compare(pointer, s["state"])
            if not s["stale"] and not complete(piece_dir(bd, sid) / pointer["gen"]):
                s["stale"] = {"mix": [f"generation {pointer['gen']} incomplete"]}
        if s["unchecked"]:
            s["stale"] = {stage: [f"unchecked: {s['unchecked']}"] for stage in STAGES}
        s["piece"] = "missing" if not pointer else ("stale" if s["stale"] else "fresh")
        out.append(s)
    return out


def link_or_copy(src, dst):
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)


def free_gen(d, gen):
    """gen when <gen>/ is free, else the first free <gen>.<n> (n = 2, 3, …): a generation is never replaced."""
    if not (d / gen).exists():
        return gen
    n = 2
    while (d / f"{gen}.{n}").exists():
        n += 1
    return f"{gen}.{n}"


def write_pointer(d, doc):
    tmp = d / f"piece.json.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, d / "piece.json")  # last: a reader sees the old generation or the whole new one


def stage_word(stage, old, stale, built, force):
    if not built:
        return "fresh" if old and stage not in stale else "reused"
    if force:
        return "rebuilt (--force)"
    if not old:
        return "built"
    return f"rebuilt ({', '.join(stale[stage])})" if stage in stale else "rebuilt"


def build_piece(bd, i, row, st, voice, work, force, new_takes):
    """One piece: reuses what is fresh, builds the stages that are not into a new generation, points at it."""
    seg, sid = bd.norm["segments"][i], bd.ids[i]
    d = piece_dir(bd, sid)
    d.mkdir(parents=True, exist_ok=True)
    old = read_pointer(d)
    keys, N = st["keys"], st["frames"]
    stale = compare(old, st) if old else {}
    took = "new" if new_takes else ("fresh" if old and "take" not in stale else ("ok" if not old else
                                                                                 f"changed ({', '.join(stale['take'])})"))
    gen = hashlib.sha1((keys["picture"] + keys["mix"]).encode()).hexdigest()[:16]
    lvl = old.get("lvl") if old else None
    if old and not stale and not force and complete(d / old["gen"]):
        gen, pic, mixed = old["gen"], "fresh", "fresh"
    elif not force and complete(d / gen):  # built before under these keys: point at it again
        pic = mixed = "reused"
        lvl = read_lvl(d / gen)
    else:
        tmp = d / f"{gen}.tmp-{os.getpid()}"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        try:
            reuse = (old and not force and old["keys"].get("picture") == keys["picture"]
                     and (d / old["gen"] / "picture.mov").is_file())
            kw = dict(st["kw"], voice=voice)
            if reuse:
                link_or_copy(d / old["gen"] / "picture.mov", tmp / "picture.mov")
            else:
                overlay_jobs(bd.norm, bd.base, work, bd.full, only={i})
                render_scenes(bd.norm, bd.base, [row if j == i else None for j in range(len(bd.ids))], bd.size,
                              bd.fps, only={i})
                if kind_of(seg) == "scene":
                    kw["picture"] = seg["_scene"]
                make_picture(tmp / "picture.mov", fps=bd.fps, **{k: kw[k] for k in PIC_ARGS if k in kw})
            for w in st["warn"]:
                print(w)
            if st["duck"]:
                kw["gain"] = ducking(st["duck"][0], st["duck"][1], row["d"], seg, bd.norm, row)
                lvl = row["lvl"]
            else:
                lvl = None
            make_mix(tmp, tmp / "picture.mov", fps=bd.fps, **{k: kw[k] for k in MIX_ARGS if k in kw})
            check_piece(sid, tmp / "piece.mov")
            (tmp / "lvl.json").write_text(json.dumps(lvl) + "\n", encoding="utf-8")  # read back on reuse
            gen = free_gen(d, gen)
            os.rename(tmp, d / gen)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        pic = stage_word("picture", old, stale, not reuse, force)
        mixed = stage_word("mix", old, stale, True, force)
    write_pointer(d, {"format": "pitch-video-piece", "version": 1, "id": sid, "mode": bd.mode, "gen": gen,
                      "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "frames": N,
                      "fps": bd.fps, "size": list(bd.size), "transport": bd.transport, "keys": keys,
                      "takes": st["takes"], "inputs": st["inputs"], "lvl": lvl})
    print(f"{sid}: take {took} · picture {pic} · mix {mixed} · {N} frames · {d / gen / 'piece.mov'}")


def cmd_piece(a, held):
    bd = open_board(a, a.draft)
    if a.stale:
        with contextlib.redirect_stdout(io.StringIO()):  # the survey's clip lines come again below
            found = survey(bd, Hashes(bd.stem, write=False))
        over = [m for s in found if s["row"] is not None
                and (m := cap_message(bd.norm["segments"][s["i"]], s["id"], s["row"], bd.fps))]
        if over:  # a fresh piece over a lowered cap is not fine either
            die("\n".join(f"error: {m}" for m in over), 1)
        targets = sorted(s["i"] for s in found if s["piece"] != "fresh")
        if not targets:
            print(f"every {bd.mode} piece is fresh")
            return
    else:
        targets = sorted({index_of(bd, sid, "--seg") for sid in a.seg})
    for sid in sorted(bd.ids[i] for i in targets):
        held.enter_context(piece_lock(bd, sid))
    hashes = Hashes(bd.stem, write=True)
    works = {}
    for i in targets:
        w = piece_dir(bd, bd.ids[i]).with_name(f"{bd.mode}.work-{os.getpid()}")
        shutil.rmtree(w, ignore_errors=True)
        w.mkdir(parents=True)
        held.callback(shutil.rmtree, w, True)
        works[i] = w
    # tts/.lock from the take check through reading the takes, released before the picture work
    with wait_lock(bd.tts / ".lock", TTS_WAIT):
        todo = {key: bd.jobs[key] for (i, _k), key in bd.where.items() if i in targets}
        new = {key for key in todo if not (bd.tts / f"{key}.wav").exists()}
        synthesize(todo, bd.norm, bd.tts, bd.flag)
        ready = {i for i in range(len(bd.ids)) if not missing_takes(bd, i)}
        rows = board_rows(bd, ready, set(targets))
        over = {i: m for i in targets if (m := cap_message(bd.norm["segments"][i], bd.ids[i], rows[i], bd.fps))}
        for m in over.values():  # an over target is not built; the others are, and the run ends 1 after them
            print(f"error: {m}", file=sys.stderr)
        targets = [i for i in targets if i not in over]
        states, voices = {}, {}
        for i in targets:
            seg = bd.norm["segments"][i]
            try:
                states[i] = segment_state(bd, i, rows[i], hashes, works[i])
            except Unchecked as e:
                die(f"segment {bd.ids[i]}: {e}")
            voices[i] = segment_voice(seg, i, bd.where, bd.tts, eff(seg, bd.norm, "gap"), works[i])
    hashes.save()
    for i in targets:
        fresh_takes = {bd.where[ik] for ik in bd.where if ik[0] == i} & new
        build_piece(bd, i, rows[i], states[i], voices[i], works[i], a.force, fresh_takes)
    if over:
        sys.exit(1)


def stand_in_secs(bd, i):
    """The stand-in length of segment i, the first that is there: its secs; the length of its current takes, the
    row that status shows (board_rows); the length of its earlier piece (this mode, then the other). Else a stop."""
    seg, sid = bd.norm["segments"][i], bd.ids[i]
    if seg.get("secs"):
        return float(seg["secs"])
    if any(j == i for j, _k in bd.where) and not missing_takes(bd, i):
        ready = {j for j in range(len(bd.ids)) if not missing_takes(bd, j)}
        return board_rows(bd, ready, set())[i]["d"]
    for mode in (bd.mode, "final" if bd.draft else "draft"):
        p = read_pointer(piece_dir(bd, sid, mode))
        if p and p.get("frames"):
            return p["frames"] / bd.fps
    die(f"stand-in {sid}: no length (no secs, no take, no earlier piece)")


def stand_in_segment(sid, secs):
    """A silent slate in the board's place: a title slide of the id, no voice, exactly the stand-in length."""
    return {"id": sid, "kind": "slide", "slide": {"layout": "title", "title": sid, "sub": "stand-in"},
            "say": [], "caps": [], "notes": [], "secs": secs, "vfade": 0}


def piece_fields(bd, doc, stand, folder):
    """The manifest fields of assemble: the tts folder, and a piece object on each item of the segments track."""
    doc["tts"] = rel(bd.tts, folder)
    said = {x["id"] for t in doc["tracks"] if t["id"] == "narration" for x in t["items"]}
    for t in doc["tracks"]:
        if t["id"] != "segments":
            continue
        for x in t["items"]:
            sid = x["id"]
            if bd.ids.index(sid) in stand:
                x["piece"] = {"mode": bd.mode, "standIn": True}
                continue
            d = piece_dir(bd, sid)
            p = read_pointer(d)
            g = d / p["gen"]
            x["piece"] = {"mode": bd.mode, "gen": p["gen"], "path": rel(g / "piece.mov", folder),
                          "stems": {"narration": rel(g / "voice.wav", folder), "source": rel(g / "source.wav", folder)},
                          "keys": p["keys"],
                          "takes": [{"item": f"{sid}.s{tk['item']}", "key": tk["key"], "sha1": tk["sha1"]}
                                    for tk in p["takes"] if f"{sid}.s{tk['item']}" in said],
                          "standIn": False}
    return doc


def cmd_assemble(a, held):
    bd = open_board(a, a.draft)
    held.enter_context(work_lock(bd.stem))
    held.enter_context(tts_lock(bd.tts))
    for sid in sorted(bd.ids):
        held.enter_context(piece_lock(bd, sid))
    stand = set()
    for sid in a.stand_in or []:
        i = index_of(bd, sid, "--stand-in")
        if i in stand:
            die(f"--stand-in {sid}: given twice")
        stand.add(i)
    secs = {i: stand_in_secs(bd, i) for i in sorted(stand)}
    music = bd.norm.get("music")
    if music and not Path(music["file"]).is_file():
        die(f"music: {music['file']} is missing")
    lines = split_takes(bd, stand)
    hashes = Hashes(bd.stem, write=True)
    # a stand-in is the way past a segment that cannot be built now: none of its inputs (find, keys, media) is read
    found = survey(bd, hashes, only=set(range(len(bd.ids))) - stand)
    hashes.save()
    for s in found:
        if s["piece"] == "missing":
            draft = " --draft" if a.draft else ""  # a draft board is built with a draft piece: the final one is another piece
            lines.append(f"piece {s['id']} missing: run build.py piece {bd.sb}{draft} --seg {s['id']}")
        elif s["piece"] == "stale":
            lines.append(f"piece {s['id']} stale: " + "; ".join(f"{st}: {', '.join(r)}" for st, r in s["stale"].items()))
        elif s["row"] is not None and (m := cap_message(bd.norm["segments"][s["i"]], s["id"], s["row"], bd.fps)):
            lines.append(f"error: {m}")
    if lines:
        print("\n".join(lines), file=sys.stderr)
        die(f"assemble stopped: {len(lines)} of {len(bd.ids)} pieces not fresh; build them or pass --stand-in <id>", 1)
    norm = dict(bd.norm, segments=[stand_in_segment(bd.ids[i], secs[i]) if i in stand else seg
                                   for i, seg in enumerate(bd.norm["segments"])])
    have = {ik: key for ik, key in bd.where.items() if ik[0] not in stand}
    rows = build_rows(norm, durations_of(have, bd.tts), bd.fps, storyboard.rec_audio(norm))
    for i, seg in enumerate(norm["segments"]):
        if "clip" in seg and i not in stand:
            rows[i]["label"] = seg_label(seg, "clip")
        if i in stand:  # a silent slate: no slideBed under it in the timeline or manifest, no music (add_music)
            rows[i]["bed"] = "none"
            rows[i]["standIn"] = True
            rows[i]["music"] = bool(bd.norm["segments"][i].get("music"))  # it keeps its run, muted over it
    max_mb = a.mb if a.mb else norm.get("maxMB", 24)
    work = Path(f"{bd.stem}_work")
    work.mkdir(parents=True, exist_ok=True)
    slates = []
    for i in sorted(stand):
        seg = norm["segments"][i]
        seg["_png"] = work / f"standin_{i}.png"
        slates.append({"kind": "slide", "out": str(seg["_png"]), "slide": seg["slide"]})
        has = read_pointer(piece_dir(bd, bd.ids[i]))  # its piece.json only: present or missing, never its state
        print(f"stand-in: {bd.ids[i]} ({'exists' if has else 'missing'})")
    run_slides(norm, work, bd.full, slates)
    pieces = []
    for i, (seg, row) in enumerate(zip(norm["segments"], rows)):
        if i in stand:
            out, vo, src = make_piece(work / f"standin_{i:03d}.mov", D=row["d"], fps=bd.fps, size=bd.size,
                                      kind="slide", picture=seg["_png"], draft=bd.draft,
                                      paper=norm.get("theme", {}).get("paper", "#faf8f3"))
            pieces.append((out, vo, src))
            continue
        p = read_pointer(piece_dir(bd, bd.ids[i]))
        g = piece_dir(bd, bd.ids[i]) / p["gen"]
        if p.get("frames") != round(row["d"] * bd.fps):
            die(f"piece {bd.ids[i]}: {p.get('frames')} frames, the timeline has {round(row['d'] * bd.fps)}", 1)
        row["lvl"] = p.get("lvl")
        pieces.append((g / "piece.mov", g / "voice.wav", g / "source.wav"))
    sb_path = Path(a.storyboard).resolve()
    t = ["--gemini-transport", a.gemini_transport] if a.gemini_transport else []
    dr = ["--draft"] if a.draft else []
    ns = ["--no-stress"] if getattr(a, "no_stress", False) else []  # the piece keys must match the assemble's
    commands = [build_command("piece", sb_path, ["--stale", *dr, *t, *ns]),
                build_command("assemble", sb_path, [*dr, *rebuild_args(a)])]
    finish_film(a, norm, rows, pieces, bd.stem, bd.size, bd.fps, bd.draft, max_mb, work,
                lambda: piece_fields(bd, manifest_doc(norm, bd.data, rows, bd.stem, sb_path, bd.size, bd.fps,
                                                      bd.draft, origins=bd.origins, commands=commands),
                                     stand, bd.stem.parent))


def read_accepted(stem):
    try:
        doc = json.loads(Path(f"{stem}.review.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    acc = doc.get("accepted") if isinstance(doc, dict) else None
    return acc if isinstance(acc, dict) else {}


def status_line(s, seg, fps, acc):
    row = s["row"]
    secs = f"{row['d']:.2f} s" if row else "-- s"
    if seg.get("maxSecs") is not None:
        secs += f" / max {seg['maxSecs']:g}" + (" OVER" if row and cap_message(seg, s["id"], row, fps) else "")
    take = "take ok" if not s["missing"] else f"take missing {len(s['missing'])}"
    pending = [r for r in s["stale"].get("take", []) if r.startswith("stress pending")]
    if pending:  # status reads the stress cache only: say why the take is missing
        take = f"take: {pending[0]}"
    parts = [f"{s['i']:02d} {s['id']}", secs, take]
    for stage in ("picture", "mix"):
        if s["unchecked"]:
            parts.append(f"{stage} unchecked ({s['unchecked']})")
        elif not s["pointer"]:
            parts.append(f"{stage} missing")
        elif stage in s["stale"]:
            parts.append(f"{stage} stale ({', '.join(s['stale'][stage])})")
        elif "take" in s["stale"]:
            parts.append(f"{stage} stale (take changed)")
        else:
            parts.append(f"{stage} fresh")
    if acc:
        parts.append(f"accepted v{acc['version']}" + ("" if acc["same"] else " (changed)"))
    return "  ".join(parts)


def cmd_status(a):
    with contextlib.redirect_stdout(sys.stderr if a.json else sys.stdout):  # --json: stdout holds the JSON only
        bd = open_board(a, a.draft, network=False, write=False)
        found = survey(bd, Hashes(bd.stem, write=False))
    accepted = read_accepted(bd.stem)
    out = []
    for s in found:
        seg = bd.norm["segments"][s["i"]]
        keys = s["state"]["keys"] if s["state"] else {stage: None for stage in STAGES}
        acc = accepted.get(s["id"])
        if isinstance(acc, dict):
            acc = {"version": acc.get("version"), "same": acc.get("keys") == keys}
        else:
            acc = None
        frames = round(s["row"]["d"] * bd.fps) if s["row"] else None
        out.append({"id": s["id"], "i": s["i"], "frames": frames,
                    "secs": round(frames / bd.fps, 3) if frames is not None else None, "maxSecs": seg.get("maxSecs"),
                    "takes": {"missing": s["missing"]}, "piece": s["piece"], "stale": s["stale"], "keys": keys,
                    "accepted": acc})
        if not a.json:
            print(status_line(s, seg, bd.fps, acc))
    if a.json:
        print(json.dumps({"storyboard": str(Path(a.storyboard).resolve()), "mode": bd.mode, "segments": out},
                         ensure_ascii=False, indent=1))


def part_kind_text(seg, sid):
    """(kind, text) of a segment row on the review page: the segment's kind and what the narrator says in it."""
    kind = next((k for k in ("clip", "scene", "still", "slide") if k in seg), "slide")
    said = " ".join(it["text"] for it in items_of(seg) if it["kind"] == "say")
    return kind, said or f"{sid} · {kind}"


def cmd_parts(a):
    """Writes <video stem>.parts.json: the CURRENT piece of every segment in the board's order, back to back, for
    video-review's "Disk" view. No film is joined and no version is recorded; after a new piece, run it again."""
    with contextlib.redirect_stdout(sys.stderr):  # (open_board and survey may print; the last line is ours)
        bd = open_board(a, a.draft, network=False, write=False)
        found = survey(bd, Hashes(bd.stem, write=False))
    video = Path(a.video).resolve() if a.video else Path(f"{bd.stem}.mp4").resolve()
    if video.suffix.lower() not in (".mp4", ".webm", ".mov", ".m4v"):
        die(f"--video {a.video}: expected the review video (.mp4, .webm, .mov or .m4v)")
    out, folder = video.with_suffix(".parts.json"), video.parent
    segs, t, notes = [], 0.0, []
    for s in found:
        sid, seg = s["id"], bd.norm["segments"][s["i"]]
        d = piece_dir(bd, sid)
        p = s["pointer"]
        g = d / p["gen"] if p and p.get("gen") else None
        if g is not None and p.get("frames") and (g / "piece.mov").is_file():
            secs = p["frames"] / (p.get("fps") or bd.fps)  # (the piece's own rate: a stale piece may predate an fps change)
            piece = {"mode": bd.mode, "gen": p["gen"], "path": rel(g / "piece.mov", folder),
                     "stems": {"narration": rel(g / "voice.wav", folder), "source": rel(g / "source.wav", folder)},
                     "keys": p.get("keys"),
                     "takes": [{"item": f"{sid}.s{tk['item']}", "key": tk["key"], "sha1": tk["sha1"]}
                               for tk in p.get("takes") or []],
                     "standIn": False}
            if s["piece"] == "stale":
                notes.append(f"part {sid}: the piece on disk is stale (" +
                             "; ".join(f"{st}: {', '.join(r)}" for st, r in s["stale"].items()) + "); it is listed as it is")
        else:
            try:  # assemble's stand-in length: secs, the current takes, an earlier piece
                with contextlib.redirect_stderr(io.StringIO()):
                    secs = stand_in_secs(bd, s["i"])
                why = ""
            except SystemExit:
                secs, why = 0.0, " (no secs, no take, no earlier piece: give it secs)"
            piece = {"mode": bd.mode, "standIn": True}
            notes.append(f"part {sid}: no {bd.mode} piece; listed as a stand-in of {secs:g} s{why} "
                         f"(build it: build.py piece {bd.sb}{' --draft' if a.draft else ''} --seg {sid})")
        kind, text = part_kind_text(seg, sid)
        segs.append({"id": sid, "a": round(t, 3), "b": round(t + secs, 3), "text": text, "kind": kind, "piece": piece})
        t += secs
    outside = sorted({x["id"] for x in segs for path in [x["piece"].get("path"), *(x["piece"].get("stems") or {}).values()]
                      if path and (path.startswith("../") or Path(path).is_absolute())})
    if outside:  # the review server serves /media/ from the review video's folder only: such a part would not play
        die(f"parts: the pieces of {', '.join(outside)} lie outside {folder}, which the review page cannot read; "
            f"put the review video next to {bd.stem.name}_pieces/ (or in a folder above it)")
    doc = {"format": "narrated-video-parts", "version": 1,
           "made": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "total": round(t, 3), "segments": segs}
    tmp = out.with_name(f".{out.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, out)  # (the page may read it at any time: never half a file)
    for n in notes:
        print(n)
    stand = sum(1 for x in segs if x["piece"]["standIn"])
    print(f"{out} · {len(segs)} parts · {t:.2f} s · {stand} stand-in(s) · {bd.mode} pieces")


def find_items(data, part=None, at=None):
    """[(segment, item, text)] of the sentence items that match --say or --at, in storyboard order."""
    hits = []
    for i, seg in enumerate(data.get("segments", [])):
        say = seg.get("say")
        items = say if isinstance(say, list) else ([say] if say else [])
        for k, it in enumerate(items):
            text = it if isinstance(it, str) else (it.get("text") if isinstance(it, dict) else None)
            if text is None:
                continue
            if (at is not None and at == (i, k)) or (part is not None and part in text):
                hits.append((i, k, text))
    return hits


def claim_prev(tts_dir, key):
    """Creates the first free <key>.prev.wav, .prev.2.wav, .prev.3.wav …: an earlier take is never overwritten.
    Exclusive create, so two redo on one shared tts/ (other boards hold other locks) never get the same name."""
    n = 1
    while True:
        prev = tts_dir / (f"{key}.prev.wav" if n == 1 else f"{key}.prev.{n}.wav")
        try:
            open(prev, "xb").close()
            return prev
        except FileExistsError:
            n += 1


def write_fix(base, origins, hits, fix):
    """{text, tts} into the file that holds each sentence: an included segment's own file, or the storyboard's
    list; each file keeps its indent, and the storyboard's include and order stay as they are."""
    files = {}
    for i, k, text in hits:
        files.setdefault(origins[i]["file"], []).append((origins[i]["path"], k, text))
    for name, edits in files.items():
        f = base / name
        raw = f.read_text(encoding="utf-8")
        doc = json.loads(raw)
        for where, k, text in edits:
            m = re.fullmatch(r"segments\[(\d+)\]", where)
            seg = doc["segments"][int(m.group(1))] if m else doc
            if not isinstance(seg["say"], list):
                seg["say"] = [seg["say"]]
            seg["say"][k] = {"text": text, "tts": fix}
        m = re.search(r"\n([ \t]+)\"", raw)
        indent = m.group(1) if m else 1
        f.write_text(json.dumps(doc, ensure_ascii=False, indent=indent) + "\n", encoding="utf-8")
        print(f"\"tts\" written next to {len(edits)} sentence(s) in {f.name}")


def cmd_redo(a, held):
    path = Path(a.storyboard).resolve()
    try:
        data, origins = storyboard.load_with_origins(str(path))
    except ValueError as e:
        die("\n".join(f"error: {x}" for x in str(e).splitlines()))
    base = path.parent
    at = None
    if a.at:
        m = re.match(r"^(\d+):(\d+)$", a.at)
        if not m:
            die("--at takes <segment>:<item>, e.g. --at 3:1")
        at = (int(m.group(1)), int(m.group(2)))
    hits = find_items(data, a.say, at)
    if not hits:
        die(f"no sentence matches {a.say!r}" if a.say else f"--at {a.at}: no sentence item there")
    voice_top = data.get("voice") or "Charon"
    if len(hits) > 1 and not a.all:
        listing = "\n".join(f"  --at {i}:{k}  {data['segments'][i].get('voice') or voice_top}  {t}" for i, k, t in hits)
        die(f"{len(hits)} sentences match; pick one with --at, or pass --all:\n{listing}")
    # the keys of the takes in use now: with --fix the new text has another key, and the old take is the one kept
    errors, _ = storyboard.validate(data, base, media=False)
    if errors:
        die("\n".join(f"error: {e}" for e in storyboard.locate(errors, origins)))
    old_norm = storyboard.normalize(copy.deepcopy(data), path)
    # a build running now would find <key>.wav gone and voice it itself: redo stops like a second build
    held.enter_context(work_lock(stem_of(old_norm, base)))
    held.enter_context(tts_lock(base / "tts"))
    stresser = stress_of(old_norm, base, a)  # online: the old keys are of stressed text too, mostly cache hits
    _, old_where = line_jobs(old_norm, transport_of(a.gemini_transport), stresser)
    old_keys = {old_where[(i, k)] for i, k, _ in hits}
    if a.fix:
        for i, k, text in hits:
            seg = data["segments"][i]
            if not isinstance(seg["say"], list):
                seg["say"] = [seg["say"]]
            seg["say"][k] = {"text": text, "tts": a.fix}
        write_fix(base, origins, hits, a.fix)
    errors, _ = storyboard.validate(data, base, media=False)
    if errors:
        die("\n".join(f"error: {e}" for e in storyboard.locate(errors, origins)))
    norm = storyboard.normalize(data, path)
    jobs, where = line_jobs(norm, transport_of(a.gemini_transport), stresser)
    keys = sorted({where[(i, k)] for i, k, _ in hits})
    for i in sorted({i for i, _, _ in hits if norm["segments"][i].get("oneTake")}):
        seg = norm["segments"][i]
        n = sum(1 for it in items_of(seg) if it["kind"] == "say")
        print(f"segment {seg_id(seg, i)} is oneTake: redo voices the whole segment ({n} sentences) in one request")
    tts_dir = base / "tts"
    tts_dir.mkdir(parents=True, exist_ok=True)
    in_use = set(where.values())
    prevs = {}
    for key in sorted(old_keys | set(keys)):
        f = tts_dir / f"{key}.wav"
        if not f.exists():
            continue
        prev = claim_prev(tts_dir, key)
        try:
            if key in keys or key not in in_use:
                os.replace(f, prev)  # the old take stays as .prev[.N].wav: rename it back (and drop the fix) to undo
            else:
                shutil.copyfile(f, prev)  # another item still says the old text: its take stays in the cache
        except FileNotFoundError:  # a guard: tts/.lock keeps other build.py runs out, so only a hand moves it now
            prev.unlink(missing_ok=True)
            continue
        prevs[key] = prev.name
        print(f"previous take: {prev}")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    moved = set()
    for i, k, _t in hits:  # one line per take moved aside; the review page follows replaces back to it
        old, new = old_where[(i, k)], where[(i, k)]
        for replaces in dict.fromkeys((old, new)):
            if replaces in prevs and replaces not in moved:
                moved.add(replaces)
                append_index(tts_dir, {"redo": True, "key": new, "replaces": replaces, "prev": prevs[replaces],
                                       "segment": seg_id(norm["segments"][i], i), "item": k, "time": now})
    synthesize({k: jobs[k] for k in keys}, norm, tts_dir, a.gemini_transport)
    for key in keys:
        j = jobs[key]
        print(f"{j['text']}\n  → {j['voice']} · TTS “{j['said']}” · {wav_secs(tts_dir / f'{key}.wav'):.2f} s · "
              f"{tts_dir / f'{key}.wav'}")
    print(f"now: build.py piece {a.storyboard} --stale, then build.py assemble {a.storyboard} "
          f"(or build.py build {a.storyboard} for a full build); only {len(keys)} line(s) are new, the rest comes from the cache")


def cmd_frame(a):
    need("ffmpeg")
    ff(["-ss", a.sec, "-i", a.video, "-frames:v", "1", "-q:v", "2", a.out])
    print(a.out)


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Build a narrated pitch video from a storyboard.")
    sub = p.add_subparsers(dest="cmd", required=True)

    def board(name, help_):
        s = sub.add_parser(name, help=help_)
        s.add_argument("storyboard")
        s.add_argument("--gemini-transport", choices=["interactions", "generate"],
                       help="passed to tts.py; default tts.py's (interactions)")
        s.add_argument("--no-stress", action="store_true",
                       help="Bulgarian lines go to the voice without automatic stress marks (other keys: pieces go stale)")
        return s

    s = board("voice", "voice only: TTS, .voice.wav, .timeline.json, .md")
    s.add_argument("--keep", action="store_true")
    s = board("draft", "half size, ultrafast, no budget")
    s.add_argument("--keep", action="store_true")
    s = board("build", "the final video under the size budget")
    s.add_argument("--mb", type=float, help="size budget in MiB; default the storyboard's maxMB")
    s.add_argument("--transcribe", action="store_true")
    s.add_argument("--srt", action="store_true")
    s.add_argument("--keep", action="store_true")
    s = board("redo", "regenerate one sentence (old take → tts/<key>.prev.wav, then .prev.2.wav …)")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--say", help="part of the sentence's text")
    g.add_argument("--at", help="<segment>:<item>")
    s.add_argument("--all", action="store_true", help="every match")
    s.add_argument("--fix", help="what TTS reads; written as {text, tts} into the file that holds the sentence")
    s = board("piece", "build the pieces of named segments into <stem>_pieces/, reusing every fresh stage")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--seg", action="append", metavar="ID", help="a segment id; repeat for more")
    g.add_argument("--stale", action="store_true", help="every stale or missing piece")
    s.add_argument("--draft", action="store_true", help="the draft pieces (half size, ultrafast)")
    s.add_argument("--force", action="store_true",
                   help="rebuild picture and mix into a new generation; takes stay cached (a new take is redo)")
    s = board("assemble", "join the fresh pieces into the video: concat, music, encode, sheet, manifest")
    s.add_argument("--draft", action="store_true", help="join the draft pieces, stream-copy the video")
    s.add_argument("--mb", type=float, help="size budget in MiB; default the storyboard's maxMB")
    s.add_argument("--stand-in", action="append", metavar="ID", help="a silent slate in place of this piece")
    s.add_argument("--transcribe", action="store_true")
    s.add_argument("--srt", action="store_true")
    s.add_argument("--keep", action="store_true")
    s = board("status", "per segment: length, takes, piece stages fresh or stale, accepted; writes nothing")
    s.add_argument("--draft", action="store_true", help="the draft pieces")
    s.add_argument("--json", action="store_true")
    s = board("parts", "write <video>.parts.json: the current piece of every segment, for video-review's Disk view")
    s.add_argument("--draft", action="store_true", help="the draft pieces")
    s.add_argument("--video", help="the review video the listing goes next to; default <stem>.mp4")
    s = sub.add_parser("frame", help="one frame of a video as an image")
    s.add_argument("video")
    s.add_argument("sec")
    s.add_argument("out")
    return p.parse_args(argv)


def main(argv=None):
    a = parse_args(argv)
    with contextlib.ExitStack() as held:  # the locks are held until the command ends, also on die(); frame takes none
        if a.cmd == "voice":
            cmd_voice(a, held)
        elif a.cmd in ("draft", "build"):
            cmd_build(a, a.cmd == "draft", held)
        elif a.cmd == "redo":
            cmd_redo(a, held)
        elif a.cmd == "piece":
            cmd_piece(a, held)
        elif a.cmd == "assemble":
            cmd_assemble(a, held)
        elif a.cmd == "status":
            cmd_status(a)
        elif a.cmd == "parts":
            cmd_parts(a)
        else:
            cmd_frame(a)


if __name__ == "__main__":
    main()
