---
paths:
  # Put the repository's code directories here: source, tests, infrastructure, scripts.
  - "src/**"
  - "tests/**"
---

# Clean code last, not first (2026-12-03)

This holds for everyone who writes code here with Claude Code, also without the owner's personal settings.

## The order

1. Write the code until the asked work is done: spec, red tests, code, tests pass (the repository's test command,
   with a log in `./tmp/claude-logs/` with a timestamp).
2. Self-review (`utils:self-review`, or the same steps by hand) and a Codex review of the code; fix the confirmed
   findings; tests pass.
3. **Only then** run the skills `clean-code:clean-code`, `clean-code:architecture-fundamentals` and
   `clean-code:clean-code-logging` (all three, every time) and clean the changed code by their rules, without
   changing behaviour. Check the change's log lines (the repository's logger, `console.*`) against
   `clean-code-logging`; with no log lines in the change, the logging pass says so in one line. For a language
   `measure.py` does not measure, apply the rules by hand and say so in the report.
4. Run the tests again, then the repository's build.
5. **Self-review and Codex review again**, now of the cleanup.

Repeat this after every larger change and for the final change before a deploy or a push.

## Why

The rules of the three skills are large and fill the context. Loaded at the start, they get in the way of the work
on the feature. First working and reviewed code, then the cleanup, then a review of the cleanup.

## Do not

- Do not load the three skills at the start of a task.
- The cleanup adds no feature and changes no behaviour; a bug found during it is fixed separately, with a red test.
- The repository's `CLAUDE.md` outranks these skills: where they disagree, `CLAUDE.md` holds.

## Comments

- No IDs in comments (tasks, decisions, review findings: `TD97`, `PF1`, `Codex F3`), no name of who asked or
  decided, no dates. The history lives in the commits, the specs and `docs/`.
- A comment that restates the code is deleted. Only a non-obvious why, a warning or a surprising consequence stays,
  as a rule on one line.
- Test-case codes in test names stay when the repository's docs find the tests by them.
