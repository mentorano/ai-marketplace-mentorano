#!/usr/bin/env python3
"""Tests for --at and --compare in measure.py and boundaries.py.

Every test builds a scratch git repository, because the two flags read files
from git refs: a working tree alone cannot show what they are for.

Run:  python3 tests/test_revisions.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "plugins" / "clean-code" / "skills" / "clean-code"
MEASURE = SKILL / "measure.py"
BOUNDARIES = SKILL / "boundaries.py"

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ts_package import SKIP_REASON, TS_PACKAGE, TS_READY, cache_env  # noqa: E402  (the tests directory goes on sys.path first)


def git(repo: Path, *args: str) -> str:
    env = dict(os.environ)
    env.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t.t"})
    proc = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, env=env, check=True)
    return proc.stdout.strip()


def write(repo: Path, files: dict[str, str]) -> None:
    for relative, body in files.items():
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)


def commit(repo: Path, files: dict[str, str], message: str) -> None:
    write(repo, files)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


def new_repo(tmp: Path, files: dict[str, str]) -> Path:
    repo = tmp / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    commit(repo, files, "base")
    return repo


def function(name: str, lines: int, params: str = "") -> str:
    """A Python function `lines` lines long, signature included."""
    body = "".join("    x = 1\n" for _ in range(lines - 2))
    return f"def {name}({params}):\n{body}    return 0\n"


def filler(lines: int) -> str:
    return "".join(f"V{i} = {i}\n" for i in range(lines))


def run(script: Path, *args: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *args], cwd=cwd, capture_output=True, text=True)


def run_json(script: Path, *args: str, cwd: Path) -> dict:
    proc = run(script, *args, "--json", cwd=cwd)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)
    return json.loads(proc.stdout)


class AtRefTest(unittest.TestCase):
    """--at reads the committed files, so another session's uncommitted work does not leak in."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = new_repo(Path(self._tmp.name), {"pkg/a.py": function("long_one", 25)})

    def tearDown(self):
        self._tmp.cleanup()

    def test_at_head_ignores_uncommitted_edits_and_untracked_files(self):
        write(self.repo, {"pkg/a.py": function("long_one", 3), "pkg/b.py": function("stray", 30)})
        data = run_json(MEASURE, "pkg", "--at", "HEAD", cwd=self.repo)
        rows = {(f["file"], f["name"]): f["lines"] for f in data["functions"]}
        self.assertEqual(rows, {("pkg/a.py", "long_one"): 25})

    def test_at_and_changed_keep_a_file_name_that_git_would_quote(self):
        git(self.repo, "checkout", "-q", "-b", "work")
        commit(self.repo, {"pkg/Екран.py": function("screen", 3)}, "cyrillic")
        at_head = run_json(MEASURE, "pkg", "--at", "HEAD", cwd=self.repo)
        changed = run_json(MEASURE, "pkg", "--changed", "--base", "main", "--at", "HEAD", cwd=self.repo)
        self.assertIn("screen", [f["name"] for f in at_head["functions"]])
        self.assertEqual([f["name"] for f in changed["functions"]], ["screen"])

    def test_at_skips_the_directories_a_walk_skips(self):
        commit(self.repo, {
            "pkg/vendor/v.py": function("vendored", 3),
            "pkg/three-0.170.0/t.py": function("library", 3),
            "pkg/dist/d.py": function("built", 3),
        }, "copies")
        data = run_json(MEASURE, "pkg", "--at", "HEAD", cwd=self.repo)
        self.assertEqual(sorted(f["name"] for f in data["functions"]), ["long_one"])

    def test_at_measures_a_skipped_directory_that_is_named(self):
        commit(self.repo, {"pkg/vendor/v.py": function("vendored", 3)}, "copy")
        data = run_json(MEASURE, "pkg/vendor", "--at", "HEAD", cwd=self.repo)
        self.assertEqual([f["name"] for f in data["functions"]], ["vendored"])
        data = run_json(MEASURE, "pkg/vendor/v.py", "--at", "HEAD", cwd=self.repo)
        self.assertEqual([f["name"] for f in data["functions"]], ["vendored"])

    def test_at_an_older_ref_measures_that_version(self):
        git(self.repo, "checkout", "-q", "-b", "work")
        commit(self.repo, {"pkg/a.py": function("long_one", 3)}, "shorter")
        data = run_json(MEASURE, "pkg", "--at", "main", cwd=self.repo)
        self.assertEqual([f["lines"] for f in data["functions"]], [25])

    def test_changed_at_head_lists_committed_changes_only(self):
        git(self.repo, "checkout", "-q", "-b", "work")
        commit(self.repo, {"pkg/c.py": function("committed", 3)}, "c")
        write(self.repo, {"pkg/a.py": function("long_one", 4), "pkg/d.py": function("untracked", 3)})
        data = run_json(MEASURE, "pkg", "--changed", "--base", "main", "--at", "HEAD", cwd=self.repo)
        self.assertEqual(sorted(f["file"] for f in data["files"]), ["pkg/c.py"])

    def test_a_path_with_no_files_at_the_ref_is_a_broken_run(self):
        proc = run(MEASURE, "nowhere", "--at", "HEAD", cwd=self.repo)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("nowhere: no files at HEAD", proc.stderr)

    def test_a_compare_with_no_files_says_so(self):
        git(self.repo, "checkout", "-q", "-b", "work")
        proc = run(MEASURE, "pkg", "--changed", "--base", "main", "--compare", cwd=self.repo)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("no Python, TypeScript, JavaScript, HTML, Kotlin, Swift, Java or shell files to measure", proc.stdout)

    def test_an_unknown_ref_is_a_broken_run_that_names_the_flag(self):
        proc = run(MEASURE, "pkg", "--at", "nowhere", cwd=self.repo)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--at", proc.stderr)

    def test_a_run_from_outside_the_repository_prints_paths_from_its_root(self):
        data = run_json(MEASURE, str(self.repo / "pkg"), "--at", "HEAD", cwd=Path(self._tmp.name))
        self.assertEqual([f["file"] for f in data["files"]], ["pkg/a.py"])


