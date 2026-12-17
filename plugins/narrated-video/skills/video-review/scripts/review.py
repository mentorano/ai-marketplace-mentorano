#!/usr/bin/env python3
"""The review file of one video: comments, versions and their archive. Used by the agent and by serve.py.

Usage:
  review.py summary <target> [--teaser]                     open comments, grouped by input file and ref path
  review.py archive <target> [--teaser] [--note TEXT]       before a rebuild: copy the current version aside
  review.py record  <target> [--teaser]                     after a successful rebuild: add the new version
  review.py resolve <target> <comment id> --status addressed|wontfix --note TEXT [--teaser]
  review.py diff    <target> <vN> <vM> [--json] [--teaser]       what changed per segment between two versions

<target>: a video file, a manifest, a review file, a pitch storyboard (its `out` manifest), or a tutorial
VIDEO_DIR (final/<name>-demo.manifest.json; --teaser picks final/<name>-teaser.manifest.json).

Exit codes: 0 OK; 1 a precondition failed (nothing changed); 2 usage.

Every change to <stem>.review.json is one read-modify-write under an exclusive flock on <stem>.review.lock,
written atomically and keeping unknown keys (mutate()). Change the file only through this module.

Segments (a pitch video built by `build.py assemble`): each chapter item of the manifest carries its `piece`.
`accepted[<segment id>]` in the review file is the owner's "accept" of that piece (accept_segment from the page;
the agent never accepts). Pieces and takes are only read here: no build lock is taken and nothing is written
into the take folder or the piece folder.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SHARED = Path(__file__).resolve().parents[3] / "shared" / "scripts"
sys.path.insert(0, str(SHARED))
import review_manifest  # noqa: E402

REVIEW_FORMAT = "video-review"
MANIFEST_FORMAT = "narrated-video-manifest"
REVIEW_SUFFIX = ".review.json"
MANIFEST_SUFFIX = ".manifest.json"
LOCK_SUFFIX = ".review.lock"
OWNER_STATUSES = ("open", "closed", "wontfix")
AGENT_STATUSES = ("addressed", "wontfix")
NOTE_REQUIRED = ("addressed", "wontfix")
SEG_ID = re.compile(r"^[A-Za-z0-9_-]+$")
TAKE_NAME = re.compile(r"^[0-9a-f]{16}(\.prev(\.[0-9]+)?)?\.wav$")
PIECE_POINTER = "piece.json"
STAGES = ("take", "picture", "mix")


class ReviewError(Exception):
    """A refused action. `code` is the HTTP status serve.py answers with: 400 bad input, 404, 409 precondition."""

    def __init__(self, msg, code=409):
        super().__init__(msg)
        self.code = code


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def rel(path, base):
    return Path(os.path.relpath(os.path.abspath(path), os.path.abspath(base))).as_posix()


def parse_time(s):
    """A datetime from an ISO time with an optional Z, or None."""
    if not isinstance(s, str) or not s:
        return None
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ReviewError(f"{path}: cannot read JSON: {e}", 400)


def write_json(path, doc):
    """Atomic: a temp file in the same folder, then os.replace."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


# ---------------------------------------------------------------- where things live

def stem_of(review_path):
    """The review file's name without .review.json (the <stem> of every sibling path)."""
    name = Path(review_path).name
    return name[:-len(REVIEW_SUFFIX)] if name.endswith(REVIEW_SUFFIX) else Path(name).stem


def lock_path(review_path):
    return Path(review_path).parent / (stem_of(review_path) + LOCK_SUFFIX)


def data_dir(review_path):
    """<stem>.review/: frames/ and versions/ live here."""
    return Path(review_path).parent / (stem_of(review_path) + ".review")


def frame_path(review_path, cid):
    return data_dir(review_path) / "frames" / f"{cid}.png"


def _from_manifest(manifest):
    name = manifest.name
    stem = name[:-len(MANIFEST_SUFFIX)] if name.endswith(MANIFEST_SUFFIX) else manifest.stem
    return manifest.parent / (stem + REVIEW_SUFFIX), {"type": "skill", "manifest": name}


def _storyboard_manifest(path, doc):
    out = Path(str(doc.get("out") or path.stem + ".mp4")).expanduser()
    out = out if out.is_absolute() else (path.parent / out).resolve()
    return out.parent / (out.stem + MANIFEST_SUFFIX)


def _tutorial_manifest(root, teaser):
    beats = root / "beats.json"
    if not beats.is_file():
        raise ReviewError(f"{root}: a folder target must be a tutorial VIDEO_DIR with beats.json", 400)
    name = read_json(beats).get("name")
    if not isinstance(name, str) or not name:
        raise ReviewError(f"{beats}: no name", 400)
    return root / "final" / f"{name}-{'teaser' if teaser else 'demo'}{MANIFEST_SUFFIX}"


def locate(target, teaser=False):
    """(review file path, subject for a new review file or None when the target is the review file itself)."""
    p = Path(target).expanduser().resolve()
    if p.is_dir():
        return _from_manifest(_tutorial_manifest(p, teaser))
    if p.name.endswith(REVIEW_SUFFIX):
        return p, None
    if p.name.endswith(MANIFEST_SUFFIX):
        return _from_manifest(p)
    if p.suffix.lower() == ".json":
        doc = read_json(p)
        fmt = doc.get("format") if isinstance(doc, dict) else None
        if fmt == MANIFEST_FORMAT:
            return _from_manifest(p)
        if fmt == REVIEW_FORMAT:
            return p, None
        if not isinstance(doc, dict) or "segments" not in doc:
            raise ReviewError(f"{p}: neither a manifest, a review file nor a pitch storyboard", 400)
        return _from_manifest(_storyboard_manifest(p, doc))
    stem = p.with_suffix("")
    review = stem.parent / (stem.name + REVIEW_SUFFIX)
    manifest = stem.parent / (stem.name + MANIFEST_SUFFIX)
    if review.exists():
        return review, None
    if manifest.exists():
        return _from_manifest(manifest)
    if not p.is_file():
        raise ReviewError(f"{p}: no such video file", 404)
    return review, {"type": "external", "video": p.name}


