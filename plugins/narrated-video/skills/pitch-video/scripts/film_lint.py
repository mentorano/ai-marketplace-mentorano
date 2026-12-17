#!/usr/bin/env python3
"""The machine-checkable findings on a storyboard before a review; writes nothing, takes no lock.

Usage:
  film_lint.py <sb.json> [--base <git ref>] [--review <file>] [--changed-ok <id> …] [--gemini-transport T]
               [--no-stress] [--json]

One line per finding: `error|warning|skip|unchecked <check>: <where>: <message>`. Checks:
  top keys         with --base: a top key of the base storyboard now gone (error), a segment id of the base gone
                   (warning; an include storyboard's ids come from the base order file)
  stress marks     Bulgarian only (its stress marks are combining characters): a precomposed ѝ/ѐ in a spoken text
                   (warning: the build replaces it before the key)
  stress           Bulgarian only, from the local bg-stress cache (no network, nothing written): a line not stressed
                   yet (error: build.py piece or voice calls bg-stress); a line sent without stress marks when they are
                   off, by --no-stress or "stress": false (warning); a stress mark (U+0300/U+0301) in a sentence's
                   shown text, which appears in the captions (warning: put it in "tts")
  stress check     Bulgarian only: each word the cached bg-stress answer is unsure of, a homograph or unknown word
                   under conf 0.7, or „дали" marked да̀ли (warning)
  length           a segment over its maxSecs, on the frames of its takes (error)
  takes            every take of the storyboard is in tts/ and not empty (error per missing one)
  accepted         a segment accepted in the review file whose stage keys or takes changed since (error, unless
                   --changed-ok <id>)
  app voice lines  a narration sentence over a line the app says (s.say in the clip's probe log) (error)

The keys are build.py's own (open_board, survey: what `build.py status` computes), so like status it needs ffmpeg,
ffprobe and an id on every segment. It does not repeat check.py, the numeric check of a built video.

Exit codes: 0 no error; 1 errors; 2 usage, an invalid storyboard, a segment without id, a missing tool, a --base
that no commit of the storyboard's repository answers to (a folder that is not a git repository stays `unchecked`).
"""
import argparse
import contextlib
import json
import posixpath
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import build  # noqa: E402
import bg_stress  # noqa: E402  (shared/scripts, on sys.path through build)

SEVERITIES = ("error", "warning", "skip", "unchecked")


class Findings(list):
    def add(self, severity, check, where, message):
        assert severity in SEVERITIES
        self.append({"severity": severity, "check": check, "where": where, "message": message})


# ---- top keys

def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    if r.returncode:
        lines = (r.stderr or r.stdout).strip().splitlines()
        raise RuntimeError(lines[-1] if lines else f"git {args[0]} failed")
    return r.stdout


def git_show(sb, ref, rel):
    """The file rel (relative to the storyboard's folder) as it is in ref."""
    prefix = git(sb.parent, "rev-parse", "--show-prefix").strip()
    path = posixpath.normpath(prefix + Path(rel).as_posix())  # git show takes no "..": an order file one folder up
    if path == ".." or path.startswith("../") or path.startswith("/"):
        raise RuntimeError(f"{rel} is outside the repository")
    return git(sb.parent, "show", f"{ref}:{path}")


def base_ids(sb, ref, base):
    """The segment ids of the base storyboard: the ids of a list, or the base order file's lines."""
    segs = base.get("segments")
    if isinstance(segs, list):
        return [s["id"] for s in segs if isinstance(s, dict) and isinstance(s.get("id"), str)]
    if isinstance(segs, dict) and isinstance(segs.get("order"), str):
        lines = (x.strip() for x in git_show(sb, ref, segs["order"]).splitlines())
        return [x for x in lines if x and not x.startswith("#")]
    return []


def check_top_keys(f, sb, ref, data, ids):
    if ref is None:
        f.add("skip", "top keys", "", "no --base")
        return
    try:
        base = json.loads(git_show(sb, ref, sb.name))
    except (OSError, RuntimeError, ValueError) as e:
        f.add("unchecked", "top keys", f"{ref}:{sb.name}", str(e))
        return
    if not isinstance(base, dict):
        f.add("unchecked", "top keys", f"{ref}:{sb.name}", "not a JSON object")
        return
    for k in base:
        if k not in data:
            f.add("error", "top keys", sb.name, f'"{k}" is in {ref} and gone now')
    try:  # the base order file in a try of its own: a failure there leaves the top keys checked
        old_ids = base_ids(sb, ref, base)
    except (OSError, RuntimeError, ValueError) as e:
        f.add("unchecked", "top keys", f"{ref}: segment ids", str(e))
        return
    for sid in old_ids:
        if sid not in ids:
            f.add("warning", "top keys", sb.name, f'segment "{sid}" is in {ref} and gone now')


