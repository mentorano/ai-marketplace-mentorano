# Merged branches and worktrees are cleaned up on time (2026-12-23)

This holds for everyone who works here with Claude Code, also without the owner's personal settings. Agent worktrees
fill the disk.

## Base and long-lived branches

<!-- Fill in for the repository: the base branch and the branches that are never deleted. -->
- The base is `<base>` (on `origin`). Merged means merged into `origin/<base>`.
- Never deleted: `<base>`, `<long-lived branches, e.g. master, main, cloudflare>`, the current checkout,
  `captain-run-*`, `captain-base-*`.

## When

- A worktree made for a test or a check: as soon as the check ends.
- Your branch and its worktree: right after the merge into `<base>` and the push.
- At the end of a captain run (its `cleanup-run.py`) and before a handoff.
- Other sessions' leftovers: at session start, or when `.claude/worktrees` holds more than about 10 worktrees.

## What

- Local branches in `git branch --merged origin/<base>`: `git branch -d` from the base checkout, never `-D`.
- Clean worktrees under `.claude/worktrees/` whose HEAD is in `origin/<base>` (or detached with the HEAD in a remote
  branch): `git worktree remove`, never `--force`; first the worktree, then its branch, then `git worktree prune`.
  <!-- If the repository has submodules, `git worktree remove` refuses: say here when `--force` is allowed. -->

## Never

- Unmerged or unpushed work; a worktree with changes.
- A worktree with untracked or ignored files other than rebuildable directories (`node_modules`, `.wrangler`,
  `dist`): `git worktree remove` deletes ignored files silently. Check with
  `git --no-optional-locks status --porcelain --ignored --untracked-files=all` (no-optional-locks leaves another
  session's index alone) and list the rest for the owner.
- A worktree a process works in (`command lsof -d cwd`).
- **Clean and merged is not unused:** a fresh writer worktree sits on the tip of the base and looks merged, so other
  sessions' items changed in the last 5 days are only listed. Older ones that are merged and clean are removed
  without asking.
- Locked worktrees (Supacode locks its own) and worktrees outside `.claude/worktrees` are only listed, with their
  size.
- In a captain run its R10 holds: other sessions' leftovers go to `queue.md`.

## Report

One line: `branches −N, worktrees −M, X GB freed` (`command du -sh .claude/worktrees` before and after), then each
item kept, with its reason.
