#!/usr/bin/env python3
"""Tests for the four skills that utils adapted from the superpowers plugin (MIT).

brainstorming, systematic-debugging, test-driven-development and writing-skills were copied
from superpowers 7.0.2 and adapted to this marketplace's way of working: a spec in `docs/plans/`
and the implementation straight from it (no separate implementation plan), self-review and the
repository's tests instead of a verification skill, the cleanup after the reviews, no pull
request. These tests pin what the adaptation must keep: no reference to a superpowers skill or
folder, the license notice, a text the public sync accepts, and each resolved conflict.

Run:  python3 tests/test_superpowers_copies.py
"""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "plugins" / "utils" / "skills"
COPIES = ("brainstorming", "systematic-debugging", "test-driven-development", "writing-skills")
NOTICE = SKILLS / "THIRD-PARTY-NOTICES.md"
NOTICE_LINE = "Adapted from the superpowers plugin (MIT), see [`../THIRD-PARTY-NOTICES.md`](../THIRD-PARTY-NOTICES.md)."
SYNC_CONFIG = ROOT / ".claude" / "skills" / "sync-public" / "config.json"
PROJECT_SETTINGS = ROOT / ".claude" / "settings.json"
MIT_LICENSE = """Copyright (c) 2025 Jesse Vincent

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit
persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the
Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE."""
DROPPED_SKILLS = (
    "writing-plans", "executing-plans", "subagent-driven-development", "using-git-worktrees",
    "finishing-a-development-branch", "verification-before-completion", "requesting-code-review",
    "receiving-code-review", "dispatching-parallel-agents", "using-superpowers",
)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def flat(path: Path) -> str:
    return " ".join(read(path).split())


def copied_files() -> list[Path]:
    return sorted(p for name in COPIES for p in (SKILLS / name).rglob("*") if p.is_file())


def mentions(needles) -> list[tuple[str, str]]:
    """(file, needle) for every needle found in a copied file."""
    texts = {path: read(path) for path in copied_files()}
    return [(str(path.relative_to(ROOT)), needle)
            for path, text in texts.items() for needle in needles if needle in text]


def pointed_files(text: str) -> list[str]:
    """Markdown link targets and "<name> in this directory" mentions."""
    links = re.findall(r"\]\(([\w./-]+\.\w+)\)", text)
    here = re.findall(r"`?([\w.-]+\.(?:md|dot|js|sh|ts))`? (?:\()?in this directory", text)
    return links + here