# ---- stress marks

def spoken_texts(raw):
    """(where, text) of every text of a segment that is spoken: a sentence's text and its tts."""
    for k, item in enumerate(build.storyboard.say_items(raw.get("say"))):
        if isinstance(item, str):
            yield f"say[{k}]", item
        elif isinstance(item, dict):
            for field in ("text", "tts"):
                if isinstance(item.get(field), str):
                    yield f"say[{k}].{field}", item[field]


SHOWN_MARKS = ("\u0300", "\u0301")  # GRAVE, ACUTE: a stress mark in a shown text is in the captions too


def check_stress(f, bd):
    if not bg_stress.is_bulgarian(bd.norm.get("language")):
        return
    for sid, raw in zip(bd.ids, bd.data["segments"]):
        for where, text in spoken_texts(raw):
            counts = build.combining_graves(text)[1]
            if counts:
                f.add("warning", "stress marks", f"{sid} {where}",
                      f"{build.graves_note(counts)}: replaced by the build before the key")
            if not where.endswith(".tts") and any(m in text for m in SHOWN_MARKS):  # say[k] or say[k].text
                f.add("warning", "stress", f"{sid} {where}",
                      'a stress mark in the shown text appears in captions; put it in "tts"')


def voiced_lines(bd):
    """(segment id, k, job, text_in) of every sentence of a Bulgarian board, in order; text_in is the sentence's
    text as the stress cache knows it: after the lexicon and the precomposed split (Stresser normalizes the rest),
    each sentence of a oneTake segment on its own."""
    spoken = build.load_lexicon(bd.norm.get("lexicon"))[0]
    for (i, k), key in sorted(bd.where.items()):
        seg, job = bd.norm["segments"][i], bd.jobs[key]
        speak = build.items_of(seg)[k]["speak"]
        text_in = build.sent_text(speak.strip() if job.get("oneTake") else speak, spoken)[0]
        if job.get("oneTake"):
            text_in = text_in.strip()
        yield bd.ids[i], k, job, text_in


def line_pending(cached, job, text_in):
    """A pending job's sentence is pending: a oneTake job is pending when any of its sentences is, so each one is
    looked up in the cache on its own."""
    if not job.get("oneTake"):
        return True
    try:
        cached.stress(text_in)
    except bg_stress.StressPending:
        return True
    return False


def check_stressed(f, bd):
    """A Bulgarian line that will be or was voiced: not stressed yet (cache miss, error), or sent without stress
    marks (opt-out, warning)."""
    if not bg_stress.is_bulgarian(bd.norm.get("language")):
        return
    cached = bg_stress.Stresser(bd.tts / "stress", write=False, network=False)
    for sid, k, job, text_in in voiced_lines(bd):
        if job.get("stress") == "pending" and line_pending(cached, job, text_in):
            f.add("error", "stress", f"{sid} say[{k}]",
                  "not stressed yet; build.py piece or voice calls bg-stress")
        elif job.get("stress") == "off" and bg_stress.has_cyrillic(text_in):
            f.add("warning", "stress", f"{sid} say[{k}]", "stress marks are off: sent without bg-stress")


def check_stress_words(f, bd):
    """The check words of each stressed line's cache entry; cache only: no network, nothing written."""
    if not bg_stress.is_bulgarian(bd.norm.get("language")):
        return
    stresser = None
    for sid, k, job, text_in in voiced_lines(bd):
        if job.get("stress") == "off":  # a pending oneTake job may hold cached sentences with check words
            continue
        stresser = stresser or bg_stress.Stresser(bd.tts / "stress", write=False, network=False)
        for c in stresser.checks(text_in):
            if c.get("why") == "dali":
                msg = "дали marked да̀ли; if it is the verb, mark далѝ in the spoken text"
            else:
                msg = f"{c.get('word')} ({c.get('source')}, conf {c.get('conf')})"
            f.add("warning", "stress check", f"{sid} say[{k}]", msg)


# ---- length and takes

