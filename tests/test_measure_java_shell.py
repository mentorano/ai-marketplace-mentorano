#!/usr/bin/env python3
"""Tests for Java and shell files in measure.py.

Run:  python3 tests/test_measure_java_shell.py
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "plugins" / "clean-code" / "skills" / "clean-code"
SCRIPT = SKILL / "measure.py"
FIXTURES = ROOT / "tests" / "fixtures" / "clean-code"
CACHE_ENV = "CLEAN_CODE_CACHE_DIR"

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
    print(f"test_measure_java_shell: parser tests skipped — {SKIP_REASON}", file=sys.stderr)


def shape(f):
    return (f.line, f.lines, f.cc, f.params, f.depth)


def rows(functions):
    return [(f.name, shape(f)) for f in sorted(functions, key=lambda f: f.line)]


def run_cli(*args):
    env = {**os.environ, CACHE_ENV: str(GRAMMAR_CACHE)}
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env=env)


class LanguageTest(unittest.TestCase):
    def test_java_and_shell_files_are_measured(self):
        self.assertEqual(measure.language_of(Path("Widget.java")), "java")
        for name in ("deploy.sh", "lib.bash", "A.SH", "prompt.zsh"):
            self.assertEqual(measure.language_of(Path(name)), "sh", name)

    def test_files_without_a_suffix_are_not_shell_by_name(self):
        for name in ("pre-push", "gradlew"):
            self.assertIsNone(measure.language_of(Path(name)), name)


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


class JavaMeasurementTest(ParserTestCase):
    def test_the_rows_of_the_sample(self):
        report = measure.build_report([FIXTURES / "Sample.java"], measure.Thresholds())
        self.assertEqual(
            rows(report.functions),
            [
                ("Widget.onTap", (7, 3, 2, 0, 1)),
                ("Widget.static", (11, 3, 1, 0, 0)),
                ("Widget.constructor", (15, 3, 1, 1, 0)),
                ("Widget.clean", (19, 3, 1, 2, 0)),
                ("Widget.tooManyParams", (23, 3, 1, 4, 0)),
                ("Widget.complexBranches", (27, 21, 11, 1, 3)),
                ("Widget.legacy", (49, 17, 4, 1, 2)),
                ("Widget.legacy.run", (61, 3, 1, 0, 0)),
                ("Widget.Shape.twice", (70, 3, 1, 0, 0)),
                ("Widget.Point.constructor", (76, 3, 2, 2, 1)),
            ],
        )
        self.assertEqual(report.unparsed, [])

    def test_the_file_row_counts_lines_and_java_suppressions(self):
        found = measure.measure_file_shape(FIXTURES / "Sample.java")
        self.assertEqual((found.language, found.lines, found.suppressions), ("java", 80, 2))

    def test_every_java_suppression_form_counts_once(self):
        body = (
            '@SuppressWarnings("unused") class A {\n'
            '    @SuppressLint("NewApi") void a() {}\n'
            "    //noinspection unchecked\n"
            "    void b() {} // NOPMD\n"
            "    // CHECKSTYLE.OFF: MagicNumber\n"
            '    @SuppressFBWarnings("EI_EXPOSE_REP") void c() {}\n'
            "}\n"
        )
        self.assertEqual(measure.measure_file_shape(self.write("A.java", body)).suppressions, 6)

    def test_comments_change_no_parameter_count_and_no_else_if_depth(self):
        body = (
            "class A {\n"
            "    Fn f = (a, /* b */ c) -> a;\n"
            "    void g(boolean a, boolean b) {\n"
            "        if (a) { x(); } else /* fallback */ if (b) { y(); }\n"
            "    }\n"
            "}\n"
        )
        self.assertEqual(rows(self.measured("A.java", body).functions), [("A.f", (2, 1, 1, 2, 0)), ("A.g", (3, 3, 3, 2, 1))])

    def test_a_long_flat_expression_does_not_break_the_run(self):
        terms = " + ".join("1" for _ in range(3000))
        report = self.measured("Long.java", f"class L {{\n    int f() {{ return {terms}; }}\n}}\n")
        self.assertEqual([(f.name, f.depth) for f in report.functions], [("L.f", 0)])

    def test_unreadable_java_is_listed_and_the_rest_is_measured(self):
        report = self.measured("Broken.java", "class A {\n    void ok() {}\n    void broken( {\n}\n")
        self.assertIn("A.ok", [f.name for f in report.functions])
        [unparsed] = report.unparsed
        self.assertIn("tree-sitter-java", unparsed.message)



class ShellMeasurementTest(ParserTestCase):
    def test_the_rows_of_the_sample(self):
        report = measure.build_report([FIXTURES / "sample.sh"], measure.Thresholds())
        self.assertEqual(
            rows(report.functions),
            [
                ("<main>", (3, 4, 2, 1, 1)),
                ("clean", (5, 3, 1, 1, 0)),
                ("deploy", (9, 16, 9, 4, 3)),
                ("wait_for", (26, 6, 3, 1, 1)),
                ("outer", (33, 4, 1, 0, 0)),
                ("outer.inner", (34, 1, 1, 10, 0)),
            ],
        )
        self.assertEqual(report.unparsed, [])

    def test_the_script_body_is_judged_on_complexity_and_depth_only(self):
        long_flat = "#!/bin/bash\n" + "".join(f'echo "$5" {n}\n' for n in range(30))
        [body] = self.measured("long.sh", long_flat).functions
        self.assertEqual((body.name, body.lines, body.params, measure.exceeded(body, measure.Thresholds())), ("<main>", 30, 5, []))
        branchy = "#!/bin/bash\n" + "".join(f"[ -n \"$x\" ] && echo {n}\n" for n in range(11))
        [body] = self.measured("branchy.sh", branchy).functions
        self.assertEqual(measure.exceeded(body, measure.Thresholds()), ["cc"])

    def test_a_script_of_functions_only_has_no_body_row(self):
        report = self.measured("lib.sh", "#!/bin/bash\n# helpers\nf() { :; }\n")
        self.assertEqual([f.name for f in report.functions], ["f"])

    def test_the_summary_counts_no_script_body_as_too_long(self):
        report = self.measured("long.sh", "#!/bin/bash\n" + "echo a\n" * 30)
        self.assertEqual((report.summary["functions"], report.summary["over_lines"]), (1, 0))

    def test_the_file_row_counts_lines_and_shellcheck_suppressions(self):
        found = measure.measure_file_shape(FIXTURES / "sample.sh")
        self.assertEqual((found.language, found.lines, found.suppressions), ("sh", 40, 1))

    def zsh_read(self, name: str, shebang: str):
        """Whether the zsh grammar read the file: bash cannot read the zsh expansion ${(k)x}."""
        report = self.measured(name, f"{shebang}\nf() {{ echo ${{(k)x}}; }}\n" if shebang else "f() { echo ${(k)x}; }\n")
        return [f.name for f in report.functions] == ["f"] and not report.unparsed

    def test_a_zsh_script_is_measured_with_the_zsh_grammar(self):
        report = self.measured("look.sh", "#!/bin/zsh\nf() {\n  echo ${(k)map} $10\n  repeat 3 { [[ -n $x ]] && echo hi }\n}\n")
        self.assertEqual(report.unparsed, [])
        self.assertEqual(rows(report.functions), [("f", (2, 4, 3, 10, 1))])

    def test_a_zsh_file_is_zsh_without_a_shebang(self):
        self.assertTrue(self.zsh_read("prompt.zsh", ""))

    def test_only_a_zsh_interpreter_makes_a_zsh_script(self):
        for shebang in ("#!/opt/zsh-tools/bin/bash", "#!/usr/bin/env bash", "#!/bin/sh"):
            self.assertFalse(self.zsh_read("t.sh", shebang), shebang)
        for shebang in ("#!/bin/zsh", "#!/usr/bin/env zsh", "#!/usr/bin/env -S zsh -f", "#! /usr/local/bin/zsh -f"):
            self.assertTrue(self.zsh_read("t.sh", shebang), shebang)

    def test_env_options_and_assignments_before_zsh_still_make_a_zsh_script(self):
        for shebang in ("#!/usr/bin/env -S LC_ALL=C zsh -f", "#!/usr/bin/env -S -u ZDOTDIR zsh -f",
                        '#!/usr/bin/env -S -C "/tmp/my project" zsh'):
            self.assertTrue(self.zsh_read("t.sh", shebang), shebang)

    def test_unreadable_zsh_names_the_zsh_grammar(self):
        report = self.measured("broken.zsh", "ok() { :; }\nbroken() { case x in\n")
        self.assertTrue(report.unparsed)
        self.assertTrue(all("tree-sitter-zsh" in u.message for u in report.unparsed))

    def test_dollar_ten_without_braces_reads_the_first_parameter(self):
        report = self.measured("p.sh", 'a() { echo "$10"; }\nb() { echo "${10}"; }\n')
        self.assertEqual(sorted((f.name, f.params) for f in report.functions), [("a", 1), ("b", 10)])

    def test_a_long_and_chain_does_not_break_the_run(self):
        chain = " && ".join("true" for _ in range(3000))
        report = self.measured("chain.sh", f"f() {{\n  {chain}\n}}\n")
        self.assertEqual([(f.name, f.cc, f.depth) for f in report.functions], [("f", 3000, 0)])

    def test_a_script_that_is_not_utf8_is_measured(self):
        path = self.tmp / "legacy.sh"
        path.write_bytes(b"#!/bin/bash\n# caf\xe9\nf() { :; }\n")
        report = measure.build_report([path], measure.Thresholds())
        self.assertEqual(([f.name for f in report.functions], report.files[0].lines), (["f"], 3))

    def test_every_shellcheck_disable_form_counts_once(self):
        body = (
            "# shellcheck disable=SC2086\n# shellcheck shell=bash disable=SC2034\n# shellcheck source=lib.sh\n"
            "# shellcheck shell=bash\ndisable=false\n"
        )
        self.assertEqual(measure.measure_file_shape(self.write("s.sh", body)).suppressions, 2)

    def test_unreadable_shell_is_listed_and_the_rest_is_measured(self):
        report = self.measured("broken.sh", "ok() { :; }\nbroken() { case x in\n")
        self.assertEqual([f.name for f in report.functions], ["ok"])
        self.assertTrue(report.unparsed)
        self.assertTrue(all("tree-sitter-bash" in u.message for u in report.unparsed))

    def test_the_cli_measures_shell_next_to_python(self):
        proc = run_cli(str(FIXTURES / "sample.sh"), str(FIXTURES / "sample.py"), "--all")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("sample.sh:9 deploy", proc.stdout)

if __name__ == "__main__":
    unittest.main()
