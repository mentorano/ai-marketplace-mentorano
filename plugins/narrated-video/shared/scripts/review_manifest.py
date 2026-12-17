#!/usr/bin/env python3
"""The review manifest: the contract between the video skills and the video-review app.

A manifest is `<stem>.manifest.json` next to the video. It lists the elements the video is built from
as timeline tracks (segments or chapters, narration, captions, music, app sound), each item with its
times on the final video and a `ref` to the input that produced it, plus how to rebuild the video.
Every relative path inside a manifest (`video`, `stems[].path`, `inputs[].path`, `ref.file`,
`rebuild.cwd`, the values of `rebuild.env`, `tts`, `piece.path`, the values of `piece.stems`) is relative to
the folder of the manifest file.

A manifest written by pitch-video `build.py assemble` also has a top-level `tts` (the take folder) and a
`piece` object on each item of the chapter track (the per-segment piece the video was joined from: `mode`,
`gen`, `path`, `stems`, `keys` {take, picture, mix}, `takes` [{item, key, sha1}], `standIn`). Both are
optional; a manifest without them stays valid.

Stdlib only. The skills import it; the review app reads what it writes.

    validate(doc) -> list[str]      every problem, one line each; [] = valid
    write(path, doc) -> None        validates (ValueError when invalid), writes atomically
    load(path) -> dict              reads and validates (ValueError on problems)
    rebase(doc, from_dir, to_dir)   a copy whose relative paths resolve from to_dir to the same files
"""
import copy
import json
import math
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath

FORMAT = "narrated-video-manifest"
VERSION = 1
KINDS = ("chapter", "narration", "caption", "music", "source")
# The kinds whose sound is a component of the final mix: with stems, each such track has one stem.
AUDIO_KINDS = ("narration", "music", "source")
TIMINGS = ("exact", "estimated")
# Times are rounded to 3 decimals, so an end may pass the rounded duration by half a millisecond.
EPS = 0.001
BUILT_AT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z")
# The music track's item ids, one per run of music segments: music, music.2, music.3 …; no item of another track
# may take one (a segment id cannot hold a dot, and storyboard.py refuses `music` as a segment id).
RESERVED = re.compile(r"^music(\.\d+)?$")
# Piece fields (build.py assemble): stage keys are 16 hex, a take's content sha1 is 40 hex; a generation is
# 16 hex with an optional `.n`, n >= 2 (`build.py piece --force` builds a new `<gen>.<n>/` beside `<gen>/`).
HEX16 = re.compile(r"[0-9a-f]{16}")
GEN = re.compile(r"[0-9a-f]{16}(\.([2-9]|[1-9][0-9]+))?")
HEX40 = re.compile(r"[0-9a-f]{40}")
PIECE_MODES = ("draft", "final")
STAGES = ("take", "picture", "mix")
# A stand-in is a slate for a segment with no built piece: it names no files and no keys.
STAND_IN_ABSENT = ("path", "gen", "stems", "keys", "takes")


def _num(v):
    # NaN and infinity are not times and are not valid JSON for the browser.
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _text(v):
    return isinstance(v, str) and v != ""


def _relative(v):
    if not _text(v) or v.startswith("~"):
        return False
    return not (PurePosixPath(v).is_absolute() or PureWindowsPath(v).is_absolute() or PureWindowsPath(v).drive)


def _path_problem(where, v):
    if not _text(v):
        return f"{where}: must be a non-empty string"
    if not _relative(v):
        return f"{where}: must be a relative path, got {v!r}"
    return None


def _check_top(doc, out):
    if doc.get("format") != FORMAT:
        out.append(f"format: must be {FORMAT!r}, got {doc.get('format')!r}")
    if doc.get("version") != VERSION:
        out.append(f"version: must be {VERSION}, got {doc.get('version')!r}")
    if not _text(doc.get("skill")):
        out.append("skill: must be a non-empty string")
    p = _path_problem("video", doc.get("video"))
    if p:
        out.append(p)
    dur = doc.get("duration")
    if not _num(dur) or dur <= 0:
        out.append(f"duration: must be a number > 0, got {dur!r}")
    for key in ("width", "height"):
        if key in doc and not (isinstance(doc[key], int) and not isinstance(doc[key], bool) and doc[key] > 0):
            out.append(f"{key}: must be an integer > 0, got {doc[key]!r}")
    if "fps" in doc and not (_num(doc["fps"]) and doc["fps"] > 0):
        out.append(f"fps: must be a number > 0, got {doc['fps']!r}")
    if "draft" in doc and not isinstance(doc["draft"], bool):
        out.append(f"draft: must be true or false, got {doc['draft']!r}")
    built = doc.get("built_at")
    if not (isinstance(built, str) and BUILT_AT.fullmatch(built) and _real_time(built)):
        out.append(f"built_at: must be a UTC ISO time with microseconds (YYYY-MM-DDTHH:MM:SS.ffffffZ), got {built!r}")
    if "tts" in doc:
        p = _path_problem("tts", doc["tts"])
        if p:
            out.append(p)