def section(text: str, heading: str) -> str:
    """The body under `heading` up to the next heading of the same or a higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    rest = text[text.index(heading) + len(heading):]
    match = re.search(rf"(?m)^#{{1,{level}}} ", rest)
    return rest[:match.start()] if match else rest


class EveryCopyTest(unittest.TestCase):
    """What holds for every copied file."""

    maxDiff = None

    def test_every_copy_has_the_notice_line_under_its_title(self):
        for name in COPIES:
            lines = read(SKILLS / name / "SKILL.md").split("\n---\n", 1)[1].strip().splitlines()
            with self.subTest(skill=name):
                self.assertTrue(lines[0].startswith("# "), lines[0])
                self.assertEqual(lines[2], NOTICE_LINE)

    def test_the_notice_carries_the_whole_mit_license(self):
        text = flat(NOTICE)
        self.assertIn("MIT License " + " ".join(MIT_LICENSE.split()), text)
        for name in COPIES:
            self.assertIn(f"`{name}`", text)

    def test_no_copy_names_a_superpowers_skill_or_folder(self):
        self.assertEqual(mentions(("superpowers:", "docs/superpowers", ".superpowers/")), [])

    def test_no_copy_sends_the_reader_to_a_skill_that_was_not_copied(self):
        self.assertEqual(mentions(DROPPED_SKILLS), [])

    @unittest.skipUnless(SYNC_CONFIG.is_file(), "the sync config is private; the public copy has none")
    def test_the_public_sync_accepts_the_copies(self):
        config = json.loads(read(SYNC_CONFIG))
        patterns = [re.compile(p, re.IGNORECASE) for p in config["deny"]]
        patterns += [re.compile(rf"\b{re.escape(name)}\b", re.IGNORECASE) for name in config["private_plugins"]]
        for path in copied_files() + [NOTICE, Path(__file__).resolve()]:
            text = read(path)
            with self.subTest(file=str(path.relative_to(ROOT))):
                self.assertEqual([p.pattern for p in patterns if p.search(text)], [])
                self.assertIsNone(re.search("[\u0400-\u04FF]", text))

    def test_every_file_a_copy_points_to_is_there(self):
        missing = [(str(path.relative_to(ROOT)), name)
                   for path in copied_files() if path.suffix == ".md"
                   for name in pointed_files(read(path)) if not (path.parent / name).is_file()]
        self.assertEqual(missing, [])

    def test_bundled_scripts_are_called_through_their_interpreter(self):
        self.assertIn('echo "Usage: bash $0', read(SKILLS / "systematic-debugging" / "find-polluter.sh"))
        render = read(SKILLS / "writing-skills" / "render-graphs.js")
        self.assertIn("'Usage: node render-graphs.js", render)
        self.assertIn("node render-graphs.js ../test-driven-development", render)
        docs = "\n".join(read(p) for p in copied_files() if p.suffix == ".md")
        self.assertIn("bash find-polluter.sh", docs)
        self.assertIn("node render-graphs.js", docs)
        self.assertNotRegex(docs, r"(?<!bash )\./find-polluter\.sh")
        self.assertNotRegex(docs, r"(?<!node )\./render-graphs\.js")


class BrainstormingTest(unittest.TestCase):
    """The spec is the last document before the code: no plan, docs/plans/, a part for the builder."""

    def setUp(self):
        self.path = SKILLS / "brainstorming" / "SKILL.md"
        self.text = read(self.path)
        self.flat = " ".join(self.text.split())

    def test_the_description_says_when_without_a_must(self):
        description = re.search(r"(?m)^description: (.*)$", self.text).group(1)
        self.assertTrue(description.strip("\"'").startswith("Use when"), description)
        self.assertNotIn("MUST", description)

    def test_the_spec_goes_to_docs_plans(self):
        self.assertIn("`docs/plans/YYYY-MM-DD-<topic>-design.md`", self.flat)
        self.assertIn("`docs/plans/done/`", self.flat)

    def test_the_spec_has_a_part_for_the_builder(self):
        body = " ".join(section(self.text, "## The Written Design").split())
        self.assertIn("**For the builder**, a short part with no steps and no code", body)
        self.assertIn("the files the change touches", body)
        self.assertIn("the five inputs most likely to break it, each with the test that pins it", body)

    def test_after_the_approval_comes_the_implementation_not_a_plan(self):
        gate = " ".join(self.text.split("<HARD-GATE>", 1)[1].split("</HARD-GATE>", 1)[0].split())
        self.assertIn("the next step is the implementation, straight from the design doc: red tests first", gate)
        self.assertIn("`utils:test-driven-development`", gate)
        self.assertIn("never starts captain", gate)
        self.assertNotRegex(self.flat, r"(?i)go on to the plan|next step is the plan|could plan from")

    def test_the_spec_is_self_reviewed_before_the_builder_check(self):
        self.assertIn("run `utils:self-review` on it and report its `self-review:` line", self.flat)
        self.assertLess(self.flat.index("**Self-review:** before anyone else reads the document"),
                        self.flat.index("builder-check-prompt.md"))
        self.assertNotRegex(read(SKILLS / "brainstorming" / "builder-check-prompt.md"), r"(?i)\bplan\b")

    def test_the_short_path_writes_and_self_reviews_the_doc_before_building(self):
        self.assertIn("write the short design doc as approved, run `utils:self-review` on it, and go on to the "
                      "implementation", self.flat)

    def test_no_visual_companion(self):
        self.assertFalse((SKILLS / "brainstorming" / "visual-companion.md").exists())
        self.assertFalse((SKILLS / "brainstorming" / "scripts").exists())
        self.assertNotIn("Visual Companion", self.text)
        for path in copied_files():
            self.assertNotIn("visual-companion", read(path), str(path))
        self.assertIn("take a screenshot of each, and show the screenshots with `utils:review-page`", self.flat)


class SystematicDebuggingTest(unittest.TestCase):
    """Verification is the whole test suite plus a self-review; diagnostics leave no trace."""

    def setUp(self):
        self.flat = flat(SKILLS / "systematic-debugging" / "SKILL.md")

    def test_the_fix_is_verified_by_the_suite_and_a_self_review(self):
        self.assertIn("`utils:test-driven-development`", self.flat)
        self.assertIn("Run the repository's whole test suite and read its output", self.flat)
        self.assertIn("then `utils:self-review` of the fix", self.flat)

    def test_diagnostics_are_temporary_and_a_kept_log_line_follows_the_logging_rules(self):
        self.assertIn("Remove the temporary diagnostics before the commit", self.flat)
        self.assertIn("`clean-code:clean-code-logging`", self.flat)

    def test_the_technique_files_came_along(self):
        for name in ("root-cause-tracing.md", "defense-in-depth.md", "condition-based-waiting.md",
                     "condition-based-waiting-example.ts", "find-polluter.sh"):
            self.assertTrue((SKILLS / "systematic-debugging" / name).is_file(), name)


class TestDrivenDevelopmentTest(unittest.TestCase):
    """A local refactor only, test-optimize's merge rule, text tests allowed for agent documents."""

    def setUp(self):
        self.text = read(SKILLS / "test-driven-development" / "SKILL.md")
        self.flat = " ".join(self.text.split())
        self.good_tests = flat(SKILLS / "test-driven-development" / "writing-good-tests.md")

    def test_the_refactor_is_local_and_the_cleanup_comes_after_the_reviews(self):
        refactor = " ".join(section(self.text, "### REFACTOR - Local Clean Up").split())
        self.assertIn("names and duplication in the code you just wrote", refactor)
        self.assertIn("without loading the clean-code skills", refactor)
        self.assertIn("Clean Code Last", refactor)
        self.assertNotIn("Extract helpers", refactor)
        self.assertIn("comes once, after the code works and is reviewed", refactor)

    def test_checks_on_one_expensive_setup_may_share_a_test(self):
        minimal = next(line for line in self.text.splitlines() if line.startswith("| **Minimal** |"))
        for needle in ("`clean-code:test-optimize`", "an expensive setup the checks write to",
                       "each check writes only state no other check reads", "soft asserts", "every check named",
                       "a setup the checks only read becomes a shared fixture with separate tests"):
            self.assertIn(needle, minimal)

    def test_a_text_test_is_the_red_test_of_an_agent_document(self):
        self.assertNotIn("Run it / pressure-test its consumer; never grep its text", self.good_tests)
        self.assertIn("a test of its required content is the red test", self.good_tests)
        self.assertIn("`utils:writing-skills`", self.good_tests)


