"""Builds the tutorial video and teaser from raw/ recordings, cards/ and audio/, in the order of beats.json.

Usage (VIDEO_DIR must point at the work directory):
  assemble.py           main video + subtitles, and the teaser when beats.json has one
  assemble.py teaser    the teaser only
  assemble.py check     validate beats.json only
  assemble.py texts     write audio/txt/<id>.txt and audio/short.lst, audio/long.lst

Outputs final/<name>-demo.mp4 and final/subtitles.srt, plus final/<name>-teaser.mp4 and
final/<name>-teaser.srt when beats.json has a "teaser", where <name> is the "name" field of beats.json.
Subtitles show each beat's "text"; the voice may say its "say" instead.
Each video gets a review manifest next to it (final/<name>-demo.manifest.json, final/<name>-teaser.manifest.json)
with the chapters, lines and subtitle cues at their times on the final video, for video-review.
"""
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "scripts"))
import review_manifest  # noqa: E402

SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
VIDEO_DEFAULT = {"width": 1280, "height": 720, "fps": 30}
SHORT_LINE = 45  # tts.py gives lines up to this many characters several takes
RATE = 48000
PIECE = ".mov"  # pieces carry PCM; the one AAC encode is in publish(), so no seam adds encoder padding
# What record.cjs leaves after a beat starts: beat() waits for the line's audio plus BEAT_HOLD (helpers.cjs),
# and after the last beat play() pauses RECORD_END_PAUSE before the run ends. assemble cuts END_MARGIN
# before that end, so the last line gets its audio plus LAST_TAIL of picture; asking for more froze
# every chapter's last frame. A freeze is left only where a new voice is longer than the recorded one.
BEAT_HOLD = 0.9
RECORD_END_PAUSE = 0.8
END_MARGIN = 0.2
LAST_TAIL = round(BEAT_HOLD + RECORD_END_PAUSE - END_MARGIN, 3)  # 1.5 s
# loudnorm stamps its last frame as a whole 0.1 s block, so a film whose length is not a multiple of 0.1 s
# came out with audio up to 0.1 s longer than the video; asetpts counts the timestamps from the samples again.
LOUDNORM = ["-af", f"loudnorm=I=-16:TP=-1.5:LRA=11,aresample={RATE},asetpts=N/SR/TB",
            "-ar", str(RATE), "-c:a", "aac", "-b:a", "128k", "-c:v", "copy"]


def die(msg):
    print(msg, file=sys.stderr)
    sys.exit(2)


def video_dir():
    """Every script but tts/transcribe works only under VIDEO_DIR; the cwd is never a silent default."""
    v = os.environ.get("VIDEO_DIR")
    if not v:
        die("VIDEO_DIR is not set; point it at the video work directory")
    return Path(v).resolve()