# ---------------------------------------------------------------- the locked read-modify-write

@contextmanager
def locked(review_path):
    fd = os.open(lock_path(review_path), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def load(review_path):
    doc = read_json(review_path)
    if not isinstance(doc, dict) or doc.get("format") != REVIEW_FORMAT:
        raise ReviewError(f"{review_path}: not a video-review file", 400)
    return doc


def mutate(review_path, fn):
    """The one way to change a review file: fn(doc) changes doc in place under the lock; its result is returned.

    An exception from fn leaves the file as it was."""
    with locked(review_path):
        doc = load(review_path)
        result = fn(doc)
        write_json(review_path, doc)
        return result


def new_review(review_path, subject):
    rdir = Path(review_path).parent
    if subject["type"] == "skill":
        mpath = rdir / subject["manifest"]
        if not mpath.is_file():
            raise ReviewError(f"{mpath}: no manifest; build the video first", 404)
        man = load_manifest(mpath)
        version = {"n": 1, "video": rel(mpath.parent / man["video"], rdir), "manifest": subject["manifest"],
                   "built_at": man.get("built_at"), "archived_at": None}
    else:
        version = {"n": 1, "video": subject["video"], "manifest": None, "built_at": None, "archived_at": None}
    return {"format": REVIEW_FORMAT, "version": 1, "subject": subject, "current_version": 1, "pending": None,
            "next_comment": 1, "versions": [version], "comments": []}


def open_review(target, teaser=False, create=False):
    """The review file path for a target; with create, writes a new review file when there is none."""
    review_path, subject = locate(target, teaser)
    if review_path.exists():
        adopt_manifest(review_path)
        return review_path
    if not create or subject is None:
        raise ReviewError(f"{review_path}: no review file yet; start serve.py on the video first", 404)
    with locked(review_path):
        if not review_path.exists():
            write_json(review_path, new_review(review_path, subject))
    return review_path


def adopt_manifest(review_path):
    """An external review whose video a skill has since built (a valid <stem>.manifest.json next to it naming
    the same video) becomes a skill review: comments and version 1 stay, version 1 gains the manifest, so the
    lanes show and archive/record work. The earlier video bytes are already replaced by the build."""
    review_path = Path(review_path)
    rdir = review_path.parent
    mpath = rdir / (stem_of(review_path) + MANIFEST_SUFFIX)
    if not mpath.is_file() or (load(review_path).get("subject") or {}).get("type") != "external":
        return

    def change(doc):
        subject = doc.get("subject") or {}
        if subject.get("type") != "external":
            return
        try:
            man = review_manifest.load(mpath)
        except (OSError, ValueError):
            return  # a broken manifest leaves the review external; serve.py still plays the video
        if rel(mpath.parent / man["video"], rdir) != subject.get("video"):
            return
        doc["subject"] = {"type": "skill", "manifest": mpath.name}
        v = find_version(doc, doc["current_version"])
        v["manifest"] = mpath.name
        v["built_at"] = man.get("built_at")
        v.setdefault("note", "reviewed as an external video before this manifest existed")

    mutate(review_path, change)


# ---------------------------------------------------------------- versions and manifests

def load_manifest(path):
    try:
        return review_manifest.load(path)
    except (OSError, ValueError) as e:
        raise ReviewError(f"{path}: invalid manifest: {e}", 409)


def find_version(doc, n):
    for v in doc.get("versions") or []:
        if v.get("n") == n:
            return v
    raise ReviewError(f"no version {n}", 404)


def require_version(doc, n):
    """A version number from a request body must name an existing version (400 otherwise)."""
    if not any(v.get("n") == n for v in doc.get("versions") or []):
        raise ReviewError(f"version: {n} is not a version of this review", 400)


def manifest_path(review_path, doc, n):
    """The manifest file of version n, or None (external video, or a version archived without one)."""
    m = find_version(doc, n).get("manifest")
    return Path(review_path).parent / m if m else None


def version_manifest(review_path, doc, n):
    """Version n's manifest as stored (paths relative to its own folder), or None when it has none or it is
    missing or invalid (the live one after `build.py voice`, for example)."""
    path = manifest_path(review_path, doc, n)
    if path is None or not path.is_file():
        return None
    try:
        return review_manifest.load(path)
    except (OSError, ValueError):
        return None


def find_item(manifest, track_id, item_id):
    for track in manifest.get("tracks") or []:
        if track.get("id") == track_id:
            for item in track.get("items") or []:
                if item.get("id") == item_id:
                    return item
    return None


# ---------------------------------------------------------------- comments

def find_comment(doc, cid):
    for c in doc.get("comments") or []:
        if c.get("id") == cid:
            return c
    raise ReviewError(f"no comment {cid}", 404)


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0


def _finite(v):
    """True when every number inside v (lists and objects included) is finite: JSON has no NaN or Infinity."""
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, dict):
        return all(_finite(x) for x in v.values())
    if isinstance(v, list):
        return all(_finite(x) for x in v)
    return True


