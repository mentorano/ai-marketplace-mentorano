#!/usr/bin/env python3
"""Tests for the one-time fill of the model and effort defaults into an older 3amigos user config
(amigos_config.fill_model_defaults, called by panel.py before it reads the config).

panel.py runs for real with HOME in a temp dir and the stub binaries of test_3amigos_config, so no
voter reaches a real model.

Run:  python3 tests/test_3amigos_fill.py
"""
from __future__ import annotations

import json
import sys
import unittest

from test_3amigos_config import (DEFAULT_CODEX, DEFAULT_FABLE, DEFAULT_GEMINI, DEFAULT_OPUS, MODEL_KEYS,
                                 ConfigTestBase, amigos_config, write_json)


class FillModelDefaultsTest(ConfigTestBase):
    """panel.py fills the missing model and effort keys into an older user config once."""

    def read_user(self):
        return json.loads((self.home / ".claude" / "3amigos" / "config.json").read_text())

    OLD = {"version": 1, "panel": ["opus", "codex", "gemini"],
           "gemini": {"fallback": "vertex", "effort": "high"}, "updated": "2026-11-18"}

    def test_old_user_config_gets_the_missing_model_keys_and_keeps_its_values(self):
        self.user_config(self.OLD)
        p = self.run_panel("--show-config", cwd=self.plain)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("panel.py: added the", p.stderr)
        data = self.read_user()
        self.assertEqual(data["setup_defaults"], amigos_config().DEFAULTS_VERSION)
        self.assertEqual(data["panel"], ["opus", "codex", "gemini"])
        self.assertEqual(data["updated"], "2026-11-18")
        self.assertEqual(data["gemini"]["effort"], "high")  # a value already there stays
        self.assertEqual(data["gemini"]["fallback"], "vertex")
        self.assertEqual((data["codex"], data["opus"], data["fable"]), (DEFAULT_CODEX, DEFAULT_OPUS, DEFAULT_FABLE))
        self.assertEqual((data["gemini"]["model"], data["gemini"]["model_fallback"]),
                         (DEFAULT_GEMINI["model"], DEFAULT_GEMINI["model_fallback"]))
        cfg = json.loads(p.stdout)
        self.assertEqual({k for k in MODEL_KEYS if cfg["sources"][k] == "user"}, MODEL_KEYS)
        self.assertEqual(cfg["setup_defaults"], amigos_config().DEFAULTS_VERSION)

    def test_old_user_config_is_filled_only_once(self):
        self.user_config(self.OLD)
        self.run_panel("--show-config", cwd=self.plain)
        filled = self.read_user()
        again = self.run_panel("--show-config", cwd=self.plain)
        self.assertEqual(again.stderr, "")
        self.assertEqual(self.read_user(), filled)

    def test_config_with_setup_defaults_is_never_filled(self):
        written = {"version": 1, "setup_defaults": "0.7.9", "codex": {"effort": "high"}}
        self.user_config(written)
        p = self.run_panel("--show-config", cwd=self.plain)
        self.assertEqual((p.returncode, p.stderr), (0, ""))
        self.assertEqual(self.read_user(), written)

    def test_failed_write_is_reported_on_stderr_and_the_panel_goes_on(self):
        path = self.user_config({"version": 1})
        path.parent.chmod(0o555)  # no new temp file in the dir
        self.addCleanup(path.parent.chmod, 0o755)
        p = self.run_panel("--show-config", cwd=self.plain)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("panel.py: could not add the", p.stderr)
        self.assertEqual(json.loads(path.read_text()), {"version": 1})
        self.assertIsNone(json.loads(p.stdout)["setup_defaults"])

    def test_unencodable_value_is_reported_and_the_file_stays(self):
        content = '{"version": 1, "updated": "\\ud800"}'
        path = self.user_config(content)
        p = self.run_panel("--show-config", cwd=self.plain)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("panel.py: could not add the", p.stderr)
        self.assertEqual(path.read_text(), content)

    def test_no_user_config_writes_no_file(self):
        self.run_panel("--show-config", cwd=self.plain)
        self.assertFalse((self.home / ".claude" / "3amigos" / "config.json").exists())

    def test_broken_or_invalid_user_config_is_left_alone(self):
        for content in ("{not json", json.dumps({"version": 1, "panel": ["codex"]})):
            with self.subTest(content=content):
                path = self.user_config(content)
                p = self.run_panel("--show-config", cwd=self.plain)
                self.assertEqual(p.returncode, 2)
                self.assertEqual(path.read_text(), content)

    def test_symlinked_user_config_is_filled_through_the_link_and_keeps_its_mode(self):
        target = write_json(self.tmp / "dotfiles" / "3amigos.json", {"version": 1})
        target.chmod(0o600)
        link = self.home / ".claude" / "3amigos" / "config.json"
        link.parent.mkdir(parents=True)
        link.symlink_to(target)
        self.run_panel("--show-config", cwd=self.plain)
        self.assertTrue(link.is_symlink())
        self.assertEqual(json.loads(target.read_text())["setup_defaults"], amigos_config().DEFAULTS_VERSION)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_check_does_not_fill(self):
        written = {"version": 1}
        self.user_config(written)
        answer = write_json(self.tmp / "fable.json", {"items": []})
        p = self.run_panel("--check", str(answer), cwd=self.plain)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.read_user(), written)

    def test_project_config_is_never_filled(self):
        repo = self.make_repo()
        written = {"version": 1, "panel": ["gemini", "opus", "fable"]}
        path = self.project_config(repo, written)
        self.show_config(cwd=repo)
        self.assertEqual(json.loads(path.read_text()), written)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + sys.argv[1:])