class WritingSkillsTest(unittest.TestCase):
    """Skills live in a plugin, the red test may be a text test, no pull request."""

    def setUp(self):
        self.dir = SKILLS / "writing-skills"
        self.flat = flat(self.dir / "SKILL.md")

    def test_no_pull_request_and_no_fork(self):
        for path in copied_files():
            text = read(path)
            with self.subTest(file=str(path.relative_to(ROOT))):
                self.assertNotRegex(text, r"(?i)push to your fork|contributing back via PR")

    def test_the_red_test_may_be_a_text_test(self):
        self.assertIn("a test of its required content", self.flat)
        self.assertIn("pressure scenario", self.flat)
        text = read(self.dir / "SKILL.md")
        self.assertIn("| **Test case** | A test of the skill's required content; for wording that must change behavior, "
                      "also a pressure scenario with a subagent |", text)
        self.assertIn("You write test cases (a test of the skill's required content, and pressure scenarios with "
                      "subagents for wording that must change behavior)", self.flat)
        self.assertIn("Run the content test, and the same scenarios WITH skill when RED ran them.", self.flat)
        checklist = " ".join(text.split("**RED Phase - Write Failing Test:**", 1)[1].split("**GREEN Phase", 1)[0].split())
        self.assertIn("- [ ] Write the test of the skill's required content and watch it fail", checklist)
        self.assertIn("(discipline skills and wording that must change behavior)", checklist)

    def test_skills_live_in_a_plugin(self):
        self.assertIn("`plugins/<plugin>/skills/<name>/SKILL.md`", self.flat)

    def test_anthropics_guide_is_linked_not_copied(self):
        self.assertFalse((self.dir / "references" / "anthropic-best-practices.md").exists())
        self.assertFalse((self.dir / "references" / "CLAUDE_MD_TESTING.md").exists())
        self.assertIn("https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices", self.flat)


