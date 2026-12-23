#!/usr/bin/env python3
"""Every SKILL.md under plugins/ has frontmatter Claude Code can load.

Run:  python3 tests/test_skills.py
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS = sorted((ROOT / "plugins").glob("*/skills/*/SKILL.md"))
EXPECTED = {
    "architecture-fundamentals",
    "3amigos",
    "bg-claude-rc",
    "bgm-stress",
    "branch-board",
    "brainstorming",
    "captain",
    "captain-setup",
    "3amigos-setup",
    "clean-code",
    "clean-code-python",
    "clean-code-typescript",
    "clean-code-kotlin",
    "clean-code-swift",
    "clean-code-logging",
    "test-optimize",
    "e2e-use-cases",
    "memory-defrag",
    "memory-init",
    "new-session-tab",
    "one-by-one",
    "pitch-video",
    "review-page",
    "self-review",
    "share-artifact",
    "systematic-debugging",
    "test-driven-development",
    "tutorial-video",
    "video-review",
    "writing-skills",
}


def frontmatter(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not match:
        return {}
    out = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        out[key.strip()] = value.strip()
    return out


class SkillFrontmatterTest(unittest.TestCase):
    def test_every_expected_skill_exists(self):
        self.assertEqual({p.parent.name for p in SKILLS}, EXPECTED)

    def test_name_matches_directory_and_description_triggers(self):
        for path in SKILLS:
            with self.subTest(skill=path.parent.name):
                fm = frontmatter(path)
                self.assertEqual(fm.get("name"), path.parent.name)
                self.assertTrue(fm.get("description", "").startswith("Use when"), fm.get("description"))
                self.assertLess(len(fm["description"]), 1024)

    def test_clean_code_skill_names_its_companion_files(self):
        text = (ROOT / "plugins" / "clean-code" / "skills" / "clean-code" / "SKILL.md").read_text()
        for companion in ("measure.py", "boundaries.py", "architecture.md", "rationalizations.md"):
            self.assertIn(companion, text)
        self.assertIn("CLAUDE_PLUGIN_ROOT", text)


class CleanCodeRunsLastTest(unittest.TestCase):
    """clean-code 0.12.0: the skills clean code that works; they never start a feature or a fix."""

    DIR = ROOT / "plugins" / "clean-code" / "skills"
    LANGUAGES = ("python", "typescript", "kotlin", "swift")

    def flat(self, name: str) -> str:
        return " ".join((self.DIR / name / "SKILL.md").read_text(encoding="utf-8").split())

    def description(self, name: str) -> str:
        return self.flat(name).split("---")[1].split("description:")[1]

    def test_the_descriptions_trigger_after_the_code_works(self):
        for name in ("clean-code", *(f"clean-code-{language}" for language in self.LANGUAGES)):
            with self.subTest(skill=name):
                self.assertIn("Not at the start of a feature or a fix", self.description(name))
                self.assertIn("its tests pass and its review is through", self.description(name))
                self.assertIn("audit", self.description(name))
                self.assertNotRegex(self.description(name), r"Use when (writing|editing)")

    def test_the_process_starts_from_working_tested_code(self):
        text = self.flat("clean-code")
        self.assertNotIn("before the first edit.", text.split("## Process")[0])
        for needle in ("the use cases of the task are done, their tests pass and the review of the code is through",
                       "The cleanup changes no behaviour"):
            self.assertIn(needle, text)


class CleanCodeStepOneTest(unittest.TestCase):
    """The commands of step 1 run as written, on a change that edits one file and adds another."""

    def test_every_command_uses_the_same_base(self):
        text = (CleanCodeRunsLastTest.DIR / "clean-code" / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("--base main", text)

    def test_the_step_one_commands_measure_the_change_and_the_full_before(self):
        self.check_step_one("topic", base=None)

    def test_work_committed_on_the_trunk_takes_the_commit_before_it(self):
        self.check_step_one("main", base='BASE="$(git rev-parse HEAD~1)"')

    def check_step_one(self, branch: str, base: str | None) -> None:
        text = (CleanCodeRunsLastTest.DIR / "clean-code" / "SKILL.md").read_text(encoding="utf-8")
        script = text.split("**1. Measure.**")[1].split("```bash\n")[1].split("```")[0]
        if base:
            script = "\n".join([base, *script.splitlines()[1:]])
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            for command in ("git init -q -b main", "git config user.email t@example.com", "git config user.name t"):
                subprocess.run(command.split(), cwd=repo, check=True)
            (repo / "old name.py").write_text("def kept(a):\n    return a\n", encoding="utf-8")
            self.commit(repo, "base")
            if branch != "main":
                subprocess.run(["git", "switch", "-q", "-c", branch], cwd=repo, check=True)
            (repo / "old name.py").write_text("def kept(a):\n    b = a\n    return b\n", encoding="utf-8")
            (repo / "new.py").write_text("def added(a, b, c, d):\n    return a\n", encoding="utf-8")
            self.commit(repo, "task")
            run = subprocess.run(["bash", "-ec", script.replace("<paths>", "'old name.py' new.py")], cwd=repo, text=True,
                                 capture_output=True, env={**os.environ, "CLAUDE_PLUGIN_ROOT": str(ROOT / "plugins" / "clean-code")})
        self.assertEqual(0, run.returncode, run.stderr)
        self.assertIn("VERDICT new_over=1", run.stdout)
        before = run.stdout.split("VERDICT")[1]
        self.assertIn("old name.py:1 kept", before)
        self.assertNotIn("added", before)

    @staticmethod
    def commit(repo: Path, message: str) -> None:
        subprocess.run(["git", "add", "."], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-q", "-m", message], cwd=repo, check=True)


class RepoRuleTemplateTest(unittest.TestCase):
    """The TODO rule loads only when a TODO or its archive is touched."""

    def test_the_todo_rule_is_scoped_by_paths(self):
        path = ROOT / "docs" / "repo-rules" / "todo-only-open.md"
        front = path.read_text(encoding="utf-8").split("---")[1]
        self.assertRegex(front, r"(?m)^paths:$")
        self.assertIn('"docs/plans/TODO*.md"', front)
        self.assertIn('"docs/plans/done/*todo-archive*.md"', front)


class MarketplaceManifestTest(unittest.TestCase):
    """The marketplace advertises each plugin at the version the plugin declares."""

    def setUp(self):
        self.marketplace = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())

    def plugin_manifest(self, name: str) -> dict:
        return json.loads((ROOT / "plugins" / name / ".claude-plugin" / "plugin.json").read_text())

    def local_entries(self) -> list[dict]:
        return [e for e in self.marketplace["plugins"] if isinstance(e["source"], str)]

    def third_party_entries(self) -> list[dict]:
        return [e for e in self.marketplace["plugins"] if not isinstance(e["source"], str)]

    def test_every_advertised_plugin_exists_with_a_manifest(self):
        for entry in self.local_entries():
            with self.subTest(plugin=entry["name"]):
                self.assertEqual(entry["source"], f"./plugins/{entry['name']}")
                self.assertEqual(self.plugin_manifest(entry["name"])["name"], entry["name"])

    def test_versions_agree_between_the_two_manifests(self):
        for entry in self.local_entries():
            with self.subTest(plugin=entry["name"]):
                self.assertEqual(entry["version"], self.plugin_manifest(entry["name"])["version"])

    def test_descriptions_agree_between_the_two_manifests(self):
        for entry in self.local_entries():
            with self.subTest(plugin=entry["name"]):
                self.assertEqual(entry["description"], self.plugin_manifest(entry["name"])["description"])

    def test_third_party_plugins_are_pinned_to_a_reviewed_commit(self):
        # Someone else's repo can change under us; an unpinned entry would ship that change unreviewed.
        for entry in self.third_party_entries():
            with self.subTest(plugin=entry["name"]):
                source = entry["source"]
                self.assertIn(source["source"], ("git-subdir", "url"))
                self.assertRegex(source.get("sha", ""), r"^[0-9a-f]{40}$")
                if source["source"] == "git-subdir":
                    self.assertEqual(Path(source["path"]).name, entry["name"])
                else:
                    self.assertTrue(source["url"].endswith(f"/{entry['name']}.git"), source["url"])
                self.assertIn("version", entry)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + sys.argv[1:])
