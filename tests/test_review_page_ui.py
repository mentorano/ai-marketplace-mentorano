#!/usr/bin/env python3
"""The owner review page (utils:review-page) in headless Chromium: its buttons per mode, the
counter, the filter and the history reload of an accept page, the export. Playwright from
PLAYWRIGHT_DIR (a node_modules parent); skipped without node or Playwright. Fixtures:
test_review_page.py.

Run:  PLAYWRIGHT_DIR=<folder with node_modules/playwright> python3 tests/test_review_page_ui.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from test_review_page import Folder, build, serve


NODE = shutil.which("node")


def have_playwright() -> bool:
    pw_dir = os.environ.get("PLAYWRIGHT_DIR")
    if not (NODE and pw_dir):
        return False
    r = subprocess.run([NODE, "-e", "require.resolve('playwright', {paths: [process.argv[1]]})", pw_dir],
                       capture_output=True)
    return r.returncode == 0


CHANGE_THEN_OK = ({"ts": "t1", "id": "LH1", "verdict": "change", "text": "bigger", "comment_id": "comment-1"},
                  {"ts": "t2", "id": "LH1", "verdict": "ok", "text": "", "comment_id": "comment-2"})
DRIVER = Path(__file__).resolve().parent / "review_page_driver.js"


@unittest.skipUnless(have_playwright(), "needs node and PLAYWRIGHT_DIR with Playwright")
class PageTest(Folder):
    """The real page: its buttons per mode, the counter and the filter, the export."""

    def drive(self, *flags: str) -> dict:
        env = {**os.environ, "COMMENTS_FILE": str(self.dir / "comments.jsonl")}
        build.build(self.dir)
        server = serve.make_server(self.dir, port=0, quiet=True)
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/index.html"
            proc = subprocess.run([NODE, str(DRIVER), *flags, url], capture_output=True, text=True, timeout=120,
                                  env=env)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_review_page_buttons_and_export_are_unchanged(self):
        out = self.drive()
        self.assertEqual(out["mode"], "review")
        self.assertEqual(out["buttons"], [["ok", "change", "question"]] * 2)
        self.assertEqual(out["navStatus"], ["—", "—"])
        self.assertIsNone(out["countAfterLoad"])
        self.assertFalse(out["hasFilter"])
        self.assertIn("write what to change or what you ask", out["msgEmptyChange"])
        self.assertIn("## LH2 — Privacy\n\n- (none)\n", out["md"])
        self.assertFalse((self.dir / "comments.jsonl").exists())
        self.assertEqual(out["gets"], 3)  # when opened, before the export, when shown again

    def test_accept_page_counts_filters_and_exports_every_section(self):
        self.write_accept()
        (self.dir / "comments.jsonl").write_text(json.dumps(
            {"ts": "t0", "id": "PR3", "verdict": "question", "text": "which?"}, ensure_ascii=False) + "\n", encoding="utf-8")
        out = self.drive()
        self.assertEqual(out["mode"], "accept")
        self.assertEqual(out["buttons"], [["Works", "Problem", "question"]] * 3)
        self.assertIn("write", out["msgEmptyProblem"])
        self.assert_counter_and_filter(out)
        self.assert_export_has_every_section(out["md"])  # exported with the filter "Problem" still on

    def assert_counter_and_filter(self, out: dict) -> None:
        self.assertTrue(out["hasFilter"])
        self.assertEqual(out["countAfterLoad"], "Works 0 · Problem 0 · Question 1 · Not tested 2")
        self.assertEqual(out["navStatus"], ["Not tested", "Not tested", "question"])
        self.assertEqual(out["countAfterEmptyProblem"], out["countAfterLoad"])
        self.assertEqual(out["countAfterProblem"], "Works 0 · Problem 1 · Question 1 · Not tested 1")
        self.assertEqual((out["visibleProblem"], out["navProblem"]), (["PR1"], ["PR1"]))
        self.assertEqual((out["visibleNotTested"], out["navNotTested"]), (["PR2"], ["PR2"]))
        # the counter covers every section whatever the filter
        self.assertEqual(out["countAfterWorks"], "Works 1 · Problem 0 · Question 1 · Not tested 1")
        self.assertEqual(out["visibleProblemAfterWorks"], [])
        self.assertEqual(out["visibleAll"], ["PR1", "PR2", "PR3"])
        self.assertEqual(out["navStatusAfterWorks"], ["Works", "Not tested", "question"])

    def assert_export_has_every_section(self, md: str) -> None:
        self.assertIn("## PR1 — The login\n\n", md)
        self.assertRegex(md, r"- [^\n]+ · \*\*Problem\*\*: white screen\n- [^\n]+ · \*\*Works\*\*\n")
        self.assertIn("## PR2 — The rating\n\n- Not tested\n", md)
        self.assertIn("## PR3 — The ban\n\n- t0 · **question**: which?\n", md)
        self.assertLess(md.index("## PR1"), md.index("## PR2"))
        self.assertLess(md.index("## PR2"), md.index("## PR3"))
        self.assertNotIn("History not loaded", md)

    def test_accept_page_without_its_history_says_the_count_is_partial(self):
        self.write_accept()
        (self.dir / "comments.jsonl").write_text(json.dumps(
            {"ts": "t0", "id": "PR1", "verdict": "Problem", "text": "white screen"}, ensure_ascii=False) + "\n", encoding="utf-8")
        out = self.drive("--no-history")
        self.assertTrue(out["countAfterLoad"].startswith("History not loaded — the counter is incomplete: "),
                        out["countAfterLoad"])
        self.assertTrue(out["md"].startswith("# Acceptance — TEST: comments\n\nHistory not loaded"), out["md"])

    def test_accept_page_reloads_its_history_when_shown_again_and_before_an_export(self):
        self.write_accept()
        (self.dir / "comments.jsonl").write_text(json.dumps(
            {"ts": "t0", "id": "PR3", "verdict": "question", "text": "which?"}, ensure_ascii=False) + "\n", encoding="utf-8")
        out = self.drive("--reload")
        self.assertTrue(out["reloadedOnShow"], out)
        self.assertEqual(out["countAfterShow"], "Works 1 · Problem 0 · Question 1 · Not tested 1")
        self.assertIn("## PR1 — The login\n\n- t2 · **Problem**: white screen\n", out["mdFresh"])
        self.assertIn("## PR2 — The rating\n\n- t1 · **Works**\n", out["mdFresh"])
        self.assertTrue(out["newerApplied"], out)
        # the held older answer (without t3) came last and changed nothing
        self.assertEqual(out["statusAfterOld"], ["Works", "Works", "question"])
        # a failed reload keeps the view: the verdicts and the counter stay
        self.assertTrue(out["msgAfterFail"].startswith("No connection"), out["msgAfterFail"])
        self.assertEqual(out["statusAfterFail"], ["Works", "Works", "question"])
        self.assertTrue(out["countKeptAfterFail"])
        self.assertTrue(out["reloadedWithLocal"])
        self.assertIn("only here", out["localAfterReload"])
        self.assertIn("only locally", out["localAfterReload"])
    def test_accept_page_reload_merges_comments_kept_only_in_the_page(self):
        def verdicts(items: list[str]) -> list[str]:  # "<ts> · <verdict>[ · only here]\n<text>"
            return [item.split("\n")[0].split(" · ")[1] for item in items]

        self.write_accept()
        (self.dir / "comments.jsonl").write_text(json.dumps(
            {"ts": "t0", "id": "PR3", "verdict": "question", "text": "which?"}, ensure_ascii=False) + "\n", encoding="utf-8")
        out = self.drive("--merge")
        self.assertEqual(verdicts(out["localKeptInOrder"]), ["Problem", "Works"], out["localKeptInOrder"])
        self.assertIn("only here", out["localKeptInOrder"][0])
        self.assertEqual(out["statusAfterLocal"][1], "Works")
        self.assertEqual(len(out["lostAnswer"]), 1, out["lostAnswer"])
        self.assertNotIn("only here", out["lostAnswer"][0])
        self.assertNotIn("only in the page", out["msgAfterLostAnswer"])
        self.assertEqual(verdicts(out["shownBeforeAnswer"]), ["question", "Works"], out["shownBeforeAnswer"])
        self.assertEqual(out["lateAnswer"], out["shownBeforeAnswer"])
        self.assertIn("new question", out["sentAfterOldGet"][-1])
        self.assertFalse(out["msgAfterBack"].startswith("No connection"), out["msgAfterBack"])

    def log(self, *rows: dict) -> None:
        (self.dir / "comments.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")

    def test_an_agents_comment_is_marked_and_never_counts_as_the_owners(self):
        self.write_accept()
        self.log({"ts": "t1", "id": "PR1", "verdict": "Problem", "text": "white screen", "comment_id": "comment-1"},
                 {"ts": "t2", "id": "PR1", "verdict": "fails", "text": "empty", "author": "tester", "comment_id": "tester-02"},
                 {"ts": "t3", "id": "PR1", "verdict": "fixed", "text": "it shows now", "author": "session", "comment_id": "session-3"},
                 {"ts": "t4", "id": "PR1", "verdict": "note", "text": "it is slow", "author": "tester", "comment_id": "tester-04"},
                 {"ts": "t5", "id": "PR2", "verdict": "passes", "text": "", "author": "tester", "comment_id": "tester-05"},
                 {"ts": "t6", "id": "PR3", "verdict": "Works", "text": ""})
        out = self.drive("--authors")
        self.assertEqual(out["navStatus"], ["Problem", "Not tested", "Works"])
        self.assertEqual(out["countAfterLoad"], "Works 1 · Problem 1 · Question 0 · Not tested 1")
        self.assertEqual(out["visibleNotTested"], ["PR2"])
        self.assertEqual(out["tested"], ["Session: fixed", "🤖 AI Mentoranov: passes", "Not tested by an agent"])
        self.assertEqual(out["navText"], ["PR1 Problem · session: fixed", "PR2 Not tested · 🤖 passes", "PR3 Works"])
        self.assertEqual(out["said"], ["t1 · Problem\nwhite screen", "🤖 AI Mentoranov · t2 · fails\nempty",
                                       "Session · t3 · fixed\nit shows now", "🤖 AI Mentoranov · t4 · note\nit is slow"])
        self.assertEqual(out["buttons"], [
            ["comment-1", ["Edit", "Remove"]], ["tester-02", ["Remove"]], ["session-3", ["Remove"]],
            ["tester-04", ["Remove"]], ["tester-05", ["Remove"]], ["line:6", ["Remove"]]])
        self.assertTrue(out["touch"])
        self.assertIn("- t2 · 🤖 AI Mentoranov · **fails**: empty\n", out["md"])
        self.assertIn("## PR2 — The rating\n\n- Not tested\n- t5 · 🤖 AI Mentoranov · **passes**\n", out["md"])

    def test_the_owner_removes_restores_and_edits_a_comment(self):
        self.log({**CHANGE_THEN_OK[0], "text": "bigger <i>"}, CHANGE_THEN_OK[1])
        out = self.drive("--changes")
        self.assertTrue(out["removed"])
        self.assertEqual(out["navAfterRemove"], ["change", "—"])
        self.assertEqual(out["undoKept"], 1)
        self.assertTrue(out["undoIsElsewhere"])  # the second tap of a double tap must not undo the first
        self.assertEqual((out["msgRemoved"], out["msgRestored"]), ("Removed: LH1 — ok", "Restored: LH1 — ok"))
        self.assertEqual(out["unchangedEdit"][:2], [True, 0])
        self.assertNotIn("edited", out["unchangedEdit"][2])
        self.assertTrue(out["restored"])
        self.assertEqual(out["orderAfterRestore"], ["comment-1", "comment-2"])
        self.assertEqual(out["navAfterRestore"], ["ok", "—"])
        self.assertEqual((out["editorText"], out["editorFocused"]), ("bigger <i>", "comment-1"))
        self.assertIn("text", out["emptyEdit"][0])
        self.assertEqual(out["emptyEdit"][1], 1)
        self.assertEqual(out["afterCancel"], "t1 · change\nbigger <i>")
        self.assertTrue(out["saved"])
        self.assertEqual(out["afterSave"], "t1 · change · edited\nsmaller <b>")
        self.assertIn("## LH1 — The reset dialog\n\n- t1 · **change** (edited): smaller <b>\n\n", out["md"])
        self.assertEqual(out["rows"], [["remove", "comment-2", None], ["restore", "comment-2", None],
                                       ["remove", "comment-2", None], ["edit", "comment-1", "smaller <b>"]])

    def test_a_refresh_keeps_what_the_owner_writes_and_what_they_removed(self):
        self.log(*CHANGE_THEN_OK)
        out = self.drive("--refresh")
        self.assertEqual(out["refsAfterPoll"], ["comment-1", "tester-03"])
        self.assertEqual((out["openEdit"], out["focusKept"], out["writing"]), ("new text", "comment-1", "still writing"))
        self.assertEqual(out["editOfRemoved"], "new text")
        self.assertEqual(out["navWhileEditOfRemoved"], ["—", "—"])
        self.assertIn("refused", out["refusedEdit"][0])
        self.assertEqual(out["refusedEdit"][1], "new text")
        self.assertTrue(out["goneAfterCancel"])
        self.assertEqual(out["refsAfterOldGet"], [])
        self.assertTrue(out["offlineMsg"])
        self.assertTrue(out["offlineKept"])
        self.assertIn("only in the page", out["localWarning"])
        self.assertEqual(out["localButtons"], ["rm"])
        self.assertTrue(out["localGone"])

    def test_a_late_answer_loses_no_text_and_undoes_no_removal(self):
        self.log(*CHANGE_THEN_OK)
        out = self.drive("--late")
        self.assertEqual(out["nextText"], "second")
        self.assertEqual(out["whileSaving"], [True, True, True])
        self.assertEqual(out["undoAfterLateAnswer"], 1)
        self.assertEqual(out["msgAfterLateAnswer"], "Removed: LH1 — ok")
        self.assertEqual(out["orderAfterTwo"], ["comment-1", "comment-2"])
        self.assertEqual(out["navAfterTwo"][0], "ok")
        self.assertEqual((out["lostShown"], out["lostUndo"], out["lostRemoved"]), (False, True, True))
        self.assertTrue(out["lostRestored"])

    def test_a_late_failure_brings_no_removed_comment_back(self):
        out = self.drive("--late-failure")
        self.assertEqual(out["afterLateFailure"], [["undo"], "Removed: LH1 — ok"])
        self.assertEqual(out["restoredDuringRemoval"], [True, ["remove", "restore"]])
        self.assertEqual(out["restoredAfterLostRemoval"], [True, ["remove", "restore"]])
        self.assertEqual(out["removedElsewhere"], [])

    def test_a_removal_under_a_filter_can_be_taken_back_and_then_expires(self):
        self.write_accept()
        self.log({"ts": "t1", "id": "PR1", "verdict": "Problem", "text": "white screen", "comment_id": "comment-1"})
        out = self.drive("--filtered")
        self.assertEqual(out["visibleWithUndo"], ["PR1"])
        start, later, again = out["bar"]
        self.assertGreater(start, 0.9)
        self.assertTrue(0.6 < later < 0.85, out["bar"])  # 1.5 of 8 seconds, also after a refresh
        self.assertGreater(again, 0.9)
        self.assertEqual(out["bars"], 1)
        self.assertTrue(out["restored"])
        self.assertEqual(out["countAfterRestore"], "Works 0 · Problem 1 · Question 0 · Not tested 2")
        self.assertTrue(out["undoExpires"])
        self.assertEqual(out["countAfterRemove"], "Works 0 · Problem 0 · Question 0 · Not tested 3")

    def test_a_bar_runs_while_an_agent_tests_a_section(self):
        now = datetime.now().astimezone()
        self.log({"ts": now.isoformat(timespec="seconds"), "id": "LH1", "verdict": "testing", "text": "",
                  "author": "tester", "comment_id": "tester-01"},
                 {"ts": (now - timedelta(hours=1)).isoformat(timespec="seconds"), "id": "LH2", "verdict": "testing",
                  "text": "", "author": "tester", "comment_id": "tester-02"})
        out = self.drive("--testing")
        # an agent that stopped without a result does not look busy for ever
        self.assertEqual(out["tested"], ["🤖 AI Mentoranov is testing…", "🤖 AI Mentoranov: started, but gave no result"])
        self.assertEqual(out["busy"], [True, False])
        self.assertEqual(out["navText"], ["LH1 — · 🤖 is testing…", "LH2 — · 🤖 no result"])
        self.assertTrue(out["barGoesOn"])  # a refresh does not start it again
        self.assertEqual(out["busyAfterNote"], [True, False])
        self.assertEqual((out["testedAfter"][0], out["busyAfter"]), ("🤖 AI Mentoranov: passes", [False, False]))

    def test_a_rebuilt_page_reloads_by_itself_when_nothing_can_be_lost(self):
        self.write_accept()
        out = self.drive("--rebuild")
        for name in ("reloadedWithoutBuild", "reloadedWhileWriting", "reloadedWhileFocused", "reloadedDuringUndo",
                     "reloadedTwice", "reloadedWithLocal"):
            with self.subTest(name=name):
                self.assertFalse(out[name])
        self.assertEqual(out["textKept"], "unfinished")
        self.assertIn("will reload", out["msgWaiting"])
        self.assertTrue(out["reloadedWhenFree"])
        self.assertTrue(out["newText"])
        self.assertEqual(out["filterKept"], ["PR2", "PR3"])
        self.assertLess(out["moved"], 5)
        self.assertIn("updated", out["msgReloaded"])

    def test_the_page_refreshes_by_itself_while_it_is_visible(self):
        out = self.drive("--timer")
        self.assertTrue(out["shownByTimer"])
        self.assertEqual(out["getsWhileHidden"], 0)

    def test_rows_without_a_comment_id_from_an_old_server_are_all_kept(self):
        out = self.drive("--old-server")
        self.assertIn("**ok**: first", out["md"])
        self.assertIn("**ok**: second", out["md"])

    def test_two_equal_comments_on_a_review_page_are_two_rows(self):
        out = self.drive("--twice")
        self.assertEqual(len(out["twice"]), 2, out["twice"])
        self.assertEqual(out["md"].split("## LH1")[1].split("## LH2")[0].count("**ok**"), 2, out["md"])
        rows = (self.dir / "comments.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len({json.loads(r)["comment_id"] for r in rows}), 2)

    def test_accept_page_merges_by_comment_id_and_orders_by_time(self):
        def verdicts(items: list[str]) -> list[str]:  # "<ts> · <verdict>[ · only here]\n<text>"
            return [item.split("\n")[0].split(" · ")[1] for item in items]

        self.write_accept()
        (self.dir / "comments.jsonl").write_text(json.dumps(  # an old record without a comment_id
            {"ts": "t0", "id": "PR3", "verdict": "question", "text": "which?"}, ensure_ascii=False) + "\n", encoding="utf-8")
        out = self.drive("--ids")
        self.assertEqual(verdicts(out["sameVerdictTwice"]), ["Works", "Works"], out["sameVerdictTwice"])
        self.assertEqual(verdicts(out["laterLocal"]), ["Works", "Problem"], out["laterLocal"])
        self.assertEqual(out["navAfterIds"], ["Problem", "Works", "question"])
        self.assertRegex(out["md"], r"## PR1 — The login\n\n- [^\n]+ · \*\*Works\*\*\n- [^\n]+ · \*\*Problem\*\*: on the phone\n")
        self.assertEqual(out["md"].split("## PR2")[1].split("## PR3")[0].count("**Works**"), 2, out["md"])
        self.assertIn("## PR3 — The ban\n\n- t0 · **question**: which?\n", out["md"])

if __name__ == "__main__":
    unittest.main()