def check_length(f, bd, found):
    for s in found:
        seg = bd.norm["segments"][s["i"]]
        if seg.get("maxSecs") is None:
            continue
        if s["row"] is None:
            f.add("skip", "length", s["id"], "take missing")
            continue
        msg = build.cap_message(seg, s["id"], s["row"], bd.fps)
        if msg:
            f.add("error", "length", s["id"], msg)


def check_takes(f, bd):
    lines = {}
    for (i, k), key in sorted(bd.where.items()):
        lines.setdefault(key, (bd.ids[i], k))
    for key, (sid, k) in sorted(lines.items(), key=lambda x: x[1]):
        wav = bd.tts / f"{key}.wav"
        try:
            empty = wav.stat().st_size == 0
        except OSError:
            f.add("error", "takes", f"{sid} say[{k}]", f"tts/{key}.wav missing")
            continue
        if empty:
            f.add("error", "takes", f"{sid} say[{k}]", f"tts/{key}.wav is empty")


# ---- accepted

def review_path(a, bd):
    return Path(a.review) if a.review else Path(f"{bd.stem}.review.json")


def read_review(path):
    """(accepted, problem): the review file's accepted map; ({}, None) without a review file."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}, None
    except (OSError, ValueError) as e:
        return {}, str(e)
    acc = doc.get("accepted") if isinstance(doc, dict) else None
    return (acc if isinstance(acc, dict) else {}), None


def take_pairs(takes):
    return [(t.get("key"), t.get("sha1")) for t in takes or [] if isinstance(t, dict)]


def changed_stages(acc, s):
    """[stage (reasons)] of what differs between the accepted entry and the inputs now; reasons come from the piece
    pointer only when it still holds the accepted keys (its inputs are then the accepted ones)."""
    now = s["state"]["keys"]
    keys = acc.get("keys") if isinstance(acc.get("keys"), dict) else {}
    stages = [st for st in build.STAGES if keys.get(st) != now[st]]
    if take_pairs(acc.get("takes")) != take_pairs(s["state"]["takes"]) and "take" not in stages:
        stages.insert(0, "take")
    pointer = s["pointer"]
    reasons = build.compare(pointer, s["state"]) if pointer and pointer.get("keys") == keys else {}
    return [f"{st} ({', '.join(reasons[st])})" if reasons.get(st) else st for st in stages]


def check_accepted(f, a, bd, surveys):
    path = review_path(a, bd)
    accepted, problem = read_review(path)
    if problem:
        f.add("unchecked", "accepted", str(path), problem)
        return
    for sid, acc in sorted(accepted.items()):
        if not isinstance(acc, dict):
            f.add("unchecked", "accepted", sid, f"accepted.{sid} is not an object")
            continue
        if sid not in bd.ids:
            f.add("warning", "accepted", sid, f"accepted segment {sid} is no longer in the storyboard")
            continue
        mode = acc.get("mode", "final")
        if mode not in surveys:
            f.add("unchecked", "accepted", sid, f"mode {mode!r} is neither draft nor final")
            continue
        s = next(x for x in surveys[mode]() if x["id"] == sid)
        if s["state"] is None:
            why = s["unchecked"] or (f"{len(s['missing'])} take(s) missing" if s["missing"] else "no keys")
            f.add("unchecked", "accepted", sid, why)
            continue
        stages = changed_stages(acc, s)
        if not stages:
            continue
        msg = f"accepted segment {sid} changed since v{acc.get('version', '?')}: {', '.join(stages)}"
        if sid in (a.changed_ok or ()):
            f.add("warning", "accepted", sid, msg + " (--changed-ok)")
        else:
            f.add("error", "accepted", sid, msg)


# ---- app voice lines

def say_spans(log):
    """[(a, b, text)] in clip time: each run of probe samples with one non-empty s.say, up to the next sample; a
    sample without a number t is passed over."""
    spans, run = [], None
    for sample in log:
        t = sample.get("t") if isinstance(sample, dict) else None
        if not isinstance(t, (int, float)) or isinstance(t, bool):
            continue
        st = sample.get("s")
        say = st.get("say") if isinstance(st, dict) else None
        say = str(say) if say else None
        if run and say != run[1]:  # the line ended, or another one started
            spans.append((run[0], float(t), run[1]))
            run = None
        if say and run is None:
            run = (float(t), say)
        last = float(t)
    if run:  # still saying at the log's end
        spans.append((run[0], last, run[1]))
    return spans


def check_voice_lines(f, bd, found):
    any_say = False
    for s in found:
        seg = bd.norm["segments"][s["i"]]
        if "clip" not in seg:
            continue
        try:
            log = json.loads(Path(bd.norm["recs"][seg["clip"]]).with_suffix(".json").read_text(encoding="utf-8"))
            log = log.get("log") or []
        except (OSError, ValueError, AttributeError):
            continue
        spans = say_spans(log)
        if not spans:
            continue
        any_say = True
        row = s["row"]
        if row is None or "_from" not in seg:
            f.add("unchecked", "app voice lines", s["id"], "take missing" if row is None else "clip not placed")
            continue
        shift = row["at"] - float(seg["_from"])
        end = row["at"] + row["d"]
        for a, b, said in spans:
            a, b = max(row["at"], a + shift), min(end, b + shift)
            if a >= b:
                continue
            for k, sent in enumerate(row.get("sents") or []):
                if not sent.get("pause") and sent["a"] < b and sent["b"] > a:
                    f.add("error", "app voice lines", f"{s['id']} say[{k}]",
                          f"sentence {sent['a']:.2f}–{sent['b']:.2f} s overlaps the app's \"{said}\" "
                          f"{a:.2f}–{b:.2f} s")
    if not any_say:
        f.add("skip", "app voice lines", "", "no s.say in the probe logs")


# ---- main

def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Findings on a storyboard before a review.")
    p.add_argument("storyboard")
    p.add_argument("--base", metavar="REF", help="a git ref to compare the top keys and segment ids with")
    p.add_argument("--review", metavar="FILE", help="the review file; default <stem>.review.json next to out")
    p.add_argument("--changed-ok", action="extend", nargs="+", metavar="ID",
                   help="accepted segments allowed to change; several ids, or the flag repeated")
    p.add_argument("--gemini-transport", choices=["interactions", "generate"],
                   help="as for build.py: the transport is in the take key")
    p.add_argument("--no-stress", action="store_true",
                   help="as for build.py: the take keys of a Bulgarian board without bg-stress marks")
    p.add_argument("--json", action="store_true")
    return p.parse_args(argv)


def lint(a):
    ns = SimpleNamespace(storyboard=a.storyboard, gemini_transport=a.gemini_transport, no_stress=a.no_stress)
    f = Findings()
    with contextlib.redirect_stdout(sys.stderr):  # build's own lines (clip placement, notes) stay off stdout
        bd = build.open_board(ns, False, network=False, write=False)  # the stress cache only: no network, no write
        found = build.survey(bd, build.Hashes(bd.stem, write=False))
        draft = []

        def draft_survey():  # only when an accepted entry names the draft pieces: its keys hold the draft size
            if not draft:
                with contextlib.redirect_stdout(sys.stderr):
                    d = build.open_board(ns, True, network=False, write=False)
                    draft.append(build.survey(d, build.Hashes(d.stem, write=False)))
            return draft[0]

        sb = Path(a.storyboard).resolve()
        check_top_keys(f, sb, a.base, bd.data, bd.ids)
        check_stress(f, bd)
        check_stressed(f, bd)
        check_stress_words(f, bd)
        check_length(f, bd, found)
        check_takes(f, bd)
        check_accepted(f, a, bd, {"final": lambda: found, "draft": draft_survey})
        check_voice_lines(f, bd, found)
    return f


def line(x):
    where = f"{x['where']}: " if x["where"] else ""
    text = f"{x['severity']} {x['check']}: {where}{x['message']}"
    return text.replace("\r", "\\r").replace("\n", "\\n")  # one finding, one line (an app line may hold a newline)


def check_base_ref(a):
    """A --base that is no commit of the storyboard's repository is a usage error (exit 2), not a green run.
    Outside a git repository, or with no git, the top keys check stays `unchecked`, as before."""
    if a.base is None:
        return
    folder = Path(a.storyboard).resolve().parent
    try:
        git(folder, "rev-parse", "--git-dir")
    except (OSError, RuntimeError):
        return
    try:
        git(folder, "rev-parse", "--verify", "--quiet", f"{a.base}^{{commit}}")
    except RuntimeError:
        print(f"error: --base {a.base}: no such commit", file=sys.stderr)
        sys.exit(2)


def main(argv=None):
    a = parse_args(argv)
    check_base_ref(a)
    f = lint(a)
    if a.json:
        print(json.dumps(f, ensure_ascii=False, indent=1))
    else:
        for x in f:
            print(line(x))
    sys.exit(1 if any(x["severity"] == "error" for x in f) else 0)


if __name__ == "__main__":
    main()
