#!/usr/bin/env python3
"""The storyboard contract of the pitch video: validation, defaults, the timing model and the voice cache key.

One module owns the rules, so voice, draft, build and check time every sentence the same way and a
storyboard fails here, with the place named, before any TTS request or ffmpeg run.

Usage: storyboard.py <storyboard.json> [--no-media]
  prints errors and warnings; exit 2 on errors, else "OK <n> segments, <m> sentences".
  --no-media skips the recording, scene, still, slide and music files (the voice draft runs before they exist).

"segments" is a list, or {"include": "<glob>", "order": "<file>"}: one segment per JSON file, in the order
the order file lists their ids. load() expands the second form into the list every consumer reads.
"""
import argparse
import copy
import glob
import hashlib
import json
import math
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared" / "scripts"))
import tts  # noqa: E402  (only the pure helpers and constants; MODEL here)

STYLE_PITCH = ("Native {language} speaker. A professional presenter introducing their own new product on stage: "
               "first person, confident, warm, with energy and a smile in the voice, crisp clear diction, normal "
               "lively pace. Natural stress. Not a teacher, not slow, not a shouting advert.")
VOICE = "Charon"
LANGUAGE = "en-US"
KINDS = ("slide", "clip", "scene", "still")
TOP_DEFAULTS = {"takes": 0, "gap": 0.35, "pre": 0.3, "post": 0.4, "vfade": 0.25, "duck": 22, "open": 3, "maxMB": 24}
VIDEO_DEFAULTS = {"width": 1920, "height": 1080, "fps": 30}
THEME_DEFAULTS = {"accent": "#2f6fd6", "accent2": "#e0803a", "paper": "#f7f6f2", "ink": "#22252a",
                  "font": "system-ui, sans-serif", "fontFeatures": "", "fontCss": ""}
MUSIC_DEFAULTS = {"under": -14, "open": -3, "from": 0, "fadeIn": 1.0, "fadeOut": 2, "ramp": 0.35}
# Keys a segment may override; effective() reads the segment first, then the top level.
SHARED_KEYS = ("gap", "pre", "post", "vfade", "duck", "open", "voice", "style")
CLIP_TIMING = ("from", "at", "find", "n", "before", "sync", "lead")
SEGMENT_KEYS = (set(KINDS) | {"id", "say", "caps", "notes", "secs", "label", "frame", "maxSecs", "oneTake", "music"}
                | set(SHARED_KEYS) | set(CLIP_TIMING))
