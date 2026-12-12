#!/usr/bin/env python3
"""Tests for Kotlin and Swift files in measure.py.

Run:  python3 tests/test_measure_kotlin_swift.py
"""
from __future__ import annotations

import importlib.util
import io
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "plugins" / "clean-code" / "skills" / "clean-code"
SCRIPT = SKILL / "measure.py"
FIXTURES = ROOT / "tests" / "fixtures" / "clean-code"

sys.path.insert(0, str(Path(__file__).resolve().parent))
from grammar_cache import GRAMMAR_CACHE, SKIP_REASON, grammars_ready  # noqa: E402  (the tests directory goes on sys.path first)


def load_measure():
    spec = importlib.util.spec_from_file_location("measure", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["measure"] = module
    spec.loader.exec_module(module)
    return module


measure = load_measure()
import grammars  # noqa: E402  (measure.py put the skill directory on sys.path)

READY = grammars_ready(grammars)
if not READY:
    print(f"test_measure_kotlin_swift: parser tests skipped — {SKIP_REASON}", file=sys.stderr)

CACHE_ENV = "CLEAN_CODE_CACHE_DIR"


def shape(f):
    return (f.line, f.lines, f.cc, f.params, f.depth)


def rows(functions):
    return [(f.name, shape(f)) for f in sorted(functions, key=lambda f: f.line)]


def run_cli(*args, cwd=None):
    env = {**os.environ, CACHE_ENV: str(GRAMMAR_CACHE)}
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env=env, cwd=cwd)


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


