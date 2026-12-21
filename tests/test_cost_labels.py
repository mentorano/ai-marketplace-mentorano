#!/usr/bin/env python3
"""Tests for cost_labels.py, the Cloud Billing labels of a Vertex AI request, and for its two copies.

narrated-video and 3amigos are installed apart, so each carries the file; the copies must be equal.
The git cases run real git in a temp folder. No network.

Run:  python3 tests/test_cost_labels.py
"""
from __future__ import annotations

import contextlib
import importlib.util
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
PLUGINS = ROOT / "plugins"
COPIES = [PLUGINS / "narrated-video" / "shared" / "scripts" / "cost_labels.py",
          PLUGINS / "3amigos" / "skills" / "3amigos" / "scripts" / "cost_labels.py"]
VALUE = re.compile(r"[a-z0-9_-]{1,63}")


def load():
    spec = importlib.util.spec_from_file_location("cost_labels", COPIES[0])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cost_labels = load()


def without_git_variables():
    """The environment without the GIT_DIR of a hook that may run the tests: with it git would work on that repo."""
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def git(folder, *args):
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *identity, *args], cwd=folder, check=True, capture_output=True, env=without_git_variables())


@contextlib.contextmanager
def inside(folder):
    before = os.getcwd()
    os.chdir(folder)
    try:
        with mock.patch.dict(os.environ, without_git_variables(), clear=True):
            yield
    finally:
        os.chdir(before)


class AppLabelTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = self.tmp / "My Shop"
        self.repo.mkdir()

    def app(self, folder):
        with inside(folder):
            return cost_labels.vertex_labels("f")["app"]

    def init(self, origin=None):
        git(self.repo, "init", "-q")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "first")
        if origin:
            git(self.repo, "remote", "add", "origin", origin)

    def test_the_origin_names_the_project_whatever_the_folder_is_called(self):
        self.init(origin="placeholder")
        for url in ("git@github.com:acme/web-shop.git", "https://github.com/acme/web-shop", "git@host:web-shop.git",
                    "https://user:secret@example.invalid/acme/web-shop.git/", "/srv/clones/web-shop"):
            with self.subTest(url=url):
                git(self.repo, "remote", "set-url", "origin", url)
                self.assertEqual(self.app(self.repo), "web-shop")

    def test_a_secret_in_the_origin_never_reaches_a_label(self):
        self.init(origin="placeholder")
        for url, want in (("https://example.invalid/acme/web-shop.git?token=s3cret", "web-shop"),
                          ("https://example.invalid/acme/web-shop#s3cret", "web-shop"),
                          ("https://user:s3cret@example.invalid", "my-shop"),
                          ("https://example.invalid?token=a/s3cret", "my-shop"),
                          ("https::https://example.invalid/web-shop.git?token=s3cret", "web-shop"),
                          ("https://example.invalid/acme/web-shop.git;session=s3cret", "web-shop"),
                          ("https://[broken/acme/web-shop.git", "web-shop")):
            with self.subTest(url=url):
                git(self.repo, "remote", "set-url", "origin", url)
                self.assertEqual(self.app(self.repo), want)

    def test_without_an_origin_the_main_checkout_names_it(self):
        self.init()
        sub = self.repo / "src"
        sub.mkdir()
        self.assertEqual(self.app(sub), "my-shop")

    def test_a_worktree_has_the_label_of_its_main_checkout(self):
        self.init()
        worktree = self.tmp / "run-20260102-0304"
        git(self.repo, "worktree", "add", "-q", str(worktree))
        self.assertEqual(self.app(worktree), "my-shop")

    def test_outside_a_repo_the_value_is_fixed(self):
        self.assertEqual(self.app(self.repo), "unknown")

    def test_git_that_is_missing_or_hangs_never_stops_the_call(self):
        for error in (FileNotFoundError("git"), subprocess.TimeoutExpired("git", 5)):
            with self.subTest(error=error), mock.patch.object(cost_labels.subprocess, "run", side_effect=error):
                self.assertEqual(cost_labels.vertex_labels("f")["app"], "unknown")


class LabelTest(unittest.TestCase):
    def test_the_four_keys_with_values_google_accepts(self):
        labels = cost_labels.vertex_labels("narrated-video")
        self.assertEqual(list(labels), ["app", "feature", "env", "user"])
        self.assertEqual((labels["feature"], labels["env"]), ("narrated-video", "dev"))
        for key, value in labels.items():
            self.assertTrue(VALUE.fullmatch(value), f"{key}={value}")

    def test_the_user_is_the_login_name(self):
        with mock.patch.object(cost_labels.getpass, "getuser", return_value="Jane.Doe"):
            self.assertEqual(cost_labels.vertex_labels("f")["user"], "jane-doe")

    def test_a_user_without_a_name_is_unknown(self):
        for error in (KeyError("uid"), OSError("no user"), ImportError("pwd")):
            with self.subTest(error=error), mock.patch.object(cost_labels.getpass, "getuser", side_effect=error):
                self.assertEqual(cost_labels.vertex_labels("f")["user"], "unknown")

    def test_label_value_keeps_only_what_google_accepts(self):
        for text, want in (("Jane Doe", "jane-doe"), ("a/b.c", "a-b-c"), ("東京", "unknown"), ("", "unknown"),
                           ("--x--", "x"), ("snake_case-1", "snake_case-1"), ("a" * 90, "a" * 63)):
            with self.subTest(text=text):
                self.assertEqual(cost_labels.label_value(text), want)


class CallSiteTest(unittest.TestCase):
    def test_the_copies_are_equal(self):
        first, second = (p.read_text(encoding="utf-8") for p in COPIES)
        self.assertEqual(first, second)

    def test_every_script_that_calls_vertex_uses_the_labels(self):
        """A new script with its own Vertex URL must take its labels from cost_labels."""
        callers = [p for ext in ("py", "js", "cjs", "mjs", "sh") for p in PLUGINS.rglob(f"*.{ext}")
                   if "/publishers/google/models/" in p.read_text(encoding="utf-8")]
        self.assertEqual(sorted(p.name for p in callers), ["gemini_rest.py", "tts.py"])
        for path in callers:
            self.assertIn("cost_labels.vertex_labels(", path.read_text(encoding="utf-8"), path)


if __name__ == "__main__":
    unittest.main()