def anchor_times(anchor):
    """{t, a, b} from a point (t) or a range (a < b); anything else is a 400."""
    if not isinstance(anchor, dict):
        raise ReviewError("anchor: expected an object", 400)
    t, a, b = anchor.get("t"), anchor.get("a"), anchor.get("b")
    if _num(t) and a is None and b is None:
        return {"t": float(t), "a": None, "b": None}
    if t is None and _num(a) and _num(b) and a < b:
        return {"t": None, "a": float(a), "b": float(b)}
    raise ReviewError("anchor: expected a time t >= 0, or a range a < b", 400)


def _text(v, what):
    if not isinstance(v, str) or not v.strip():
        raise ReviewError(f"{what}: expected a non-empty string", 400)
    return v


def add_comment(review_path, version, anchor, text):
    """Creates an open comment; for an item anchor, item_text and ref come from that version's manifest,
    with ref.file rebased to the review folder. Returns the stored comment."""
    text = _text(text, "text")
    times = anchor_times(anchor)
    rdir = Path(review_path).parent

    def change(doc):
        require_version(doc, version)
        stored = dict(times)
        if doc["subject"].get("type") == "skill":
            stored.update(track=None, item=None, item_text=None, ref=None)
            track, item_id = anchor.get("track"), anchor.get("item")
            if track is not None or item_id is not None:
                mpath = manifest_path(review_path, doc, version)
                if mpath is None or not mpath.is_file():
                    raise ReviewError(f"version {version} has no manifest", 409)
                man = review_manifest.rebase(load_manifest(mpath), mpath.parent, rdir)
                item = find_item(man, track, item_id)
                if item is None:
                    raise ReviewError(f"no item {track}/{item_id} in version {version}", 400)
                stored.update(track=track, item=item_id, item_text=item.get("text"), ref=item.get("ref"))
        cid = f"c{doc.get('next_comment', 1)}"
        doc["next_comment"] = doc.get("next_comment", 1) + 1
        at = now()
        comment = {"id": cid, "version": version, "created_at": at, "updated_at": at, "anchor": stored,
                   "text": text, "frame": None, "status": "open", "resolution": None, "history": []}
        doc.setdefault("comments", []).append(comment)
        return comment

    return mutate(review_path, change)


def update_comment(review_path, cid, fields):
    """Owner edit: text, anchor times, frame.shapes. Returns the stored comment."""
    unknown = set(fields) - {"text", "anchor", "frame"}
    if unknown:
        raise ReviewError(f"cannot change {', '.join(sorted(unknown))}", 400)
    text = _text(fields["text"], "text") if "text" in fields else None
    times = anchor_times(fields["anchor"]) if "anchor" in fields else None
    shapes = None
    if "frame" in fields:
        frame = fields["frame"]
        if not isinstance(frame, dict) or set(frame) != {"shapes"} or not isinstance(frame["shapes"], list):
            raise ReviewError("frame: only {\"shapes\": [...]} can be changed", 400)
        if not _finite(frame["shapes"]):
            raise ReviewError("frame.shapes: numbers must be finite", 400)
        shapes = frame["shapes"]

    def change(doc):
        c = find_comment(doc, cid)
        if text is not None:
            c["text"] = text
        if times is not None:
            c["anchor"].update(times)
        if shapes is not None:
            c["frame"] = {**(c.get("frame") or {}), "shapes": shapes}
        c["updated_at"] = now()
        return c

    return mutate(review_path, change)


def set_status(review_path, cid, status, note, by, version=None):
    """One status change by "owner" or "agent": sets status and resolution, appends to history."""
    allowed = OWNER_STATUSES if by == "owner" else AGENT_STATUSES
    if status not in allowed:
        raise ReviewError(f"status: {by} sets one of {', '.join(allowed)}", 400)
    note = note.strip() if isinstance(note, str) and note.strip() else None
    if status in NOTE_REQUIRED and not note:
        raise ReviewError(f"status {status} needs a note", 409)

    def change(doc):
        c = find_comment(doc, cid)
        n = doc["current_version"] if version is None else version
        require_version(doc, n)
        entry = {"status": status, "version": n, "note": note, "by": by, "at": now()}
        c["status"] = status
        c["resolution"] = dict(entry)
        c.setdefault("history", []).append(entry)
        c["updated_at"] = entry["at"]
        return c

    return mutate(review_path, change)


def delete_comment(review_path, cid):
    def change(doc):
        c = find_comment(doc, cid)
        doc["comments"].remove(c)
        return c

    mutate(review_path, change)
    frame_path(review_path, cid).unlink(missing_ok=True)


def save_frame(review_path, cid, png):
    """Writes frames/<id>.png and points the comment's frame.image at it."""
    path = frame_path(review_path, cid)

    def change(doc):
        c = find_comment(doc, cid)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(png)
        os.replace(tmp, path)
        a = c["anchor"]
        frame = c.get("frame") or {}
        frame["image"] = rel(path, Path(review_path).parent)
        frame.setdefault("t", a.get("t") if a.get("t") is not None else a.get("a"))
        frame.setdefault("shapes", [])
        c["frame"] = frame
        c["updated_at"] = now()
        return c

    return mutate(review_path, change)


# ---------------------------------------------------------------- archive / record

def _require_skill(doc, action):
    if (doc.get("subject") or {}).get("type") != "skill":
        raise ReviewError(f"{action}: only a skill video has versions (this review is of an external video)")


def archive(review_path, note=None):
    """Copies version N (video, manifest, stems) to versions/v<N>/ and sets pending = N + 1.

    The whole archive runs under the review lock, so two archives never share the v<N>.tmp folder."""
    review_path = Path(review_path)
    with locked(review_path):
        doc = load(review_path)
        warnings = _archive_copy(review_path, doc, note)
        write_json(review_path, doc)
    return warnings