class LanguageTest(unittest.TestCase):
    def test_kotlin_and_swift_files_are_measured(self):
        for name in ("a.kt", "build.gradle.kts", "A.KT"):
            self.assertEqual(measure.language_of(Path(name)), "kt", name)
        self.assertEqual(measure.language_of(Path("View.swift")), "swift")

    def test_collect_takes_kotlin_and_swift_and_skips_their_build_trees(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for directory in ("src", ".build", "Pods", "DerivedData", ".gradle"):
                (root / directory).mkdir()
                (root / directory / "A.kt").write_text("fun a() {}\n")
                (root / directory / "B.swift").write_text("func b() {}\n")
            found = sorted(str(p.relative_to(root)) for p in measure.collect_files([root], changed=False, base="main"))
        self.assertEqual(found, ["src/A.kt", "src/B.swift"])


class CacheTest(unittest.TestCase):
    def test_each_package_has_its_own_directory_named_for_its_version_and_python(self):
        self.assertEqual(set(grammars.GRAMMARS), {"kt", "swift", "java", "sh", "zsh"})
        names = [package.home_name() for package in grammars.PACKAGES]
        self.assertEqual(len(set(names)), len(names))
        for package, name in zip(grammars.PACKAGES, names):
            for part in (package.distribution, package.version, sys.implementation.cache_tag):
                self.assertIn(part, name)

    def test_the_cache_lives_under_the_clean_code_cache_directory(self):
        package = grammars.GRAMMARS["sh"]
        with mock.patch.dict(os.environ, {CACHE_ENV: "/somewhere/cc"}):
            self.assertEqual(grammars.cache_home(package), Path("/somewhere/cc") / package.home_name())


class GrammarVersionsTest(unittest.TestCase):
    def test_a_pin_behind_pypi_is_named_and_fails_the_check(self):
        import grammar_versions
        newest = {package.distribution: package.version for package in grammars.PACKAGES}
        self.assertEqual(grammar_versions.report(newest)[1], False)
        kotlin = grammars.GRAMMARS["kt"]
        newest[kotlin.distribution] = "9.9.9"
        lines, behind = grammar_versions.report(newest)
        self.assertTrue(behind)
        self.assertIn(f"{kotlin.distribution} {kotlin.version} pinned, 9.9.9 on PyPI", lines)

    def test_pypi_out_of_reach_is_exit_two(self):
        import grammar_versions
        with mock.patch.object(grammar_versions, "latest", side_effect=OSError("offline")), redirect_stderr(io.StringIO()):
            self.assertEqual(grammar_versions.main(), 2)


@unittest.skipUnless(READY, SKIP_REASON)
class FirstUseInstallTest(unittest.TestCase):
    """The first run installs what a language needs into an empty cache; pip is faked by copying the test cache."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.cache = Path(self._tmp.name) / "cache"
        self.package = grammars.GRAMMARS["sh"]
        self.home = self.cache / self.package.home_name()
        self.calls: list[list[str]] = []
        self.cwds: list[str] = []
        self.no_wheel: set[str] = set()

    def tearDown(self):
        self._tmp.cleanup()

    def fake_install(self, command, **kwargs):
        self.calls.append(command)
        self.cwds.append(kwargs.get("cwd") or os.getcwd())
        package = next(found for found in grammars.PACKAGES if found.pin == command[-1])
        if package.distribution in self.no_wheel:
            return subprocess.CompletedProcess(command, 1, "", "ERROR: no matching distribution")
        target = Path(command[command.index("--target") + 1])
        shutil.copytree(GRAMMAR_CACHE / package.home_name() / "lib", target)
        return subprocess.CompletedProcess(command, 0, "", "")

    def install(self, package=None, home=None, **patches):
        stderr = io.StringIO()
        patches.setdefault("_has_pip", mock.Mock(return_value=True))
        with mock.patch.object(grammars.subprocess, "run", side_effect=self.fake_install), redirect_stderr(stderr):
            with mock.patch.multiple(grammars, **patches):
                grammars.ensure_installed(package or self.package, home or self.home)
        return stderr.getvalue()

    def parse_with(self, name):
        with mock.patch.dict(os.environ, {CACHE_ENV: str(self.cache)}), redirect_stderr(io.StringIO()):
            with mock.patch.object(grammars.subprocess, "run", side_effect=self.fake_install):
                with mock.patch.object(grammars, "_has_pip", return_value=True):
                    return grammars.parser(name)

    def test_a_language_installs_the_core_and_its_own_grammar_only(self):
        self.parse_with("sh")
        self.assertEqual([call[-1] for call in self.calls], [grammars.CORE.pin, grammars.GRAMMARS["sh"].pin])
        self.parse_with("sh")
        self.assertEqual(len(self.calls), 2)

    def test_a_grammar_without_a_wheel_stops_only_its_own_language(self):
        self.no_wheel.add(grammars.GRAMMARS["kt"].distribution)
        self.parse_with("sh")
        with self.assertRaises(measure.MeasureError) as ctx:
            self.parse_with("kt")
        self.assertIn(grammars.GRAMMARS["kt"].pin, str(ctx.exception))

    def test_the_first_run_installs_once_and_says_so(self):
        note = self.install()
        self.assertTrue(grammars.installed(self.home, self.package))
        self.assertIn(str(self.home), note)
        self.assertIn(self.package.pin, note)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][:3], [sys.executable, "-m", "pip"])
        self.assertIn("--only-binary", self.calls[0])
        self.install()
        self.assertEqual(len(self.calls), 1)

    def test_the_install_runs_outside_the_measured_directory(self):
        # `python -m pip` imports from the working directory first: a project's own pip.py must not run.
        self.install()
        self.assertNotEqual(Path(self.cwds[0]).resolve(), Path.cwd().resolve())

    def test_a_failed_uv_install_names_the_uv_command(self):
        failed = subprocess.CompletedProcess([], 1, "", "network down")
        patches = {"_has_pip": mock.Mock(return_value=False), "_which": mock.Mock(return_value="/bin/uv")}
        with mock.patch.object(grammars.subprocess, "run", return_value=failed), redirect_stderr(io.StringIO()):
            with mock.patch.multiple(grammars, **patches), self.assertRaises(measure.MeasureError) as ctx:
                grammars.ensure_installed(self.package, self.home)
        expected = shlex.join(["/bin/uv", "pip", "install", "--python", sys.executable, "--target", str(self.home / "lib")])
        self.assertIn(expected, str(ctx.exception))

    def test_without_pip_the_install_goes_through_uv(self):
        self.install(_has_pip=mock.Mock(return_value=False), _which=mock.Mock(return_value="/bin/uv"))
        self.assertEqual(self.calls[0][:3], ["/bin/uv", "pip", "install"])
        self.assertIn(sys.executable, self.calls[0])

    def test_a_failed_install_is_a_broken_run_that_names_the_command(self):
        failed = subprocess.CompletedProcess([], 1, "", "ERROR: no matching distribution")
        with mock.patch.object(grammars.subprocess, "run", return_value=failed), redirect_stderr(io.StringIO()):
            with mock.patch.object(grammars, "_has_pip", return_value=True), self.assertRaises(measure.MeasureError) as ctx:
                grammars.ensure_installed(self.package, self.home)
        message = str(ctx.exception)
        self.assertIn("no matching distribution", message)
        self.assertIn(shlex.join(["-m", "pip", "install", "--target", str(self.home / "lib")]), message)
        self.assertIn(self.package.pin, message)
        self.assertIn(CACHE_ENV, message)
        self.assertIn(f"(cd {shlex.quote(str(self.home.parent))} && ", message)
        self.assertFalse(self.home.exists())

    def test_without_pip_and_uv_the_error_says_what_is_missing_and_how_to_get_it(self):
        with mock.patch.multiple(grammars, _has_pip=mock.Mock(return_value=False), _which=mock.Mock(return_value=None)):
            with redirect_stderr(io.StringIO()), self.assertRaises(measure.MeasureError) as ctx:
                grammars.ensure_installed(self.package, self.home)
        message = str(ctx.exception)
        self.assertIn("neither pip nor uv", message)
        self.assertIn("-I -m ensurepip", message)
        self.assertIn("pip install --target", message)

    def test_a_missing_package_directory_or_install_record_makes_the_cache_incomplete(self):
        parts = [self.package.module, self.package.install_record]
        for name in parts:
            (self.home / "lib" / name).mkdir(parents=True)
        self.assertTrue(grammars.installed(self.home, self.package))
        for name in parts:
            with self.subTest(missing=name):
                (self.home / "lib" / name).rmdir()
                self.assertFalse(grammars.installed(self.home, self.package))
                (self.home / "lib" / name).mkdir()

    def test_a_half_written_cache_directory_is_replaced(self):
        # An interrupted install by hand writes straight into the directory.
        (self.home / "lib" / self.package.module).mkdir(parents=True)
        self.install()
        self.assertTrue(grammars.installed(self.home, self.package))

    def test_the_command_by_hand_quotes_a_path_with_a_space(self):
        home = Path(self._tmp.name) / "my cache" / self.package.home_name()
        failed = subprocess.CompletedProcess([], 1, "", "boom")
        with mock.patch.object(grammars.subprocess, "run", return_value=failed), redirect_stderr(io.StringIO()):
            with self.assertRaises(measure.MeasureError) as ctx:
                grammars.ensure_installed(self.package, home)
        self.assertIn(f"--target '{home / 'lib'}'", str(ctx.exception))


@unittest.skipUnless(READY, SKIP_REASON)
class ParserTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        patcher = mock.patch.dict(os.environ, {CACHE_ENV: str(GRAMMAR_CACHE)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name: str, body: str) -> Path:
        path = self.tmp / name
        path.write_text(body)
        return path

    def measured(self, name: str, body: str):
        return measure.build_report([self.write(name, body)], measure.Thresholds())


class KotlinMeasurementTest(ParserTestCase):
    def test_the_rows_of_the_sample(self):
        report = measure.build_report([FIXTURES / "sample.kt"], measure.Thresholds())
        self.assertEqual(
            rows(report.functions),
            [
                ("Widget.init", (7, 3, 1, 0, 0)),
                ("Widget.constructor", (11, 1, 1, 1, 0)),
                ("Widget.label.get", (14, 1, 2, 0, 1)),
                ("Widget.count.set", (17, 3, 1, 1, 0)),
                ("Widget.clean", (21, 3, 1, 2, 0)),
                ("Widget.tooManyParams", (25, 1, 1, 4, 0)),
                ("Widget.complexBranches", (27, 16, 11, 1, 3)),
                ("Widget.Companion.create", (45, 1, 1, 0, 0)),
                ("Int.doubled", (49, 1, 1, 0, 0)),
                ("outer", (51, 4, 1, 1, 0)),
                ("outer.inner", (52, 1, 1, 1, 0)),
                ("adder", (56, 1, 1, 2, 0)),
                ("config", (58, 3, 1, 0, 0)),
            ],
        )

    def test_the_file_row_counts_lines_and_kotlin_suppressions(self):
        found = measure.measure_file_shape(FIXTURES / "sample.kt")
        self.assertEqual((found.language, found.lines, found.suppressions), ("kt", 64, 2))

    def test_every_kotlin_suppression_form_counts_once(self):
        body = (
            '@file:Suppress("TooManyFunctions")\n'
            '@Suppress("LongMethod") fun a() {}\n'
            '@SuppressWarnings("unused") fun b() {}\n'
            '@SuppressLint("NewApi") fun c() {}\n'
            "//noinspection SpellCheckingInspection\n"
            "fun d() {} // ktlint-disable no-wildcard-imports\n"
            "/* ktlint-enable no-wildcard-imports */\n"
            '@get:Suppress("unused") val e = 1\n'
        )
        self.assertEqual(measure.measure_file_shape(self.write("s.kt", body)).suppressions, 7)

    def test_a_comment_is_no_lambda_parameter_and_no_receiver(self):
        body = "val add = { a: Int, /* offset */ b: Int -> a + b }\nfun /* public API */ size() = 1\n"
        self.assertEqual(rows(self.measured("c.kt", body).functions), [("add", (1, 1, 1, 2, 0)), ("size", (2, 1, 1, 0, 0))])

    def test_trailing_lambdas_belong_to_their_function_and_add_no_depth(self):
        body = "fun Screen(items: List<Int>) {\n    Column {\n        Row {\n            if (items.isEmpty()) Text()\n        }\n    }\n}\n"
        [row] = self.measured("Screen.kt", body).functions
        self.assertEqual((row.name, row.cc, row.depth), ("Screen", 2, 1))

    def test_an_extension_receiver_is_no_parameter_and_a_safe_call_no_branch(self):
        [row] = self.measured("e.kt", "fun String.tidy(n: Int) = this?.trim()?.take(n)\n").functions
        self.assertEqual((row.name, row.params, row.cc), ("String.tidy", 1, 1))

    def test_a_build_script_is_kotlin(self):
        report = self.measured("build.gradle.kts", 'plugins {\n    id("app")\n}\nfun helper() = 1\n')
        self.assertEqual([f.name for f in report.functions], ["helper"])

    def test_spec_blocks_are_containers_and_each_test_is_a_row(self):
        body = (
            'class CalcSpec : DescribeSpec({\n'
            '    describe("adds") {\n'
            '        it("two numbers") {\n'
            '            if (a > 0 && b > 0) check()\n'
            '        }\n'
            '        context("negative") {\n'
            '            it("works") { check() }\n'
            '        }\n'
            '    }\n'
            '})\n'
        )
        self.assertEqual(
            rows(self.measured("CalcSpec.kt", body).functions),
            [('CalcSpec.it("two numbers")', (3, 3, 3, 0, 1)), ('CalcSpec.it("works")', (7, 1, 1, 0, 0))],
        )

    def test_the_init_block_of_a_spec_class_is_a_container(self):
        body = 'class InitSpec : FunSpec() {\n    init {\n        test("a") { check() }\n    }\n}\n'
        self.assertEqual(rows(self.measured("InitSpec.kt", body).functions), [('InitSpec.test("a")', (3, 1, 1, 0, 0))])

    def test_a_spec_named_only_in_a_type_argument_does_not_make_a_container(self):
        body = "class Worker : Repository<WorkerSpec>() {\n    init {\n        if (ready) start()\n    }\n}\n"
        self.assertEqual(rows(self.measured("Worker.kt", body).functions), [("Worker.init", (2, 3, 2, 0, 1))])

    def test_a_spek_object_body_is_a_container(self):
        body = 'object T : Spek({ group("g") { test("t") { } } })\n'
        self.assertEqual(rows(self.measured("T.kt", body).functions), [('T.test("t")', (1, 1, 1, 0, 0))])

    def test_a_container_inside_a_function_leaves_its_lambdas_to_that_function(self):
        body = 'fun helper() {\n    describe("x") {\n        it("y") { if (a) 1 }\n    }\n}\n'
        self.assertEqual(rows(self.measured("h.kt", body).functions), [("helper", (1, 5, 2, 0, 1))])

    def test_gradle_blocks_are_containers_and_task_actions_are_rows(self):
        body = (
            "android {\n"
            "    defaultConfig { minSdk = 21 }\n"
            "}\n"
            'tasks.register("x") {\n'
            "    doLast {\n"
            "        if (a) println(1)\n"
            "    }\n"
            "}\n"
            "fun helper() = listOf(1).map { it }\n"
            "val pick = { n: Int -> n }\n"
        )
        self.assertEqual(
            rows(self.measured("build.gradle.kts", body).functions),
            [("doLast()", (5, 3, 2, 0, 1)), ("helper", (9, 1, 1, 0, 0)), ("pick", (10, 1, 1, 1, 0))],
        )

    def test_a_kotlin_script_that_is_not_a_build_script_keeps_its_top_level_lambdas(self):
        report = self.measured("tool.main.kts", "run { if (a) 1 }\n")
        self.assertEqual(rows(report.functions), [("run()", (1, 1, 2, 0, 1))])

    def test_unparsable_kotlin_is_listed_and_the_rest_is_measured(self):
        # The grammar rejects some valid Kotlin (`open` as a name): one such file must not stop the run.
        broken = self.write("broken.kt", "fun ok() {}\nfun broken( {\n")
        report = measure.build_report([broken, FIXTURES / "sample.kt"], measure.Thresholds())
        self.assertIn("ok", [f.name for f in report.functions])
        self.assertEqual(report.summary["functions"], 13 + 1)
        [unparsed] = report.unparsed
        self.assertEqual((unparsed.file.endswith("broken.kt"), unparsed.line), (True, 2))
        self.assertIn("tree-sitter-kotlin", unparsed.message)

    def test_the_cli_lists_unparsed_kotlin_and_exits_zero(self):
        broken = self.write("broken.kt", "class {\n")
        proc = run_cli(str(broken))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("UNPARSED", proc.stdout)
        self.assertIn("broken.kt:1", proc.stdout)


# Two inits share a name; their position in the file tells them apart.
SWIFT_SAMPLE_ROWS = [
    ("Widget.init", (7, 3, 1, 1, 0)),
    ("Widget.init", (11, 4, 2, 1, 1)),
    ("Widget.label", (16, 3, 2, 0, 0)),
    ("Widget.count.get", (21, 1, 1, 0, 0)),
    ("Widget.count.set", (22, 1, 1, 1, 0)),
    ("Widget.tracked.didSet", (26, 1, 1, 0, 0)),
    ("Widget.subscript", (29, 3, 1, 1, 0)),
    ("Widget.clean", (33, 3, 1, 2, 0)),
    ("Widget.tooManyParams", (37, 1, 1, 4, 0)),
    ("Widget.complexBranches", (39, 16, 14, 1, 3)),
    ("Int.doubled", (58, 1, 1, 0, 0)),
    ("outer", (61, 4, 1, 1, 0)),
    ("outer.inner", (62, 1, 1, 1, 0)),
    ("adder", (66, 1, 1, 2, 0)),
]


class SwiftMeasurementTest(ParserTestCase):
    def test_the_rows_of_the_sample(self):
        report = measure.build_report([FIXTURES / "sample.swift"], measure.Thresholds())
        self.assertEqual(rows(report.functions), SWIFT_SAMPLE_ROWS)

    def test_the_file_row_counts_lines_and_swiftlint_suppressions(self):
        found = measure.measure_file_shape(FIXTURES / "sample.swift")
        self.assertEqual((found.language, found.lines, found.suppressions), ("swift", 70, 2))

    def test_every_swift_suppression_form_counts_once_and_enable_does_not(self):
        body = (
            "// swiftlint:disable force_cast\n"
            "// swiftlint:disable:next line_length\n"
            "let a = 1 // swiftlint:disable:this identifier_name\n"
            "// swiftlint:disable:previous identifier_name\n"
            "// swiftlint:enable force_cast\n"
            "// swift-format-ignore\n"
        )
        self.assertEqual(measure.measure_file_shape(self.write("s.swift", body)).suppressions, 5)

    def test_closures_bound_in_one_declaration_take_their_own_names(self):
        report = self.measured("b.swift", "let first = { 1 }, second = { 2 }\n")
        self.assertEqual([f.name for f in report.functions], ["first", "second"])

    def test_a_subscript_with_an_implicit_getter_starts_at_its_signature(self):
        body = "struct A {\n  subscript(\n    i: Int\n  ) -> Int {\n    i\n  }\n}\n"
        self.assertEqual(rows(self.measured("s.swift", body).functions), [("A.subscript", (2, 5, 1, 1, 0))])

    def test_a_protocol_requirement_is_no_function(self):
        body = "protocol P {\n    subscript(i: Int) -> Int { get set }\n    var v: Int { get set }\n    init(x: Int)\n}\n"
        self.assertEqual(self.measured("P.swift", body).functions, [])

    def test_a_swiftui_body_is_one_function_and_its_closures_add_no_depth(self):
        body = "struct V: View {\n    var body: some View {\n        VStack {\n            if flag { Text(\"a\") }\n        }\n    }\n}\n"
        [row] = self.measured("V.swift", body).functions
        self.assertEqual((row.name, row.cc, row.depth), ("V.body", 2, 1))

    def test_unparsable_swift_is_listed_and_the_rest_is_measured(self):
        # The grammar lags the compiler: valid Swift it cannot read must not stop the run.
        broken = self.write("broken.swift", "func ok() {}\nfunc broken( {\n")
        report = measure.build_report([broken, FIXTURES / "sample.swift"], measure.Thresholds())
        self.assertIn("ok", [f.name for f in report.functions])
        self.assertEqual(report.summary["functions"], 14 + 1)
        [unparsed] = report.unparsed
        self.assertEqual((unparsed.file.endswith("broken.swift"), unparsed.line), (True, 2))
        self.assertIn("tree-sitter-swift", unparsed.message)
        self.assertEqual(report.summary["unparsed_scripts"], 1)

    def test_only_the_function_that_holds_unreadable_swift_is_left_out(self):
        # `()` as a value compiles, and the grammar cannot read it.
        report = self.measured("unit.swift", "func a() { g(()) }\nfunc b(x: Int) -> Int { x }\n")
        self.assertEqual([f.name for f in report.functions], ["b"])
        self.assertEqual([script.line for script in report.unparsed], [1])

    def test_the_cli_lists_unparsed_swift_and_exits_zero(self):
        broken = self.write("broken.swift", "func broken( {\n")
        proc = run_cli(str(broken))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertRegex(proc.stdout, r"\nUNPARSED .*: 1\n  \S*broken\.swift:1  \S.*\nSUMMARY ")
        self.assertRegex(proc.stdout, r"unparsed_scripts=1\n$")


@unittest.skipUnless(READY, SKIP_REASON)
class CompareTest(unittest.TestCase):
    def test_compare_judges_a_kotlin_and_a_swift_function_that_crossed(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            git(repo, "init", "-q", "-b", "master")
            git(repo, "config", "user.email", "t@example.com")
            git(repo, "config", "user.name", "t")
            (repo / "A.kt").write_text("fun pick(a: Int) = a\n")
            (repo / "B.swift").write_text("func pick(_ a: Int) -> Int { a }\n")
            git(repo, "add", ".")
            git(repo, "commit", "-q", "-m", "before")
            git(repo, "checkout", "-q", "-b", "change")
            (repo / "A.kt").write_text("fun pick(a: Int, b: Int, c: Int, d: Int) = a\n")
            (repo / "B.swift").write_text("func pick(_ a: Int, _ b: Int, _ c: Int, _ d: Int) -> Int { a }\n")
            proc = run_cli(".", "--changed", "--base", "master", "--compare", cwd=repo)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("BEFORE merge-base ", proc.stdout)
        self.assertRegex(proc.stdout, r"\nVERDICT new_over=0 crossed=2 .* unparsed_scripts=0\n$")


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + sys.argv[1:])
