#!/usr/bin/env python3
"""Compare the pinned tree-sitter packages with their newest release on PyPI.

Usage:
    grammar_versions.py

A maintenance check for this plugin, not part of a measurement: a grammar
that lags its compiler lists valid code as UNPARSED, and a newer release may
read it. Prints one line per package and exits 1 when any pin is behind, 0
when all are current, 2 when PyPI cannot be read. Raising a pin is an edit
of GRAMMARS in grammars.py, then the tests and a recount on real code.
"""
from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from grammars import PACKAGES, Package  # noqa: E402  (the skill directory goes on sys.path first)

PYPI = "https://pypi.org/pypi/{name}/json"
TIMEOUT_SECONDS = 20


def latest(package: Package) -> str:
    with urllib.request.urlopen(PYPI.format(name=package.distribution), timeout=TIMEOUT_SECONDS) as response:
        return json.load(response)["info"]["version"]


def report(newest: dict[str, str]) -> tuple[list[str], bool]:
    """One line per package and whether any pin is behind."""
    lines, behind = [], False
    for package in PACKAGES:
        found = newest[package.distribution]
        if found == package.version:
            lines.append(f"{package.distribution} {package.version} current")
        else:
            behind = True
            lines.append(f"{package.distribution} {package.version} pinned, {found} on PyPI")
    return lines, behind


def main() -> int:
    try:
        newest = {package.distribution: latest(package) for package in PACKAGES}
    except (OSError, ValueError, KeyError) as exc:
        print(f"grammar_versions.py: cannot read PyPI: {exc}", file=sys.stderr)
        return 2
    lines, behind = report(newest)
    print("\n".join(lines))
    return 1 if behind else 0


if __name__ == "__main__":
    sys.exit(main())
