"""Function measurement for bash, sh and zsh scripts through tree-sitter-bash and tree-sitter-zsh.

Imported by measure.py; nothing runs this file. The rules follow
measure-ts.mjs where shell has the same thing:

- A function is a named function (`name() { }`, `function name { }`). The
  top level of a script, where most shell code lives, is one more row named
  `<main>`; a threshold judges only its cc and depth, as its length is the
  file row's job and its `$N` are the script's command line.
- cc counts if, elif, each case item except one whose only pattern is `*`,
  loops (for, while, until), the ternary of an arithmetic expansion, and
  `&&` and `||`, in a command list and inside `[[ ]]` alike.
- depth counts if, case and loops; an elif stays at the depth of its if.
- params is the highest positional parameter the function reads (`$3`,
  `${3:-x}`); `$@` and `$*` are none. A shell function declares no
  parameters, and the positions it reads are its parameter list.

A script whose shebang names zsh, or a `.zsh` file without a shebang, goes
through the zsh grammar, where `$10` is the tenth parameter and `repeat` is
a loop; the bash grammar fails on zsh expansions such as `${(k)x}`. A region
the grammar cannot read is listed as unparsed, a function that holds one is
not measured, and every other function is.
"""
from __future__ import annotations

import shlex
from pathlib import Path

import grammars
from languages import SCRIPT_BODY, FunctionMeasure, _display
from tree_nodes import is_error, node_text, read_bytes, unparsed
from typescript import Parsed

FUNCTION = "function_definition"
# zsh adds `repeat N { }` and `select`; a node type one grammar lacks never matches there.
LOOPS = frozenset({
    "for_statement", "c_style_for_statement", "while_statement", "until_statement", "repeat_statement", "select_statement",
})
BRANCHES = frozenset({"if_statement", "elif_clause", "ternary_expression", *LOOPS})
OPERATORS = frozenset({"&&", "||"})
BLOCKS = frozenset({"if_statement", "case_statement", *LOOPS})
EXPANSIONS = frozenset({"simple_expansion", "expansion"})
ENV_OPTIONS_WITH_ARGUMENT = frozenset({"-u", "--unset", "-C", "--chdir"})


def _own_nodes(fn):
    """Every node inside fn without entering a function defined in it."""
    stack = list(fn.children)
    while stack:
        node = stack.pop()
        if node.type == FUNCTION:
            continue
        yield node
        stack.extend(node.children)


def _is_fallback(item) -> bool:
    """A case item whose only pattern is `*`: the default of a switch."""
    patterns = []
    for child in item.children:
        if child.type == ")":
            break
        if child.is_named:
            patterns.append(node_text(child))
    return patterns == ["*"]


def _complexity(fn) -> int:
    cc = 1
    for node in _own_nodes(fn):
        if node.type in BRANCHES or node.type in OPERATORS:
            cc += 1
        elif node.type == "case_item" and not _is_fallback(node):
            cc += 1
    return cc


def _depth(fn) -> int:
    best = 0
    stack = [(fn, 0)]
    while stack:
        node, current = stack.pop()
        best = max(best, current)
        stack.extend((child, current + (child.type in BLOCKS)) for child in node.children if child.type != FUNCTION)
    return best


def _positional(node) -> int:
    """The position a `$N` or `${N…}` expansion reads, or 0 for any other."""
    if node.type == "special_variable_name":
        # The zsh grammar names a positional parameter so, and in zsh `$10` is the tenth.
        text = node_text(node)
        return int(text) if text.isdigit() else 0
    if node.type not in EXPANSIONS:
        return 0
    name = next((child for child in node.children if child.type == "variable_name"), None)
    text = node_text(name) if name is not None else ""
    if not text.isdigit():
        return 0
    # Without braces only one digit is the position: `$10` is `$1` followed by a 0.
    return int(text if node.type == "expansion" else text[0])


def _params(fn) -> int:
    return max((_positional(node) for node in _own_nodes(fn)), default=0)


def _name(fn) -> str:
    parts = []
    node = fn
    while node is not None:
        if node.type == FUNCTION:
            name = node.child_by_field_name("name")
            parts.append(node_text(name) if name is not None else "anonymous")
        node = node.parent
    return ".".join(reversed(parts))


def _row(fn, file: str) -> FunctionMeasure:
    return FunctionMeasure(
        file=file,
        name=_name(fn),
        line=fn.start_point[0] + 1,
        lines=fn.end_point[0] - fn.start_point[0] + 1,
        cc=_complexity(fn),
        params=_params(fn),
        depth=_depth(fn),
    )


def _script_body(root, file: str) -> FunctionMeasure | None:
    """The top level of the script as one row; none when it holds only functions and comments."""
    statements = [child for child in root.children if child.type not in (FUNCTION, "comment")]
    if not statements or any(is_error(node) or node.has_error for node in statements):
        return None
    lines = {line for node in statements for line in range(node.start_point[0], node.end_point[0] + 1)}
    return FunctionMeasure(
        file=file, name=SCRIPT_BODY, line=statements[0].start_point[0] + 1, lines=len(lines),
        cc=_complexity(root), params=_params(root), depth=_depth(root),
    )


def _functions(root, file: str) -> list[FunctionMeasure]:
    out: list[FunctionMeasure] = []
    stack = [root]
    while stack:
        node = stack.pop()
        if is_error(node):
            continue
        if node.type == FUNCTION and not node.has_error:
            out.append(_row(node, file))
        stack.extend(reversed(node.children))
    return out


def interpreter(source: bytes) -> str | None:
    """The program a shebang runs: `zsh` for `#!/bin/zsh` and for `#!/usr/bin/env -S zsh -f`."""
    first = source.split(b"\n", 1)[0]
    if not first.startswith(b"#!"):
        return None
    line = first[2:].decode("utf-8", errors="replace")
    try:
        # env -S splits its string the way a shell does, quotes included.
        words = shlex.split(line)
    except ValueError:
        words = line.split()
    if words and words[0].rsplit("/", 1)[-1] == "env":
        words = _env_command(words[1:])
    return words[0].rsplit("/", 1)[-1] if words else None


def _env_command(words: list[str]) -> list[str]:
    """The command env runs, after its options, their arguments and NAME=value settings."""
    rest = list(words)
    while rest and (rest[0].startswith("-") or "=" in rest[0]):
        option = rest.pop(0)
        if option in ENV_OPTIONS_WITH_ARGUMENT and rest:
            rest.pop(0)
    return rest


def dialect(path: Path, source: bytes) -> str:
    """"zsh" for a zsh shebang, or for a `.zsh` file without one; "sh" (bash) otherwise."""
    program = interpreter(source)
    if program is None:
        return "zsh" if path.suffix.lower() == ".zsh" else "sh"
    return "zsh" if program == "zsh" else "sh"


def measure_script(path: Path, source: bytes) -> Parsed:
    file = _display(path)
    grammar = dialect(path, source)
    root = grammars.parser(grammar).parse(source).root_node
    body = _script_body(root, file)
    functions = _functions(root, file) + ([body] if body is not None else [])
    return Parsed(functions=functions, unparsed=unparsed(root, file, grammars.GRAMMARS[grammar].label))


def parse_files(files: list[Path]) -> Parsed:
    parsed = Parsed(functions=[], unparsed=[])
    for path in files:
        found = measure_script(path, read_bytes(path))
        parsed.functions.extend(found.functions)
        parsed.unparsed.extend(found.unparsed)
    return parsed