def _bare(name):
    """A file name of the archive folder as a manifest path: `~x` or `C:x` keep a ./ in front, which the
    manifest validator needs to see them as relative."""
    return "./" + name if name.startswith("~") or ":" in name else name


def _archive_copy(review_path, doc, note):
    """The archive under the lock: checks, copies into v<N>.tmp, renames it to v<N>, updates doc in place."""
    rdir = review_path.parent
    _require_skill(doc, "archive")
    if doc.get("pending") is not None:
        raise ReviewError(f"archive: version {doc['pending']} is pending; rebuild and run record first")
    n = doc["current_version"]
    entry = find_version(doc, n)
    video = rdir / entry["video"]
    if not video.is_file():
        raise ReviewError(f"archive: the current video {video} does not exist")
    vdir = data_dir(review_path) / "versions" / f"v{n}"
    tmp = vdir.with_name(f"v{n}.tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    if vdir.exists():
        raise ReviewError(f"archive: {vdir} exists but no version is pending; remove it by hand")
    warnings = []
    tmp.mkdir(parents=True)
    try:
        shutil.copy2(video, tmp / video.name)
        mpath = manifest_path(review_path, doc, n)
        man_name = None
        if mpath is not None and mpath.is_file():
            man = load_manifest(mpath)
            man_name = mpath.name
            used = {video.name, man_name}
            copy = review_manifest.rebase(man, mpath.parent, vdir)
            # Inputs, refs and rebuild keep pointing at the live files; the video and stems at the copies.
            copy["video"] = _bare(video.name)
            for k, (stem, live) in enumerate(zip(copy.get("stems") or [], man.get("stems") or [])):
                src = mpath.parent / live["path"]
                if not src.is_file():
                    raise ReviewError(f"archive: the stem {src} the manifest lists does not exist")
                name = src.name if src.name not in used else f"stem{k}-{src.name}"
                used.add(name)
                shutil.copy2(src, tmp / name)
                stem["path"] = _bare(name)
            review_manifest.write(tmp / man_name, copy)
        else:
            warnings.append(f"warning: version {n} has no manifest; archived the video only")
        os.rename(tmp, vdir)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    entry["video"] = rel(vdir / video.name, rdir)
    entry["manifest"] = rel(vdir / man_name, rdir) if man_name else None
    entry["archived_at"] = now()
    if note:
        entry["note"] = note
    doc["pending"] = n + 1
    return warnings


def record(review_path):
    """After a rebuild: adds version `pending` for the live video and manifest, when the manifest is newer."""
    review_path = Path(review_path)
    rdir = review_path.parent

    def change(doc):
        _require_skill(doc, "record")
        pending = doc.get("pending")
        if pending is None:
            raise ReviewError("record: nothing archived; run archive before the rebuild")
        mpath = rdir / doc["subject"]["manifest"]
        if not mpath.is_file():
            raise ReviewError(f"record: no live manifest {mpath}; the rebuild has not finished")
        man = load_manifest(mpath)
        new = parse_time(man.get("built_at"))
        old = parse_time(find_version(doc, doc["current_version"]).get("built_at"))
        if new is None or (old is not None and new <= old):
            raise ReviewError(f"record: {mpath.name} is not newer than version {doc['current_version']}; "
                              "rebuild first")
        version = {"n": pending, "video": rel(mpath.parent / man["video"], rdir),
                   "manifest": doc["subject"]["manifest"], "built_at": man["built_at"], "archived_at": None}
        doc["versions"].append(version)
        doc["current_version"] = pending
        doc["pending"] = None
        return version

    return mutate(review_path, change)


# ---------------------------------------------------------------- segments: pieces, takes, accepted

def stamp():
    """Now as a UTC ISO time with microseconds (the `at` of an accepted entry)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def segment_items(manifest):
    """[(track id, item)] for every chapter item that carries a `piece`, in film order of each track."""
    out = []
    for track in (manifest or {}).get("tracks") or []:
        if track.get("kind") != "chapter":
            continue
        for item in track.get("items") or []:
            if isinstance(item.get("piece"), dict):
                out.append((track.get("id"), item))
    return out


def find_segment(manifest, sid):
    for _, item in segment_items(manifest):
        if item.get("id") == sid:
            return item
    return None


def pointer_path(review_path, mdir, sid, piece):
    """The `piece.json` that points at the live generation of this segment, or None.

    From the manifest's own piece path (<mode folder>/<gen>/piece.mov → <mode folder>/piece.json), so an
    archived version, whose paths are rebased, still finds the live pointer. A stand-in names no path: its
    pointer is <stem>_pieces/<id>/<mode>/piece.json next to the review file (the pieces sit next to `out`)."""
    if piece.get("path"):
        return (Path(mdir) / piece["path"]).parent.parent / PIECE_POINTER
    if piece.get("mode") and SEG_ID.fullmatch(sid or ""):
        return Path(review_path).parent / f"{stem_of(review_path)}_pieces" / sid / piece["mode"] / PIECE_POINTER
    return None


def read_pointer(path):
    """{gen, keys, built_at} of a piece.json now, or None (missing, unreadable, or not a pointer)."""
    if path is None:
        return None
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or not isinstance(doc.get("gen"), str):
        return None
    return {"gen": doc["gen"], "keys": doc.get("keys"), "built_at": doc.get("built_at")}


def take_sha1s(takes):
    return sorted((t.get("item"), t.get("sha1")) for t in takes or [] if isinstance(t, dict))


def same_piece(accepted, piece):
    """True when an accepted entry has the stage keys and take sha1s of `piece`."""
    if not accepted or not piece or piece.get("standIn"):
        return False
    return (accepted.get("keys") == piece.get("keys")
            and take_sha1s(accepted.get("takes")) == take_sha1s(piece.get("takes")))


def tts_dir(mdir, manifest):
    """The manifest's take folder, or None when it names none."""
    t = (manifest or {}).get("tts")
    return Path(mdir) / t if t else None


def read_index(tts):
    """The lines of <tts>/index.jsonl that parse to objects; a torn last line (a writer mid-append) is skipped."""
    if tts is None:
        return []
    try:
        text = (Path(tts) / "index.jsonl").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    out = []
    for line in text.splitlines():
        try:
            doc = json.loads(line)
        except ValueError:
            continue
        if isinstance(doc, dict):
            out.append(doc)
    return out


def earlier_keys(key, index):
    """The keys a take replaced, newest first: following `replaces` of the redo lines backwards from `key`."""
    out, seen, todo = [], {key}, [key]
    while todo:
        k = todo.pop(0)
        for line in reversed(index):
            old = line.get("replaces")
            if line.get("key") != k or not isinstance(old, str) or not TAKE_NAME.fullmatch(old + ".wav"):
                continue
            if old not in seen:
                seen.add(old)
                out.append(old)
                todo.append(old)
    return out


def take_file(tts, name, key):
    """{name, key, size, mtime} of one take file, or None when it is missing or empty (a claim being filled)."""
    try:
        st = (Path(tts) / name).stat()
    except OSError:
        return None
    if st.st_size <= 0 or not (Path(tts) / name).is_file():
        return None
    return {"name": name, "key": key, "size": st.st_size, "mtime": st.st_mtime}


def prev_names(tts, key):
    """The names of <key>.prev[.N].wav files in the take folder."""
    try:
        names = os.listdir(tts)
    except OSError:
        return []
    return [n for n in names if n.startswith(key + ".prev") and TAKE_NAME.fullmatch(n)]


def take_candidates(tts, key, index):
    """(A, [B…]) for one take: A = <key>.wav; B = its .prev files, then the earlier keys' .wav and .prev files
    (newest mtime first). Zero-size and missing files are left out."""
    if tts is None:
        return None, []
    a = take_file(tts, f"{key}.wav", key)
    b = [take_file(tts, n, key) for n in prev_names(tts, key)]
    for old in earlier_keys(key, index):
        b.append(take_file(tts, f"{old}.wav", old))
        b.extend(take_file(tts, n, old) for n in prev_names(tts, old))
    return a, sorted((f for f in b if f), key=lambda f: (-f["mtime"], f["name"]))


def offered_keys(manifest, index):
    """Every take key the segment listing of this manifest offers: its takes' keys and their earlier keys."""
    keys = set()
    for _, item in segment_items(manifest):
        for take in item["piece"].get("takes") or []:
            key = take.get("key") if isinstance(take, dict) else None
            if isinstance(key, str):
                keys.add(key)
                keys.update(earlier_keys(key, index))
    return keys


def last_index_lines(index, keys):
    """{key: the last index.jsonl line of that key} for the given keys. A take line (text, voice, seed, secs)
    wins over a later redo line, which carries none of that; a key with only redo lines gets its last one."""
    takes, redos = {}, {}
    for line in index:
        if line.get("key") in keys:
            (redos if line.get("redo") else takes)[line["key"]] = line
    return {**redos, **takes}


def previous_chapters(review_path, doc, n):
    """(the version before n, its chapter items {id: (position, item)}), or None when n is the first version
    or the one before it has no readable manifest."""
    earlier = [v.get("n") for v in doc.get("versions") or []
               if isinstance(v.get("n"), int) and not isinstance(v.get("n"), bool) and v["n"] < n]
    if not earlier:
        return None
    p = max(earlier)
    man = version_manifest(review_path, doc, p)
    return (p, _chapters(man)) if man is not None else None


def since_previous(prev, item):
    """`since` of a segment in GET /api/segments: {version, status, stages}, what `review.py diff <prev> <n>`
    says of it; None when there is no previous version to compare with."""
    if prev is None:
        return None
    p, chapters = prev
    status, stages = _segment_change(chapters.get(item.get("id"), (None, None))[1], item)
    return {"version": p, "status": status, "stages": stages}


def item_number(item):
    """k of a take item `<segment id>.s<k>`, or None."""
    m = re.fullmatch(r".+\.s([0-9]+)", item) if isinstance(item, str) else None
    return int(m.group(1)) if m else None


def take_slices(tts, takes):
    """{item: {"a", "b"}} for the takes of one segment that share a oneTake take: the sentence's span in
    <key>.wav from tts/<key>.split.json, the k-th item of the key in item order getting the k-th sentence (as
    build.py times the captions). Only a split of the take file now on disk counts (its sha1); a missing,
    unreadable or stale split, or a sentence count that differs, gives no slice: the page plays the whole take."""
    out, by_key = {}, {}
    for t in takes:
        if item_number(t.get("item")) is not None:
            by_key.setdefault(t["key"], []).append(t["item"])
    for key, items in by_key.items():
        try:
            doc = json.loads((Path(tts) / f"{key}.split.json").read_text(encoding="utf-8"))
            spans = [(float(x["a"]), float(x["b"])) for x in doc["sentences"]]
            sha = hashlib.sha1((Path(tts) / f"{key}.wav").read_bytes()).hexdigest()
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        if (doc.get("sha1") != sha or len(spans) != len(items)
                or not all(math.isfinite(a) and math.isfinite(b) and 0 <= a < b for a, b in spans)):
            continue
        for item, (a, b) in zip(sorted(items, key=item_number), spans, strict=True):
            out[item] = {"a": a, "b": b}
    return out


def music_stem(manifest):
    """The path of the manifest's music stem (relative to the manifest's folder), or None: the stem of the
    track of kind music (its items `music`, `music.2` … are the runs; one stem carries them all)."""
    tracks = {t.get("id"): t.get("kind") for t in (manifest or {}).get("tracks") or [] if isinstance(t, dict)}
    for stem in (manifest or {}).get("stems") or []:
        if isinstance(stem, dict) and tracks.get(stem.get("track")) == "music" and isinstance(stem.get("path"), str):
            return stem["path"]
    return None


def music_slice(review_path, mdir, stem, item):
    """{path, a, b} of the film's music stem under a chapter item marked `music` (path relative to the review
    file, a/b the item's film interval: the segment player plays that slice under the piece); else None."""
    a, b = item.get("a"), item.get("b")
    if item.get("music") is not True or stem is None or not all(isinstance(x, (int, float)) for x in (a, b)):
        return None
    return {"path": rel(mdir / stem, Path(review_path).parent), "a": a, "b": b}


def segments_listing(review_path, n):
    """GET /api/segments: per segment item with a piece in version n, the piece, the pointer on disk now,
    whether it is live and playable, the accepted entry, the takes A/B, and `since`: what changed against the
    previous version (the comparison of `review.py diff`), and `music`: the film's music slice under the segment
    (music_slice). Reads only; takes no lock."""
    review_path = Path(review_path)
    doc = load(review_path)
    find_version(doc, n)
    man = version_manifest(review_path, doc, n)
    if man is None:
        raise ReviewError(f"version {n} has no readable manifest", 404)
    mdir = manifest_path(review_path, doc, n).parent
    tts = tts_dir(mdir, man)
    index = read_index(tts)
    accepted = doc.get("accepted") if isinstance(doc.get("accepted"), dict) else {}
    prev = previous_chapters(review_path, doc, n)
    music = music_stem(man)
    keys, segments = set(), []
    for track_id, item in segment_items(man):
        piece, sid = item["piece"], item.get("id")
        disk = read_pointer(pointer_path(review_path, mdir, sid, piece))
        gen_dir = (mdir / piece["path"]).parent if piece.get("path") else None
        takes, seg_keys = [], set()
        for take in piece.get("takes") or []:
            a, b = take_candidates(tts, take["key"], index)
            takes.append({"item": take.get("item"), "key": take["key"], "sha1": take.get("sha1"), "a": a, "b": b})
            seg_keys.update(f["key"] for f in ([a] if a else []) + b)
            seg_keys.add(take["key"])
        seg_index = last_index_lines(index, seg_keys)
        slices = take_slices(tts, takes) if tts is not None else {}
        for t in takes:
            t["index"] = seg_index.get(t["key"])
            t["slice"] = slices.get(t["item"])  # a oneTake sentence: its span in A (<key>.wav); None: the whole take
        keys |= seg_keys
        acc = accepted.get(sid)
        segments.append({
            "id": sid, "track": track_id, "a": item.get("a"), "b": item.get("b"), "text": item.get("text"),
            "piece": piece, "disk": disk,
            "live": bool(disk and not piece.get("standIn") and disk["gen"] == piece.get("gen")),
            "playable": bool(gen_dir and gen_dir.is_dir()),
            "accepted": acc, "acceptedSame": same_piece(acc, piece), "takes": takes, "index": seg_index,
            "since": since_previous(prev, item), "music": music_slice(review_path, mdir, music, item)})
    return {"version": n, "tts": man.get("tts"), "segments": segments, "index": last_index_lines(index, keys)}


def take_path(review_path, n, name):
    """The take file `name` of version n's take folder, when the name is a take name and its key is one the
    segment listing of version n offers; else a 404."""
    if not TAKE_NAME.fullmatch(name or ""):
        raise ReviewError(f"not a take name: {name}", 404)
    review_path = Path(review_path)
    doc = load(review_path)
    find_version(doc, n)
    man = version_manifest(review_path, doc, n)
    tts = tts_dir(manifest_path(review_path, doc, n).parent, man) if man is not None else None
    if tts is None or name[:16] not in offered_keys(man, read_index(tts)):
        raise ReviewError(f"version {n} offers no take {name}", 404)
    return tts, name


def accept_segment(review_path, sid, version, note=None):
    """The owner accepts segment `sid` as built in `version`: under the review lock, the segment must have a
    built piece there whose generation is the live one (piece.json now). Returns the accepted entry."""
    if not isinstance(sid, str) or not SEG_ID.fullmatch(sid):
        raise ReviewError(f"not a segment id: {sid!r}", 404)
    if not isinstance(version, int) or isinstance(version, bool):
        raise ReviewError("version: expected an integer", 400)
    if note is not None and not isinstance(note, str):
        raise ReviewError("note: expected a string", 400)
    note = note.strip() if note and note.strip() else None

    def change(doc):
        require_version(doc, version)
        mpath = manifest_path(review_path, doc, version)
        man = version_manifest(review_path, doc, version)
        if man is None:
            raise ReviewError(f"version {version} has no readable manifest", 409)
        item = find_segment(man, sid)
        if item is None:
            raise ReviewError(f"no segment {sid} with a piece in version {version}", 404)
        piece = item["piece"]
        if piece.get("standIn"):
            raise ReviewError("a stand-in cannot be accepted", 409)
        disk = read_pointer(pointer_path(review_path, mpath.parent, sid, piece))
        if disk is None or disk["gen"] != piece.get("gen"):
            raise ReviewError(f"the piece of {sid} changed since v{version}: reload", 409)
        entry = {"version": version, "mode": piece.get("mode"), "gen": piece["gen"], "keys": piece.get("keys"),
                 "takes": piece.get("takes"), "by": "owner", "at": stamp(), "note": note}
        accepted = doc.get("accepted") if isinstance(doc.get("accepted"), dict) else {}
        accepted[sid] = entry
        doc["accepted"] = accepted
        return entry

    return mutate(review_path, change)


def unaccept_segment(review_path, sid):
    """Removes accepted[sid] under the review lock; a 404 when it is not accepted. Returns the removed entry."""
    def change(doc):
        accepted = doc.get("accepted") if isinstance(doc.get("accepted"), dict) else {}
        if sid not in accepted:
            raise ReviewError(f"segment {sid} is not accepted", 404)
        return accepted.pop(sid)

    return mutate(review_path, change)


# ---------------------------------------------------------------- diff

def parse_version(s):
    """3 from "3" or "v3"; None otherwise."""
    m = re.fullmatch(r"v?([0-9]+)", str(s))
    return int(m.group(1)) if m else None


def _clock(t):
    if t is None:
        return "—"
    t = round(t, 1)  # 59.96 s is 01:00.0, not 00:60.0
    return f"{int(t // 60):02d}:{t % 60:04.1f}"


def _chapters(manifest):
    """{id: (position from 1, item)} of the chapter items, pieces or not."""
    out = {}
    for track in manifest.get("tracks") or []:
        if track.get("kind") == "chapter":
            for item in track.get("items") or []:
                out.setdefault(item.get("id"), (len(out) + 1, item))
    return out


def _stages(old, new):
    """The changed stages between two pieces; None when either side has no keys."""
    if not old or not new or old.get("standIn") or new.get("standIn"):
        return None
    ok, nk = old.get("keys") or {}, new.get("keys") or {}
    changed = [s for s in STAGES if ok.get(s) != nk.get(s)]
    if "take" not in changed and take_sha1s(old.get("takes")) != take_sha1s(new.get("takes")):
        changed.insert(0, "take")
    return changed


def _segment_change(it_o, it_n):
    """(status, changed stages) of one chapter item from an older version (it_o) to a newer one (it_n), either
    None when the item is not in that version. The status is the word `review.py diff` prints. Stages: the piece's
    (STAGES) plus "music" when the segment's own "music" flag differs (a neighbour's flag change is on its row)."""
    p_o, p_n = (it_o or {}).get("piece"), (it_n or {}).get("piece")
    if it_o is None:
        return "added", []
    if it_n is None:
        return "removed", []
    if not p_o or not p_n:
        return "no keys", []
    if p_o.get("standIn") and p_n.get("standIn"):
        return "stand-in", []
    if p_o.get("standIn"):
        return "stand-in → piece", []
    if p_n.get("standIn"):
        return "piece → stand-in", []
    stages = _stages(p_o, p_n)
    if stages is not None and bool(it_o.get("music")) != bool(it_n.get("music")):
        stages = stages + ["music"]  # music is a film layer, outside the piece keys: the chapter item's flag
    return ("changed" if stages else "same"), stages


def _take_changes(old, new, mdir, manifest):
    """[{item, key, path, was}] for the takes of `new` whose key or sound differs from `old`."""
    before = {t.get("item"): t for t in (old or {}).get("takes") or []}
    tts = tts_dir(mdir, manifest)
    out = []
    for t in (new or {}).get("takes") or []:
        was = before.get(t.get("item"))
        if was and was.get("key") == t.get("key") and was.get("sha1") == t.get("sha1"):
            continue
        path = str((tts / f"{t['key']}.wav").resolve()) if tts else None
        out.append({"item": t.get("item"), "key": t.get("key"), "path": path,
                    "was": was.get("key") if was else None, "sameKey": bool(was and was.get("key") == t.get("key"))})
    return out


def _addressed(doc, n, m, review_path):
    """{segment id: [comment ids]} of comments addressed or won't-fixed in a version in (n, m], by the segment
    their anchor item is or belongs to (its `parent` in the comment's own version, else the `<id>.` prefix)."""
    manifests, out = {}, {}
    for c in doc.get("comments") or []:
        if not any(h.get("status") in AGENT_STATUSES and isinstance(h.get("version"), int) and n < h["version"] <= m
                   for h in c.get("history") or []):
            continue
        item_id = (c.get("anchor") or {}).get("item")
        if not item_id:
            continue
        v = c.get("version")
        if v not in manifests:
            try:
                manifests[v] = version_manifest(review_path, doc, v)
            except ReviewError:
                manifests[v] = None
        sid = item_id
        item = find_item(manifests[v], c["anchor"].get("track"), item_id) if manifests[v] else None
        if item and item.get("parent"):
            sid = item["parent"]
        elif item is None and "." in item_id:
            sid = item_id.split(".", 1)[0]
        out.setdefault(sid, []).append(c["id"])
    return out


def diff(review_path, n, m):
    """What changed per segment from version n to version m: a dict (see diff_text for the lines)."""
    review_path = Path(review_path)
    doc = load(review_path)
    mans, dirs = {}, {}
    for v in (n, m):
        find_version(doc, v)
        mans[v] = version_manifest(review_path, doc, v)
        if mans[v] is None:
            raise ReviewError(f"version {v} has no readable manifest", 404)
        dirs[v] = manifest_path(review_path, doc, v).parent
    old, new = _chapters(mans[n]), _chapters(mans[m])
    addressed = _addressed(doc, n, m, review_path)
    rows = []
    for sid in list(new) + [k for k in old if k not in new]:
        pos_o, it_o = old.get(sid, (None, None))
        pos_n, it_n = new.get(sid, (None, None))
        row = {"id": sid, "a": it_n.get("a") if it_n else None, "from": pos_o, "to": pos_n,
               "stages": [], "takes": [], "piece": None, "addresses": addressed.get(sid, [])}
        p_o, p_n = (it_o or {}).get("piece"), (it_n or {}).get("piece")
        if it_n and p_n and p_n.get("path"):
            row["piece"] = str((dirs[m] / p_n["path"]).resolve())
        row["status"], row["stages"] = _segment_change(it_o, it_n)
        if "take" in row["stages"]:
            row["takes"] = _take_changes(p_o, p_n, dirs[m], mans[m])
        rows.append(row)
    counts = {k: sum(r["status"] == k for r in rows) for k in ("changed", "added", "removed")}
    counts["changed"] += sum(r["status"] in ("stand-in → piece", "piece → stand-in") for r in rows)
    return {"from": n, "to": m, "segments": len(new), **counts, "rows": rows}


def diff_text(d):
    """The lines of `review.py diff`."""
    lines = [f"v{d['from']} → v{d['to']} · {d['segments']} segments · {d['changed']} changed · "
             f"{d['added']} added · {d['removed']} removed"]
    width = max([len(str(r["id"])) for r in d["rows"]] + [8])
    for r in d["rows"]:
        what = {"no keys": "no keys (built by build)", "stand-in": "stand-in (no keys)"}.get(r["status"], r["status"])
        if r["status"] == "changed":
            what = "changed: " + ", ".join(r["stages"])
        if r["from"] and r["to"] and r["from"] != r["to"]:
            what = f"moved {r['from']} → {r['to']}, {what}"
        line = f"{r['id']:<{width}} {_clock(r['a']):>7}  {what}"
        if r["addresses"]:
            line += "   addresses " + " ".join(r["addresses"])
        if r["piece"] and r["status"] in ("changed", "added", "stand-in → piece"):
            line += f"   piece {r['piece']}"
        lines.append(line)
        for t in r["takes"]:
            was = "same key, a new take" if t["sameKey"] else (f"was {t['was']}" if t["was"] else "new")
            lines.append(f"{'':<{width}} {'':>7}  take {t['item']} {t['path'] or t['key']} ({was})")
    return "\n".join(lines)


# ---------------------------------------------------------------- summary

def _anchor_line(a):
    if a.get("t") is not None:
        return f"at {a['t']:.3f} s"
    return f"{a['a']:.3f}-{a['b']:.3f} s"


def summary(review_path):
    """The open comments as text, grouped by input file and ref path; what the agent reads first."""
    review_path = Path(review_path)
    doc = load(review_path)
    rdir = review_path.parent
    open_ = [c for c in doc.get("comments") or [] if c.get("status") == "open"]
    head = (f"{review_path}: {len(open_)} open comment(s); current version v{doc['current_version']}"
            + (f", v{doc['pending']} pending" if doc.get("pending") is not None else ""))
    lines = [head]
    groups = {}
    for c in open_:
        ref = c["anchor"].get("ref") or {}
        groups.setdefault((ref.get("file") or "", ref.get("path") or ""), []).append(c)
    for (file, path), comments in sorted(groups.items()):
        lines.append("")
        lines.append(f"== {file} :: {path}" if file else "== (no element; time only)")
        for c in sorted(comments, key=lambda c: (c["anchor"].get("t") or c["anchor"].get("a") or 0, c["id"])):
            a = c["anchor"]
            lines.append(f"{c['id']}  v{c['version']}  {_anchor_line(a)}"
                         + (f"  {a['track']}/{a['item']}" if a.get("item") else ""))
            if a.get("item_text"):
                lines.append(f"    item: {a['item_text']}")
            lines.append(f"    comment: {c['text']}")
            image = (c.get("frame") or {}).get("image")
            if image:
                lines.append(f"    frame: {(rdir / image).resolve()}")
    return "\n".join(lines)


# ---------------------------------------------------------------- CLI

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("summary", "archive", "record", "resolve", "diff"):
        p = sub.add_parser(name)
        p.add_argument("target")
        p.add_argument("--teaser", action="store_true", help="a tutorial VIDEO_DIR target: the teaser manifest")
        if name == "archive":
            p.add_argument("--note")
        if name == "resolve":
            p.add_argument("comment")
            p.add_argument("--status", required=True, choices=AGENT_STATUSES)
            p.add_argument("--note", required=True)
        if name == "diff":
            p.add_argument("old", help="the earlier version, v3 or 3")
            p.add_argument("new", help="the later version, v4 or 4")
            p.add_argument("--json", action="store_true", help="the result as JSON")
    args = ap.parse_args(argv)
    if args.cmd == "diff":
        versions = [parse_version(args.old), parse_version(args.new)]
        if None in versions:
            ap.error("diff: versions are numbers, v3 or 3")
    try:
        review_path = open_review(args.target, args.teaser)
        if args.cmd == "summary":
            print(summary(review_path))
        elif args.cmd == "archive":
            for w in archive(review_path, args.note):
                print(w, file=sys.stderr)
            print(f"archived v{load(review_path)['current_version']}; rebuild, then run record")
        elif args.cmd == "record":
            v = record(review_path)
            print(f"recorded v{v['n']} ({v['video']})")
        elif args.cmd == "diff":
            d = diff(review_path, *versions)
            print(json.dumps(d, ensure_ascii=False, indent=2) if args.json else diff_text(d))
        else:
            c = set_status(review_path, args.comment, args.status, args.note, "agent")
            print(f"{c['id']}: {c['status']} in v{c['resolution']['version']}")
    except ReviewError as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