class PlainToneTest(unittest.TestCase):
    """utils 0.15.0: current models follow a plain rule with its reason; shouting makes them over-apply it."""

    NAMES = ("systematic-debugging", "test-driven-development", "writing-skills")

    def test_the_rules_are_said_at_normal_volume(self):
        for name in self.NAMES:
            with self.subTest(skill=name):
                text = read(SKILLS / name / "SKILL.md")
                self.assertNotRegex(text, r"\b(MUST|NEVER|ALWAYS|MANDATORY|IMPORTANT|STOP|ESPECIALLY)\b")
                self.assertNotRegex(text, r"(?i)iron law|red flags|spirit of|no exceptions")

    def test_no_reference_file_teaches_to_shout_or_to_delete_working_code(self):
        self.assertFalse((SKILLS / "writing-skills" / "references" / "persuasion-principles.md").exists())
        for path in sorted((SKILLS / "writing-skills" / "references").glob("*.md")):
            with self.subTest(file=path.name):
                self.assertNotRegex(read(path), r"(?i)delete (it|code|200|means)|start over|YOU MUST|red flags|bulletproof\b")

    def test_an_exception_to_tdd_is_the_owners(self):
        self.assertIn("Ask your human partner before you skip it", flat(SKILLS / "test-driven-development" / "SKILL.md"))

    def test_working_code_is_never_deleted_for_the_order_of_work(self):
        text = flat(SKILLS / "test-driven-development" / "SKILL.md")
        self.assertNotRegex(text, r"(?i)delete (it|code|means)|start over")
        self.assertIn("Keep the code", text)
        self.assertIn("take the change out, watch the test fail, put the change back", text)

    def test_the_substance_stayed(self):
        tdd = flat(SKILLS / "test-driven-development" / "SKILL.md")
        for needle in ("Write the test first", "watch it fail", "project's suite, not just your file"):
            self.assertIn(needle, tdd)
        debugging = flat(SKILLS / "systematic-debugging" / "SKILL.md")
        for needle in ("Find the root cause before you fix anything", "After three failed fixes",
                       "root-cause-tracing.md", "One change at a time"):
            self.assertIn(needle, debugging)
        writing = flat(SKILLS / "writing-skills" / "SKILL.md")
        self.assertIn("Start with the plain rule and its reason", writing)
        self.assertIn("references/bulletproofing.md", writing)


class WiringTest(unittest.TestCase):
    """The README lists the skills and this repository turns superpowers off."""

    def test_the_readme_lists_the_four_skills(self):
        readme = read(ROOT / "README.md")
        for name in COPIES:
            self.assertIn(f"| `utils:{name}` |", readme)

    @unittest.skipUnless(PROJECT_SETTINGS.is_file(), "the project settings are private; the public copy has none")
    def test_this_repository_turns_superpowers_off(self):
        settings = json.loads(read(PROJECT_SETTINGS))
        self.assertIs(settings["enabledPlugins"]["superpowers@claude-plugins-official"], False)


if __name__ == "__main__":
    unittest.main()
