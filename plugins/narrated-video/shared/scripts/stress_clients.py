"""Find the stress clients of other plugins, and run the bgm-stress plugin's stress.py --json for one text.

Standard library only; used by bg_stress.py, which turns BgmError into its StressError.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

BGM_CLIENT_REL = "skills/bgm-stress/stress.py"
BGM_TIMEOUT = 660                  # over the client's own 600 s, so the client reports its timeout first
STDERR_TAIL = 5


class BgmError(Exception):
    """str() is the whole message."""


def _config_dir() -> Path:
    env = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    return Path(env).expanduser() if env else Path.home() / ".claude"


def _install_path(inst) -> Path | None:
    where = inst.get("installPath") if isinstance(inst, dict) else None
    return Path(where).expanduser() if isinstance(where, str) and where else None


def _install_paths(plugins: dict, prefix: str):
    for name, installs in plugins.items():
        if isinstance(name, str) and name.startswith(prefix) and isinstance(installs, list):
            yield from filter(None, map(_install_path, installs))


def installed_plugin_file(prefix: str, rel: str) -> Path | None:
    """rel inside the first installed plugin whose key starts with prefix (installed_plugins.json), None if none."""
    path = _config_dir() / "plugins" / "installed_plugins.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    plugins = data.get("plugins") if isinstance(data, dict) else None
    if not isinstance(plugins, dict):
        return None
    return next((p / rel for p in _install_paths(plugins, prefix) if (p / rel).is_file()), None)


def find_bgm_client() -> Path | None:
    """$BGM_STRESS_CLIENT (that path or nothing), else installed_plugins.json, else the sibling checkout."""
    env = os.environ.get("BGM_STRESS_CLIENT", "").strip()
    if env:
        path = Path(env).expanduser()
        return path if path.is_file() else None
    found = installed_plugin_file("bgm-stress@", BGM_CLIENT_REL)
    if found:
        return found
    sibling = Path(__file__).resolve().parents[3] / "bgm-stress" / BGM_CLIENT_REL
    return sibling if sibling.is_file() else None


def run_bgm(client: Path, text: str) -> dict:
    """The bgm-stress client's --json answer for text: {"text", "words"}. BgmError."""
    try:
        done = subprocess.run([sys.executable, str(client), "--json"], input=text, capture_output=True, text=True,
                              timeout=BGM_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise BgmError(f"bgm-stress: {client} took over {BGM_TIMEOUT} s") from None
    except OSError as e:
        raise BgmError(f"bgm-stress: {client} could not start: {e}") from None
    if done.returncode != 0:
        tail = " | ".join(done.stderr.strip().splitlines()[-STDERR_TAIL:])
        raise BgmError(f"bgm-stress: {client} failed (exit {done.returncode}): {tail}")
    return _answer(client, done.stdout)


def _answer(client: Path, stdout: str) -> dict:
    try:
        answer = json.loads(stdout)
    except ValueError:
        raise BgmError(f"bgm-stress: {client} printed no JSON answer") from None
    if not _is_answer(answer):
        raise BgmError(f"bgm-stress: {client}: the answer has no text, or its words are not a list of words")
    return answer


def _is_answer(answer) -> bool:
    if not isinstance(answer, dict) or not isinstance(answer.get("text"), str) or not answer["text"].strip():
        return False
    words = answer.get("words")
    return isinstance(words, list) and all(isinstance(w, dict) and isinstance(w.get("word"), str) for w in words)
