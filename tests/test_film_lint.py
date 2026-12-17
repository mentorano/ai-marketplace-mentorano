#!/usr/bin/env python3
"""Tests for pitch-video's film_lint.py: one case per check, both severities, --changed-ok, the skip lines,
--base against a temporary git repo. No TTS: the takes are written as wavs under the keys build.py computes."""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from unittest import mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "plugins" / "narrated-video" / "skills" / "pitch-video" / "scripts"
SHARED = ROOT / "plugins" / "narrated-video" / "shared" / "scripts"
sys.path[:0] = [str(SCRIPTS), str(SHARED)]
HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
HAVE_GIT = bool(shutil.which("git"))

try:
    import build
    import film_lint
    IMPORT_ERROR = None
except Exception as e:  # numpy missing and the like: the suite skips with the reason
    build = film_lint = None
    IMPORT_ERROR = e


def slide(sid, say, **more):
    return {"id": sid, "slide": {"layout": "title", "title": sid.upper()}, "say": say, **more}


def write_wav(path, secs):
    rate = 48000
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{int(rate * secs)}h", *([1000] * int(rate * secs))))


def run_lint(argv):
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            film_lint.main(argv)
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
    return code, out.getvalue(), err.getvalue()


class LintCase(unittest.TestCase):
    """The helpers; no tests of its own."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pv-lint-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        saved = os.environ.pop("GEMINI_API_KEY", None)  # the take key's transport is then "vertex"
        if saved is not None:
            self.addCleanup(os.environ.__setitem__, "GEMINI_API_KEY", saved)

    def board(self, segments, **top):
        sb = self.tmp / "sb.json"
        data = {"out": "sb.mp4", "video": {"width": 320, "height": 240, "fps": 10}, "segments": segments, **top}
        sb.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        return sb

    def where(self, sb):
        """{(segment id, item): take key}, as build.py computes them."""
        with contextlib.redirect_stdout(io.StringIO()):
            norm, _, _ = build.load_board(str(sb), media=False)
            _, where = build.line_jobs(norm, build.transport_of(None))
        return {(norm["segments"][i]["id"], k): key for (i, k), key in where.items()}

    def takes(self, sb, secs=1.0):
        where = self.where(sb)
        for key in set(where.values()):
            write_wav(sb.parent / "tts" / f"{key}.wav", secs)
        return where

    def survey(self, sb, draft=False):
        with contextlib.redirect_stdout(io.StringIO()):
            bd = build.open_board(SimpleNamespace(storyboard=str(sb), gemini_transport=None), draft)
            found = build.survey(bd, build.Hashes(bd.stem, write=False))
        return {s["id"]: s for s in found}

    def accept(self, sb, sid, draft=False, version=4):
        s = self.survey(sb, draft)[sid]
        st = s["state"]
        entry = {"version": version, "mode": "draft" if draft else "final", "keys": st["keys"],
                 "takes": [{"item": f"{sid}.s{t['item']}", "key": t["key"], "sha1": t["sha1"]} for t in st["takes"]],
                 "by": "owner", "at": "2026-10-29T10:00:00.000000Z"}
        review = self.tmp / "sb.review.json"
        accepted = json.loads(review.read_text(encoding="utf-8"))["accepted"] if review.exists() else {}
        review.write_text(json.dumps({"accepted": {**accepted, sid: entry}}), encoding="utf-8")
        return s

    def lines(self, *argv):
        code, out, err = run_lint([*map(str, argv)])
        return code, out.splitlines(), err


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing (build.open_board needs them)")
class FilmLint(LintCase):
    # ---- clean board, skip lines, usage

    def test_clean_board_has_only_the_skip_lines(self):
        sb = self.board([slide("a", "First."), slide("b", "Second.")])
        self.takes(sb)
        code, out, err = self.lines(sb)
        self.assertEqual(code, 0, err)
        self.assertEqual(out, ["skip top keys: no --base", "skip app voice lines: no s.say in the probe logs"])

    def test_json_output(self):
        sb = self.board([slide("a", "First.")])
        code, out, err = run_lint([str(sb), "--json"])
        self.assertEqual(code, 1, err)
        doc = json.loads(out)
        self.assertIn({"severity": "skip", "check": "top keys", "where": "", "message": "no --base"}, doc)
        self.assertEqual([x["check"] for x in doc if x["severity"] == "error"], ["takes"])

    def test_invalid_storyboard_and_missing_id_exit_2(self):
        self.assertEqual(run_lint([str(self.board([]))])[0], 2)
        sb = self.board([slide("a", "First."), {"slide": {"layout": "title", "title": "T"}, "say": "No id."}])
        code, _out, err = run_lint([str(sb)])
        self.assertEqual(code, 2)
        self.assertIn("segments[1] has no id", err)

    # ---- takes

    def test_missing_and_empty_take_are_errors(self):
        sb = self.board([slide("a", "First."), slide("b", "Second.")])
        where = self.takes(sb)
        (self.tmp / "tts" / f"{where[('a', 0)]}.wav").unlink()
        (self.tmp / "tts" / f"{where[('b', 0)]}.wav").write_bytes(b"")
        code, out, _err = self.lines(sb)
        self.assertEqual(code, 1)
        self.assertIn(f"error takes: a say[0]: tts/{where[('a', 0)]}.wav missing", out)
        self.assertIn(f"error takes: b say[0]: tts/{where[('b', 0)]}.wav is empty", out)

    # ---- length

    def test_over_max_secs_is_an_error_on_frames(self):
        sb = self.board([slide("a", "First.", maxSecs=0.5), slide("b", "Second.", maxSecs=60)])
        self.takes(sb)
        code, out, _err = self.lines(sb)
        self.assertEqual(code, 1)
        length = [x for x in out if " length: " in x]
        self.assertEqual(len(length), 1, out)
        self.assertRegex(length[0], r"^error length: a: segment a: \d+ frames \([\d.]+ s\) over maxSecs 0.5 "
                                    r"\(5 frames at 10 fps\)$")

    def test_length_with_a_missing_take_is_skipped(self):
        sb = self.board([slide("a", "First.", maxSecs=60)])
        code, out, _err = self.lines(sb)
        self.assertEqual(code, 1)  # the missing take itself is the takes error
        self.assertIn("skip length: a: take missing", out)

    # ---- stress marks

    def test_precomposed_grave_in_bulgarian_is_a_warning(self):
        sb = self.board([slide("a", ["Тя ѝ каза.", {"text": "Добре.", "tts": "Добрѐ."}])], language="bg-BG",
                        stress=False)  # no stress cache here, so stress on would make both lines pending
        self.takes(sb)
        code, out, _err = self.lines(sb)
        self.assertEqual(code, 0)
        self.assertIn("warning stress: a say[0]: stress marks are off: sent without bg-stress", out)
        self.assertIn("warning stress marks: a say[0]: 1 precomposed grave letter(s) (ѝ×1) sent as base letter + "
                      "U+0300: replaced by the build before the key", out)
        self.assertTrue(any(x.startswith("warning stress marks: a say[1].tts: ") for x in out), out)
        self.assertFalse(any(x.startswith("warning stress marks: a say[1].text") for x in out), out)

    def test_other_languages_have_no_stress_check(self):
        sb = self.board([slide("a", "Тя ѝ каза.")], language="en-US")
        self.takes(sb)
        _code, out, _err = self.lines(sb)
        self.assertFalse(any("stress marks" in x for x in out), out)

    # ---- accepted

    def test_accepted_unchanged_passes(self):
        sb = self.board([slide("a", "First."), slide("b", "Second.")])
        self.takes(sb)
        self.accept(sb, "a")
        code, out, err = self.lines(sb)
        self.assertEqual(code, 0, err)
        self.assertFalse(any(" accepted: " in x for x in out), out)

    def test_accepted_changed_is_an_error_without_a_piece_folder(self):
        sb = self.board([slide("a", "First."), slide("b", "Second.")])
        self.takes(sb)
        self.accept(sb, "a")
        self.assertFalse((self.tmp / "sb_pieces").exists())
        self.board([slide("a", "First.", duck=18), slide("b", "Second.")])
        code, out, _err = self.lines(sb)
        self.assertEqual(code, 1)
        self.assertIn("error accepted: a: accepted segment a changed since v4: mix", out)

    def test_changed_ok_turns_it_into_a_warning(self):
        sb = self.board([slide("a", "First.")])
        self.takes(sb)
        self.accept(sb, "a")
        self.board([slide("a", "First.", duck=18)])
        code, out, _err = self.lines(sb, "--changed-ok", "a")
        self.assertEqual(code, 0)
        self.assertIn("warning accepted: a: accepted segment a changed since v4: mix (--changed-ok)", out)

    def test_changed_ok_takes_several_ids(self):
        sb = self.board([slide("a", "First."), slide("b", "Second.")])
        self.takes(sb)
        self.accept(sb, "a")
        self.accept(sb, "b")
        self.board([slide("a", "First.", duck=18), slide("b", "Second.", duck=18)])
        for argv in (["--changed-ok", "a", "b"], ["--changed-ok", "a", "--changed-ok", "b"]):
            code, out, _err = self.lines(sb, *argv)
            self.assertEqual(code, 0, argv)
            self.assertEqual(len([x for x in out if x.startswith("warning accepted: ")]), 2, out)

    def test_reasons_come_from_the_piece_pointer_of_the_accepted_keys(self):
        sb = self.board([slide("a", "First.")])
        self.takes(sb)
        st = self.accept(sb, "a")["state"]
        d = self.tmp / "sb_pieces" / "a" / "final"
        d.mkdir(parents=True)
        (d / "piece.json").write_text(json.dumps({"gen": "0" * 16, "keys": st["keys"], "inputs": st["inputs"]}))
        self.board([slide("a", "First.", duck=18)])
        code, out, _err = self.lines(sb)
        self.assertEqual(code, 1)
        line = next(x for x in out if x.startswith("error accepted: "))
        self.assertRegex(line, r"^error accepted: a: accepted segment a changed since v4: mix \(duck 22 → 18\)$")

    def test_a_changed_take_is_named(self):
        sb = self.board([slide("a", "First.")])
        where = self.takes(sb)
        self.accept(sb, "a")
        write_wav(self.tmp / "tts" / f"{where[('a', 0)]}.wav", 1.5)  # another take under the same key (redo)
        code, out, _err = self.lines(sb)
        self.assertEqual(code, 1)
        line = next(x for x in out if x.startswith("error accepted: "))
        self.assertTrue(line.startswith("error accepted: a: accepted segment a changed since v4: take"), line)

    def test_draft_accepted_is_compared_in_draft_mode(self):
        sb = self.board([slide("a", "First.")])
        self.takes(sb)
        self.accept(sb, "a", draft=True)
        code, out, err = self.lines(sb)
        self.assertEqual(code, 0, err)
        self.assertFalse(any(" accepted: " in x for x in out), out)

    def test_accepted_with_a_missing_take_is_unchecked(self):
        sb = self.board([slide("a", "First.")])
        where = self.takes(sb)
        self.accept(sb, "a")
        (self.tmp / "tts" / f"{where[('a', 0)]}.wav").unlink()
        _code, out, _err = self.lines(sb)
        self.assertIn("unchecked accepted: a: 1 take(s) missing", out)

    def test_review_option_names_the_file(self):
        sb = self.board([slide("a", "First.")])
        self.takes(sb)
        self.accept(sb, "a")
        other = self.tmp / "other.review.json"
        (self.tmp / "sb.review.json").rename(other)
        self.board([slide("a", "First.", duck=18)])
        self.assertEqual(self.lines(sb)[0], 0)  # the default file is gone
        self.assertEqual(self.lines(sb, "--review", other)[0], 1)

    # ---- app voice lines

    def clip_board(self, log):
        rec = self.tmp / "rec" / "app.mp4"
        rec.parent.mkdir()
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=d=6:s=320x240:r=10", "-f",
                        "lavfi", "-i", "sine=f=440:d=6:r=48000", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a",
                        "aac", "-shortest", str(rec)], check=True)
        rec.with_suffix(".json").write_text(json.dumps({"log": log}), encoding="utf-8")
        sb = self.board([slide("a", "First."), {"id": "b", "clip": "app", "from": 0, "say": "The clip talks."}],
                        recs={"app": "rec/app.mp4"})
        self.takes(sb)
        return sb

    def test_narration_over_an_app_voice_line_is_an_error(self):
        sb = self.clip_board([{"t": 0, "s": {}}, {"t": 0.5, "s": {"say": "Hello"}}, {"t": 1.0, "s": {"say": "Hello"}},
                              {"t": 2.0, "s": {}}])
        code, out, _err = self.lines(sb)
        self.assertEqual(code, 1)
        voice = [x for x in out if " app voice lines: " in x]
        self.assertEqual(len(voice), 1, out)
        self.assertRegex(voice[0], r'^error app voice lines: b say\[0\]: sentence [\d.]+–[\d.]+ s overlaps the '
                                   r'app\'s "Hello" [\d.]+–[\d.]+ s$')

    def test_a_two_line_app_say_stays_one_finding_line(self):
        sb = self.clip_board([{"t": 0, "s": {}}, {"t": 0.5, "s": {"say": "Hello\nworld"}}, {"t": 2.0, "s": {}}])
        code, out, _err = self.lines(sb)
        self.assertEqual(code, 1)
        voice = [x for x in out if " app voice lines: " in x]
        self.assertEqual(len(voice), 1, out)
        self.assertIn('"Hello\\nworld"', voice[0])
        self.assertTrue(all(x.split(" ", 1)[0] in film_lint.SEVERITIES for x in out), out)

    def test_app_voice_line_outside_the_narration_passes(self):
        sb = self.clip_board([{"t": 0, "s": {}}, {"t": 4.0, "s": {"say": "Later"}}, {"t": 5.0, "s": {}}])
        code, out, err = self.lines(sb)
        self.assertEqual(code, 0, err)
        self.assertFalse(any("app voice lines" in x for x in out), out)  # a log with say: no skip line either


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing (build.open_board needs them)")
@unittest.skipUnless(HAVE_GIT, "git missing")
class FilmLintBase(LintCase):
    """--base: the storyboard (and an include storyboard's order file) as committed in a temporary repo."""

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.tmp), "-c", "user.email=t@example.com", "-c", "user.name=t",
                        "-c", "commit.gpgsign=false", *args],
                       check=True, capture_output=True)

    def commit(self):
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")

    def test_gone_top_key_is_an_error_and_a_gone_segment_a_warning(self):
        self.board([slide("a", "First."), slide("b", "Second.")], title="Film")
        self.commit()
        sb = self.board([slide("a", "First.")])
        self.takes(sb)
        code, out, _err = self.lines(sb, "--base", "HEAD")
        self.assertEqual(code, 1)
        self.assertIn('error top keys: sb.json: "title" is in HEAD and gone now', out)
        self.assertIn('warning top keys: sb.json: segment "b" is in HEAD and gone now', out)
        self.assertNotIn("skip top keys: no --base", out)

    def test_included_segments_read_the_base_order_file(self):
        (self.tmp / "segments").mkdir()
        for sid in ("a", "b"):
            (self.tmp / "segments" / f"{sid}.json").write_text(json.dumps(
                {"slide": {"layout": "title", "title": sid}, "say": f"Line {sid}."}))
        (self.tmp / "order.txt").write_text("# film order\na\n\nb\n")
        sb = self.board({"include": "segments/*.json", "order": "order.txt"})
        self.commit()
        (self.tmp / "segments" / "b.json").unlink()
        (self.tmp / "order.txt").write_text("a\n")
        self.takes(sb)
        code, out, err = self.lines(sb, "--base", "HEAD")
        self.assertEqual(code, 0, err)
        self.assertEqual([x for x in out if "top keys" in x], ['warning top keys: sb.json: segment "b" is in HEAD and '
                                                               'gone now'])

    def sub_board(self):
        """film/sb.json with its segments in film/segments/ and the order file one folder up."""
        film = self.tmp / "film"
        (film / "segments").mkdir(parents=True)
        for sid in ("a", "b"):
            (film / "segments" / f"{sid}.json").write_text(json.dumps(
                {"slide": {"layout": "title", "title": sid}, "say": f"Line {sid}."}))
        (self.tmp / "order.txt").write_text("a\nb\n")
        sb = film / "sb.json"
        sb.write_text(json.dumps({"out": "sb.mp4", "title": "Film", "video": {"width": 320, "height": 240, "fps": 10},
                                  "segments": {"include": "segments/*.json", "order": "../order.txt"}}))
        return sb

    def drop_b_and_title(self, sb):
        (sb.parent / "segments" / "b.json").unlink()
        (self.tmp / "order.txt").write_text("a\n")
        data = json.loads(sb.read_text())
        del data["title"]
        sb.write_text(json.dumps(data))
        self.takes(sb)

    def test_an_order_file_one_folder_up(self):
        sb = self.sub_board()
        self.commit()
        self.drop_b_and_title(sb)
        code, out, _err = self.lines(sb, "--base", "HEAD")
        self.assertEqual(code, 1)
        self.assertEqual([x for x in out if "top keys" in x],
                         ['error top keys: sb.json: "title" is in HEAD and gone now',
                          'warning top keys: sb.json: segment "b" is in HEAD and gone now'])

    def test_an_unreadable_base_order_file_keeps_the_top_keys_checked(self):
        sb = self.sub_board()
        self.git("init", "-q")
        self.git("add", "film")  # the order file is not in the base
        self.git("commit", "-q", "-m", "base")
        self.drop_b_and_title(sb)
        code, out, _err = self.lines(sb, "--base", "HEAD")
        self.assertEqual(code, 1)
        self.assertIn('error top keys: sb.json: "title" is in HEAD and gone now', out)
        self.assertTrue(any(x.startswith("unchecked top keys: HEAD: segment ids: ") for x in out), out)

    def test_an_unknown_ref_is_a_usage_error(self):  # a typo in the ref must not pass green
        sb = self.board([slide("a", "First.")])
        self.commit()
        self.takes(sb)
        code, out, err = self.lines(sb, "--base", "no-such-ref")
        self.assertEqual(code, 2)
        self.assertEqual(out, [])
        self.assertIn("error: --base no-such-ref: no such commit", err)

    def test_an_empty_ref_is_a_usage_error(self):  # --base "$BASE" with BASE empty
        sb = self.board([slide("a", "First.")])
        self.commit()
        self.takes(sb)
        code, out, err = self.lines(sb, "--base", "")
        self.assertEqual(code, 2)
        self.assertEqual(out, [])
        self.assertIn("no such commit", err)

    def test_a_base_outside_a_git_repository_stays_unchecked(self):
        sb = self.board([slide("a", "First.")])  # the temporary folder is no repository
        self.takes(sb)
        patcher = mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.tmp.parent)})  # no repo above
        patcher.start()
        self.addCleanup(patcher.stop)
        code, out, _err = self.lines(sb, "--base", "main")
        self.assertEqual(code, 0)
        self.assertTrue(any(x.startswith("unchecked top keys: main:sb.json: ") for x in out), out)