BEFORE = {
    "pkg/a.py": "\n".join(
        [
            function("stays_clean", 2, "a"),
            function("will_cross", 2, "a, b, c"),
            function("grows", 25),
            function("will_fix", 25),
            function("untouched_long", 25),
        ]
    ),
    "pkg/big.py": filler(510),
    "pkg/small.py": filler(495),
}

AFTER = {
    "pkg/a.py": "\n".join(
        [
            function("stays_clean", 2, "a"),
            function("will_cross", 2, "a, b, c, d"),
            function("grows", 27),
            function("will_fix", 3),
            function("untouched_long", 25),
            function("new_long", 25),
            function("new_clean", 3),
        ]
    )
    + "Z = 1  # noqa: E501\n",
    "pkg/big.py": filler(520),
    "pkg/small.py": filler(505),
}


class CompareTest(unittest.TestCase):
    """--compare measures the same files at the merge-base and gives each function a verdict."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.repo = new_repo(Path(cls._tmp.name), BEFORE)
        git(cls.repo, "checkout", "-q", "-b", "work")
        commit(cls.repo, AFTER, "work")
        cls.data = run_json(MEASURE, "pkg", "--changed", "--base", "main", "--compare", cwd=cls.repo)
        cls.text = run(MEASURE, "pkg", "--changed", "--base", "main", "--compare", cwd=cls.repo).stdout

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def verdicts(self):
        return {row["name"]: row["verdict"] for row in self.data["compare"]["functions"]}

    def test_every_function_gets_the_verdict_its_numbers_earn(self):
        self.assertEqual(
            self.verdicts(),
            {
                "will_cross": "crossed",
                "grows": "grew",
                "will_fix": "fixed",
                "untouched_long": "still-over",
                "new_long": "new-over",
                "new_clean": "new",
            },
        )

    def test_a_crossed_row_names_the_new_threshold(self):
        row = next(r for r in self.data["compare"]["functions"] if r["name"] == "will_cross")
        self.assertEqual(row["flags"], ["params"])
        self.assertEqual((row["before"]["params"], row["after"]["params"]), (3, 4))

    def test_files_get_verdicts_for_the_500_line_cap_and_suppressions(self):
        rows = {(r["file"], r["verdict"]) for r in self.data["compare"]["files"]}
        self.assertEqual(
            rows,
            {("pkg/big.py", "grew"), ("pkg/small.py", "crossed"), ("pkg/a.py", "suppressions-up")},
        )

    def test_the_verdict_line_counts_every_kind(self):
        self.assertIn(
            "VERDICT new_over=1 crossed=1 grew=1 fixed=1 file_new_over=0 file_crossed=1 file_grew=1 suppressions_up=1"
            " unparsed_scripts=0\n",
            self.text,
        )

    def test_the_text_keeps_both_summary_lines(self):
        before = next(line for line in self.text.splitlines() if line.startswith("BEFORE "))
        self.assertIn("functions=5", before)
        self.assertIn("SUMMARY functions=7", self.text)

    def test_quiet_rows_show_only_with_all(self):
        self.assertNotIn("untouched_long", self.text)
        self.assertNotIn("new_clean", self.text)
        full = run(MEASURE, "pkg", "--changed", "--base", "main", "--compare", "--all", cwd=self.repo).stdout
        self.assertIn("untouched_long", full)
        self.assertIn("new_clean", full)

    def test_an_explicit_ref_is_used_as_the_before(self):
        data = run_json(MEASURE, "pkg", "--compare", "HEAD", cwd=self.repo)
        self.assertEqual({r["verdict"] for r in data["compare"]["functions"]}, {"still-over"})
        self.assertEqual(data["compare"]["verdict"]["crossed"], 0)


class CompareAgainstWorkingTreeTest(unittest.TestCase):
    def test_without_at_the_after_side_is_the_working_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = new_repo(Path(tmp), {"pkg/a.py": function("f", 3)})
            write(repo, {"pkg/a.py": function("f", 30)})
            data = run_json(MEASURE, "pkg", "--compare", "HEAD", cwd=repo)
        self.assertEqual([(r["name"], r["verdict"]) for r in data["compare"]["functions"]], [("f", "crossed")])


class ComparePathsTest(unittest.TestCase):
    """The two sides are read from different directories; their rows must still pair up."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = new_repo(Path(self._tmp.name), {"pkg/a.py": function("f", 3), "other/b.py": function("g", 3)})
        write(self.repo, {"other/b.py": function("g", 30)})

    def tearDown(self):
        self._tmp.cleanup()

    def pairs(self, *args: str, cwd: Path) -> list[tuple[str, str]]:
        data = run_json(MEASURE, *args, "--compare", "HEAD", cwd=cwd)
        return [(r["file"], r["verdict"]) for r in data["compare"]["functions"]]

    def test_a_path_above_the_working_directory_pairs_up(self):
        [(file, verdict)] = self.pairs("../other", cwd=self.repo / "pkg")
        self.assertEqual(verdict, "crossed")
        self.assertTrue(file.endswith("other/b.py"), file)
        self.assertNotIn("clean-code-", file)

    def test_a_path_outside_the_repository_is_a_broken_run(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            write(Path(elsewhere), {"x.py": function("h", 3)})
            proc = run(MEASURE, "pkg", elsewhere, "--compare", "HEAD", cwd=self.repo)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("inside the repository", proc.stderr)

    def test_an_absolute_path_pairs_up(self):
        [(file, verdict)] = self.pairs(str(self.repo / "other"), cwd=self.repo)
        self.assertEqual((file, verdict), ("other/b.py", "crossed"))


@unittest.skipUnless(TS_READY, SKIP_REASON)
class CompareTypeScriptTest(unittest.TestCase):
    def test_the_snapshot_finds_the_projects_typescript_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = new_repo(Path(tmp), {".gitignore": "node_modules\n", "web/src/a.ts": "export const f = () => 1;\n"})
            (repo / "web" / "node_modules").mkdir()
            os.symlink(TS_PACKAGE, repo / "web" / "node_modules" / "typescript")
            long_body = "".join(f"  const v{i} = {i};\n" for i in range(25))
            write(repo, {"web/src/a.ts": f"export const f = () => {{\n{long_body}  return 1;\n}};\n"})
            data = run_json(MEASURE, "web/src", "--compare", "HEAD", cwd=repo)
            self.assertTrue((repo / "web" / "node_modules" / "typescript" / "package.json").is_file())
        self.assertEqual([(r["name"], r["verdict"]) for r in data["compare"]["functions"]], [("f", "crossed")])
        self.assertTrue((TS_PACKAGE / "package.json").is_file())

    def test_a_node_modules_linked_outside_the_repository_still_compares(self):
        # A worktree often links node_modules to the main checkout's; the link leaves the repository.
        with tempfile.TemporaryDirectory() as tmp:
            outside = Path(tmp) / "main-checkout" / "web" / "node_modules"
            outside.mkdir(parents=True)
            os.symlink(TS_PACKAGE, outside / "typescript")
            repo = new_repo(Path(tmp), {".gitignore": "node_modules\n", "web/src/a.ts": "export const f = () => 1;\n"})
            os.symlink(outside, repo / "web" / "node_modules")
            long_body = "".join(f"  const v{i} = {i};\n" for i in range(25))
            commit(repo, {"web/src/a.ts": f"export const f = () => {{\n{long_body}  return 1;\n}};\n"}, "longer")
            proc = run(MEASURE, "web/src/a.ts", "--compare", "HEAD~1", cwd=repo)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("VERDICT ", proc.stdout)


def script_function(name: str, lines: int) -> str:
    """A JavaScript function `lines` lines long."""
    body = "".join(f"  const v{i} = {i};\n" for i in range(lines - 3))
    return f"function {name}() {{\n{body}  return 1;\n}}\n"


def page(*scripts: str) -> str:
    blocks = "".join(f"<script>\n{script}</script>\n" for script in scripts)
    return f'<!doctype html>\n<p>text</p>\n<script type="application/json">{{"rows": []}}</script>\n{blocks}'


@unittest.skipUnless(TS_READY, SKIP_REASON)
class CompareJavaScriptAndHtmlTest(unittest.TestCase):
    """--changed and --compare treat a .js or .html file as they treat a .ts file."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        base = {
            ".gitignore": "node_modules\n",
            "web/app.js": script_function("grows", 5) + script_function("stays", 5),
            "web/worker.mjs": "export const untouched = () => 1;\n",
            "web/index.html": page(script_function("inPage", 5)),
            "web/old.html": page(script_function("moved", 5)),
        }
        self.repo = new_repo(self.tmp, base)
        (self.repo / "web" / "node_modules").mkdir()
        os.symlink(TS_PACKAGE, self.repo / "web" / "node_modules" / "typescript")
        git(self.repo, "checkout", "-q", "-b", "work")
        # An empty cache and no npm: both sides must parse with the project's own package.
        self.env = cache_env(self.tmp)

    def tearDown(self):
        self._tmp.cleanup()

    def measure(self, *args: str) -> subprocess.CompletedProcess:
        command = [sys.executable, str(MEASURE), "web", "--changed", "--base", "main", "--compare", *args]
        return subprocess.run(command, cwd=self.repo, capture_output=True, text=True, env=self.env)

    def compare(self, *args: str) -> dict:
        proc = self.measure(*args, "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def verdicts(self, data: dict) -> dict[tuple[str, str], str]:
        return {(r["file"], r["name"]): r["verdict"] for r in data["compare"]["functions"]}

    def test_a_changed_javascript_file_is_compared_row_by_row(self):
        write(self.repo, {"web/app.js": script_function("grows", 25) + script_function("stays", 5)})
        data = self.compare()
        self.assertEqual([f["file"] for f in data["files"]], ["web/app.js"])
        self.assertEqual(self.verdicts(data), {("web/app.js", "grows"): "crossed"})
        self.assertEqual(data["compare"]["verdict"]["crossed"], 1)

    def test_a_changed_inline_script_is_compared_at_its_html_line(self):
        commit(self.repo, {"web/index.html": page(script_function("inPage", 25), script_function("added", 3))}, "longer")
        data = self.compare("--at", "HEAD")
        self.assertEqual(
            self.verdicts(data), {("web/index.html", "inPage"): "crossed", ("web/index.html", "added"): "new"}
        )
        [row] = [r for r in data["compare"]["functions"] if r["name"] == "inPage"]
        self.assertEqual((row["before"]["line"], row["before"]["lines"], row["after"]["lines"]), (5, 5, 25))
        self.assertEqual(data["before"]["summary"]["functions"], 1)

    def test_a_new_and_a_renamed_html_file_are_new_rows(self):
        write(self.repo, {"web/fresh.html": page(script_function("fresh", 25))})
        git(self.repo, "mv", "web/old.html", "web/renamed.html")
        data = self.compare()
        self.assertEqual(sorted(f["file"] for f in data["files"]), ["web/fresh.html", "web/renamed.html"])
        self.assertEqual(
            self.verdicts(data), {("web/fresh.html", "fresh"): "new-over", ("web/renamed.html", "moved"): "new"}
        )

    def test_an_inline_script_that_does_not_parse_stays_in_the_verdict(self):
        # A page template: the functions of that block have no row, so zeros alone would read as clean.
        template = "const rows = {{ rows|tojson }};\n" + script_function("hidden", 30)
        write(self.repo, {"web/index.html": page(script_function("inPage", 5), template)})
        proc = self.measure()
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))
        self.assertIn("UNPARSED scripts, their functions are not measured: 1\n  web/index.html:12  ", proc.stdout)
        self.assertIn("{{ rows|tojson }}", (self.repo / "web" / "index.html").read_text().split("\n")[11])
        self.assertRegex(proc.stdout, r"\nSUMMARY functions=1 .* unparsed_scripts=1\n")
        self.assertRegex(proc.stdout, r"\nBEFORE .* unparsed_scripts=0\n")
        self.assertRegex(proc.stdout, r"\nVERDICT new_over=0 .* suppressions_up=0 unparsed_scripts=1\n$")

    def test_an_html_file_over_the_cap_is_judged_by_its_script_lines(self):
        write(self.repo, {"web/index.html": page(script_function("inPage", 5), filler_script(600))})
        data = self.compare()
        self.assertEqual([(c["verdict"], c["before"]["lines"]) for c in data["compare"]["files"]], [("crossed", 5)])


def filler_script(lines: int) -> str:
    return "".join(f"const c{i} = {i};\n" for i in range(lines))


PACKAGE = {
    "app/__init__.py": "",
    "app/orders/__init__.py": "",
    "app/orders/services/__init__.py": "",
    "app/orders/services/orders.py": "X = 1\n",
    "app/orders/api/__init__.py": "",
    "app/orders/api/orders.py": "from app.orders.services import orders\n",
}


class BoundariesRevisionTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = new_repo(Path(self._tmp.name), PACKAGE)
        git(self.repo, "checkout", "-q", "-b", "work")
        commit(self.repo, {"app/orders/services/orders.py": "from app.orders.api import orders\n"}, "upward")

    def tearDown(self):
        self._tmp.cleanup()

    def test_at_measures_the_package_as_committed_at_the_ref(self):
        self.assertEqual(run_json(BOUNDARIES, "app", "--at", "main", cwd=self.repo)["summary"]["upward"], 0)
        self.assertEqual(run_json(BOUNDARIES, "app", "--at", "HEAD", cwd=self.repo)["summary"]["upward"], 1)

    def test_at_head_ignores_an_uncommitted_edit(self):
        write(self.repo, {"app/orders/services/orders.py": "X = 1\n"})
        self.assertEqual(run_json(BOUNDARIES, "app", "--at", "HEAD", cwd=self.repo)["summary"]["upward"], 1)

    def test_compare_prints_the_before_line_and_the_counts_that_went_up(self):
        proc = run(BOUNDARIES, "app", "--base", "main", "--compare", cwd=self.repo)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("BEFORE ", proc.stdout)
        self.assertIn("VERDICT up=upward:0->1", proc.stdout)

    def test_compare_with_nothing_worse_says_so(self):
        proc = run(BOUNDARIES, "app", "--compare", "HEAD", cwd=self.repo)
        self.assertIn("VERDICT up=none", proc.stdout)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + sys.argv[1:])
