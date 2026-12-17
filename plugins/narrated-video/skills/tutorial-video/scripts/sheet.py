"""Contact sheet of a raw chapter: two frames per beat, at 30% and 90% of its audio.

Usage: VIDEO_DIR=<work dir> sheet.py <chapter>   ->  raw/<chapter>/sheet.png
"""
import subprocess
import sys

from assemble import SAFE_ID, die, dur, read_timeline, video_dir


def split_frames(planned):
    """ffmpeg exits 0 and writes nothing for a seek past the end, so only files on disk count."""
    files = [f for f, _, _ in planned if f.exists()]
    return files, [x for x in planned if not x[0].exists()]


def main(argv):
    if len(argv) != 1:
        die(__doc__.strip())
    ch = argv[0]
    if not SAFE_ID.fullmatch(ch):
        die(f"chapter id {ch!r} must match {SAFE_ID.pattern}")
    root = video_dir()
    raw = root / "raw" / ch
    tl, tl_path = read_timeline(root, ch)  # the webm next to timeline.json, also in a copied VIDEO_DIR
    out = raw / "frames"
    out.mkdir(exist_ok=True)
    for old in out.glob("*.png"):  # frames of an earlier take would land in the tile
        old.unlink()
    planned = []
    for i, b in enumerate(tl["beats"]):
        wav = root / "audio" / f"{b['id']}.wav"
        if not wav.exists():
            die(f"no audio for {b['id']} at {wav}")
        d = dur(wav)
        for k, frac in enumerate((0.3, 0.9)):
            f = out / f"{i:02d}{k}-{b['id']}.png"
            t = b["t"] + d * frac
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(root / tl["video"]),
                            "-frames:v", "1", "-vf", "scale=640:-1", str(f)], check=True)
            planned.append((f, b["id"], t))
    if not planned:
        die(f"{ch}: {tl_path} has no beats")
    files, missing = split_frames(planned)
    for _, bid, t in missing:
        print(f"{ch}: no frame for {bid} at {t:.2f}s; past the end of the video, the recording is too short",
              file=sys.stderr)
    if not files:
        sys.exit(1)
    sheet = raw / "sheet.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-pattern_type", "glob", "-i", str(out / "*.png"),
                    "-vf", f"tile=4x{-(-len(files) // 4)}", "-frames:v", "1", str(sheet)], check=True)
    print(sheet, len(files))
    if missing:
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
