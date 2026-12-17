"""Cut the middle of every long silence (a wait the viewer need not sit through) out of the video and shift the subtitles.

Paths are relative to VIDEO_DIR and must stay inside it.
Usage: VIDEO_DIR=<work dir> cut_silence.py <in.mp4> <in.srt> <out.mp4> <out.srt> [--min 6] [--keep-before 2.5] [--keep-after 2.0]
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile

EVENT = re.compile(r"silence_(start|end): (-?[0-9.]+)")
STAMP = re.compile(r"(\d\d:\d\d:\d\d,\d\d\d) --> (\d\d:\d\d:\d\d,\d\d\d)")


def encode(fps):
    return ["-c:v", "libx264", "-crf", "20", "-preset", "medium", "-pix_fmt", "yuv420p", "-r", fps,
            "-c:a", "aac", "-b:a", "128k", "-ar", "48000"]


def detect_cuts(src, min_silence, keep_before, keep_after):
    log = subprocess.run(["ffmpeg", "-nostats", "-i", src, "-af", f"silencedetect=n=-40dB:d={min_silence:g}", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    return cuts_from(silences(EVENT.findall(log)), min_silence, keep_before, keep_after)


def cuts_from(spans, min_silence, keep_before, keep_after):
    return [(a + keep_before, b - keep_after) for a, b in spans
            if b - a > min_silence and b - keep_after > a + keep_before]


def silences(events):
    """Pairs each silence start with the end that follows it; a trailing silence without an end is left alone."""
    spans, start = [], None
    for kind, value in events:
        if kind == "start":
            start = max(0.0, float(value))
        elif start is not None:
            spans.append((start, float(value)))
            start = None
    return spans


def probe(src, entry, stream=None):
    sel = ["-select_streams", stream] if stream else []
    return subprocess.run(["ffprobe", "-v", "error", *sel, "-show_entries", entry, "-of", "csv=p=0", src],
                          capture_output=True, text=True, check=True).stdout.strip()


def kept(cuts, total):
    spans, t0 = [], 0.0
    for a, b in cuts:
        spans.append((t0, a))
        t0 = b
    return spans + [(t0, total)]


def render(src, dst, cuts):
    """Seeks after -i: a seek before it gave wrong segment lengths on the assembled mp4.
    Keeps the input's frame rate, so the segments join without a rate change."""
    fps = probe(src, "stream=r_frame_rate", "v:0")
    total = float(probe(src, "format=duration"))
    tmp = tempfile.mkdtemp(dir=os.path.dirname(os.path.abspath(dst)))
    try:
        names = []
        for i, (a, b) in enumerate(kept(cuts, total)):
            name = os.path.join(tmp, f"seg{i}.mp4")
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", src, "-ss", f"{a:.3f}", "-to", f"{b:.3f}", *encode(fps), name],
                           check=True)
            names.append(name)
        listing = os.path.join(tmp, "list.txt")
        with open(listing, "w", encoding="utf-8") as f:
            f.write("".join("file '" + n.replace("'", "'\\''") + "'\n" for n in names))
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", listing, "-c", "copy",
                        "-movflags", "+faststart", dst], check=True)
    finally:
        shutil.rmtree(tmp)


def parse(ts):
    h, m, rest = ts.split(":")
    s, ms = rest.split(",")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


def fmt(t):
    ms = round(max(0.0, t) * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def shift_time(t, cuts):
    """A time inside a cut lands on the cut point; a time after it moves back by the cut's length."""
    return t - sum(min(b, t) - a for a, b in cuts if t > a)


def shift_srt(text, cuts):
    return STAMP.sub(lambda m: f"{fmt(shift_time(parse(m[1]), cuts))} --> {fmt(shift_time(parse(m[2]), cuts))}", text)


def under(root, path):
    """Relative paths are taken from VIDEO_DIR, and nothing outside it is read or written."""
    p = os.path.realpath(os.path.join(root, path))
    if os.path.commonpath([root, p]) != root:
        print(f"{path}: outside VIDEO_DIR {root}", file=sys.stderr)
        sys.exit(2)
    return p


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    for a in ("in_mp4", "in_srt", "out_mp4", "out_srt"):
        ap.add_argument(a)
    ap.add_argument("--min", type=float, default=6.0, help="shortest silence to cut, seconds")
    ap.add_argument("--keep-before", type=float, default=2.5, help="silence kept after the sound stops, seconds")
    ap.add_argument("--keep-after", type=float, default=2.0, help="silence kept before the sound resumes, seconds")
    args = ap.parse_args(argv)
    if not os.environ.get("VIDEO_DIR"):
        print("VIDEO_DIR is not set; point it at the video work directory", file=sys.stderr)
        sys.exit(2)
    root = os.path.realpath(os.environ["VIDEO_DIR"])
    for a in ("in_mp4", "in_srt", "out_mp4", "out_srt"):
        setattr(args, a, under(root, getattr(args, a)))
    cuts = detect_cuts(args.in_mp4, args.min, args.keep_before, args.keep_after)
    render(args.in_mp4, args.out_mp4, cuts)
    with open(args.in_srt, encoding="utf-8") as f:
        text = f.read()
    with open(args.out_srt, "w", encoding="utf-8") as f:
        f.write(shift_srt(text, cuts))
    for a, b in cuts:
        print(f"cut {a:.1f}-{b:.1f} ({b - a:.1f} s)")


if __name__ == "__main__":
    main(sys.argv[1:])
