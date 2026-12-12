"""Helpers on tree-sitter nodes shared by tree_functions.py and shell.py; nothing runs this file."""
from __future__ import annotations

from pathlib import Path

from languages import MeasureError
from typescript import UnparsedScript


def node_text(node) -> str:
    return node.text.decode("utf-8", errors="replace")


def is_error(node) -> bool:
    return node.type == "ERROR" or node.is_missing


def error_regions(root) -> list:
    """Each region the grammar could not read: an ERROR node, or a token it had to invent."""
    out = []
    stack = [root] if root.has_error else []
    while stack:
        node = stack.pop()
        if is_error(node):
            out.append(node)
            continue
        if node.has_error:
            stack.extend(reversed(node.children))
    return out


def unparsed(root, file: str, grammar: str) -> list[UnparsedScript]:
    """One row per region the grammar could not read; the function holding it gets no row."""
    message = f"syntax the {grammar} grammar cannot read"
    return [UnparsedScript(file=file, line=node.start_point[0] + 1, message=message) for node in error_regions(root)]


def read_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise MeasureError(f"{path}: cannot read: {exc}") from exc