def load_beats(root):
    path = root / "beats.json"
    if not path.exists():
        die(f"no beats.json in {root}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        die(f"{path}: not valid JSON: {e}")
    errors = validate_beats(data)
    if errors:
        die(f"{path}:\n" + "\n".join(f"  {e}" for e in errors))
    return data


# ---------------------------------------------------------------- schema


def _str(v):
    return isinstance(v, str) and v.strip() != ""


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def has_card(ch):
    """A chapter that stays on the same screen shows its title inside the page (record.cjs), not on a card."""
    return ch.get("card") is not False


def recorded_beats(ch):
    """Beats played over the recording: all but the first of a carded chapter, which plays over its card.
    A card-only chapter (one beat, with a card) has none and no timeline."""
    return ch["beats"][1:] if has_card(ch) else ch["beats"]


def _check_beat(b, where, errors):
    if not isinstance(b, dict):
        errors.append(f"{where}: must be an object")
        return
    if not _str(b.get("id")):
        errors.append(f"{where}: needs \"id\"")
    elif not SAFE_ID.fullmatch(b["id"]):
        errors.append(f"{where}: id {b['id']!r} must match {SAFE_ID.pattern}")
    if not _str(b.get("text")):
        errors.append(f"{where}: needs a non-empty \"text\"")
    if "say" in b and not _str(b["say"]):
        errors.append(f"{where}: \"say\" must be a non-empty string")


def _check_video(v, errors):
    if not isinstance(v, dict):
        errors.append("video: must be an object")
        return
    for k in ("width", "height", "fps"):
        x = v.get(k, VIDEO_DEFAULT[k])
        if not isinstance(x, int) or isinstance(x, bool) or x <= 0:
            errors.append(f"video.{k}: must be a positive integer")
        elif k != "fps" and x % 2:
            errors.append(f"video.{k}: must be even (yuv420p)")


def _check_chapter(ch, i, errors):
    where = f"chapters[{i}]"
    if not isinstance(ch, dict):
        errors.append(f"{where}: must be an object")
        return
    cid = ch.get("id")
    if not _str(cid):
        errors.append(f"{where}: needs \"id\"")
    elif not SAFE_ID.fullmatch(cid):
        errors.append(f"{where}: id {cid!r} must match {SAFE_ID.pattern}")
    elif cid == "teaser":
        errors.append(f"{where}: id \"teaser\" is reserved for the teaser card")
    if not _str(ch.get("title")):
        errors.append(f"{where}: needs a non-empty \"title\"")
    if "subtitle" in ch and not isinstance(ch["subtitle"], str):
        errors.append(f"{where}: \"subtitle\" must be a string")
    if "card" in ch and not isinstance(ch["card"], bool):
        errors.append(f"{where}: \"card\" must be true or false")
    for k in ("caption_top", "caption_left"):
        if ch.get(k) is not None and not _num(ch[k]):
            errors.append(f"{where}: \"{k}\" must be a number or null")
    beats = ch.get("beats")
    if not isinstance(beats, list) or not beats:
        errors.append(f"{where}: needs a non-empty \"beats\" list")
        return
    for k, b in enumerate(beats):
        _check_beat(b, f"{where}.beats[{k}]", errors)


def _check_teaser(data, chapters, errors):
    lines = data["teaser"]
    if not isinstance(lines, list) or len(lines) < 2:
        errors.append("teaser: needs at least 2 lines (the first over the teaser card, the last over the last chapter's card)")
        return
    tc = data.get("teaser_card")
    if not isinstance(tc, dict) or not _str(tc.get("title")):
        errors.append("teaser_card: needs an object with a \"title\" when there is a teaser")
    if chapters and isinstance(chapters[-1], dict) and not has_card(chapters[-1]):
        errors.append("teaser: the last line plays over the last chapter's card; give the last chapter a card")
    by_id = {c["id"]: c for c in chapters
             if isinstance(c, dict) and isinstance(c.get("id"), str) and isinstance(c.get("beats"), list)}
    for k, b in enumerate(lines):
        _check_beat(b, f"teaser[{k}]", errors)
        if not isinstance(b, dict) or k in (0, len(lines) - 1):
            continue
        clip = b.get("clip")
        if not isinstance(clip, dict):
            errors.append(f"teaser[{k}]: needs \"clip\": {{\"chapter\", \"beat\", \"shift\"}}")
            continue
        ch = by_id.get(clip.get("chapter")) if isinstance(clip.get("chapter"), str) else None
        if ch is None:
            errors.append(f"teaser[{k}].clip: no chapter {clip.get('chapter')!r}")
            continue
        ids = [x.get("id") for x in ch["beats"] if isinstance(x, dict)]
        if not isinstance(clip.get("beat"), str) or clip["beat"] not in ids:
            errors.append(f"teaser[{k}].clip: chapter {ch['id']!r} has no beat {clip.get('beat')!r}")
        elif clip["beat"] not in [x.get("id") for x in recorded_beats(ch) if isinstance(x, dict)]:
            errors.append(f"teaser[{k}].clip: beat {clip['beat']!r} plays over a card, not a recording; pick a later beat")
        if "shift" in clip and not _num(clip["shift"]):
            errors.append(f"teaser[{k}].clip: \"shift\" must be a number")


def validate_beats(data):
    """The single validator of beats.json; record.cjs and cards.cjs call `assemble.py check` for it.
    Returns a list of error strings, empty when the file is valid."""
    if not isinstance(data, dict):
        return ["beats.json: must be a JSON object"]
    errors = []
    name = data.get("name")
    if not _str(name):
        errors.append("name: required")
    elif not SAFE_ID.fullmatch(name):
        errors.append(f"name: {name!r} must match {SAFE_ID.pattern} (it names the output files)")
    if "language" in data and not _str(data["language"]):
        errors.append("language: must be a language tag such as en-US")
    if "video" in data:
        _check_video(data["video"], errors)
    if "brand" in data and not isinstance(data["brand"], dict):
        errors.append("brand: must be an object")
    if "zoom_target" in data and not _str(data["zoom_target"]):
        errors.append("zoom_target: must be a CSS selector")
    chapters = data.get("chapters")
    if not isinstance(chapters, list) or not chapters:
        errors.append("chapters: needs a non-empty list")
        chapters = []
    for i, ch in enumerate(chapters):
        _check_chapter(ch, i, errors)
    if data.get("teaser") is not None:
        _check_teaser(data, chapters, errors)
    seen = set()
    ids = [c.get("id") for c in chapters if isinstance(c, dict)]
    for c in chapters:
        if isinstance(c, dict) and isinstance(c.get("beats"), list):
            ids += [b.get("id") for b in c["beats"] if isinstance(b, dict)]
    if isinstance(data.get("teaser"), list):
        ids += [b.get("id") for b in data["teaser"] if isinstance(b, dict)]
    for i in ids:
        if not isinstance(i, str):
            continue
        if i in seen:
            errors.append(f"id {i!r} is used more than once; ids are unique across chapters, beats and teaser lines")
        seen.add(i)
    return errors


def video_spec(data):
    v = {**VIDEO_DEFAULT, **data.get("video", {})}
    return v["width"], v["height"], v["fps"]


def spoken(b):
    return b.get("say") or b["text"]


def all_lines(data):
    return [b for c in data["chapters"] for b in c["beats"]] + list(data.get("teaser") or [])


def write_texts(data, root):
    """The per-line input files of tts.py, and the short/long split that decides how many takes a line gets."""
    txt = root / "audio" / "txt"
    txt.mkdir(parents=True, exist_ok=True)
    short, long_ = [], []
    for b in all_lines(data):
        s = spoken(b)
        (txt / f"{b['id']}.txt").write_text(s, encoding="utf-8")  # no newline: tts.py counts characters
        (short if len(s) <= SHORT_LINE else long_).append(b["id"])
    (root / "audio" / "short.lst").write_text("".join(f"{i}\n" for i in short), encoding="utf-8")
    (root / "audio" / "long.lst").write_text("".join(f"{i}\n" for i in long_), encoding="utf-8")
    return short, long_


# ---------------------------------------------------------------- recordings


def read_timeline(root, cid):
    path = root / "raw" / cid / "timeline.json"
    if not path.exists():
        die(f"{cid}: no recording at {path}; record the chapter (only a one-line chapter with a card is a card alone)")
    try:
        tl = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        die(f"{cid}: {path} is not valid JSON: {e}")
    if isinstance(tl, dict) and isinstance(tl.get("video"), str) and tl["video"]:
        tl["video"] = str(recording(root, path, tl["video"]))
    return tl, path


_far_warned = set()


def recording(root, timeline, stored):
    """The chapter's video file. record.cjs stores the absolute path of the webm, which lies next to timeline.json;
    in a copied or moved VIDEO_DIR that path still names the old folder, whose files would be read without a word.
    The file of that name next to timeline.json wins; the stored path is used only when it is not there."""
    local = timeline.parent / Path(stored).name
    if local.is_file():
        return local
    far = (root / stored).resolve()
    if far.is_file() and not far.is_relative_to(root.resolve()) and far not in _far_warned:
        _far_warned.add(far)
        print(f"warning: {timeline} names {far}, outside VIDEO_DIR {root}, and no {local.name} lies next to it; "
              "reading the recording from there", file=sys.stderr)
    return root / stored


def check_timeline(root, ch, ids):
    """record.cjs writes timeline.json even when a chapter stops early, so every needed line must be in it, done."""
    tl, path = read_timeline(root, ch["id"])
    if tl.get("complete") is not True:
        die(f"{ch['id']}: {path} is not complete (the recording stopped early; see error.png); record it again")
    got = {b.get("id"): b for b in tl.get("beats", [])}
    missing = [i for i in ids if i not in got]
    if missing:
        die(f"{ch['id']}: {path} lacks lines {missing}; record the chapter again")
    undone = [i for i in ids if got[i].get("done") is None]
    if undone:
        die(f"{ch['id']}: {path} has lines without \"done\" {undone}; record the chapter again")
    if not (root / tl.get("video", "")).is_file():
        die(f"{ch['id']}: {path} names a video that does not exist: {tl.get('video')!r}")
    return tl


def check_recordings(data, root, only=None):
    """Checks every chapter with beats played over a recording (all, or the ids in `only`); exits 2 on the first gap."""
    for ch in data["chapters"]:
        if only is not None and ch["id"] not in only:
            continue
        ids = [b["id"] for b in recorded_beats(ch)]
        if ids:
            check_timeline(root, ch, ids)


def check_audio(data, root, lines):
    missing = [b["id"] for b in lines if not (root / "audio" / f"{b['id']}.wav").exists()]
    if missing:
        die(f"no audio for {missing} in {root / 'audio'}; run tts.py on audio/txt/<id>.txt first")


# ---------------------------------------------------------------- subtitles


def split_sentences(text):
    return [p.strip() for p in re.split(r"(?<=[.!?])\s+", text) if p.strip()]


def cues(beats, text, adur, base=0.0):
    """Subtitle cues: each beat split into sentences, timed by character share of its audio.
    beats: list of (id, start seconds); text: id -> subtitle text; adur: id -> audio seconds."""
    out = []
    for bid, t in beats:
        parts, d = split_sentences(text[bid]), adur(bid)
        total = sum(len(p) for p in parts)
        cur = base + t
        for p in parts:
            span = d * len(p) / total
            out.append((cur, cur + span, p))
            cur += span
    return out


def wrap(s, n=44):
    words, lines, cur = s.split(), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > n:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    lines.append(cur)
    return "\n".join(lines)


def ts(x, sep=","):
    h, r = divmod(round(max(0, x) * 1000), 3_600_000)
    m, r = divmod(r, 60_000)
    s, ms = divmod(r, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def srt_text(cs):
    return "\n".join(f"{i}\n{ts(a)} --> {ts(b)}\n{wrap(t)}\n" for i, (a, b, t) in enumerate(cs, 1))


# ---------------------------------------------------------------- review manifest

BEATS_REF = "../beats.json"  # the manifests live in final/, beats.json in VIDEO_DIR


def r3(x):
    return round(x, 3)


def item(iid, a, b, text, path, **extra):
    return {"id": iid, "a": r3(a), "b": r3(b), "text": text, **extra, "ref": {"file": BEATS_REF, "path": path}}


def line_item(iid, line, a, d, parent, path):
    """A narration item: the subtitle text, and the "say" the voice reads instead when beats.json sets one."""
    extra = {"say": line["say"]} if line.get("say") else {}
    return item(iid, a, a + d, line["text"], path, **extra, parent=parent)


def caption_items(nid, cs, path):
    """The SRT cues of one line, at the same times; the times are estimates (character share of the audio)."""
    return [item(f"{nid}.c{j}", a, b, t, path) for j, (a, b, t) in enumerate(cs)]


def track(tid, kind, label, items, timing="exact"):
    return {"id": tid, "kind": kind, "label": label, "timing": timing, "items": items}


def manifest_doc(data, video, duration, tracks, command):
    w, h, fps = video_spec(data)
    return {
        "format": "narrated-video-manifest",
        "version": 1,
        "skill": "tutorial-video",
        "video": video,
        "duration": r3(duration),
        "width": w, "height": h, "fps": fps,
        "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "inputs": [{"role": "beats", "path": BEATS_REF}, {"role": "chapters", "path": "../chapters.cjs"}],
        "rebuild": {"cwd": "..", "env": {"VIDEO_DIR": ".."}, "commands": [command]},
        "tracks": [t for t in tracks if t["items"]],
    }


# ---------------------------------------------------------------- ffmpeg


def concat_line(path):
    """A line of an ffmpeg concat list; a quote in the path closes the quoted string, so it is escaped."""
    return "file '" + str(path).replace("'", "'\\''") + "'\n"


def run(args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def dur(path):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                          "-of", "csv=p=0", str(path)]))


