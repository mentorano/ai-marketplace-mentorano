#!/usr/bin/env python3
"""Tests for plugins/utils/hooks/self_review_hooks.py: the handover reminder and the Stop check.

The hook runs for real as a subprocess with JSON on stdin; the Stop check reads a transcript
written here in the shape Claude Code writes (one JSON record per line).

Run:  python3 tests/test_self_review_hooks.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "plugins" / "utils" / "hooks" / "self_review_hooks.py"
HOOKS_JSON = ROOT / "plugins" / "utils" / "hooks" / "hooks.json"
RESULT = "self-review: 2 findings, 2 fixed, 0 rejected, 0 decisions"


def run_hook(mode: str, event) -> dict | None:
    stdin = event if isinstance(event, str) else json.dumps(event)
    p = subprocess.run([sys.executable, str(HOOK), mode], input=stdin, capture_output=True, text=True, timeout=20)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout) if p.stdout.strip() else None


def prompt(text, **fields) -> dict:
    return {"type": "user", "message": {"role": "user", "content": text}, **fields}


def typed(text) -> dict:
    return prompt(text, promptSource="typed", origin={"kind": "human"})


def say(text: str) -> dict:
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def tool(name: str, call: str = "t", **given) -> dict:
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": call, "name": name, "input": given}]}}


def result(call: str = "t", error: bool = False) -> dict:
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": call, "content": "ok", **({"is_error": True} if error else {})}]}}


class PostToolUseTest(unittest.TestCase):
    def test_a_written_handover_prompt_gets_the_reminder(self):
        cases = [(path, name) for path in ("/r/tmp/handover-next-20261216.md", "/r/tmp/captain/x/handoff-r2.md")
                 for name in ("Write", "Edit")]
        for path, name in cases:
            with self.subTest(path=path, tool=name):
                out = run_hook("post-tool-use", {"tool_name": name, "tool_input": {"file_path": path}})
                context = out["hookSpecificOutput"]["additionalContext"]
                self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "PostToolUse")
                self.assertIn("utils:self-review", context)
                self.assertIn(path, context)

    def test_other_files_and_tools_get_nothing(self):
        for event in ({"tool_name": "Write", "tool_input": {"file_path": "/r/src/handover.py"}},
                      {"tool_name": "Edit", "tool_input": {"file_path": "/r/skills/captain/reference/handoff.md"}},
                      {"tool_name": "Write", "tool_input": {"file_path": "/r/docs/plans/a.md"}},
                      {"tool_name": "Read", "tool_input": {"file_path": "/r/tmp/handover-a.md"}},
                      {"tool_name": "Write"}):
            with self.subTest(event=event):
                self.assertIsNone(run_hook("post-tool-use", event))

    def test_bad_input_is_silent(self):
        self.assertIsNone(run_hook("post-tool-use", "not json"))
        self.assertIsNone(run_hook("nonsense", {}))


class StopTest(unittest.TestCase):
    def stop(self, records: list[dict], active: bool = False, last: str = "") -> dict | None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.jsonl"
            path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
            return run_hook("stop", {"hook_event_name": "Stop", "transcript_path": str(path),
                                     "stop_hook_active": active, "last_assistant_message": last})

    def test_a_spec_a_handover_or_a_commit_without_a_result_line_blocks_once(self):
        for work in (tool("Write", file_path="/r/docs/plans/x-design.md", content="x"),
                     tool("Edit", file_path="/r/tmp/handover-x-20261216.md"),
                     tool("Write", file_path="/r/docs/specs/y-design.md"),
                     tool("Bash", command="git add -A && git commit -q -m x"),
                     tool("Bash", command="git -C /r commit -F msg.txt"),
                     tool("Write", file_path="/r/docs/superpowers/plans/x.md"),
                     tool("Write", file_path="/r/tmp/captain/run/handoff-20261216-1000.md"),
                     # Codex r1 F1, F2: an amend, quoted paths, global options, a full path to git
                     tool("Bash", command="git commit --amend --no-edit"),
                     tool("Bash", command='git -C "/tmp/my repo" commit -m x'),
                     tool("Bash", command="git --no-pager commit -m 'keep --no-edit flag'"),
                     tool("Bash", command="/usr/bin/git commit -m a"),
                     # round 2: a prefix, an assignment, a loop, a subshell
                     tool("Bash", command="git add -A && command git commit -q -F msg.txt && git push"),
                     tool("Bash", command="GIT_EDITOR=true git commit --amend --no-edit"),
                     tool("Bash", command="for f in a b; do git commit -q -m $f; done"),
                     tool("Bash", command="(cd /r && git commit -m a)"),
                     tool("Bash", command="cd /r\ngit commit -F - <<'EOF'\nfix: a; b | c\nEOF"),
                     # round 3: a comment before the line end, a condition, a plan named in lower case
                     tool("Bash", command="git add -A  # stage all\ngit commit -m 'x'"),
                     tool("Bash", command="if git commit -m x; then git push; fi"),
                     # round 4: apostrophes in comments, a quoted #, the other wrappers and --null's kin
                     tool("Bash", command="git add src # don't stage tmp\ngit commit -F m.txt # we're done"),
                     tool("Bash", command='git commit -m "#12 fix"'),
                     tool("Bash", command="while true; do sudo git commit -m a; break; done"),
                     tool("Write", file_path="/r/docs/plans/todo-flow-design.md")):
            with self.subTest(work=work["message"]["content"][0]["input"]):
                out = self.stop([prompt("make it"), work, result(), say("Done.")])
                self.assertEqual(out["decision"], "block")
                self.assertIn("utils:self-review", out["reason"])
                self.assertIsNone(self.stop([prompt("make it"), work, result(), say("Done.")], active=True))

    def test_a_result_line_after_the_work_lets_the_turn_end(self):
        for line in (RESULT, "self-review: skipped — only a typo in a comment", f"**{RESULT}**",
                     "self-review: skipped (docs only)",
                     # the forms captain writers report in
                     "3. self-review: 2 findings, 1 fixed, 1 rejected, 0 decisions.",
                     "   - self-review: 1 finding, 1 fixed (a long line)",
                     "self-review (manual): 1 findings, 1 fixed, 0 rejected, 1 decisions.",
                     "ТП5 self-review: 0 findings, 0 fixed, 0 rejected, 0 decisions"):
            with self.subTest(line=line):
                self.assertIsNone(self.stop([prompt("go"), tool("Bash", command="git commit -m a"),
                                             result(), say(f"Done.\n\n{line}")]))

    def test_the_review_before_the_commit_covers_it(self):  # Fable r1 F1: the pass comes first
        self.assertIsNone(self.stop([typed("go"), tool("Write", file_path="/r/docs/plans/a.md"), result(),
                                     say(RESULT), tool("Bash", command="git commit -m a"), result(),
                                     say("pushed")]))

    def test_a_review_that_ended_the_previous_turn_covers_the_next_turns_commit(self):  # Fable r2 F2
        reviewed = [typed("change it"), tool("Edit", file_path="/r/src/a.py"), result(), say(f"Ready.\n{RESULT}")]
        commit = [typed("yes, commit and push"), tool("Bash", command="git commit -m a && git push"), result(),
                  say("pushed")]
        self.assertIsNone(self.stop(reviewed + commit))
        # a change after the review, or no review at all: the commit needs one
        changed = reviewed + [typed("one more fix"), tool("Edit", file_path="/r/src/a.py"), result(), say("done")]
        self.assertEqual(self.stop(changed + commit)["decision"], "block")
        self.assertEqual(self.stop(reviewed[:3] + [say("Ready.")] + commit)["decision"], "block")
        # round 3: a change in the same turn as the commit needs a new review too
        same_turn = [typed("one more fix and commit"), tool("Edit", file_path="/r/src/a.py"), result(),
                     tool("Bash", command="git commit -m a"), result(), say("done")]
        self.assertEqual(self.stop(reviewed + same_turn)["decision"], "block")
        # round 4: two commits after the reviewed turn change no file, so both are covered
        two = [typed("commit and push"), tool("Bash", call="c1", command="git commit -m a"), result("c1"),
               tool("Bash", call="c2", command="git -C /o commit --amend --no-edit"), result("c2"), say("pushed")]
        self.assertIsNone(self.stop(reviewed + two))

    def test_the_last_message_counts_when_the_transcript_lags(self):  # Fable r1 F2
        records = [typed("go"), tool("Bash", command="git commit -m a"), result()]
        self.assertEqual(self.stop(records)["decision"], "block")
        self.assertIsNone(self.stop(records, last=f"Done.\n{RESULT}"))

    def test_a_mention_or_an_empty_skip_is_no_result_line(self):  # Codex r1 F3
        for text in ("Example: self-review: 1 finding", "self-review: skipped", "see self-review: 2 findings",
                     "**self-review: skipped**", "self-review: skipped\n\nDone, pushed."):
            with self.subTest(text=text):
                out = self.stop([typed("go"), tool("Bash", command="git commit -m a"), result(), say(text)])
                self.assertEqual(out["decision"], "block")

    def test_work_after_the_last_result_line_blocks_and_is_named(self):
        out = self.stop([prompt("go"), tool("Bash", command="git commit -m a"), say(RESULT),
                         tool("Write", file_path="/r/docs/plans/b.md"), result(), say("ok")])
        self.assertEqual(out["decision"], "block")
        self.assertIn("/r/docs/plans/b.md", out["reason"])
        self.assertNotIn("a commit", out["reason"])

    def test_only_the_turn_since_the_owner_prompt_counts(self):
        records = [prompt("first"), tool("Bash", command="git commit -m a"), say("Done."),
                   prompt("now a question"), say("An answer.")]
        self.assertIsNone(self.stop(records))
        # Codex r1 F6, Fable r1 F3: an owner prompt by its fields, whatever its first character
        for text in ("[ВР1] what is left?", "<command-message>captain</command-message>",
                     '<pasted_content id="1">log</pasted_content> why?'):
            with self.subTest(text=text):
                self.assertIsNone(self.stop([typed("go"), tool("Bash", command="git commit -m a"),
                                             say("Done."), typed(text), say("answer")]))
        system = prompt("<task-notification>done</task-notification>", promptSource="system",
                        origin={"kind": "task-notification"})
        self.assertEqual(self.stop([typed("go"), tool("Bash", command="git commit -m a"), system,
                                    say("ok")])["decision"], "block")
        # a notification or a peer message is no owner prompt: the turn goes on
        records = [prompt("go"), tool("Bash", command="git commit -m a"),
                   prompt("<task-notification>done</task-notification>"),
                   prompt("[cc-peers] Reply from x"), say("ok")]
        self.assertEqual(self.stop(records)["decision"], "block")

    def test_reads_code_merges_and_subagents_need_nothing(self):
        for work in (tool("Read", file_path="/r/docs/plans/a.md"),
                     tool("Write", file_path="/r/src/main.py"),
                     tool("Bash", command="git -C /r commit --no-edit"),
                     tool("Bash", command="git log --grep commit"),
                     # Codex r1 F9: no commit is written
                     tool("Bash", command="echo git commit"), tool("Bash", command="git commit --dry-run"),
                     tool("Bash", command="git commit-graph write"),
                     # round 2: quoted text, and the forms that imply --dry-run
                     tool("Bash", command="echo 'git add . && git commit -m example'"),
                     tool("Bash", command="git commit --short"), tool("Bash", command="git commit --porcelain"),
                     tool("Bash", command="git commit --long"), tool("Bash", command="git commit -z"),
                     tool("Bash", command="# git commit -m x"),
                     tool("Bash", command="# git add -A && git commit -m x"),
                     tool("Bash", command='git commit -m "#12 fix" --dry-run'),
                     tool("Bash", command="git commit --null"),
                     tool("Write", file_path="/r/docs/plans/Done/old.md"),
                     # Fable r1 F5: TODO and the archive are no spec or plan
                     tool("Edit", file_path="/r/docs/plans/TODO.md"),
                     tool("Write", file_path="/r/docs/plans/done/todo-archive-5.md"),
                     {**tool("Bash", command="git commit -m a"), "isSidechain": True}):
            with self.subTest(work=work["message"]["content"][0]["input"]):
                self.assertIsNone(self.stop([prompt("go"), work, say("ok")]))

    def test_a_failed_call_counts_for_nothing(self):  # Codex r1 F8
        self.assertIsNone(self.stop([typed("go"), tool("Bash", call="c1", command="git commit -m a"),
                                     result("c1", error=True), say("nothing to commit")]))
        out = self.stop([typed("go"), tool("Bash", call="c1", command="git commit -m a"), result("c1", error=True),
                         tool("Bash", call="c2", command="git commit -m b"), result("c2"), say("ok")])
        self.assertEqual(out["decision"], "block")

    def test_a_missing_or_broken_transcript_is_silent(self):
        self.assertIsNone(run_hook("stop", {"transcript_path": "/no/such/file.jsonl"}))
        self.assertIsNone(run_hook("stop", {}))
        self.assertIsNone(self.stop([{"type": "assistant", "message": {"content": "plain"}}]))


class SubagentStopTest(unittest.TestCase):
    """Each writer subagent runs its self-review in its own context (SubagentStop)."""

    def subagent_stop(self, records: list[dict], active: bool = False, last: str = "") -> dict | None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "agent-a1.jsonl"
            side = [{**r, "isSidechain": True} for r in records]
            path.write_text("\n".join(json.dumps(r) for r in side) + "\n", encoding="utf-8")
            return run_hook("subagent-stop", {"hook_event_name": "SubagentStop", "agent_id": "a1",
                                              "agent_type": "general-purpose", "transcript_path": "/no/parent.jsonl",
                                              "agent_transcript_path": str(path), "stop_hook_active": active,
                                              "last_assistant_message": last})

    @staticmethod
    def handback(text: str) -> dict:
        return tool("SubagentHandback", call="h", message=text)

    def test_a_writer_that_commits_without_a_result_line_is_sent_back_once(self):
        work = [prompt("Task: fix the bug and commit"), tool("Edit", file_path="/r/src/a.py"), result(),
                tool("Bash", command="git commit -m fix"), result(), self.handback("Done, commit abc123.")]
        out = self.subagent_stop(work)
        self.assertEqual(out["decision"], "block")
        self.assertIn("utils:self-review", out["reason"])
        self.assertIsNone(self.subagent_stop(work, active=True))

    def test_the_result_line_in_the_handback_report_or_the_last_message_counts(self):
        base = [prompt("Task: fix and commit"), tool("Edit", file_path="/r/src/a.py"), result()]
        for tail, last in (([say(RESULT), tool("Bash", command="git commit -m a"), result(),
                             self.handback("Done.")], ""),
                           ([tool("Bash", command="git commit -m a"), result(),
                             self.handback(f"Done.\n{RESULT}")], ""),
                           ([tool("Write", file_path="/r/docs/plans/x.md"), result()], f"ok\n{RESULT}")):
            with self.subTest(tail=len(tail), last=bool(last)):
                self.assertIsNone(self.subagent_stop(base + tail, last=last))

    def test_a_writer_that_changed_code_without_a_commit_needs_a_review(self):  # astra r5 F1
        work = [prompt("Task: fix the bug"), tool("Edit", file_path="/r/src/a.py"), result(), self.handback("Done.")]
        self.assertEqual(self.subagent_stop(work)["decision"], "block")
        self.assertIsNone(self.subagent_stop(work[:-1] + [self.handback(f"Done.\n{RESULT}")]))

    def test_a_change_after_the_review_needs_a_new_one_before_the_commit(self):  # astra r5 F2
        work = [prompt("Task: fix and commit"), tool("Edit", file_path="/r/src/a.py"), result(), say(RESULT),
                tool("Edit", file_path="/r/src/a.py"), result(), tool("Bash", command="git commit -m a"), result(),
                self.handback("Done.")]
        self.assertEqual(self.subagent_stop(work)["decision"], "block")

    def test_the_result_at_the_end_of_report_item_2_counts(self):  # Fable r5 F1: captain's frame
        base = [prompt("Task: fix and commit"), tool("Edit", file_path="/r/src/a.py"), result(),
                tool("Bash", command="git commit -m a"), result()]
        for report in ("1. ok\n2. Done: commit 2e11ec1 on captain/w-x. self-review: 0 findings, 0 fixed, 0 rejected, 0 decisions.",
                       "- **self-review:** 0 findings, 0 fixed, 0 rejected, 0 decisions"):
            with self.subTest(report=report[:30]):
                self.assertIsNone(self.subagent_stop(base + [self.handback(report)]))

    def test_a_coordinator_message_starts_a_new_turn(self):  # Fable r5 F2
        follow_up = {"type": "user", "isMeta": True, "origin": {"kind": "coordinator"},
                     "message": {"role": "user", "content": "The coordinator sent a message: fix F1 and commit"}}
        work = [prompt("Task: fix and commit"), tool("Edit", file_path="/r/src/a.py"), result(),
                self.handback(f"Done.\n{RESULT}"), follow_up, tool("Edit", file_path="/r/src/a.py"), result(),
                tool("Bash", command="git commit -m fix"), result(), self.handback("Done.")]
        self.assertEqual(self.subagent_stop(work)["decision"], "block")

    def test_a_reader_or_a_no_files_report_needs_nothing(self):
        self.assertIsNone(self.subagent_stop([prompt("Task: review"), tool("Read", file_path="/r/a.py"), result(),
                                              self.handback("Verdict: approve")]))
        self.assertIsNone(self.subagent_stop([prompt("Task: tag"), tool("Bash", command="git commit -m a"), result(),
                                              self.handback("self-review: no files")]))

    def test_a_missing_agent_transcript_is_silent(self):
        self.assertIsNone(run_hook("subagent-stop", {"hook_event_name": "SubagentStop"}))


class HooksJsonTest(unittest.TestCase):
    def test_hooks_json_wires_the_three_events_to_the_script(self):
        hooks = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))["hooks"]
        post, stop, sub = hooks["PostToolUse"][0], hooks["Stop"][0], hooks["SubagentStop"][0]
        self.assertTrue(sub["hooks"][0]["command"].endswith("self_review_hooks.py\" subagent-stop"))
        self.assertEqual(post["matcher"], "Write|Edit")
        self.assertTrue(post["hooks"][0]["command"].endswith("self_review_hooks.py\" post-tool-use"))
        self.assertTrue(stop["hooks"][0]["command"].endswith("self_review_hooks.py\" stop"))
        self.assertIn("${CLAUDE_PLUGIN_ROOT}", stop["hooks"][0]["command"])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]] + sys.argv[1:])