def _real_time(s):
    try:
        datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError:
        return False
    return True


def _check_inputs(doc, out):
    inputs = doc.get("inputs")
    if not isinstance(inputs, list):
        out.append("inputs: must be a list")
        return
    for n, inp in enumerate(inputs):
        if not isinstance(inp, dict):
            out.append(f"inputs[{n}]: must be an object")
            continue
        if not _text(inp.get("role")):
            out.append(f"inputs[{n}].role: must be a non-empty string")
        p = _path_problem(f"inputs[{n}].path", inp.get("path"))
        if p:
            out.append(p)


def _check_rebuild(doc, out):
    rb = doc.get("rebuild")
    if not isinstance(rb, dict):
        out.append("rebuild: must be an object {cwd, env, commands}")
        return
    p = _path_problem("rebuild.cwd", rb.get("cwd"))
    if p:
        out.append(p)
    env = rb.get("env")
    if not isinstance(env, dict):
        out.append("rebuild.env: must be an object")
    else:
        for k, v in env.items():
            if not isinstance(v, str):
                out.append(f"rebuild.env.{k}: must be a string")
            elif not _relative(v):
                out.append(f"rebuild.env.{k}: must be a relative path, got {v!r}")
    cmds = rb.get("commands")
    if not (isinstance(cmds, list) and cmds and all(_text(c) for c in cmds)):
        out.append("rebuild.commands: must be a non-empty list of non-empty strings")


def _check_item(where, item, dur, out):
    if not _text(item.get("id")):
        out.append(f"{where}.id: must be a non-empty string")
    a, b = item.get("a"), item.get("b")
    if not (_num(a) and _num(b)):
        out.append(f"{where}: a and b must be numbers, got a={a!r} b={b!r}")
    else:
        if a >= b:
            out.append(f"{where}: a must be < b, got a={a} b={b}")
        if _num(dur) and (a < 0 or b > dur + EPS):
            out.append(f"{where}: a..b {a}..{b} is outside [0, {dur}]")
    if not isinstance(item.get("text"), str):
        out.append(f"{where}.text: must be a string")
    for key in ("say", "voice", "parent"):
        if key in item and not _text(item[key]):
            out.append(f"{where}.{key}: must be a non-empty string when set")
    ref = item.get("ref")
    if not isinstance(ref, dict):
        out.append(f"{where}.ref: required, an object {{file, path}}")
        return
    p = _path_problem(f"{where}.ref.file", ref.get("file"))
    if p:
        out.append(p)
    if not _text(ref.get("path")):
        out.append(f"{where}.ref.path: must be a non-empty string")


def _check_tracks(doc, out):
    """Checks the tracks and items; returns {track id: kind} and all item ids for the later checks."""
    tracks = doc.get("tracks")
    kinds, seen, parents = {}, {}, []
    if not isinstance(tracks, list) or not tracks:
        out.append("tracks: must be a non-empty list")
        return kinds, seen
    dur = doc.get("duration")
    for t, track in enumerate(tracks):
        tw = f"tracks[{t}]"
        if not isinstance(track, dict):
            out.append(f"{tw}: must be an object")
            continue
        tid = track.get("id")
        if not _text(tid):
            out.append(f"{tw}.id: must be a non-empty string")
        elif tid in kinds:
            out.append(f"{tw}.id: {tid!r} is used by another track")
        else:
            kinds[tid] = track.get("kind")
        if track.get("kind") not in KINDS:
            out.append(f"{tw}.kind: must be one of {', '.join(KINDS)}, got {track.get('kind')!r}")
        if not _text(track.get("label")):
            out.append(f"{tw}.label: must be a non-empty string")
        if track.get("timing") not in TIMINGS:
            out.append(f"{tw}.timing: must be exact or estimated, got {track.get('timing')!r}")
        items = track.get("items")
        if not isinstance(items, list) or not items:
            out.append(f"{tw}.items: must be a non-empty list (a track with no items is left out)")
            continue
        for i, item in enumerate(items):
            iw = f"{tw}.items[{i}]"
            if not isinstance(item, dict):
                out.append(f"{iw}: must be an object")
                continue
            _check_item(iw, item, dur, out)
            iid = item.get("id")
            if _text(iid):
                if iid in seen:
                    out.append(f"{iw}.id: {iid!r} is already used at {seen[iid]} (ids are unique across all tracks)")
                else:
                    seen[iid] = iw
                if RESERVED.fullmatch(iid) and track.get("kind") != "music":
                    out.append(f"{iw}.id: {iid!r} is reserved for the music track")
            if _text(item.get("parent")):
                parents.append((iw, item["parent"]))
    for iw, parent in parents:
        if parent not in seen:
            out.append(f"{iw}.parent: {parent!r} names no item of this manifest")
    return kinds, seen