@unittest.skipIf(build is None, f"build.py does not import here: {IMPORT_ERROR}")
@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing (build.open_board needs them)")
class FilmLintStress(LintCase):
    """The stress and stress check findings, from a stress cache the test writes; no network (a socket would go
    to port 9 and fail), nothing written by film_lint."""

    def setUp(self):
        super().setUp()
        for name, value in (("BG_STRESS_URL", "http://127.0.0.1:9"), ("BG_STRESS_CLIENT", str(self.tmp / "none.py")),
                            ("BG_STRESS_API_KEY", None)):
            saved = os.environ.pop(name, None)
            if value is not None:
                os.environ[name] = value
            self.addCleanup(self.restore_env, name, saved)

    @staticmethod
    def restore_env(name, saved):
        os.environ.pop(name, None)
        if saved is not None:
            os.environ[name] = saved

    def cache(self, sb, text_in, out, check=()):
        """One entry of the stress cache, in the format bg_stress writes (tts/stress/<sha1>.json)."""
        bs = film_lint.bg_stress
        path = sb.parent / "tts" / "stress" / f"{bs.cache_name(text_in)}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        entry = {"version": bs.STRESS_CACHE_VERSION, "mark": bs.MARK, "in": text_in, "out": out,
                 "check": list(check), "at": "2026-10-29T10:00:00Z"}
        path.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
        return path

    def stress_files(self, sb):
        d = sb.parent / "tts" / "stress"
        return sorted(p.name for p in d.iterdir()) if d.is_dir() else []

    def test_an_uncached_bulgarian_line_is_pending_and_nothing_is_written(self):
        sb = self.board([slide("a", ["Тя каза.", "Добре."])], language="bg-BG")
        code, out, _err = self.lines(sb)
        self.assertEqual(code, 1)
        for k in (0, 1):
            self.assertIn(f"error stress: a say[{k}]: not stressed yet; build.py piece or voice calls bg-stress", out)
        self.assertEqual(self.stress_files(sb), [])

    def test_a_cached_line_is_not_pending_and_lists_its_check_words(self):
        sb = self.board([slide("a", ["Тя каза пара.", "Добре."])], language="bg")
        self.cache(sb, "Тя каза пара.", "Тя ка̀за па̀ра.", [
            {"word": "па̀ра", "source": "homograph", "conf": 0.55, "why": "conf"},
            {"word": "да̀ли", "source": "dictionary", "conf": 1.0, "why": "dali"}])
        before = self.stress_files(sb)
        _code, out, _err = self.lines(sb)
        self.assertNotIn("error stress: a say[0]: not stressed yet; build.py piece or voice calls bg-stress", out)
        self.assertIn("error stress: a say[1]: not stressed yet; build.py piece or voice calls bg-stress", out)
        self.assertIn("warning stress check: a say[0]: па̀ра (homograph, conf 0.55)", out)
        self.assertIn("warning stress check: a say[0]: дали marked да̀ли; if it is the verb, mark далѝ in the spoken "
                      "text", out)
        self.assertFalse(any(x.startswith("warning stress check: a say[1]") for x in out), out)
        self.assertEqual(self.stress_files(sb), before)

    def test_a_cached_line_without_check_words_has_no_stress_finding(self):
        sb = self.board([slide("a", "Тя каза.")], language="bg-BG")
        self.cache(sb, "Тя каза.", "Тя ка̀за.")
        _code, out, _err = self.lines(sb)
        self.assertFalse(any(x.split(":")[0] in ("error stress", "warning stress", "warning stress check")
                             for x in out), out)

    def test_one_take_sentences_are_looked_up_one_by_one(self):
        sb = self.board([slide("a", ["Тя каза пара.", "Добре."], oneTake=True)], language="bg-BG")
        self.cache(sb, "Тя каза пара.", "Тя ка̀за па̀ра.",
                   [{"word": "па̀ра", "source": "homograph", "conf": 0.5, "why": "conf"}])
        self.cache(sb, "Добре.", "Добрѐ.")
        _code, out, _err = self.lines(sb)
        self.assertIn("warning stress check: a say[0]: па̀ра (homograph, conf 0.5)", out)
        self.assertFalse(any(x.startswith("warning stress check: a say[1]") for x in out), out)

    def test_one_take_pending_names_only_the_uncached_sentence(self):
        sb = self.board([slide("a", ["Тя каза пара.", "Добре."], oneTake=True)], language="bg-BG")
        self.cache(sb, "Тя каза пара.", "Тя ка̀за па̀ра.",
                   [{"word": "па̀ра", "source": "homograph", "conf": 0.5, "why": "conf"}])
        code, out, _err = self.lines(sb)
        self.assertEqual(code, 1)
        self.assertIn("error stress: a say[1]: not stressed yet; build.py piece or voice calls bg-stress", out)
        self.assertFalse(any(x.startswith("error stress: a say[0]") for x in out), out)
        self.assertIn("warning stress check: a say[0]: па̀ра (homograph, conf 0.5)", out)

    def test_stress_false_warns_per_bulgarian_line(self):
        sb = self.board([slide("a", ["Тя каза.", "OK."])], language="bg-BG", stress=False)
        self.takes(sb)
        code, out, _err = self.lines(sb)
        self.assertEqual(code, 0, out)
        self.assertIn("warning stress: a say[0]: stress marks are off: sent without bg-stress", out)
        self.assertFalse(any(x.startswith("warning stress: a say[1]") for x in out), out)  # no Cyrillic: not sent
        self.assertFalse(any(x.startswith("error stress") for x in out), out)

    def test_no_stress_flag_warns_instead_of_pending(self):
        sb = self.board([slide("a", "Тя каза.")], language="bg-BG")
        _code, out, _err = self.lines(sb, "--no-stress")
        self.assertIn("warning stress: a say[0]: stress marks are off: sent without bg-stress", out)
        self.assertFalse(any(x.startswith("error stress") for x in out), out)

    def test_a_mark_in_the_shown_text_is_a_warning(self):
        sb = self.board([slide("a", ["Тя ка̀за.", {"text": "Добре́.", "tts": "Добрѐ."},
                                     {"text": "Да.", "tts": "Да̀."}])], language="bg-BG", stress=False)
        _code, out, _err = self.lines(sb)
        msg = 'a stress mark in the shown text appears in captions; put it in "tts"'
        self.assertIn(f"warning stress: a say[0]: {msg}", out)
        self.assertIn(f"warning stress: a say[1].text: {msg}", out)
        self.assertFalse(any(msg in x and x.startswith(("warning stress: a say[1].tts", "warning stress: a say[2]"))
                             for x in out), out)

    def test_other_languages_have_no_stress_findings(self):
        sb = self.board([slide("a", ["Тя каза.", "Hello."])], language="en-US")
        self.takes(sb)
        code, out, _err = self.lines(sb)
        self.assertEqual(code, 0, out)
        self.assertFalse(any(" stress" in x.split(":")[0] for x in out), out)
        self.assertEqual(self.stress_files(sb), [])


if __name__ == "__main__":
    unittest.main()
