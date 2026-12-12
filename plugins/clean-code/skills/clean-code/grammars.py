"""The tree-sitter parsers for Kotlin, Swift, Java and shell, installed on first use into the plugin's cache.

Imported by tree_rules.py, tree_functions.py and shell.py; nothing runs this file. Python has
no parser for these languages, so the `tree-sitter` core package and the grammar
packages are installed with pip (or uv when the interpreter has no pip) into
the clean-code cache, as binary wheels at fixed versions. Each package has a
directory of its own, installed only when a run first meets a file of its
language: a shell project fetches no Kotlin grammar, a grammar with no wheel
for the platform stops only its own language, and a new version of one
grammar leaves the others in place. A directory name carries the package,
its version, the Python version and the platform, because the core package
is a compiled extension for one Python. Nothing is ever installed into the
measured repository or into the Python environment that runs measure.py.
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from languages import MeasureError
from typescript import CACHE_ENV, INSTALL_TIMEOUT_SECONDS, cache_root


@dataclass(frozen=True)
class Package:
    distribution: str
    version: str

    @property
    def module(self) -> str:
        return self.distribution.replace("-", "_")

    @property
    def pin(self) -> str:
        return f"{self.distribution}=={self.version}"

    @property
    def label(self) -> str:
        return f"{self.distribution} {self.version}"

    @property
    def install_record(self) -> str:
        # pip writes a package's install record once its files are in place.
        return f"{self.module}-{self.version}.dist-info"

    def home_name(self) -> str:
        return f"{self.distribution}-{self.version}-{sys.implementation.cache_tag}-{sys.platform}-{platform.machine().lower()}"


CORE = Package("tree-sitter", "0.27.0")
GRAMMARS = {
    "kt": Package("tree-sitter-kotlin", "1.1.0"),
    "swift": Package("tree-sitter-swift", "0.7.4"),
    "java": Package("tree-sitter-java", "0.23.5"),
    "sh": Package("tree-sitter-bash", "0.25.1"),
    "zsh": Package("tree-sitter-zsh", "0.64.3"),
}
PACKAGES = (CORE, *GRAMMARS.values())


@dataclass(frozen=True)
class _Install:
    """One package and the cache directory it goes into."""

    package: Package
    home: Path

    @property
    def lib(self) -> Path:
        return self.home / "lib"


def _note(text: str) -> None:
    print(f"measure.py: {text}", file=sys.stderr)


def _which(name: str) -> str | None:
    return shutil.which(name)


def _has_pip() -> bool:
    return importlib.util.find_spec("pip") is not None


def cache_home(package: Package) -> Path:
    return cache_root() / package.home_name()


def installed(home: Path, package: Package) -> bool:
    return all((home / "lib" / name).is_dir() for name in (package.module, package.install_record))


def _pip_command(pin: str, target: Path) -> list[str]:
    return [sys.executable, "-m", "pip", "install", "--target", str(target), "--only-binary", ":all:", "--no-deps",
            "--no-input", "--disable-pip-version-check", "--quiet", pin]


def _uv_command(uv: str, pin: str, target: Path) -> list[str]:
    return [uv, "pip", "install", "--python", sys.executable, "--target", str(target), "--only-binary", ":all:",
            "--no-deps", "--quiet", pin]


def _installer(pin: str, target: Path) -> list[str] | None:
    """The pip install into target, or the uv one when the Python has no pip; None with neither."""
    if _has_pip():
        return _pip_command(pin, target)
    uv = _which("uv")
    return _uv_command(uv, pin, target) if uv is not None else None


def _install_failed(install: _Install, why: str) -> MeasureError:
    pin = install.package.pin
    # From the cache directory, in a subshell: `python -m pip` would import a pip.py of the directory it starts in.
    command = _installer(pin, install.lib) or _pip_command(pin, install.lib)
    manual = f"(cd {shlex.quote(str(install.home.parent))} && {shlex.join(command)})"
    return MeasureError(
        f"Kotlin, Swift, Java and shell are parsed with tree-sitter, and the one-time install of {pin} into the "
        "clean-code cache failed:\n"
        f"{why}\n"
        "Install it by hand (needs network access):\n"
        f"  {manual}\n"
        f"{CACHE_ENV} moves the cache directory."
    )


def _install_command(install: _Install, target: Path) -> list[str]:
    command = _installer(install.package.pin, target)
    if command is None:
        ensurepip = shlex.join([sys.executable, "-I", "-m", "ensurepip", "--upgrade"])
        raise _install_failed(
            install,
            f"{sys.executable} has neither pip nor uv; add pip with `{ensurepip}`, or install uv (https://docs.astral.sh/uv/)",
        )
    return command


def _run_install(command: list[str], cwd: Path) -> str | None:
    """The reason the install failed, or None."""
    env = {**os.environ, "PIP_REQUIRE_VIRTUALENV": "0"}
    try:
        # `python -m pip` imports from its working directory first, so it never runs in the measured project.
        proc = subprocess.run(command, capture_output=True, text=True, timeout=INSTALL_TIMEOUT_SECONDS, env=env, cwd=cwd)
    except subprocess.TimeoutExpired:
        return f"the install did not finish in {INSTALL_TIMEOUT_SECONDS} seconds"
    if proc.returncode == 0:
        return None
    return proc.stderr.strip() or f"the installer exited with {proc.returncode}"


def _publish(staging: Path, install: _Install) -> None:
    """Move a finished install into place; a parallel run that finished first wins."""
    if install.home.exists() and not installed(install.home, install.package):
        # An install by hand that stopped half way writes straight into the directory.
        shutil.rmtree(install.home, ignore_errors=True)
    try:
        os.rename(staging, install.home)
    except OSError as exc:
        if not installed(install.home, install.package):
            raise _install_failed(install, f"cannot move the installed package into place: {exc}") from exc


def _staged_install(install: _Install) -> None:
    install.home.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f"{install.home.name}.", dir=install.home.parent))
    try:
        failure = _run_install(_install_command(install, staging / "lib"), cwd=staging)
        if failure is None and not installed(staging, install.package):
            failure = f"the installer finished but left no {install.package.module} package"
        if failure:
            raise _install_failed(install, failure)
        _publish(staging, install)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def ensure_installed(package: Package, home: Path) -> None:
    if installed(home, package):
        return
    _note(f"installing {package.pin} once into {home} (the measured repository is not touched)")
    install = _Install(package, home)
    try:
        _staged_install(install)
    except OSError as exc:
        raise _install_failed(install, f"cannot write the cache directory: {exc}") from exc


def _importable(package: Package) -> None:
    home = cache_home(package)
    ensure_installed(package, home)
    lib = str(home / "lib")
    if lib not in sys.path:
        sys.path.insert(0, lib)


def language(name: str):
    """The tree-sitter Language for a key of GRAMMARS; the core and that grammar are installed on first use."""
    _importable(CORE)
    _importable(GRAMMARS[name])
    tree_sitter = importlib.import_module("tree_sitter")
    grammar = importlib.import_module(GRAMMARS[name].module)
    return tree_sitter.Language(grammar.language())


def parser(name: str):
    found = language(name)
    return importlib.import_module("tree_sitter").Parser(found)
