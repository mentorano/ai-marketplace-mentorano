"""Find the clean-code cache the Kotlin and Swift tests parse with.

The tree-sitter packages are installed once by run-tests.sh into the repo's
tmp/clean-code-cache (CLEAN_CODE_TEST_GRAMMAR_CACHE moves it). A test points
CLEAN_CODE_CACHE_DIR at that directory, so no test downloads anything. When
the packages are missing the parser tests skip with SKIP_REASON.
"""
from __future__ import annotations

import os
from pathlib import Path

ENV_VAR = "CLEAN_CODE_TEST_GRAMMAR_CACHE"
REPO_ROOT = Path(__file__).resolve().parent.parent
GRAMMAR_CACHE = Path(os.environ.get(ENV_VAR) or REPO_ROOT / "tmp" / "clean-code-cache").resolve()
SKIP_REASON = (
    f"needs the tree-sitter packages in {GRAMMAR_CACHE}: run ./run-tests.sh once (it installs them), "
    f"or set {ENV_VAR} to a clean-code cache that has them"
)


def grammars_ready(grammars) -> bool:
    return all(grammars.installed(GRAMMAR_CACHE / package.home_name(), package) for package in grammars.PACKAGES)