def _check_stems(doc, kinds, out):
    stems = doc.get("stems")
    if stems is None or stems == []:
        return
    if not isinstance(stems, list):
        out.append("stems: must be a list")
        return
    covered = {}
    for n, stem in enumerate(stems):
        sw = f"stems[{n}]"
        if not isinstance(stem, dict):
            out.append(f"{sw}: must be an object")
            continue
        p = _path_problem(f"{sw}.path", stem.get("path"))
        if p:
            out.append(p)
        track = stem.get("track")
        if not _text(track):
            out.append(f"{sw}.track: must be a non-empty string, got {track!r}")
        elif track in covered:
            out.append(f"{sw}.track: {track!r} already has a stem at {covered[track]}")
        elif track not in kinds:
            # A sound component with no items has no track (pitch: no segment has a bed, but the
            # build still writes a silent .source.wav); its stem is listed all the same.
            covered[track] = sw
        elif kinds[track] not in AUDIO_KINDS:
            out.append(f"{sw}.track: {track!r} is a {kinds[track]} track, not a sound component")
        else:
            covered[track] = sw
    # All or nothing: with stems, every sound component of the final mix has its stem.
    for tid, kind in kinds.items():
        if kind in AUDIO_KINDS and tid not in covered:
            out.append(f"stems: the {kind} track {tid!r} has no stem (stems are all or nothing)")


def _hex(v, pattern):
    return isinstance(v, str) and pattern.fullmatch(v) is not None


def _check_piece_files(where, piece, out):
    p = _path_problem(f"{where}.path", piece.get("path"))
    if p:
        out.append(p)
    if not _hex(piece.get("gen"), GEN):
        out.append(f"{where}.gen: must be 16 lower-case hex with an optional .n (n >= 2), got {piece.get('gen')!r}")
    stems = piece.get("stems")
    if not isinstance(stems, dict):
        out.append(f"{where}.stems: must be an object {{track: path}}")
    else:
        for k, v in stems.items():
            p = _path_problem(f"{where}.stems.{k}", v)
            if p:
                out.append(p)


def _check_piece_keys(where, piece, narration, out):
    keys = piece.get("keys")
    if not isinstance(keys, dict):
        out.append(f"{where}.keys: must be an object {{{', '.join(STAGES)}}}")
    else:
        for stage in STAGES:
            if not _hex(keys.get(stage), HEX16):
                out.append(f"{where}.keys.{stage}: must be 16 lower-case hex, got {keys.get(stage)!r}")
        for k, v in keys.items():
            if k not in STAGES and not _hex(v, HEX16):
                out.append(f"{where}.keys.{k}: must be 16 lower-case hex, got {v!r}")
    takes = piece.get("takes")
    if not isinstance(takes, list):
        out.append(f"{where}.takes: must be a list")
        return
    for n, take in enumerate(takes):
        tw = f"{where}.takes[{n}]"
        if not isinstance(take, dict):
            out.append(f"{tw}: must be an object {{item, key, sha1}}")
            continue
        if not isinstance(take.get("item"), str) or take["item"] not in narration:
            out.append(f"{tw}.item: {take.get('item')!r} names no narration item of this manifest")
        if not _hex(take.get("key"), HEX16):
            out.append(f"{tw}.key: must be 16 lower-case hex, got {take.get('key')!r}")
        if not _hex(take.get("sha1"), HEX40):
            out.append(f"{tw}.sha1: must be 40 lower-case hex, got {take.get('sha1')!r}")