class Build:
    def __init__(self, data, root):
        self.b, self.root = data, root
        self.w, self.h, self.fps = video_spec(data)
        self.final, self.work = root / "final", root / "work"
        for d in (self.final, self.work):
            d.mkdir(parents=True, exist_ok=True)
        self.name = data["name"]
        self.text = {b["id"]: b["text"] for b in all_lines(data)}
        self.order = [c["id"] for c in data["chapters"]]
        self.old = root / os.environ.get("RECORDED_AUDIO_DIR", "audio-recorded")  # relative to VIDEO_DIR
        self.enc = ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(self.fps),
                    "-c:a", "pcm_s16le", "-ar", str(RATE), "-ac", "1"]
        self._dur = {}

    def part(self, sub, name):
        """Each chapter's parts live in work/<chapter id>/; joined results in work/_*, which no id can name."""
        d = self.work / sub
        d.mkdir(parents=True, exist_ok=True)
        return d / name

    def wav(self, i):
        return self.root / "audio" / f"{i}.wav"

    def adur(self, i):
        if i not in self._dur:
            self._dur[i] = dur(self.wav(i))
        return self._dur[i]

    def odur(self, i):
        """Length of the line the footage was recorded with (old voice), else the current one."""
        p = self.old / f"{i}.wav"
        return dur(p) if p.exists() else self.adur(i)

    def frames(self, x):
        """Every piece is a whole number of frames long, so the video of the joined parts stays where the timeline says."""
        return max(1, round(x * self.fps))

    def cut(self, n):
        """Filter tails that end video and audio of a piece at exactly n frames: trim by frame count, not by
        seconds that round to one frame more, and PCM by sample count, so the audio matches the frames."""
        return f"trim=end_frame={n}", f"aresample={RATE},apad,atrim=end_sample={round(n * RATE / self.fps)}"

    def fade_in(self, d):
        """fade=in turns the frame at its start fully black, so every join showed a black frame;
        starting the fade one frame early leaves the first frame dim instead, with timing unchanged.
        The input must already be at the output fps, else the one-frame shift rounds to zero."""
        return f"setpts=PTS+1/{self.fps}/TB,fade=in:st=0:d={d},setpts=PTS-STARTPTS"

    def fade_out(self, end, d):
        """The last frame starts anywhere in the final frame before end; ending the fade one frame
        after end keeps that frame dim, not black, wherever it starts."""
        return f"fade=out:st={end - d + 1 / self.fps:.3f}:d={d}"

    def card(self, img, audio_id, out, lead=0.5, tail=1.3):
        n = self.frames(lead + self.adur(audio_id) + tail)
        length = n / self.fps
        vcut, acut = self.cut(n)
        ms = int(lead * 1000)
        run(["-loop", "1", "-t", f"{length + 1:.3f}", "-i", str(img), "-i", str(self.wav(audio_id)),
             "-filter_complex", f"[0:v]scale={self.w}:{self.h},fps={self.fps},{vcut},"
             f"{self.fade_in(0.4)},{self.fade_out(length, 0.4)}[v];"
             f"[1:a]adelay={ms}|{ms},{acut}[a]",
             "-map", "[v]", "-map", "[a]", *self.enc, str(out)])
        return length

    def clip(self, video, start, end, beats, out):
        """beats: list of (audio_id, offset seconds within the clip). Returns the length, cut to whole frames."""
        n = self.frames(end - start)
        length = n / self.fps
        vcut, acut = self.cut(n)
        inputs, filt, labels = [], [], []
        for k, (bid, off) in enumerate(beats):
            inputs += ["-i", str(self.wav(bid))]
            ms = max(0, int(off * 1000))
            filt.append(f"[{k + 1}:a]adelay={ms}|{ms}[a{k}]")
            labels.append(f"[a{k}]")
        filt.append(f"{''.join(labels)}amix=inputs={len(beats)}:normalize=0,{acut}[a]")
        # A clip near the end of a recording can run past it; the last frame holds for the rest.
        a = round(start * self.fps)  # on the fps grid first, as in retimed(): a VFR trim by time loses the cut frame
        filt.append(f"[0:v]fps={self.fps}:start_time=0,trim=start_frame={a}:end_frame={a + n},setpts=PTS-STARTPTS,"
                    f"tpad=stop_mode=clone:stop={n},{vcut},"
                    f"{self.fade_in(0.3)},{self.fade_out(length, 0.35)}[v]")
        run(["-i", str(video), *inputs, "-filter_complex", ";".join(filt), "-map", "[v]", "-map", "[a]", *self.enc, str(out)])
        return length

    def concat(self, parts, out):
        lst = out.parent / (out.stem + ".txt")
        lst.write_text("".join(concat_line(p) for p in parts))
        run(["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", "-movflags", "+faststart", str(out)])

    def publish(self, parts, out):
        """Joins the PCM parts and levels the loudness of the final file; this is the only AAC encode, and the
        video stream is copied, so timing holds."""
        joined = self.part("_final", f"{out.stem}{PIECE}")
        self.concat(parts, joined)
        run(["-i", str(joined), *LOUDNORM, "-movflags", "+faststart", str(out)])

    def retimed(self, tl, bs, out):
        """Cuts the raw chapter at beat starts and freezes the last frame of a beat when its new
        narration is longer than the recorded slot, so each line still starts with its action.
        Everything is counted in frames of the output grid: the recording (often VFR) is put on that
        grid once, and each segment's cut, the voice offsets and the SRT all use the same counts."""
        fps = self.fps
        segs, offs, total = [], [], 0
        for k, b in enumerate(bs):
            a = max(0, round((b["t"] - (0.6 if k == 0 else 0.0)) * fps))
            lead = max(0, round(b["t"] * fps) - a)
            # need counts from b["t"] on the same grid as e, so rounding alone never adds a frame of freeze.
            if k + 1 < len(bs):
                e = round(bs[k + 1]["t"] * fps)
                need = round((b["t"] + self.adur(b["id"]) + BEAT_HOLD) * fps) - a
            else:
                e0 = min(tl["end"] - END_MARGIN, max(b["t"] + self.odur(b["id"]) + 2.2, b.get("done", 0) + 0.8))
                e = round(e0 * fps)
                need = round((b["t"] + self.adur(b["id"]) + LAST_TAIL) * fps) - a
            src = max(0, e - a)
            size = max(1, src, need)
            segs.append((a, a + src, size))
            offs.append((b["id"], (total + lead) / fps))
            total += size
        t = total / fps
        vcut, acut = self.cut(total)
        n = len(segs)
        # fps first: on a VFR recording a trim by time drops the frame shown at the cut, and the next
        # one can come much later; on the grid, frame a is what the page showed at a/fps.
        f = [f"[0:v]fps={fps}:start_time=0,split={n}" + "".join(f"[s{i}]" for i in range(n))]
        for i, (a, e, size) in enumerate(segs):
            # A recording shorter than its timeline, or a longer narration, holds the last frame.
            f.append(f"[s{i}]trim=start_frame={a}:end_frame={max(e, a + 1)},setpts=PTS-STARTPTS,"
                     f"tpad=stop_mode=clone:stop={size},trim=end_frame={size}[v{i}]")
        f.append("".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0,{vcut},"
                 f"{self.fade_in(0.3)},{self.fade_out(t, 0.35)}[v]")
        inputs = []
        for k, (bid, off) in enumerate(offs):
            inputs += ["-i", str(self.wav(bid))]
            d = round(off * RATE)  # in samples, so the voice starts on its frame, not on a rounded millisecond
            f.append(f"[{k + 1}:a]aresample={RATE},adelay={d}S|{d}S[a{k}]")
        f.append("".join(f"[a{k}]" for k in range(len(offs))) + f"amix=inputs={len(offs)}:normalize=0,{acut}[a]")
        run(["-i", str(self.root / tl["video"]), *inputs, "-filter_complex", ";".join(f),
             "-map", "[v]", "-map", "[a]", *self.enc, str(out)])
        print("  retimed", out.name, "freeze total", round(sum(size - (e - a) for a, e, size in segs) / fps, 1))
        return t, offs

    def title_card(self, ch, idx):
        cid, tid = ch["id"], ch["beats"][0]["id"]
        cpath = self.part(cid, f"card{PIECE}")
        edge = idx in (0, len(self.order) - 1)
        lead = 0.6
        clen = self.card(self.root / "cards" / f"{cid}.png", tid, cpath, lead=lead, tail=1.8 if edge else 1.2)
        return cpath, clen, [(tid, lead)]

    def chapter(self, ch, idx):
        cid = ch["id"]
        parts, beats, length = [], [], 0.0
        if has_card(ch):
            cpath, length, beats = self.title_card(ch, idx)
            parts.append(cpath)
        want = [b["id"] for b in recorded_beats(ch)]
        if want:
            tl, _ = read_timeline(self.root, cid)
            got = {b["id"]: b for b in tl["beats"]}
            vpath = self.part(cid, f"video{PIECE}")
            vlen, offs = self.retimed(tl, [got[i] for i in want], vpath)
            parts.append(vpath)
            beats += [(bid, length + o) for bid, o in offs]
            length += vlen
        out = self.part("_parts", f"{idx:02d}{PIECE}")
        self.concat(parts, out)
        return out, length, beats

    def main(self):
        all_cues, files, offset = [], [], 0.0
        chapters, lines, caps = [], [], []
        for i, ch in enumerate(self.b["chapters"]):
            f, d, beats = self.chapter(ch, i)
            cid, at = ch["id"], {bid: t for bid, t in beats}
            chapters.append(item(f"ch:{cid}", offset, offset + d, ch["title"], f"chapters[{i}]"))
            for m, b in enumerate(ch["beats"]):  # every beat is placed: over the card or the recording
                nid, path = f"{cid}/{b['id']}", f"chapters[{i}].beats[{m}]"
                cs = [(x + offset, y + offset, t) for x, y, t in cues([(b["id"], at[b["id"]])], self.text, self.adur)]
                all_cues += cs
                lines.append(line_item(nid, b, offset + at[b["id"]], self.adur(b["id"]), f"ch:{cid}", path))
                caps += caption_items(nid, cs, path)
            files.append(f)
            print(f"CHAPTER {offset:7.2f} {d:6.2f} {ch['title']}")
            offset += d
        out = self.final / f"{self.name}-demo.mp4"
        self.publish(files, out)
        (self.final / "subtitles.srt").write_text(srt_text(all_cues), encoding="utf-8")
        review_manifest.write(self.final / f"{self.name}-demo.manifest.json", manifest_doc(
            self.b, out.name, offset,
            [track("chapters", "chapter", "Chapters", chapters), track("narration", "narration", "Narration", lines),
             track("captions", "caption", "Captions", caps, "estimated")],
            'python3 "$S/assemble.py"'))
        print(out, f"{offset:.1f}s")

    def beat_t(self, cid, bid):
        tl, path = read_timeline(self.root, cid)
        for b in tl["beats"]:
            if b.get("id") == bid:
                return self.root / tl["video"], b["t"], tl["end"]
        die(f"{cid}: {path} has no line {bid!r} for the teaser clip; record the chapter again")

    def teaser(self):
        """The first teaser line sounds over cards/teaser.png and the last over the last chapter's card;
        every line between has "clip": {"chapter", "beat", "shift"} and plays over that moment of the recording."""
        lines = self.b["teaser"]
        first, last, middle = lines[0]["id"], lines[-1]["id"], lines[1:-1]
        parts, beats, t = [], [], 0.0
        spans = []  # (part id, start, length, text, ref path) of each piece, for the review manifest
        p = self.part("_teaser", f"card1{PIECE}")
        t += self.card(self.root / "cards" / "teaser.png", first, p, lead=0.5, tail=0.9)
        spans.append(("teaser:card1", 0.0, t, self.b["teaser_card"]["title"], "teaser_card"))
        parts.append(p)
        beats.append((first, 0.5))
        for k, b in enumerate(middle):
            video, bt, end = self.beat_t(b["clip"]["chapter"], b["clip"]["beat"])
            start = max(0.0, bt + b["clip"].get("shift", 0.0))
            if start >= end - 1 / self.fps:  # tpad needs at least one frame to hold
                die(f"teaser line {b['id']}: clip starts at {start:.2f}s, but the recording of "
                    f"{b['clip']['chapter']} ends at {end:.2f}s; lower its \"shift\"")
            p = self.part("_teaser", f"clip{k}{PIECE}")
            length = self.clip(video, start, start + self.adur(b["id"]) + 1.4, [(b["id"], 0.4)], p)
            spans.append((f"teaser:clip{k}", t, length, f"{b['clip']['chapter']}/{b['clip']['beat']}",
                          f"teaser[{k + 1}].clip"))
            parts.append(p)
            beats.append((b["id"], t + 0.4))
            t += length
        p = self.part("_teaser", f"card2{PIECE}")
        beats.append((last, t + 0.4))
        length = self.card(self.root / "cards" / f"{self.order[-1]}.png", last, p, lead=0.4, tail=1.6)
        spans.append(("teaser:card2", t, length, self.b["chapters"][-1]["title"], f"chapters[{len(self.order) - 1}]"))
        t += length
        parts.append(p)
        out = self.final / f"{self.name}-teaser.mp4"
        self.publish(parts, out)
        (self.final / f"{self.name}-teaser.srt").write_text(srt_text(cues(beats, self.text, self.adur)), encoding="utf-8")
        self.teaser_manifest(out, t, spans, beats)
        print(out, f"{t:.1f}s")

    def teaser_manifest(self, out, duration, spans, beats):
        """Line n plays over part n: the first over the teaser card, each middle one over its clip, the last
        over the last chapter's card."""
        parts = [item(pid, a, a + d, text, path) for pid, a, d, text, path in spans]
        lines, caps = [], []
        for n, (line, (bid, at)) in enumerate(zip(self.b["teaser"], beats)):
            nid, path = f"teaser/{bid}", f"teaser[{n}]"
            lines.append(line_item(nid, line, at, self.adur(bid), spans[n][0], path))
            caps += caption_items(nid, cues([(bid, at)], self.text, self.adur), path)
        review_manifest.write(self.final / f"{self.name}-teaser.manifest.json", manifest_doc(
            self.b, out.name, duration,
            [track("parts", "chapter", "Parts", parts), track("narration", "narration", "Narration", lines),
             track("captions", "caption", "Captions", caps, "estimated")],
            'python3 "$S/assemble.py" teaser'))


