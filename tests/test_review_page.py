#!/usr/bin/env python3
"""Tests for the owner review page (utils:review-page): plugins/utils/skills/review-page/scripts/.

build.py turns sections.json into index.html, comments.py prints the owner's comments for the
triage, SKILL.md says when a session starts a page. The shared fixtures live here too; the
server is in test_review_page_server.py, the page in a browser in test_review_page_ui.py.

Run:  python3 tests/test_review_page.py
"""
from __future__ import annotations

import html
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "plugins" / "utils" / "skills" / "review-page" / "scripts"
sys.path.insert(0, str(SCRIPTS))


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"review_page_{name}", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build = load("build")
serve = load("serve")
comments = load("comments")

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def sections() -> dict:
    return {
        "title": "Review — the dialogs",
        "intro": "Two changes to review.",
        "sections": [
            {"id": "LH1", "title": "The reset dialog", "task": "ZD3",
             "text": ["New text <b>with a tag</b> and {{SECTIONS}}."], "look": "is the text clear",
             "links": [{"href": "http://127.0.0.1:5173/admin", "label": "live"}],
             "notes": ["No picture of the empty state."],
             "shots": [{"src": "LH1/dialog 390x844.png", "caption": "phone, dark"}],
             "code": "- old\n+ new"},
            {"id": "LH2", "title": "Privacy", "text": "One paragraph."},
        ],
    }


def accept_sections() -> dict:
    return {
        "title": "Acceptance — TEST",
        "mode": "accept",
        "sections": [
            {"id": "PR1", "title": "The login", "steps": ["Open <b>admin</b>", "Press \"Log in\""],
             "links": [{"href": "https://test.example.org/admin", "label": "TEST"}],
             "shots": [{"src": "PR1/login-390x844.png", "caption": "phone"}]},
            {"id": "PR2", "title": "The rating", "text": "New deadline."},
            {"id": "PR3", "title": "The ban"},
        ],
    }


REVIEW_VERDICTS = [["ok", "ok", False], ["change", "chg", True], ["question", "q", True]]
ACCEPT_VERDICTS = [["Works", "ok", False], ["Problem", "chg", True], ["question", "q", True]]


def page_verdicts(page: str) -> list:
    match = re.search(r'data-verdicts="([^"]*)"', page)
    return json.loads(html.unescape(match.group(1))) if match else None


class Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "review"
        (self.dir / "LH1").mkdir(parents=True)
        (self.dir / "LH1" / "dialog 390x844.png").write_bytes(PNG)
        self.write(sections())

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, data) -> None:
        (self.dir / "sections.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def write_accept(self, data=None) -> None:
        (self.dir / "PR1").mkdir(exist_ok=True)
        (self.dir / "PR1" / "login-390x844.png").write_bytes(PNG)
        self.write(data or accept_sections())

    def page(self) -> str:
        return (self.dir / "index.html").read_text(encoding="utf-8")

class BuildTest(Folder):
    def test_builds_an_escaped_page_with_every_section(self):
        code, text = build.build(self.dir)
        self.assertEqual(code, 0, text)
        self.assertTrue(text.startswith("BUILT "), text)
        page = (self.dir / "index.html").read_text(encoding="utf-8")
        self.assertIn('<section id="LH1" data-title="The reset dialog">', page)
        self.assertIn('<section id="LH2"', page)
        self.assertIn("&lt;b&gt;with a tag&lt;/b&gt;", page)
        self.assertNotIn("<b>with a tag</b>", page)
        # a placeholder inside the owner's text is not expanded
        self.assertIn("and {{SECTIONS}}.", page)
        self.assertNotRegex(page, r"\{\{(TITLE|INTRO)\}\}")
        self.assertIn('src="LH1/dialog%20390x844.png"', page)
        self.assertIn("Look at: is the text clear", page)
        self.assertIn("(ZD3)", page)
        self.assertIn('href="http://127.0.0.1:5173/admin"', page)
        self.assertIn("<pre>- old\n+ new</pre>", page)
        self.assertIn("<title>Review — the dialogs</title>", page)

    def test_a_section_says_what_was_tested_and_what_was_not(self):
        data = sections()
        data["sections"][0].update(tested="Chrome 390×844: <b>saves</b>.", not_tested="a real phone.")
        data["sections"][1].update(not_tested="dev and prod.")
        self.write(data)
        self.assertEqual(build.build(self.dir)[0], 0)
        page = self.page()
        self.assertIn('<div class="tests"><b>Tested:</b> Chrome 390×844: &lt;b&gt;saves&lt;/b&gt;. '
                      '<b>Not tested:</b> a real phone.</div>', page)
        self.assertIn('<div class="tests"><b>Not tested:</b> dev and prod.</div>', page)
        self.assertEqual(page.count('<div class="tests">'), 2)
        data["sections"][0]["tested"] = ["Chrome"]
        self.write(data)
        code, text = build.build(self.dir)
        self.assertEqual(code, 2)
        self.assertIn("sections[0].tested", text)

    def test_a_page_without_mode_is_a_review_page(self):
        build.build(self.dir)
        page = self.page()
        self.assertEqual(page_verdicts(page), REVIEW_VERDICTS)
        self.assertIn('data-mode="review"', page)
        self.assertNotIn('"yes"', page)
        self.assertIn("prefers-color-scheme:dark", page)
        self.assertIn("Download all comments (.md)", page)
        self.assertIn("&quot;ok&quot; here means &quot;looks right&quot;, not permission for a merge, a push or any other action.", page)
        # review mode has no counter and no filter
        self.assertNotIn('id="count"', page)
        self.assertNotIn('id="filter"', page)

    def test_an_accept_page_has_its_verdicts_steps_counter_and_filter(self):
        self.write_accept()
        code, text = build.build(self.dir)
        self.assertEqual(code, 0, text)
        page = self.page()
        self.assertEqual(page_verdicts(page), ACCEPT_VERDICTS)
        self.assertIn('data-mode="accept"', page)
        self.assertIn('<ol class="steps"><li>Open &lt;b&gt;admin&lt;/b&gt;</li><li>Press &quot;Log in&quot;</li></ol>', page)
        self.assertNotIn("<b>admin</b>", page)
        self.assertIn('href="https://test.example.org/admin"', page)
        self.assertIn('id="count"', page)
        self.assertIn('id="filter"', page)
        for word in ("All", "Not tested", "Problem"):
            self.assertIn(f">{word}</button>", page)
        # the intro names "Works" and what it does not grant
        self.assertIn("&quot;Works&quot; here means &quot;tested and it works&quot;, not permission for a merge, a push, a deploy or any other action.", page)
        self.assertNotIn("&quot;ok&quot; here means", page)

    def test_accept_takes_zero_or_one_shot_per_section(self):
        self.write_accept()
        self.assertEqual(build.build(self.dir)[0], 0)  # PR1 one shot, PR2 and PR3 none
        data = accept_sections()
        (self.dir / "PR1" / "login-375x667.png").write_bytes(PNG)
        data["sections"][0]["shots"].append({"src": "PR1/login-375x667.png"})
        self.write(data)
        code, text = build.build(self.dir)
        self.assertEqual(code, 2, text)
        self.assertIn("sections[0].shots", text)
        # the same two shots are fine on a review page
        del data["mode"]
        self.write(data)
        self.assertEqual(build.build(self.dir)[0], 0)

    def test_a_bad_mode_or_bad_steps_is_bad_input(self):
        cases = {
            "unknown mode": lambda d: d.update(mode="acceptance"),
            "mode not a string": lambda d: d.update(mode=["accept"]),
            "steps a string": lambda d: d["sections"][1].update(steps="one step"),
            "steps not strings": lambda d: d["sections"][1].update(steps=["a", 2]),
        }
        for name, change in cases.items():
            with self.subTest(case=name):
                data = accept_sections()
                change(data)
                self.write_accept(data)
                code, text = build.build(self.dir)
                self.assertEqual(code, 2, text)
        data = accept_sections()
        data["mode"] = "review"
        self.write_accept(data)
        self.assertEqual(build.build(self.dir)[0], 0)

    def test_a_build_that_changes_nothing_leaves_the_page_alone(self):
        build.build(self.dir)
        index = self.dir / "index.html"
        os.utime(index, (1_000_000_000, 1_000_000_000))
        self.assertEqual(build.build(self.dir)[0], 0)
        self.assertEqual(index.stat().st_mtime, 1_000_000_000)  # an open page reloads on a newer file
        data = sections()
        data["title"] = "Other"
        self.write(data)
        build.build(self.dir)
        self.assertGreater(index.stat().st_mtime, 1_000_000_000)
        # a browser sees whole seconds: a second build within one still counts as newer
        first = int(index.stat().st_mtime)
        self.write(sections())
        build.build(self.dir)
        self.assertGreater(int(index.stat().st_mtime), first)
        self.assertEqual([p.name for p in self.dir.iterdir() if "index" in p.name], ["index.html"])

    def test_a_missing_screenshot_writes_nothing(self):
        (self.dir / "LH1" / "dialog 390x844.png").unlink()
        code, text = build.build(self.dir)
        self.assertEqual(code, 1)
        self.assertIn("MISSING LH1 LH1/dialog 390x844.png", text)
        self.assertFalse((self.dir / "index.html").exists())

    def test_bad_input_is_refused(self):
        cases = {
            "duplicate id": lambda d: d["sections"][1].update(id="LH1"),
            "one-letter id": lambda d: d["sections"][0].update(id="F1"),
            "shot outside": lambda d: d["sections"][0]["shots"][0].update(src="../x.png"),
            "absolute shot": lambda d: d["sections"][0]["shots"][0].update(src="/etc/x.png"),
            "script link": lambda d: d["sections"][0]["links"][0].update(href="javascript:alert(1)"),
            "no title": lambda d: d.update(title=""),
            "no sections": lambda d: d.update(sections=[]),
            "shots not a list": lambda d: d["sections"][0].update(shots="x.png"),
        }
        for name, change in cases.items():
            with self.subTest(case=name):
                data = sections()
                change(data)
                self.write(data)
                code, _ = build.build(self.dir)
                self.assertEqual(code, 2)

    def test_cli_exit_codes(self):
        ok = subprocess.run([sys.executable, str(SCRIPTS / "build.py"), str(self.dir)],
                            capture_output=True, text=True, timeout=30)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        bad = subprocess.run([sys.executable, str(SCRIPTS / "build.py")],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(bad.returncode, 2)

class CommentsReportTest(Folder):
    def test_report_by_section_marks_new_rows_and_strays(self):
        rows = [{"ts": "t1", "id": "LH1", "verdict": "change", "text": "larger"},
                {"ts": "t2", "id": "LH2", "verdict": "ok", "text": ""},
                {"ts": "t3", "id": "LH1", "verdict": "question", "text": "why\nso?"},
                {"ts": "t4", "id": "ZZ9", "verdict": "ok", "text": ""}]
        text = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n{broken\n"
        (self.dir / "comments.jsonl").write_text(text, encoding="utf-8")
        out = comments.report(self.dir, since=2)
        self.assertTrue(out.startswith("Lines: 5\n"), out)
        self.assertLess(out.index("## LH1 — The reset dialog"), out.index("## LH2 — Privacy"))
        self.assertIn("Last: question", out)
        self.assertIn("- L1 t1 **change**: larger", out)
        self.assertIn("- L3 [new] t3 **question**: why\n  so?", out)
        self.assertIn("## No section", out)
        self.assertIn("'ZZ9'", out)

    def test_a_line_still_being_written_is_left_for_the_next_read(self):
        done = json.dumps({"ts": "t1", "id": "LH1", "verdict": "ok", "text": ""}, ensure_ascii=False)
        half = json.dumps({"ts": "t2", "id": "LH2", "verdict": "ok", "text": ""}, ensure_ascii=False)
        (self.dir / "comments.jsonl").write_text(done + "\n" + half, encoding="utf-8")
        out = comments.report(self.dir)
        self.assertTrue(out.startswith("Lines: 1\n"), out)
        self.assertIn("- L1 [new] t1 **ok**", out)  # no --since: every row is new
        self.assertNotIn("t2", out)

    def test_a_multibyte_character_cut_mid_write_does_not_break_the_read(self):
        done = json.dumps({"ts": "t1", "id": "LH1", "verdict": "ok", "text": ""}, ensure_ascii=False)
        tail = '{"ts": "t2", "id": "LH2", "verdict": "question", "text": "'.encode("utf-8") + "é".encode("utf-8")[:1]
        (self.dir / "comments.jsonl").write_bytes(done.encode("utf-8") + b"\n" + tail)
        out = comments.report(self.dir)
        self.assertTrue(out.startswith("Lines: 1\n"), out)
        self.assertIn("- L1 [new] t1 **ok**", out)  # no --since: every row is new

    def test_no_comments_yet(self):
        out = comments.report(self.dir)
        self.assertTrue(out.startswith("Lines: 0\n"))
        self.assertEqual(out.count("Last: no comment"), 2)
        self.assertNotIn("Not tested", out)

    def test_review_mode_output_is_unchanged(self):
        rows = [{"ts": "t1", "id": "LH1", "verdict": "ok", "text": ""}]
        (self.dir / "comments.jsonl").write_text(json.dumps(rows[0], ensure_ascii=False) + "\n", encoding="utf-8")
        self.assertEqual(comments.report(self.dir).splitlines(), [
            "Lines: 1", "# Review — the dialogs", "",
            "## LH1 — The reset dialog", "Last: ok", "- L1 [new] t1 **ok**", "",
            "## LH2 — Privacy", "Last: no comment"])

    def test_accept_report_names_the_not_tested_sections_at_the_end(self):
        self.write_accept()
        rows = [{"ts": "t1", "id": "PR1", "verdict": "Problem", "text": "white screen"},
                {"ts": "t2", "id": "PR1", "verdict": "Works", "text": ""}]
        text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        (self.dir / "comments.jsonl").write_text(text, encoding="utf-8")
        out = comments.report(self.dir, since=1)
        self.assertTrue(out.startswith("Lines: 2\n"), out)
        self.assertIn("## PR1 — The login\nLast: Works\n- L1 t1 **Problem**: white screen\n- L2 [new] t2 **Works**", out)
        self.assertIn("## PR2 — The rating\nLast: Not tested\n", out)
        self.assertNotIn("no comment", out)
        self.assertTrue(out.rstrip().endswith("## Not tested\n- PR2 — The rating\n- PR3 — The ban"), out)

class CommentChangesReportTest(Folder):
    """comments.py on a file with agents' comments and with removed, restored and edited ones."""

    def log(self, *rows: dict) -> None:
        (self.dir / "comments.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")

    @staticmethod
    def row(n: int, verdict: str, **more) -> dict:
        return {"ts": f"t{n}", "id": "LH1", "verdict": verdict, "text": "", "comment_id": f"comment-{n}", **more}

    @staticmethod
    def change(event: str, n: int, **more) -> dict:
        return {"ts": "t9", "event": event, "ref": f"comment-{n}", "id": "LH1", **more}

    def test_an_agents_comment_is_named_and_is_never_the_last_verdict(self):
        self.log(self.row(1, "change", text="bigger"), self.row(2, "passes", author="tester"),
                 self.row(3, "fixed", text="it is big now", author="session"),
                 self.row(4, "passes", id="LH2", author="tester"))
        out = comments.report(self.dir, since=1)
        self.assertIn("## LH1 — The reset dialog\nLast: change\n- L1 t1 **change**: bigger\n"
                      "- L2 [new] t2 [tester] **passes**\n- L3 [new] t3 [session] **fixed**: it is big now\n", out)
        self.assertIn("## LH2 — Privacy\nLast: no comment\n- L4 [new] t4 [tester] **passes**", out)

    def test_an_accept_section_only_an_agent_tested_is_still_not_tested(self):
        self.write_accept()
        self.log(self.row(1, "passes", id="PR1", author="tester"), self.row(2, "Works", id="PR2"),
                 self.row(3, "Works", id="PR3"), {"ts": "t4", "event": "remove", "ref": "comment-3", "id": "PR3"})
        out = comments.report(self.dir)
        self.assertIn("## PR1 — The login\nLast: Not tested\n", out)
        self.assertTrue(out.rstrip().endswith("## Not tested\n- PR1 — The login\n- PR3 — The ban"), out)

    def test_a_removed_comment_falls_back_to_the_one_before(self):
        self.log(self.row(1, "change", text="bigger"), self.row(2, "ok"), self.change("remove", 2))
        out = comments.report(self.dir)
        self.assertTrue(out.startswith("Lines: 3\n"), out)
        self.assertIn("Last: change\n- L1 [new] t1 **change**: bigger\n\n", out)

    def test_a_change_of_a_comment_already_read_is_new(self):
        first = [self.row(1, "change", text="bigger"), self.row(2, "question", text="why"), self.row(3, "ok"), self.change("remove", 3)]
        self.log(*first, self.change("remove", 1), self.change("edit", 2, text="why so"), self.change("restore", 3))
        out = comments.report(self.dir, since=4)
        self.assertIn("- L1 [new] t1 **change** (removed): bigger\n"
                      "- L2 [new] t2 **question** (edited): why so\n"
                      "- L3 [new] t3 **ok** (restored)\n", out)
        self.assertIn("Last: ok\n", out)
        # read again after that: nothing is new and the removed one is gone
        again = comments.report(self.dir, since=7)
        self.assertNotIn("[new]", again)
        self.assertNotIn("bigger", again)
        self.assertIn("- L2 t2 **question** (edited): why so", again)

    def test_a_comment_written_and_removed_between_two_reads_is_not_shown(self):
        self.log(self.row(1, "change", text="by mistake"), self.change("remove", 1),
                 self.row(2, "ok"), self.change("remove", 2), self.change("restore", 2))
        out = comments.report(self.dir)
        self.assertNotIn("by mistake", out)
        self.assertIn("- L3 [new] t2 **ok**\n", out + "\n")

    def test_broken_changes_are_ignored(self):
        self.log(self.row(1, "ok"), {"event": "remove", "ref": ["x"]}, {"event": "remove"}, {"event": {"a": 1}, "ref": "comment-1"},
                 {"event": "edit", "ref": "comment-1", "text": 5}, self.change("remove", 7), self.row(8, "ok", author=["x"]))
        out = comments.report(self.dir)
        self.assertIn("Last: ok\n- L1 [new] t1 **ok**\n", out)
        self.assertNotIn("No section", out)


class UtilsSkillTextTest(unittest.TestCase):
    """The utils:review-page skill: when a normal session starts a page and how it ends it."""

    def setUp(self):
        self.text = (SCRIPTS.parent / "SKILL.md").read_text(encoding="utf-8")
        match = re.match(r"---\n(.*?)\n---\n", self.text, re.S)
        self.assertIsNotNone(match, "SKILL.md has no frontmatter")
        self.frontmatter = match.group(1)
        self.body = self.text[match.end():]
        self.flat = " ".join(self.text.split())
        self.flat_body = " ".join(self.body.split())

    def test_frontmatter_names_the_skill_and_its_triggers(self):
        self.assertIn("name: review-page", self.frontmatter.splitlines())
        description = next(line for line in self.frontmatter.splitlines()
                           if line.startswith("description:"))
        for needle in ("two or more", "review page", "\"done\""):
            with self.subTest(needle=needle):
                self.assertIn(needle, description)
        self.assertRegex(description, r"[Nn]ot for yes/no")

    def test_the_body_names_the_scripts_and_their_flags(self):
        for needle in ("scripts/build.py", "scripts/serve.py", "--lan", "scripts/comments.py",
                       "--since", "start_new_session=True"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.body)

    def test_background_agents_start_a_page_only_on_their_prompts_word(self):
        self.assertIn("only when its prompt says so", self.flat)

    def test_the_stop_command_stands_in_its_own_code_block(self):
        self.assertIn("kill <PID>", self.body)
        self.assertIn("its own code block", self.flat_body)

    def test_a_pid_that_is_no_longer_the_server_is_not_killed(self):
        self.assertIn("the server is already gone: do not kill that PID, and say so",
                      self.flat_body)
        self.assertIn("shows both `serve.py` and this page's review folder path",
                      self.flat_body)

    def test_the_owners_request_gets_a_page_also_for_one_item(self):
        self.assertIn("The owner's request always gets a page, also for a single item.",
                      self.flat_body)
        self.assertIn("One item, and the session decides on its own: no page.", self.flat_body)

    def test_the_start_one_liner_leaves_the_shell_where_it_was(self):
        line = next(line for line in self.body.splitlines() if "start_new_session=True" in line)
        self.assertNotIn("cd ", line)

    def test_a_handoff_carries_the_open_page(self):
        self.assertIn("A handoff or handover prompt written while a page is open carries the "
                      "review folder, the PID, the URL and the phone URL, and `lines read: <n>`",
                      self.flat_body)

    def test_ok_on_the_page_grants_nothing(self):
        self.assertIn("\"ok\"", self.flat_body)
        self.assertIn("never grants", self.flat_body)

    def test_accept_mode_has_its_triggers_and_grants_nothing(self):
        description = next(line for line in self.frontmatter.splitlines() if line.startswith("description:"))
        for needle in ("test deployed changes live", "test checklist", "acceptance checklist", 'in accept mode "Works", "Problem", "question"'):
            with self.subTest(needle=needle):
                self.assertIn(needle, description)
        self.assertIn('`"mode": "accept"`', self.body)
        self.assertIn("\"Works\" on an accept page means \"I tested it and it works\" and never grants",
                      self.flat_body)
        self.assertIn("zero or one per section, phone size", self.flat_body)

    def test_the_page_is_never_published(self):
        self.assertIn("The page and its files are never a claude.ai artifact, never committed, "
                      "never published", self.flat_body)

    def test_the_tester_starts_for_working_behaviour_or_when_everything_is_asked_for(self):
        for needle in ("only when the page has working behaviour to test", '"test everything"', "every section",
                       "`tester-prompt.md`", '`model: "opus"`', '`effort: "medium"`',
                       "check each finding in the code before you fix it", "scripts/say.py"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.flat_body)

    def test_the_page_is_ordered_for_the_owner_and_kept_up_to_date(self):
        for needle in ("First the items that need the owner's opinion", '"My choice: …"', '"After your comment: …"',
                       '"Fixed after the test: …"', "`tested` and `not_tested`"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.flat_body)

    def test_an_agents_comment_is_never_the_owners_answer(self):
        self.assertIn("Rows marked [tester] or [session] are never the owner's answer", self.flat_body)
        self.assertIn("a row marked (removed) closes that request", self.flat_body)

    def test_the_tester_prompt_holds_its_limits(self):
        text = " ".join((SCRIPTS.parent / "tester-prompt.md").read_text(encoding="utf-8").split())
        for needle in ("say.py", "--as tester", "before you start a section", "Do not trust the page",
                       "Change no code", "Commit nothing", "only the test data you made", "file:line",
                       "Never write all the comments at the end", "skipped"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)

    def test_no_captain_run_state_in_a_normal_session(self):
        self.assertNotIn("run.md", self.text)
        self.assertNotIn("## Processes", self.text)

    def test_the_readme_lists_the_skill(self):
        readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
        self.assertIn("`utils:review-page`", readme)
        self.assertIn("plugins/utils/skills/review-page/SKILL.md", readme)
        changelog = " ".join((ROOT / "CHANGELOG.md").read_text(encoding="utf-8").split())
        self.assertIn("New skill `review-page`", changelog)
        self.assertIn("`review-page` gets an accept mode", changelog)


if __name__ == "__main__":
    unittest.main()