def _check_piece(where, piece, narration, out):
    if not isinstance(piece, dict):
        out.append(f"{where}: must be an object")
        return
    stand_in = piece.get("standIn", False)
    if not isinstance(stand_in, bool):
        out.append(f"{where}.standIn: must be true or false, got {stand_in!r}")
        return
    if "mode" in piece and piece["mode"] not in PIECE_MODES:
        out.append(f"{where}.mode: must be one of {', '.join(PIECE_MODES)}, got {piece['mode']!r}")
    if stand_in:
        extra = [k for k in STAND_IN_ABSENT if k in piece]
        if extra:
            out.append(f"{where}: a stand-in has no {', '.join(extra)}")
        return
    _check_piece_files(where, piece, out)
    _check_piece_keys(where, piece, narration, out)


def _check_pieces(doc, out):
    """`piece` only on chapter items, each valid; its takes name narration items (any track order)."""
    all_tracks = doc.get("tracks") if isinstance(doc.get("tracks"), list) else []
    tracks = [(t, track) for t, track in enumerate(all_tracks)
              if isinstance(track, dict) and isinstance(track.get("items"), list)]
    narration = {it.get("id") for _, track in tracks if track.get("kind") == "narration"
                 for it in track["items"] if isinstance(it, dict) and _text(it.get("id"))}
    for t, track in tracks:
        for i, item in enumerate(track["items"]):
            if not isinstance(item, dict) or "piece" not in item:
                continue
            where = f"tracks[{t}].items[{i}].piece"
            if track.get("kind") != "chapter":
                out.append(f"{where}: only an item of a chapter track has a piece")
                continue
            _check_piece(where, item["piece"], narration, out)


def validate(doc):
    """Every problem of a manifest, one line each; an empty list means valid."""
    if not isinstance(doc, dict):
        return ["manifest: must be a JSON object"]
    out = []
    _check_top(doc, out)
    _check_inputs(doc, out)
    _check_rebuild(doc, out)
    kinds, _ = _check_tracks(doc, out)
    _check_stems(doc, kinds, out)
    _check_pieces(doc, out)
    return out


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def write(path, doc):
    """Validates `doc` and writes it atomically to `path` (temp file in the same folder + os.replace).

    `built_at` is set to now when the doc has none; a given one is kept (an archived copy keeps its own).
    Raises ValueError with the joined problems when the doc is invalid; nothing is written then.
    """
    if isinstance(doc, dict) and "built_at" not in doc:
        doc = {**doc, "built_at": _now()}
    problems = validate(doc)
    if problems:
        raise ValueError(f"invalid manifest {path}:\n" + "\n".join(problems))
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def load(path):
    """Reads and validates a manifest; raises ValueError on unreadable JSON or any problem."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except ValueError as e:
        raise ValueError(f"manifest {path} is not valid JSON: {e}") from e
    problems = validate(doc)
    if problems:
        raise ValueError(f"invalid manifest {path}:\n" + "\n".join(problems))
    return doc


def rebase(doc, from_dir, to_dir):
    """A copy of `doc` whose relative paths resolve from `to_dir` to the files they named from `from_dir`."""
    src, dst = os.path.abspath(from_dir), os.path.abspath(to_dir)

    def move(p):
        if not isinstance(p, str) or not _relative(p):
            return p
        return Path(os.path.relpath(os.path.normpath(os.path.join(src, p)), dst)).as_posix()

    out = copy.deepcopy(doc)
    if "video" in out:
        out["video"] = move(out["video"])
    if "tts" in out:
        out["tts"] = move(out["tts"])
    for entry in (out.get("stems") or []) + (out.get("inputs") or []):
        if isinstance(entry, dict) and "path" in entry:
            entry["path"] = move(entry["path"])
    for track in out.get("tracks") or []:
        for item in (track.get("items") if isinstance(track, dict) else None) or []:
            ref = item.get("ref") if isinstance(item, dict) else None
            if isinstance(ref, dict) and "file" in ref:
                ref["file"] = move(ref["file"])
            piece = item.get("piece") if isinstance(item, dict) else None
            if isinstance(piece, dict):
                if "path" in piece:
                    piece["path"] = move(piece["path"])
                if isinstance(piece.get("stems"), dict):
                    piece["stems"] = {k: move(v) for k, v in piece["stems"].items()}
    rb = out.get("rebuild")
    if isinstance(rb, dict):
        if "cwd" in rb:
            rb["cwd"] = move(rb["cwd"])
        if isinstance(rb.get("env"), dict):
            rb["env"] = {k: move(v) for k, v in rb["env"].items()}
    return out