def check_cards(data, root, chapters, teaser):
    need = [root / "cards" / f"{c['id']}.png" for c in chapters if has_card(c)]
    if teaser:
        need.append(root / "cards" / "teaser.png")
    missing = [str(p) for p in need if not p.exists()]
    if missing:
        die(f"missing cards {missing}; run cards.cjs first")


def teaser_chapters(data):
    return {b["clip"]["chapter"] for b in data["teaser"][1:-1]}


def main(argv):
    root = video_dir()
    data = load_beats(root)
    cmd = argv[0] if argv else None
    if cmd == "check":
        print(f"{root / 'beats.json'}: ok")
        return
    if cmd == "texts":
        short, long_ = write_texts(data, root)
        print(f"{root / 'audio' / 'txt'}: {len(short) + len(long_)} lines, {len(short)} short, {len(long_)} long")
        return
    if cmd not in (None, "teaser"):
        die(__doc__.strip())
    with_teaser = bool(data.get("teaser"))
    if cmd == "teaser" and not with_teaser:
        die('beats.json has no "teaser"')
    if cmd is None:
        check_recordings(data, root)
        check_audio(data, root, [b for c in data["chapters"] for b in c["beats"]])
        check_cards(data, root, data["chapters"], False)
    if with_teaser:
        check_recordings(data, root, only=teaser_chapters(data))
        check_audio(data, root, data["teaser"])
        check_cards(data, root, [data["chapters"][-1]], True)
    build = Build(data, root)
    if cmd is None:
        build.main()
    if with_teaser:
        build.teaser()


if __name__ == "__main__":
    main(sys.argv[1:])
