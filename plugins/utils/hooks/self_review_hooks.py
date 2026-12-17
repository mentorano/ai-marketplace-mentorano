#!/usr/bin/env python3
"""Hooks that keep the self-review from being skipped (utils:self-review).

    python3 self_review_hooks.py post-tool-use   PostToolUse on Write and Edit
    python3 self_review_hooks.py stop             Stop
    python3 self_review_hooks.py subagent-stop    SubagentStop

post-tool-use: a handover prompt or a handoff was just written (`handover-*.md`, `handoff-*.md`):
the model gets one line of context to run the utils:self-review skill on it now, before a new
session reads it.

stop (the main session) and subagent-stop (a subagent, on its own transcript, so each writer runs
its self-review in its own context; its final report, a SubagentHandback call, counts as text): the turn
wrote a spec, a plan or a handover (a `.md` under `docs/plans/`, `docs/specs/`, `docs/superpowers/`,
a `*-design.md` under `docs/`, `handover-*.md`, `handoff-*.md`; not `TODO*.md` and not
`docs/plans/done/`) with no self-review result line after the last such write, or made a commit
with no result line anywhere in the turn (the pass comes before the commit) and no earlier turn
that ended its work with one (reviewed, then "commit it" in the next turn). For a subagent a write of
any file counts, not only of those documents. Then the turn is
not ended once, with the reason. A failed tool call counts for nothing. `stop_hook_active` (the
model already went on once for this stop) lets it end, so it never loops. A turn starts at the
owner's last prompt (`promptSource` typed, queued or sdk, or `origin.kind` human; records without
those fields: any text that is not a known automatic message). The result line is a line of its
own, `self-review: <n> findings, <m> fixed, <k> rejected, <d> decisions`,
`self-review: skipped <reason>` or `self-review: no files`; `last_assistant_message` is read too,
since the transcript may lag the turn's last message.

Reads the hook input as JSON on stdin; prints nothing and exits 0 when there is nothing to say,
and on any error: a broken hook must never block the owner's work.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys

WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
HANDOVER = re.compile(r"^(handover|handoff)-.*\.md$", re.I)
REVIEWED_DIRS = ("/docs/plans/", "/docs/specs/", "/docs/superpowers/")
NOT_REVIEWED = re.compile(r"((?i:/docs/plans/done/)|/TODO[^/]*\.md$)")
RESULT_LINE = re.compile(  # its own line (maybe after a list number or topic ID), or after a sentence end
    r"(?:^[\s>*`_-]*(?:\d+[.)][ \t]+|[A-Za-zА-Яа-я]{1,3}\d+[.:)]?[ \t]+)?|[.;!?)][ \t]+)[*_`]*"
    r"self-review(?:[ \t]*\([^)\n]*\))?[*_`]*:[*_`]*[ \t]*(?:\d+ findings?\b|skipped\b[ \t:,—–(-]*\w|no files\b)",
    re.I | re.M)
OWNER_SOURCES = {"typed", "queued", "sdk"}
AUTOMATIC = ("<task-notification", "<system-reminder", "<cross-session-message", "<agent-message",
             "<teammate-message", "<local-command", "[cc-peers]", "Another Claude session")
SHELL_SEPARATORS = re.compile(r"\s*(?:&&|\|\||[;&|\n])\s*")
SHELL_PUNCTUATION = "();<>|&\n"
GIT_OPTIONS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}
WRAPPERS = {"command", "env", "time", "exec", "nohup", "sudo", "do", "then", "else", "if", "elif", "while",
            "until", "{", "!"}
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
DRY_RUN = {"--dry-run", "--short", "--porcelain", "--long", "-z", "--null"}  # each implies --dry-run
MAX_NAMED = 5
RESULT, COMMIT = "<result line>", "a commit"
HANDBACK = "SubagentHandback"
CHANGED = "changed files"


def handover_path(path: str) -> bool:
    return bool(HANDOVER.match(os.path.basename(path)))


def reviewed_output(path: str) -> bool:
    """A spec, a plan or a handover: the outputs the self-review rule names."""
    norm = "/" + path.replace(os.sep, "/").lstrip("/")
    if not norm.endswith(".md") or NOT_REVIEWED.search(norm):
        return False
    return handover_path(norm) or any(d in norm for d in REVIEWED_DIRS) or (
        "/docs/" in norm and norm.endswith("-design.md"))


def post_tool_use(event: dict) -> dict | None:
    if event.get("tool_name") not in WRITE_TOOLS:
        return None
    path = str((event.get("tool_input") or {}).get("file_path") or "")
    if not handover_path(path):
        return None
    return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": (
        f"You wrote a handover or handoff ({path}). Run the utils:self-review skill on it now, in "
        "this session, before any new session reads it; for a handover prompt, new-session-tab.py "
        "opens no tab without its result line (--self-review).")}}


def commit_words(words: list[str]) -> list[str] | None:
    """The words after `git … commit` of one simple command, or None when it is no commit.
    Wrappers (`command`, `env`, a loop's `do`) and variable assignments before git are skipped."""
    i = skip_while(words, 0, lambda w: w in WRAPPERS or bool(ASSIGNMENT.match(w)))
    if i >= len(words) or os.path.basename(words[i]) != "git":
        return None
    i += 1
    while i < len(words) and words[i].startswith("-"):
        i += 2 if words[i] in GIT_OPTIONS_WITH_VALUE else 1
    return words[i + 1:] if i < len(words) and words[i] == "commit" else None


def skip_while(words: list[str], i: int, skip) -> int:
    while i < len(words) and skip(words[i]):
        i += 1
    return i


def strip_comments(command: str) -> str:
    """The command without its `#` comments: a `#` that starts a word outside quotes, up to the
    line end (kept). Apostrophes inside a comment then cannot open a quote."""
    out, quote, i = [], None, 0
    while i < len(command):
        if quote is None and starts_comment(command, i, out):
            i = line_end(command, i)
            continue
        step = 2 if command[i] == "\\" and quote != "'" else 1  # an escaped character stays as it is
        piece = command[i:i + step]
        quote = next_quote(piece, quote)
        out.append(piece)
        i += step
    return "".join(out)


def starts_comment(command: str, i: int, out: list[str]) -> bool:
    return command[i] == "#" and (not out or out[-1][-1] in " \t\n;&|()")


def line_end(command: str, i: int) -> int:
    end = command.find("\n", i)
    return len(command) if end < 0 else end


def next_quote(piece: str, quote: str | None) -> str | None:
    """The open quote after this piece: a quote opens on ' or ", and closes on the same one."""
    if len(piece) != 1:
        return quote
    if quote is None:
        return piece if piece in "'\"" else None
    return None if piece == quote else quote


def simple_commands(command: str) -> list[list[str]]:
    """The words of each simple command, split at shell operators and line ends outside quotes."""
    command = strip_comments(command)
    lexer = shlex.shlex(command, posix=True, punctuation_chars=SHELL_PUNCTUATION)
    lexer.whitespace, lexer.whitespace_split, lexer.commenters = " \t\r", True, ""
    try:
        tokens = list(lexer)
    except ValueError:  # an unclosed quote: fall back to a plain split
        return [part.split() for part in SHELL_SEPARATORS.split(command)]
    commands, words = [], []
    for token in tokens:
        if token and all(c in SHELL_PUNCTUATION for c in token):
            commands.append(words)
            words = []
        else:
            words.append(token)
    return commands + [words]


def makes_commit(command: str) -> bool:
    """A `git commit` that writes one: not a dry run, and not a merge's plain `--no-edit`."""
    for words in simple_commands(command):
        rest = commit_words(words)
        if rest is None or DRY_RUN & set(rest):
            continue
        if "--no-edit" in rest and "--amend" not in rest:
            continue
        return True
    return False


def owner_prompt(record: dict) -> bool:
    if record.get("type") != "user" or record.get("isMeta") or record.get("isSidechain"):
        return False
    origin = record.get("origin")
    if record.get("promptSource") is not None or isinstance(origin, dict):
        return record.get("promptSource") in OWNER_SOURCES or (
            isinstance(origin, dict) and origin.get("kind") == "human")
    text = typed_text((record.get("message") or {}).get("content"))
    return bool(text.strip()) and not text.lstrip().startswith(AUTOMATIC)


def typed_text(content) -> str:
    """The text of a user record that carries no promptSource or origin field; "" for a tool result."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list) or any(b.get("type") == "tool_result" for b in content if isinstance(b, dict)):
        return ""
    return "".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


def read_records(transcript: str) -> list[dict]:
    with open(transcript, encoding="utf-8", errors="replace") as fh:
        lines = fh.readlines()
    records = []
    for line in lines:
        try:
            records.append(json.loads(line))
        except ValueError:
            continue
    return records


def split_turn(records: list[dict]) -> tuple[list[dict], list[dict]]:
    """(the records before the owner's last prompt, the records after it)."""
    for i in range(len(records) - 1, -1, -1):
        if owner_prompt(records[i]):
            return records[:i], records[i + 1:]
    return [], records


def commit_covered(records: list[dict]) -> bool:
    """The last commit follows a result line with no successful write of any file between them,
    also across the owner's prompts (reviewed, then "commit it"); commits between them change no
    file, so they are stepped over."""
    failed = failed_calls(records)
    worked = [b for b in assistant_blocks(records) if b.get("type") == "text" or b.get("id") not in failed]
    commits = [i for i, b in enumerate(worked) if work_named(b) == COMMIT]
    return bool(commits) and ends_with_result_line(worked[:commits[-1]])


def ends_with_result_line(worked: list[dict]) -> bool:
    """The last of these blocks that is a result line or a write of any file is a result line."""
    for block in reversed(worked):
        if classify(block, set()) == RESULT:
            return True
        if block.get("type") == "tool_use" and block.get("name") in WRITE_TOOLS:
            return False
    return False


def blocks(record: dict) -> list[dict]:
    if record.get("isSidechain"):
        return []
    content = (record.get("message") or {}).get("content")
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def failed_calls(records: list[dict]) -> set[str]:
    """The ids of tool calls whose result is an error."""
    return {b.get("tool_use_id") for r in records if r.get("type") == "user" for b in blocks(r)
            if b.get("type") == "tool_result" and b.get("is_error")}


def work_named(block: dict) -> str | None:
    """What a tool call produced that needs a self-review: a file path, or "a commit"."""
    if block.get("type") != "tool_use":
        return None
    given = block.get("input") or {}
    if block.get("name") in WRITE_TOOLS:
        path = str(given.get("file_path") or given.get("notebook_path") or "")
        return path if reviewed_output(path) else None
    if block.get("name") == "Bash" and makes_commit(str(given.get("command") or "")):
        return COMMIT
    return None


def unreviewed(records: list[dict], last_message: str = "", any_write: bool = False) -> list[str]:
    """The outputs of the turn that no result line covers: a reviewed write needs a line after
    it; a commit needs one before it with no write of any file between; with any_write (a writer
    subagent) a write of any file needs a line after it too."""
    failed = failed_calls(records)
    pending: list[str] = []
    reviewed = committed = False
    for block in assistant_blocks(records):
        event = classify(block, failed)
        if event == RESULT:
            pending, reviewed, committed = [], True, False
            continue
        if wrote_file(block, failed):
            reviewed, event = False, event or (CHANGED if any_write else None)
        committed = committed or (event == COMMIT and not reviewed)
        add_pending(pending, event)
    return [] if RESULT_LINE.search(last_message) else pending + ([COMMIT] if committed else [])


def add_pending(pending: list[str], event: str | None) -> None:
    if event and event not in (COMMIT, *pending):
        pending.append(event)


def wrote_file(block: dict, failed: set[str]) -> bool:
    return block.get("type") == "tool_use" and block.get("name") in WRITE_TOOLS and block.get("id") not in failed


def classify(block: dict, failed: set[str]) -> str | None:
    """RESULT for a result line, COMMIT or a reviewed file path for a tool call that worked."""
    if block.get("type") == "text":
        return RESULT if RESULT_LINE.search(str(block.get("text") or "")) else None
    if block.get("name") == HANDBACK:  # a subagent's final report is a tool call, not text
        return RESULT if RESULT_LINE.search(str((block.get("input") or {}).get("message") or "")) else None
    return work_named(block) if block.get("id") not in failed else None


def assistant_blocks(records: list[dict]):
    for record in records:
        if record.get("type") == "assistant":
            yield from blocks(record)


def stop(event: dict) -> dict | None:
    """The main session's Stop."""
    if event.get("stop_hook_active") or not event.get("transcript_path"):
        return None
    return check(read_records(str(event["transcript_path"])), str(event.get("last_assistant_message") or ""))


def subagent_stop(event: dict) -> dict | None:
    """A subagent's SubagentStop: the same check on its own transcript, where every record is a
    sidechain one and a turn starts at the last message the parent sent it."""
    if event.get("stop_hook_active") or not event.get("agent_transcript_path"):
        return None
    records = [as_main_record(r) for r in read_records(str(event["agent_transcript_path"]))]
    return check(records, str(event.get("last_assistant_message") or ""), any_write=True)


def as_main_record(record: dict) -> dict:
    """A subagent record read like a main one; a message from the coordinator starts a turn."""
    record = {**record, "isSidechain": False}
    if isinstance(record.get("origin"), dict) and record["origin"].get("kind") == "coordinator":
        record.update(isMeta=False, promptSource="typed")
    return record


def check(records: list[dict], last_message: str, any_write: bool = False) -> dict | None:
    before, turn = split_turn(records)
    pending = unreviewed(turn, last_message, any_write)
    if pending == [COMMIT] and commit_covered(before + turn):  # reviewed, then „commit it“ in the next turn
        pending = []
    if not pending:
        return None
    shown = ", ".join(pending[:MAX_NAMED]) + (" …" if len(pending) > MAX_NAMED else "")
    return {"decision": "block", "reason": (
        f"This turn wrote outputs with no self-review for them: {shown}. Run the utils:self-review "
        "skill on them now and report its result line on a line of its own (self-review: <n> "
        "findings, <m> fixed, <k> rejected, <d> decisions). When a self-review truly does not apply, "
        "say so on a line that starts with 'self-review: skipped' and gives the reason.")}


HANDLERS = {"post-tool-use": post_tool_use, "stop": stop, "subagent-stop": subagent_stop}


def main(argv: list[str]) -> int:
    try:
        handler = HANDLERS[argv[1]]
        result = handler(json.load(sys.stdin))
    except Exception:  # a broken hook must never block the owner's work
        return 0
    if result:
        print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
