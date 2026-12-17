#!/usr/bin/env python3
"""bgm-stress: Bulgarian stress marks from the public bgmstress model (CPU; offline after the first download).

Usage:
  stress.py [--json] [--style grave|acute|plus] [text]      (stdin when no text is given)

Plain output: the marked text, then one `check: <word> (model, conf <c>)` line on stderr for every word the
model was unsure of. --json: one object, the part of the bg-stress server's answer that narrated-video reads,
  {"text": <marked text>, "words": [{"word", "idx", "source", "conf"}]}
where idx is the stressed vowel (0 = first), source is model, given (the author's own mark) or fixed (a word the
number normalizer wrote), and conf is the model's probability for that vowel.

The model runs in its own interpreter: `uv run --no-project --with <pinned wheel> python -I -c <runner>`, or
$BGM_STRESS_PYTHON (an interpreter that has bgmstress installed). This script itself is standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys

REVISION = "5407401c8865fa29298142ffeec053ef5c434922"
WHEEL = f"https://huggingface.co/monydochev/bgmstress/resolve/{REVISION}/bgmstress-0.2.2-py3-none-any.whl"
REQUIREMENT = f"bgmstress @ {WHEEL}"
LOW_CONF = 0.7
TIMEOUT = 600                      # the first run installs the wheel and downloads the 18 MB model
STDERR_TAIL = 5
SOURCES = {"model": "model", "yours": "given", "fixed": "fixed"}
SECRET_VARS = ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN")
STYLES = ("grave", "acute", "plus")

RUNNER = """import json, sys
from bgmstress import Stress
model = Stress(revision=sys.argv[1])
text = sys.stdin.read()
print(json.dumps({"text": model.mark(text, style=sys.argv[2]), "words": model.analyze(text)}, ensure_ascii=False))
"""

NO_RUNNER = ("bgm-stress: no uv and no BGM_STRESS_PYTHON. Install uv (`brew install uv`, or "
             "https://docs.astral.sh/uv/getting-started/installation/), or run "
             f"`pip install \"{REQUIREMENT}\"` in a Python 3.10+ environment and set BGM_STRESS_PYTHON to its python")


class StressError(Exception):
    pass


def command(style: str) -> list[str]:
    """The command that runs the model; StressError when neither uv nor $BGM_STRESS_PYTHON is there."""
    python = os.environ.get("BGM_STRESS_PYTHON", "").strip()
    if python:
        return [python, "-I", "-c", RUNNER, REVISION, style]
    uv = shutil.which("uv")
    if uv is None:
        raise StressError(NO_RUNNER)
    # --isolated and --no-config: no .venv, no uv.toml of the folder it runs in reaches the model's interpreter
    return [uv, "run", "--isolated", "--no-project", "--no-config", "--with", REQUIREMENT, "python", "-I", "-c", RUNNER,
            REVISION, style]


def run_model(text: str, style: str) -> dict:
    """{"text", "words"} from the runner: the marked text and bgmstress analyze() words. StressError."""
    try:
        done = subprocess.run(command(style), input=text, capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise StressError(f"bgm-stress: the model run took over {TIMEOUT} s") from None
    except OSError as e:
        raise StressError(f"bgm-stress: the model run could not start: {e}") from None
    if done.returncode != 0:
        tail = " | ".join(done.stderr.strip().splitlines()[-STDERR_TAIL:])
        raise StressError(f"bgm-stress: the model run failed (exit {done.returncode}): {_mask(tail)}")
    try:
        answer = json.loads(done.stdout)
    except ValueError:
        raise StressError("bgm-stress: the model run printed no JSON answer") from None
    if not isinstance(answer, dict) or not isinstance(answer.get("text"), str) \
            or not isinstance(answer.get("words"), list):
        raise StressError("bgm-stress: the model answer has no text or no words")
    return answer


def _mask(text: str) -> str:
    for name in SECRET_VARS:
        secret = os.environ.get(name, "").strip()
        if secret:
            text = text.replace(secret, "***")
    return text


def _conf(word: dict) -> float:
    probs, vowel = word.get("probs"), word.get("vowel")
    if not isinstance(probs, list) or not isinstance(vowel, int) or not 0 <= vowel < len(probs):
        return 1.0
    return round(float(probs[vowel]), 4)


def server_words(words: list) -> list[dict]:
    """bgmstress analyze() words with the bg-stress server's names: word, idx, source, conf."""
    return [{"word": w.get("word"), "idx": w.get("vowel"), "source": SOURCES.get(w.get("source"), w.get("source")),
             "conf": _conf(w)}
            for w in words if isinstance(w, dict)]


def doubtful(words: list[dict]) -> list[dict]:
    """The model's words whose stressed vowel has a probability under LOW_CONF."""
    return [w for w in words if w["source"] == "model" and w["conf"] < LOW_CONF]


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Bulgarian stress marks from the bgmstress model")
    parser.add_argument("text", nargs="?", help="the text (default: stdin)")
    parser.add_argument("--json", action="store_true", help="print one JSON object: the text and its words")
    parser.add_argument("--style", choices=STYLES, default="grave",
                        help="grave U+0300 (default), acute U+0301, or plus: '+' before the stressed vowel")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    text = args.text if args.text is not None else sys.stdin.read()
    if not text.strip():
        print("bgm-stress: no text: give it as the argument or on stdin", file=sys.stderr)
        return 2
    try:
        answer = run_model(text, args.style)
    except StressError as e:
        print(e, file=sys.stderr)
        return 2 if str(e) == NO_RUNNER else 1
    words = server_words(answer["words"])
    if args.json:
        print(json.dumps({"text": answer["text"], "words": words}, ensure_ascii=False))
        return 0
    print(answer["text"])
    for w in doubtful(words):
        print(f"check: {w['word']} (model, conf {w['conf']})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