LAYOUTS = ("title", "points", "split", "steps", "end")
CAP_POS = ("bottom", "top", "head", "left", "right", "tl", "tr")
TONES = ("ok", "bad", "info")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
SEG_ID = re.compile(r"^[A-Za-z0-9_-]+$")
RESERVED_ID = re.compile(r"^(seg-\d+|music)$")  # the review manifest's positional segment ids and its music item
GLOB_MAGIC = re.compile(r"[*?[]")
LEADING_SEGMENT = re.compile(r"^segments\[(\d+)\]")
REC_AT = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_-]*)@(\d+(?:\.\d+)?)$")
PERCENT = re.compile(r"^(\d+(?:\.\d+)?)%$")
HEX = re.compile(r"^#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
FUNC = re.compile(r"^(rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\(([^()]*)\)$", re.IGNORECASE)
ARG = re.compile(r"^(?:[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?(?:%|deg|rad|grad|turn)?|none)$", re.IGNORECASE)
COLOR_SPACES = {"srgb", "srgb-linear", "display-p3", "a98-rgb", "prophoto-rgb", "rec2020", "xyz", "xyz-d50", "xyz-d65"}
NAMED_COLOURS = set("""
aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue blueviolet brown burlywood
cadetblue chartreuse chocolate coral cornflowerblue cornsilk crimson cyan darkblue darkcyan darkgoldenrod darkgray
darkgreen darkgrey darkkhaki darkmagenta darkolivegreen darkorange darkorchid darkred darksalmon darkseagreen
darkslateblue darkslategray darkslategrey darkturquoise darkviolet deeppink deepskyblue dimgray dimgrey dodgerblue
firebrick floralwhite forestgreen fuchsia gainsboro ghostwhite gold goldenrod gray green greenyellow grey honeydew
hotpink indianred indigo ivory khaki lavender lavenderblush lawngreen lemonchiffon lightblue lightcoral lightcyan
lightgoldenrodyellow lightgray lightgreen lightgrey lightpink lightsalmon lightseagreen lightskyblue lightslategray
lightslategrey lightsteelblue lightyellow lime limegreen linen magenta maroon mediumaquamarine mediumblue
mediumorchid mediumpurple mediumseagreen mediumslateblue mediumspringgreen mediumturquoise mediumvioletred
midnightblue mintcream mistyrose moccasin navajowhite navy oldlace olive olivedrab orange orangered orchid
palegoldenrod palegreen paleturquoise palevioletred papayawhip peachpuff peru pink plum powderblue purple
rebeccapurple red rosybrown royalblue saddlebrown salmon sandybrown seagreen seashell sienna silver skyblue
slateblue slategray slategrey snow springgreen steelblue tan teal thistle tomato turquoise violet wheat white
whitesmoke yellow yellowgreen transparent currentcolor
""".split())
# The default voice reads about 7.4-8.7 s per 115 chars (gemini-3.8-flash-tts); the validator has no
# wav yet, so a lone sentence is judged by its length at 0.07 s/char.
SECS_PER_CHAR = 0.07
SHORT_SEGMENT = 2.0
LEAD = {"say": 0.4, "pause": 0.3}
EPS = 1e-6


def is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def public(obj):
    """Keys starting with _ are comments, ignored everywhere."""
    return {k: v for k, v in obj.items() if not k.startswith("_")}


class Checker:
    """Collects errors with the place they were found, so one run lists every problem of a storyboard."""

    def __init__(self, base, media, width, height):
        self.base, self.media, self.width, self.height = base, media, width, height
        self.errors = []

    def err(self, where, msg):
        self.errors.append(f"{where}: {msg}")

    def keys(self, obj, where, allowed, required=()):
        if not isinstance(obj, dict):
            self.err(where, "expected an object")
            return None
        obj = public(obj)
        for k in sorted(set(obj) - set(allowed)):
            self.err(f"{where}.{k}", "unknown key")
        for k in required:
            if k not in obj:
                self.err(f"{where}.{k}", "required")
        return obj

    def num(self, obj, key, where, lo=None, hi=None, gt=None, integer=False):
        if key not in obj:
            return
        x = obj[key]
        ok = is_int(x) if integer else is_num(x)
        if not ok:
            self.err(f"{where}.{key}", "expected an integer" if integer else "expected a number")
        elif (lo is not None and x < lo) or (hi is not None and x > hi) or (gt is not None and x <= gt):
            rng = f"> {gt}" if gt is not None else f"{lo if lo is not None else '-inf'}..{hi if hi is not None else 'inf'}"
            self.err(f"{where}.{key}", f"{x} out of range ({rng})")

    def text(self, obj, key, where, empty=False):
        if key in obj and not (isinstance(obj[key], str) and (empty or obj[key])):
            self.err(f"{where}.{key}", "expected a non-empty string" if not empty else "expected a string")

    def choice(self, obj, key, where, options):
        if key in obj and obj[key] not in options:
            self.err(f"{where}.{key}", f"expected one of {', '.join(options)}")

    def point(self, obj, key, where, inside=False):
        if key not in obj:
            return
        p = obj[key]
        if not (isinstance(p, list) and len(p) == 2 and all(is_num(v) for v in p)):
            self.err(f"{where}.{key}", "expected [x, y] numbers")
        elif inside and not (0 <= p[0] <= self.width and 0 <= p[1] <= self.height):
            self.err(f"{where}.{key}", f"{p} outside the {self.width}x{self.height} frame")

    def file(self, obj, key, where, always=False):
        """A path is a non-empty string; it must exist when media files are checked (or always, for the lexicon)."""
        if key not in obj:
            return
        p = obj[key]
        if not (isinstance(p, str) and p):
            self.err(f"{where}.{key}", "expected a path")
        elif (self.media or always) and not resolve(self.base, p).is_file():
            self.err(f"{where}.{key}", f"file not found: {resolve(self.base, p)}")


def resolve(base, path):
    p = Path(path).expanduser()
    return p if p.is_absolute() else (Path(base) / p).resolve()


def load(path):
    """The storyboard JSON and its directory, against which every relative path resolves; no defaults applied.

    Included segments are expanded, so data["segments"] is the list every consumer reads. A ValueError carries
    every problem of the include form, one per line."""
    data, base, _ = expand(path)
    return data, base


def load_with_origins(path):
    """(data, origins): load()'s data and, index-aligned with data["segments"], where each segment is written:
    {"file": <path relative to the storyboard folder>, "path": "segments[i]" in a list storyboard, "segment" in
    an included file}."""
    data, _, origins = expand(path)
    return data, origins


def expand(path):
    p = Path(path).resolve()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ValueError(f"storyboard {p}: {e}") from e
    segs = data.get("segments") if isinstance(data, dict) else None
    if isinstance(segs, dict):
        data["segments"], origins = include_segments(segs, p.parent)
    elif isinstance(segs, list):
        origins = [{"file": p.name, "path": f"segments[{i}]"} for i in range(len(segs))]
    else:
        origins = []  # validate() names the problem
    return data, p.parent, origins


def include_segments(spec, base):
    """The segment list of {"include": glob, "order": file} and its origins; every problem in one ValueError."""
    errors = []
    spec = public(spec)
    for k in sorted(set(spec) - {"include", "order"}):
        errors.append(f"segments.{k}: unknown key")
    for k in ("include", "order"):
        if k not in spec:
            errors.append(f"segments.{k}: required")
        elif not (isinstance(spec[k], str) and spec[k]):
            errors.append(f"segments.{k}: expected a non-empty string")
    if not errors and Path(spec["include"]).expanduser().is_absolute():
        errors.append("segments.include: expected a glob relative to the storyboard folder")
    if errors:
        raise ValueError("\n".join(errors))
    pattern, order_name = spec["include"], Path(spec["order"]).as_posix()
    files = segment_files(base, pattern, errors)
    listed = read_order(base, order_name, errors)
    first = {}
    for line, sid in listed:
        if sid in first:
            errors.append(f'{order_name}:{line}: "{sid}" is listed twice (first at line {first[sid]})')
            continue
        first[sid] = line
        if sid not in files:
            errors.append(f'{order_name}:{line}: "{sid}" has no file {expected_file(pattern, sid)}')
    for sid, name in files.items():
        if sid not in first:
            errors.append(f"{name}: not listed in {order_name}")
    # every matched file is read, listed or not, so all its problems come in this one run
    read = {sid: read_segment_file(base, name, sid, errors) for sid, name in files.items()}
    segs = [read[sid] for sid in first if sid in files]
    origins = [{"file": files[sid], "path": "segment"} for sid in first if sid in files]
    if errors:
        raise ValueError("\n".join(errors))
    return segs, origins


def segment_files(base, pattern, errors):
    """{id: path relative to the storyboard folder} of the files the glob matches; an id is the file name
    without .json."""
    files = {}
    for rel in sorted(glob.glob(pattern, root_dir=base, recursive=True)):
        name = Path(rel).as_posix()
        if not (Path(base) / rel).is_file():
            continue
        if not name.endswith(".json"):
            errors.append(f"{name}: not a .json file")
            continue
        sid = Path(name).name[:-len(".json")]
        if sid in files:
            errors.append(f'{name}: id "{sid}" is also the file {files[sid]}')
        else:
            files[sid] = name
    if not files:
        errors.append("segments.include: matches no file")
    return files


def read_order(base, order_name, errors):
    """[(line number, id)] of the order file; blank lines and lines starting with # are skipped."""
    try:
        text = resolve(base, order_name).read_text(encoding="utf-8")
    except OSError as e:
        errors.append(f"segments.order: cannot read {order_name}: {e.strerror or e}")
        return []
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if line and not line.startswith("#"):
            out.append((n, line))
    return out


def expected_file(pattern, sid):
    """The file an id needs, named the way the include glob would match it."""
    head = Path(pattern).parent
    if GLOB_MAGIC.search(head.as_posix()):
        return f"{sid}.json matching {pattern}"
    return (head / f"{sid}.json").as_posix()


def read_segment_file(base, name, sid, errors):
    """One included segment with its id (the file name) first; problems go to errors."""
    try:
        seg = json.loads((Path(base) / name).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        errors.append(f"{name}: {e}")
        return {}
    if not isinstance(seg, dict):
        errors.append(f"{name}: expected one segment object")
        return {}
    if "id" in seg and seg["id"] != sid:
        errors.append(f"{name}: id {json.dumps(seg['id'], ensure_ascii=False)} differs from the file name")
    if not SEG_ID.fullmatch(sid):
        errors.append(f'{name}: id "{sid}" from the file name: expected letters, digits, _ and -')
    elif RESERVED_ID.fullmatch(sid):
        errors.append(f'{name}: id "{sid}" is reserved (seg-<digits> and music name the manifest\'s own items)')
    return {"id": sid, **{k: v for k, v in seg.items() if k != "id"}}


def locate(messages, origins):
    """Messages that start with segments[i] name the included file instead, e.g.
    "segments/intro.json: segment.say[1]: …"; a list storyboard's messages are returned unchanged."""
    out = []
    for msg in messages:
        m = LEADING_SEGMENT.match(msg)
        i = int(m.group(1)) if m else None
        if i is None or i >= len(origins) or origins[i]["path"] != "segment":
            out.append(msg)
        else:
            out.append(f"{origins[i]['file']}: segment{msg[m.end():]}")
    return out


def missing_ids(segments):
    """The errors piece, assemble and status stop on: every segment needs an id there (draft and build still
    name a segment without one seg-<i>)."""
    return [f"segments[{i}] has no id: piece, assemble and status need one on every segment "
            f"(seg-N changes when segments move)"
            for i, s in enumerate(segments) if not (isinstance(s, dict) and s.get("id"))]


def cap_frames(max_secs, fps):
    """The most frames a segment with this maxSecs may have."""
    return math.floor(max_secs * fps + EPS)


def over_cap(name, frames, max_secs, fps):
    """The message for a segment longer than its maxSecs, or None when it fits."""
    cap = cap_frames(max_secs, fps)
    if frames <= cap:
        return None
    return (f"segment {name}: {frames} frames ({frames / fps:.2f} s) over maxSecs {max_secs:g} "
            f"({cap} frames at {fps:g} fps)")


def say_items(say):
    """say as a list of raw items; a single string is one sentence."""
    if say is None:
        return []
    return [say] if isinstance(say, str) else list(say) if isinstance(say, list) else []


def is_pause(item):
    return isinstance(item, dict) and "pause" in public(item)


def is_sentence(item):
    return isinstance(item, str) or (isinstance(item, dict) and "text" in public(item))


def check_top(c, top):
    c.text(top, "title", "top", empty=True)
    c.text(top, "language", "top")
    c.text(top, "model", "top")
    c.text(top, "voice", "top")
    c.text(top, "style", "top")
    if "out" in top and not (isinstance(top["out"], str) and top["out"].endswith(".mp4") and len(top["out"]) > 4):
        c.err("top.out", "expected a path ending .mp4")
    c.num(top, "takes", "top", 0, 12, integer=True)
    check_shared_nums(c, top, "top")
    c.num(top, "maxMB", "top", gt=0)
    c.file(top, "lexicon", "top", always=True)
    if "lexicon" in top:
        check_lexicon(c, top["lexicon"])
    if "stress" in top and not isinstance(top["stress"], bool):  # false = no bg-stress marks, loudly
        c.err("top.stress", "expected true or false")


def check_lexicon(c, path):
    p = resolve(c.base, path) if isinstance(path, str) and path else None
    if p is None or not p.is_file():
        return
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        c.err("top.lexicon", f"{p}: {e}")
        return
    if not (isinstance(data, dict) and isinstance(data.get("spoken", {}), dict)
            and isinstance(data.get("voice_f0", {}), dict)):
        c.err("top.lexicon", f"{p}: expected {{\"spoken\": {{...}}, \"voice_f0\": {{...}}}}")


def check_shared_nums(c, obj, where):
    c.num(obj, "gap", where, 0, 5)
    c.num(obj, "pre", where, 0, 5)
    c.num(obj, "post", where, 0, 5)
    c.num(obj, "vfade", where, 0, 3)
    c.num(obj, "duck", where, 0, 60)
    c.num(obj, "open", where, 0, 60)


def check_video(c, video):
    v = c.keys(video, "video", VIDEO_DEFAULTS)
    if v is None:
        return
    for key, lo, hi in (("width", 320, 7680), ("height", 240, 4320)):
        c.num(v, key, "video", lo, hi, integer=True)
        if is_int(v.get(key)) and v[key] % 2:
            c.err(f"video.{key}", f"{v[key]} must be even")
    c.num(v, "fps", "video", 1, 60, integer=True)


def check_theme(c, theme):
    t = c.keys(theme, "theme", THEME_DEFAULTS)
    if t is None:
        return
    for key in ("accent", "accent2", "paper", "ink"):
        if key in t and not (isinstance(t[key], str) and is_colour(t[key])):
            c.err(f"theme.{key}", f"expected a CSS colour, got {t[key]!r}")
    for key in ("font", "fontFeatures", "fontCss"):
        c.text(t, key, "theme", empty=True)


def is_colour(value):
    """A hex colour, a CSS named colour, or a colour function whose arguments are numbers (a typo must not pass)."""
    v = value.strip()
    if HEX.match(v) or v.lower() in NAMED_COLOURS:
        return True
    m = FUNC.match(v)
    if not m:
        return False
    args = [a for a in re.split(r"[\s,/]+", m.group(2).strip()) if a]
    if m.group(1).lower() == "color":
        if not args or args[0].lower() not in COLOR_SPACES:
            return False
        args = args[1:]
    return 3 <= len(args) <= 4 and all(ARG.match(a) for a in args)


def check_recs(c, recs):
    r = c.keys(recs, "recs", set(public(recs)) if isinstance(recs, dict) else ())
    if r is None:
        return {}
    for name in r:
        if not NAME.match(name):
            c.err(f"recs.{name}", "a name is letters, digits, _ and -, starting with a letter or digit")
        c.file(r, name, "recs")
    return r


def check_slide_bed(c, bed, recs):
    b = c.keys(bed, "slideBed", ("clip", "at"), ("clip",))
    if b is None:
        return
    if "clip" in b and not (isinstance(b["clip"], str) and b["clip"] in recs):
        c.err("slideBed.clip", f"{b['clip']!r} is not a name in recs")
    c.num(b, "at", "slideBed", lo=0)


def check_music(c, music):
    m = c.keys(music, "music", {"file"} | set(MUSIC_DEFAULTS), ("file",))
    if m is None:
        return
    c.file(m, "file", "music")
    c.num(m, "under", "music", -60, 0)
    c.num(m, "open", "music", -60, 0)
    c.num(m, "from", "music", lo=0)
    c.num(m, "fadeIn", "music", 0, 10)
    c.num(m, "fadeOut", "music", 0, 10)
    c.num(m, "ramp", "music", 0.05, 2)


def check_slide(c, slide, where, recs):
    if isinstance(slide, dict) and "html" in public(slide):
        s = c.keys(slide, where, ("html",), ("html",))
        c.file(s, "html", where)
        return
    s = c.keys(slide, where, ("layout", "kicker", "title", "sub", "points", "img", "phone"), ("layout", "title"))
    if s is None:
        return
    c.choice(s, "layout", where, LAYOUTS)
    c.text(s, "title", where, empty=True)
    c.text(s, "kicker", where, empty=True)
    c.text(s, "sub", where, empty=True)
    if "points" in s and not (isinstance(s["points"], list) and all(isinstance(p, str) for p in s["points"])):
        c.err(f"{where}.points", "expected a list of strings")
    if s.get("layout") in ("points", "steps") and not (isinstance(s.get("points"), list) and s["points"]):
        c.err(f"{where}.points", f"required, non-empty, for layout {s['layout']}")
    if "phone" in s and not isinstance(s["phone"], bool):
        c.err(f"{where}.phone", "expected true or false")
    if "img" in s:
        img = s["img"]
        m = REC_AT.match(img) if isinstance(img, str) else None
        if m and m.group(1) not in recs:
            c.err(f"{where}.img", f"{m.group(1)!r} is not a name in recs")
        elif not m:
            c.file(s, "img", where)


def check_say(c, seg, where):
    say = seg.get("say")
    if "say" not in seg:
        return []
    if isinstance(say, str):
        if not say:
            c.err(f"{where}.say", "expected a non-empty string")
        return [say]
    if not (isinstance(say, list) and say):
        c.err(f"{where}.say", "expected a string or a non-empty list")
        return []
    for k, item in enumerate(say):
        w = f"{where}.say[{k}]"
        if isinstance(item, str):
            if not item:
                c.err(w, "expected a non-empty string")
        elif isinstance(item, dict) and "pause" in public(item):
            p = c.keys(item, w, ("pause",))
            c.num(p, "pause", w, 0.1, 30)
        elif isinstance(item, dict):
            t = c.keys(item, w, ("text", "tts"), ("text",))
            c.text(t, "text", w)
            c.text(t, "tts", w)
        else:
            c.err(w, "expected a sentence string, {\"text\"[, \"tts\"]} or {\"pause\": s}")
    return say


def check_caps(c, seg, where, n_say):
    if "caps" not in seg:
        return
    caps = seg["caps"]
    if not isinstance(caps, list):
        c.err(f"{where}.caps", "expected a list")
        return
    if len(caps) > n_say:
        c.err(f"{where}.caps", f"{len(caps)} captions for {n_say} say items")
    for k, cap in enumerate(caps):
        w = f"{where}.caps[{k}]"
        if cap is None or isinstance(cap, str):
            continue
        o = c.keys(cap, w, ("text", "kind", "pos", "arrow", "from"), ("text",))
        if o is None:
            continue
        c.text(o, "text", w, empty=True)
        c.choice(o, "kind", w, TONES)
        c.choice(o, "pos", w, CAP_POS)
        c.point(o, "arrow", w, inside=True)
        c.point(o, "from", w, inside=True)


def check_notes(c, seg, where):
    if "notes" not in seg:
        return
    notes = seg["notes"]
    if not isinstance(notes, list):
        c.err(f"{where}.notes", "expected a list")
        return
    for k, note in enumerate(notes):
        w = f"{where}.notes[{k}]"
        n = c.keys(note, w, ("at", "d", "text", "tone", "pos", "w", "arrow"), ("text", "at"))
        if n is None:
            continue
        c.text(n, "text", w, empty=True)
        at = n.get("at")
        m = PERCENT.match(at) if isinstance(at, str) else None
        if "at" in n and not ((is_num(at) and at >= 0) or (m and float(m.group(1)) <= 100)):
            c.err(f"{w}.at", "expected seconds >= 0 or \"NN%\" (0-100)")
        c.num(n, "d", w, gt=0)
        c.choice(n, "tone", w, TONES)
        c.point(n, "pos", w)
        c.point(n, "arrow", w)
        c.num(n, "w", w, 80, c.width, integer=True)


def check_clip_timing(c, seg, where, say):
    has = [k for k in ("from", "at", "find") if k in seg]
    if len(has) > 1:
        c.err(where, f"at most one of from, at, find (got {', '.join(has)})")
    c.num(seg, "from", where, lo=0)
    c.num(seg, "at", where, lo=0)
    c.text(seg, "find", where)
    c.num(seg, "n", where, lo=1, integer=True)
    c.num(seg, "before", where, lo=0)
    c.num(seg, "sync", where, lo=0, integer=True)
    c.num(seg, "lead", where, lo=0)
    if "sync" in seg and not ("at" in seg or "find" in seg):
        c.err(f"{where}.sync", "needs at or find")
    for k in ("n", "before"):
        if k in seg and "find" not in seg:
            c.err(f"{where}.{k}", "only with find")
    if "lead" in seg and "sync" not in seg:
        c.err(f"{where}.lead", "only with sync")
    if is_int(seg.get("sync")) and seg["sync"] >= len(say):
        c.err(f"{where}.sync", f"{seg['sync']} is not an index into say ({len(say)} items)")


def check_segment(c, raw, i, recs):
    where = f"segments[{i}]"
    seg = c.keys(raw, where, SEGMENT_KEYS)
    if seg is None:
        return None
    kinds = [k for k in KINDS if k in seg]
    if len(kinds) != 1:
        c.err(where, f"exactly one of slide, clip, scene, still (got {', '.join(kinds) or 'none'})")
    kind = kinds[0] if kinds else None
    if kind == "slide":
        check_slide(c, seg["slide"], f"{where}.slide", recs)
    elif kind == "clip":
        if not isinstance(seg["clip"], str) or seg["clip"] not in recs:
            c.err(f"{where}.clip", f"{seg['clip']!r} is not a name in recs")
    elif kind == "scene":
        s = c.keys(seg["scene"], f"{where}.scene", ("html", "query", "start"), ("html",))
        if s is not None:
            c.file(s, "html", f"{where}.scene")
            c.text(s, "query", f"{where}.scene", empty=True)
            c.num(s, "start", f"{where}.scene", lo=0)
    elif kind == "still":
        s = c.keys(seg["still"], f"{where}.still", ("file", "fit", "bg"), ("file",))
        if s is not None:
            c.file(s, "file", f"{where}.still")
            c.choice(s, "fit", f"{where}.still", ("cover", "contain"))
            c.choice(s, "bg", f"{where}.still", ("blur", "paper"))
    say = check_say(c, seg, where)
    check_caps(c, seg, where, len(say))
    check_notes(c, seg, where)
    c.text(seg, "voice", where)
    c.text(seg, "style", where)
    check_shared_nums(c, seg, where)
    c.num(seg, "secs", where, gt=0)
    c.num(seg, "maxSecs", where, gt=0)
    check_one_take(c, seg, where, say)
    if "music" in seg and not isinstance(seg["music"], bool):
        c.err(f"{where}.music", "expected true or false")
    c.text(seg, "label", where, empty=True)
    check_id(c, seg, where)
    c.choice(seg, "frame", where, ("auto", "full", "phone"))
    timing = [k for k in CLIP_TIMING if k in seg]
    if kind == "clip":
        check_clip_timing(c, seg, where, say)
    elif timing:
        c.err(where, f"clip timing keys only on a clip segment ({', '.join(timing)})")
    if "notes" in seg and kind == "slide":
        c.err(f"{where}.notes", "not on a slide")
    if "frame" in seg and kind not in ("clip", "still"):
        c.err(f"{where}.frame", "only on a clip or a still")
    if "label" in seg and kind != "clip":
        c.err(f"{where}.label", "only on a clip")
    if not say and "secs" not in seg:
        c.err(where, "a segment with no say needs secs")
    return seg


def check_one_take(c, seg, where, say):
    """oneTake: one TTS request for the whole segment, so its say holds sentences only."""
    if "oneTake" not in seg:
        return
    if not isinstance(seg["oneTake"], bool):
        c.err(f"{where}.oneTake", "expected true or false")
    elif seg["oneTake"]:
        pauses = [k for k, item in enumerate(say) if is_pause(item)]
        if pauses:
            c.err(f"{where}.oneTake", f"a oneTake segment holds no pause (say[{pauses[0]}])")


def check_id(c, seg, where):
    """The segment's id in the review manifest; without one the manifest names it seg-<i>."""
    if "id" not in seg:
        return
    sid = seg["id"]
    if not (isinstance(sid, str) and SEG_ID.fullmatch(sid)):
        c.err(f"{where}.id", "expected a string of letters, digits, _ and -")
    elif RESERVED_ID.fullmatch(sid):
        c.err(f"{where}.id", f"{sid!r} is reserved (seg-<digits> and music name the manifest's own items)")


def check_ids_unique(c, segs):
    seen = {}
    for i, seg in enumerate(segs):
        sid = seg.get("id") if isinstance(seg, dict) else None
        if not isinstance(sid, str):
            continue
        if sid in seen:
            c.err(f"segments[{i}].id", f"{sid!r} is already the id of segments[{seen[sid]}]")
        else:
            seen[sid] = i


def validate(data, base, media=True):
    """(errors, warnings) for a raw storyboard; media=False skips every media file but still checks the lexicon."""
    if not isinstance(data, dict):
        return ["top: expected an object"], []
    top = public(data)
    video = top.get("video") if isinstance(top.get("video"), dict) else {}
    w, h = video.get("width", 1920), video.get("height", 1080)
    c = Checker(Path(base), media, w if is_int(w) else 1920, h if is_int(h) else 1080)
    allowed = {"segments", "out", "title", "language", "lexicon", "model", "voice", "style", "video", "theme",
               "recs", "slideBed", "music", "stress"} | set(TOP_DEFAULTS) | {"gap", "pre", "post", "vfade", "duck", "open"}
    c.keys(top, "top", allowed, ("segments",))
    check_top(c, top)
    if "video" in top:
        check_video(c, top["video"])
    if "theme" in top:
        check_theme(c, top["theme"])
    recs = check_recs(c, top["recs"]) if "recs" in top else {}
    if "slideBed" in top:
        check_slide_bed(c, top["slideBed"], recs)
    if "music" in top:
        check_music(c, top["music"])
    segs = top.get("segments")
    if "segments" in top and not (isinstance(segs, list) and segs):
        c.err("top.segments", "expected a non-empty list")
        segs = []
    checked = [check_segment(c, s, i, recs) for i, s in enumerate(segs or [])]
    check_ids_unique(c, checked)
    check_music_segments(c, top, checked)
    warnings = [] if c.errors else collect_warnings(top, checked)
    return c.errors, warnings


def check_music_segments(c, top, segs):
    """Music plays only in the segments marked "music": true (since 0.6.0); the top-level block names the file."""
    marked = [i for i, s in enumerate(segs) if isinstance(s, dict) and s.get("music") is True]
    if "music" in top and not marked:
        c.err("music", 'since 0.6.0 the music plays only in segments with "music": true; add it to the segments '
                       'that should have music, or remove the block')
    if "music" not in top:
        for i in marked:
            c.err(f"segments[{i}].music", "needs the top-level music block with the file")


def collect_warnings(top, segs):
    """Things that build but usually sound wrong. Timing is not known here, so it is estimated."""
    out = []
    prev_last, prev_voice = None, None
    for i, seg in enumerate(segs):
        items = say_items(seg.get("say"))
        caps = seg.get("caps", [])
        noted = noted_pauses(seg, top, items)
        for k, item in enumerate(items):
            cap = caps[k] if k < len(caps) else None
            if is_pause(item) and cap is None and k not in noted:
                out.append(f"segments[{i}].say[{k}]: a pause with neither a caption nor a note over it")
            if k and is_pause(item) and is_pause(items[k - 1]):
                out.append(f"segments[{i}].say[{k}]: two pauses back to back")
        if items and prev_last is not None and is_pause(items[0]) and is_pause(prev_last):
            out.append(f"segments[{i}]: two pauses adjacent across the join with segments[{i - 1}]")
        prev_last = items[-1] if items else None
        if is_num(seg.get("secs")) and is_num(seg.get("maxSecs")) and seg["secs"] > seg["maxSecs"]:
            out.append(f"segments[{i}]: secs {seg['secs']:g} over maxSecs {seg['maxSecs']:g}")
        sentences = [x for x in items if is_sentence(x)]
        if len(items) == 1 and sentences:
            chars = len(speak_of(sentences[0]))
            if chars * SECS_PER_CHAR < SHORT_SEGMENT:
                out.append(f"segments[{i}]: one sentence of about {chars * SECS_PER_CHAR:.1f} s ({chars} chars) "
                           f"leaves a hole in the voice; lengthen it or join it to a neighbour")
        # A narrator change inside a run of fading joins sounds like one section with two voices.
        if effective(seg, top, "vfade", TOP_DEFAULTS["vfade"]) == 0:
            prev_voice = None
        elif sentences:
            voice = effective(seg, top, "voice", VOICE)
            if prev_voice is not None and voice != prev_voice:
                out.append(f"segments[{i}]: voice changes {prev_voice} -> {voice} inside a run of segments with "
                           f"vfade > 0; change narrators at a hard cut (vfade 0)")
            prev_voice = voice
    return out


def noted_pauses(seg, top, items):
    """Indexes of pauses a note lies over, on voice lengths estimated from the text (the wavs do not exist yet);
    timeline() repeats the same overlap rule on the real lengths when it fills a pause's caption."""
    notes = seg.get("notes") or []
    if not notes:
        return set()
    norm_items = [{"kind": "pause", "secs": x["pause"]} if is_pause(x) else {"kind": "say"} for x in items]
    lens = [0.0 if is_pause(x) else len(speak_of(x)) * SECS_PER_CHAR for x in items]
    pre = effective(seg, top, "pre", TOP_DEFAULTS["pre"])
    lay = layout_voice(norm_items, lens, effective(seg, top, "gap", TOP_DEFAULTS["gap"]))
    voice_len = lay[-1]["b"] if lay else 0.0
    d = segment_duration(voice_len, seg.get("secs"), pre, effective(seg, top, "post", TOP_DEFAULTS["post"]), 1000)
    windows = [note_window({"d": None, **public(n)}, 0.0, d, pre, voice_len) for n in notes]
    return {k for k, x in enumerate(lay) if x["pause"]
            and any(w["a"] < pre + x["b"] and w["b"] > pre + x["a"] for w in windows)}


def speak_of(item):
    if isinstance(item, str):
        return item
    return item.get("tts") or item["text"]


def effective(seg, top, key, default=None):
    """The segment's value if it sets the key, else the top level's (gap, pre, post, vfade, duck, open, voice, style)."""
    if key in seg:
        return seg[key]
    return top.get(key, default)


def normalize(data, sb_path):
    """A copy of a valid storyboard with every default filled, every path absolute and say/caps in one form.

    Segment-level gap/pre/post/vfade/duck/open/voice/style stay absent unless set: read them with effective().
    Each segment gains "kind"; say becomes [{"kind": "say", "text", "speak"} | {"kind": "pause", "secs"}];
    caps becomes a list parallel to say of None | {"text", "kind", "pos", "arrow", "from"}."""
    sb_path = Path(sb_path).resolve()
    base = sb_path.parent
    top = strip(copy.deepcopy(data))
    language = top.setdefault("language", LANGUAGE)
    out = resolve(base, top.get("out") or sb_path.stem + ".mp4")
    top["out"] = str(out)
    top.setdefault("title", out.stem)
    top["lexicon"] = str(resolve(base, top["lexicon"])) if top.get("lexicon") else None
    top.setdefault("model", tts.MODEL)
    top.setdefault("voice", VOICE)
    top.setdefault("stress", True)  # build.py stresses Bulgarian lines with bg-stress unless false
    if "style" not in top:
        top["style"] = STYLE_PITCH.format(language=language)
    for k, v in TOP_DEFAULTS.items():
        top.setdefault(k, v)
    top["video"] = {**VIDEO_DEFAULTS, **top.get("video", {})}
    top["theme"] = {**THEME_DEFAULTS, **top.get("theme", {})}
    top["recs"] = {k: str(resolve(base, v)) for k, v in top.get("recs", {}).items()}
    if "slideBed" in top:
        top["slideBed"] = {"at": 0, **top["slideBed"]}
    else:
        top["slideBed"] = None
    if "music" in top:
        top["music"] = {**MUSIC_DEFAULTS, **top["music"], "file": str(resolve(base, top["music"]["file"]))}
    else:
        top["music"] = None
    top["segments"] = [normalize_segment(s, base) for s in top["segments"]]
    return top


def strip(obj):
    """Drops _comment keys at every level."""
    if isinstance(obj, dict):
        return {k: strip(v) for k, v in obj.items() if not k.startswith("_")}
    if isinstance(obj, list):
        return [strip(v) for v in obj]
    return obj


def normalize_segment(seg, base):
    kind = next(k for k in KINDS if k in seg)
    seg["kind"] = kind
    if kind == "slide":
        s = seg["slide"]
        if "html" in s:
            s["html"] = str(resolve(base, s["html"]))
        else:
            s.setdefault("points", [])
            s.setdefault("phone", False)
            img = s.get("img")
            if isinstance(img, str) and not REC_AT.match(img):
                s["img"] = str(resolve(base, img))
    elif kind == "scene":
        seg["scene"] = {"query": "", "start": 0, **seg["scene"]}
        seg["scene"]["html"] = str(resolve(base, seg["scene"]["html"]))
    elif kind == "still":
        seg["still"] = {"fit": "cover", "bg": "blur", **seg["still"]}
        seg["still"]["file"] = str(resolve(base, seg["still"]["file"]))
    if kind in ("clip", "still"):
        seg.setdefault("frame", "auto")
    items = []
    for item in say_items(seg.get("say")):
        if is_pause(item):
            items.append({"kind": "pause", "secs": item["pause"]})
        else:
            text = item if isinstance(item, str) else item["text"]
            items.append({"kind": "say", "text": text, "speak": speak_of(item)})
    seg["say"] = items
    caps = [normalize_cap(c) for c in seg.get("caps", [])]
    seg["caps"] = caps + [None] * (len(items) - len(caps))
    seg["notes"] = [{"d": None, "tone": "info", "pos": None, "w": 760, "arrow": None, **n} for n in seg.get("notes", [])]
    if "find" in seg:
        seg.setdefault("n", 1)
        seg.setdefault("before", 2)
    if "sync" in seg:
        seg.setdefault("lead", LEAD[items[seg["sync"]]["kind"]])
    return seg


def normalize_cap(cap):
    if cap is None:
        return None
    if isinstance(cap, str):
        cap = {"text": cap}
    return {"kind": "info", "pos": "bottom", "arrow": None, "from": None, **cap}


def cache_key(*, model, voice, style, spoken, takes, target_f0, temperature, seed, transport, trim, loudnorm):
    """16 hex chars naming one generated sentence; every input that changes the wav is in it, the caption is not.

    spoken is the text after the lexicon (a stress fix must miss the old take); takes is the effective count,
    tts.take_count on the text before the lexicon; target_f0 is voice_f0.get(voice), None for a voice in neither
    the lexicon nor the default table and None for one take; temperature and seed are None on the interactions
    transport, which sends neither."""
    blob = json.dumps([model, voice, style, spoken, takes, target_f0, temperature, seed, transport, trim, loudnorm],
                      ensure_ascii=False)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def layout_voice(items, durations, gap):
    """[{"a", "b", "pause"}] relative to the voice start: a sentence lasts its wav, sentences are gap apart.

    durations is parallel to items; a pause's entry is not read (its secs is its length). A pause replaces the
    gap on both sides, so a leading, trailing or inner pause adds no gap."""
    out, t = [], 0.0
    for k, item in enumerate(items):
        pause = item["kind"] == "pause"
        if k and not pause and items[k - 1]["kind"] != "pause":
            t += gap
        length = float(item["secs"]) if pause else float(durations[k])
        out.append({"a": t, "b": t + length, "pause": pause})
        t += length
    return out


def segment_duration(voice_len, secs, pre, post, fps):
    """Whole frames, so the picture and the sound of every piece end together; secs counts as in the final build."""
    need = max(secs or 0.0, voice_len + pre + post if voice_len else 0.0)
    frames = math.ceil(round(need * fps, 6))  # the rounding keeps 1.1 s at 30 fps at 33 frames, not 34
    return (max(1, frames) if need > 0 else 0) / fps


def timeline(norm, durations, fps, has_audio=None):
    """The timeline's "segments" with absolute times from normalized data and the wav length of every (segment, item) sentence;
    in a oneTake segment the entry is the sentence's (a, b) in the segment's one take instead (one_take_layout).

    lvl is None (build measures the source); a pause without a caption takes the text of a note over it.
    has_audio maps a recs name to whether its file has an audio stream (rec_audio()); a name missing or None
    counts as sound, so the voice draft, made before any recording exists, assumes every clip has its sound."""
    rows, start = [], 0.0
    for i, seg in enumerate(norm["segments"]):
        items = seg["say"]
        pre, post = effective(seg, norm, "pre"), effective(seg, norm, "post")
        if seg.get("oneTake"):
            lay = one_take_layout(i, items, durations)
        else:
            lens = [it["secs"] if it["kind"] == "pause" else durations[(i, k)] for k, it in enumerate(items)]
            lay = layout_voice(items, lens, effective(seg, norm, "gap"))
        voice_len = lay[-1]["b"] if lay else 0.0
        d = segment_duration(voice_len, seg.get("secs"), pre, post, fps)
        at = start
        notes = [note_window(n, at, d, pre, voice_len) for n in seg["notes"]]
        sents = []
        for k, (it, x) in enumerate(zip(items, lay, strict=True)):
            a, b = at + pre + x["a"], at + pre + x["b"]
            cap = seg["caps"][k]["text"] if seg["caps"][k] else None
            if it["kind"] == "pause":
                if cap is None:
                    cap = next((n["text"] for n in notes if n["a"] < b and n["b"] > a), None)
                sents.append({"a": a, "b": b, "pause": True, "text": None, "cap": cap})
            else:
                sents.append({"a": a, "b": b, "text": it["text"], "cap": cap})
        row = {"i": i, "at": at, "d": d, "kind": seg["kind"], "label": label(seg),
               "voice": effective(seg, norm, "voice"), "duck": effective(seg, norm, "duck"),
               "open": effective(seg, norm, "open"), "bed": bed(seg, norm, has_audio or {}), "lvl": None,
               "music": bool(seg.get("music")), "sents": sents, "notes": notes, "quiet": quiet(at, d, pre, sents)}
        check_row(row)
        rows.append(row)
        start = at + d
    return rows


def one_take_layout(i, items, durations):
    """A oneTake segment's sentences at the times of the split of its one take: durations[(i, k)] is (a, b) in take
    time (build.py, tts/<key>.split.json). The take is the voice as is, so no gap is added; it holds no pause."""
    lay = []
    for k, item in enumerate(items):
        span = durations.get((i, k)) if item["kind"] == "say" else None
        if not (isinstance(span, (tuple, list)) and len(span) == 2):
            raise ValueError(f"segment {i}: oneTake needs the split times (a, b) of each sentence, item {k} has "
                             f"{'a pause' if item['kind'] == 'pause' else repr(span)}")
        lay.append({"a": float(span[0]), "b": float(span[1]), "pause": False})
    return lay


def note_window(note, at, d, pre, voice_len):
    """Seconds count from the segment start, "NN%" from the voice start over its length (the source's rule)."""
    m = PERCENT.match(note["at"]) if isinstance(note["at"], str) else None
    rel = pre + voice_len * float(m.group(1)) / 100 if m else float(note["at"])
    a = at + min(rel, d)
    b = at + d if note.get("d") is None else min(at + d, a + note["d"])
    return {"a": a, "b": b, "text": note["text"]}


def quiet(at, d, pre, sents):
    """Voice-free intervals that are expected: the lead-in, the gaps, the pauses and the tail; all of it with no say."""
    if not sents:
        return [[at, at + d]]
    out, t = [], at
    for s in sents:
        if s["a"] > t + EPS:
            out.append([t, s["a"]])
        if s.get("pause"):
            out.append([s["a"], s["b"]])
        t = s["b"]
    if at + d > t + EPS:
        out.append([t, at + d])
    return out


def check_row(row):
    """The invariant every consumer relies on: each interval lies inside its segment."""
    lo, hi = row["at"], row["at"] + row["d"]
    for s in row["sents"] + row["notes"] + [{"a": a, "b": b} for a, b in row["quiet"]]:
        if not (lo - EPS <= s["a"] <= s["b"] + EPS and s["b"] <= hi + EPS):
            raise AssertionError(f"segment {row['i']}: [{s['a']}, {s['b']}] outside [{lo}, {hi}]")


def label(seg):
    kind = seg["kind"]
    if kind == "clip":
        if "from" in seg:
            return f"{seg['clip']} from {seg['from']:.1f} s"
        if "at" in seg:
            return f"{seg['clip']} at {seg['at']:.1f} s"
        if "find" in seg:
            return f"{seg['clip']} find #{seg['n']}"
        return f"{seg['clip']} from 0.0 s"
    if kind == "slide":
        return "slide html" if "html" in seg["slide"] else f"slide {seg['slide']['layout']}"
    return f"{kind} {Path(seg[kind]['html' if kind == 'scene' else 'file']).name}"


def bed(seg, norm, has_audio):
    """What plays under the voice; a recording without an audio stream is no bed, so check allows its silence."""
    if seg["kind"] == "clip":
        return "none" if has_audio.get(seg["clip"]) is False else "source"
    slide_bed = norm.get("slideBed")
    return "slideBed" if slide_bed and has_audio.get(slide_bed["clip"]) is not False else "none"


def rec_audio(norm):
    """{recs name: True/False} from ffprobe, None when the file or ffprobe is missing (then counted as sound)."""
    out = {}
    for name, path in norm["recs"].items():
        if not Path(path).is_file():
            out[name] = None
            continue
        try:
            r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                                "-of", "csv=p=0", path], capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            out[name] = None
            continue
        out[name] = bool(r.stdout.strip()) if r.returncode == 0 else None
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description="Validate a pitch-video storyboard.")
    p.add_argument("storyboard")
    p.add_argument("--no-media", action="store_true", help="do not check recordings, scenes, stills, slides, music")
    a = p.parse_args(argv)
    try:
        data, origins = load_with_origins(a.storyboard)
    except ValueError as e:
        for line in str(e).splitlines():
            print(f"error: {line}", file=sys.stderr)
        return 2
    errors, warnings = validate(data, Path(a.storyboard).resolve().parent, media=not a.no_media)
    for e in locate(errors, origins):
        print(f"error: {e}", file=sys.stderr)
    for w in locate(warnings, origins):
        print(f"warning: {w}", file=sys.stderr)
    if errors:
        return 2
    segs = data["segments"]
    sentences = sum(1 for s in segs for x in say_items(s.get("say")) if is_sentence(x))
    print(f"OK {len(segs)} segments, {sentences} sentences")
    return 0


if __name__ == "__main__":
    sys.exit(main())
