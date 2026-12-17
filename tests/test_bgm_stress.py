#!/usr/bin/env python3
"""Tests for plugins/bgm-stress/skills/bgm-stress/stress.py.

The model never runs here except in the live test: the tests replace run_model with a stub that
answers like the runner (the marked text plus bgmstress analyze() words). The live test runs the
real model through uv and skips when uv is not installed.

Run:  python3 tests/test_bgm_stress.py
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "plugins" / "bgm-stress" / "skills" / "bgm-stress" / "stress.py"
_SPEC = importlib.util.spec_from_file_location("bgm_stress_script", SCRIPT)
stress = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(stress)

GRAVE = "\u0300"
MODEL_ANSWER = {
    "text": f"Ча{GRAVE}кахме два ча{GRAVE}са в се{GRAVE}дем.",
    "words": [
        {"word": "Чакахме", "stressed": f"Ча{GRAVE}кахме", "vowel": 0, "source": "model", "probs": [1.0, 0.0, 0.0]},
        {"word": "часа", "stressed": f"ча{GRAVE}са", "vowel": 0, "source": "model", "probs": [0.55, 0.45]},
        {"word": "седем", "stressed": f"се{GRAVE}дем", "vowel": 0, "source": "fixed", "probs": [1.0, 0.0]},
        {"word": "музика", "stressed": f"музи{GRAVE}ка", "vowel": 1, "source": "yours", "probs": [0.1, 0.9, 0.0]},
    ],
}


def run_main(*argv: str, stdin: str = "") -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err), mock.patch("sys.stdin", io.StringIO(stdin)):
        code = stress.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class AnswerShapeTest(unittest.TestCase):
    def test_words_take_the_bg_stress_server_shape(self):
        words = stress.server_words(MODEL_ANSWER["words"])
        self.assertEqual(words[0], {"word": "Чакахме", "idx": 0, "source": "model", "conf": 1.0})
        self.assertEqual(words[1], {"word": "часа", "idx": 0, "source": "model", "conf": 0.55})
        self.assertEqual(words[2]["source"], "fixed")
        self.assertEqual(words[3], {"word": "музика", "idx": 1, "source": "given", "conf": 0.9})

    def test_a_word_without_probabilities_gets_full_confidence(self):
        words = stress.server_words([{"word": "се", "vowel": 0, "source": "fixed", "probs": []}])
        self.assertEqual(words[0]["conf"], 1.0)

    def test_only_model_words_under_the_threshold_are_checked(self):
        checks = stress.doubtful(stress.server_words(MODEL_ANSWER["words"]))
        self.assertEqual([c["word"] for c in checks], ["часа"])
        self.assertLess(checks[0]["conf"], stress.LOW_CONF)


class CommandTest(unittest.TestCase):
    def test_uv_runs_the_pinned_wheel_and_revision(self):
        with mock.patch.dict(os.environ, {}, clear=False), mock.patch("shutil.which", return_value="/bin/uv"):
            os.environ.pop("BGM_STRESS_PYTHON", None)
            cmd = stress.command("grave")
        self.assertEqual(cmd[:7], ["/bin/uv", "run", "--isolated", "--no-project", "--no-config", "--with",
                                   stress.REQUIREMENT])
        self.assertIn(stress.REVISION, stress.REQUIREMENT)
        self.assertIn(f"/resolve/{stress.REVISION}/", stress.WHEEL)
        self.assertEqual(cmd[-2:], [stress.REVISION, "grave"])
        self.assertIn("-I", cmd)

    def test_bgm_stress_python_runs_without_uv(self):
        with mock.patch.dict(os.environ, {"BGM_STRESS_PYTHON": "/opt/py/bin/python3"}), \
                mock.patch("shutil.which", return_value=None):
            cmd = stress.command("plus")
        self.assertEqual(cmd[:3], ["/opt/py/bin/python3", "-I", "-c"])
        self.assertEqual(cmd[-1], "plus")

    def test_no_uv_and_no_python_names_both_fixes(self):
        with mock.patch.dict(os.environ, {}, clear=False), mock.patch("shutil.which", return_value=None):
            os.environ.pop("BGM_STRESS_PYTHON", None)
            code, out, err = run_main("Текст.")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("uv", err)
        self.assertIn("pip install", err)
        self.assertIn("BGM_STRESS_PYTHON", err)


class MainTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(stress, "run_model", return_value=MODEL_ANSWER)
        self.run_model = patcher.start()
        self.addCleanup(patcher.stop)

    def test_plain_prints_the_text_and_the_unsure_words(self):
        code, out, err = run_main("Чакахме два часа в 7.")
        self.assertEqual(code, 0)
        self.assertEqual(out, MODEL_ANSWER["text"] + "\n")
        self.assertIn("check: часа (model, conf 0.55)", err)
        self.assertEqual(self.run_model.call_args.args, ("Чакахме два часа в 7.", "grave"))

    def test_json_prints_the_server_answer_shape(self):
        code, out, _ = run_main("--json", "--style", "acute", stdin="Чакахме два часа.")
        self.assertEqual(code, 0)
        answer = json.loads(out)
        self.assertEqual(answer["text"], MODEL_ANSWER["text"])
        self.assertEqual(answer["words"], stress.server_words(MODEL_ANSWER["words"]))
        self.assertEqual(self.run_model.call_args.args, ("Чакахме два часа.", "acute"))

    def test_empty_text_is_an_error(self):
        code, out, err = run_main(stdin="  \n")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("no text", err)
        self.run_model.assert_not_called()

    def test_a_failing_model_run_is_exit_1_with_its_reason(self):
        self.run_model.side_effect = stress.StressError("bgm-stress: the model run failed: boom")
        code, out, err = run_main("Текст.")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("boom", err)


class RunModelTest(unittest.TestCase):
    def test_a_non_zero_exit_reports_the_last_stderr_lines(self):
        done = subprocess.CompletedProcess([], 1, stdout="", stderr="a\nb\nModuleNotFoundError: bgmstress\n")
        with mock.patch.object(stress, "command", return_value=["x"]), \
                mock.patch("subprocess.run", return_value=done):
            with self.assertRaises(stress.StressError) as ctx:
                stress.run_model("Текст.", "grave")
        self.assertIn("ModuleNotFoundError: bgmstress", str(ctx.exception))

    def test_a_secret_in_the_stderr_tail_is_masked(self):
        done = subprocess.CompletedProcess([], 1, stdout="", stderr="auth failed for hf_SeCrEt123\n")
        with mock.patch.dict(os.environ, {"HF_TOKEN": "hf_SeCrEt123"}), \
                mock.patch.object(stress, "command", return_value=["x"]), \
                mock.patch("subprocess.run", return_value=done):
            with self.assertRaises(stress.StressError) as ctx:
                stress.run_model("Текст.", "grave")
        self.assertNotIn("hf_SeCrEt123", str(ctx.exception))
        self.assertIn("auth failed for ***", str(ctx.exception))

    def test_the_text_goes_on_stdin(self):
        done = subprocess.CompletedProcess([], 0, stdout=json.dumps(MODEL_ANSWER), stderr="")
        with mock.patch.object(stress, "command", return_value=["x"]), \
                mock.patch("subprocess.run", return_value=done) as run:
            self.assertEqual(stress.run_model("Текст.", "grave"), MODEL_ANSWER)
        self.assertEqual(run.call_args.kwargs["input"], "Текст.")

    def test_an_answer_that_is_not_json_is_an_error(self):
        done = subprocess.CompletedProcess([], 0, stdout="oops", stderr="")
        with mock.patch.object(stress, "command", return_value=["x"]), \
                mock.patch("subprocess.run", return_value=done):
            with self.assertRaises(stress.StressError):
                stress.run_model("Текст.", "grave")


@unittest.skipUnless(shutil.which("uv"), "uv is not installed")
class LiveTest(unittest.TestCase):
    def test_the_real_model_marks_a_sentence(self):
        result = subprocess.run([sys.executable, str(SCRIPT), "--json", "Чакахме два часа."],
                                capture_output=True, text=True, timeout=600)
        self.assertEqual(result.returncode, 0, result.stderr)
        answer = json.loads(result.stdout)
        self.assertEqual(answer["text"], f"Ча{GRAVE}кахме два ча{GRAVE}са.")
        self.assertEqual([w["word"] for w in answer["words"]], ["Чакахме", "часа"])


if __name__ == "__main__":
    unittest.main()
