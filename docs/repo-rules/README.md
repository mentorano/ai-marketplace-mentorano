# Repository rule templates

Rules that every repository needs in `.claude/rules/`, so they hold for everyone who works there with Claude Code,
also without the owner's personal settings. Each template is in English; the copy in a repository is filled in for
that repository and written in the language of its own docs.

| Template | What it asks | Fill in |
|---|---|---|
| [clean-code-last.md](clean-code-last.md) | the clean-code skills run after the code works and is reviewed, not before | the `paths` globs of the code directories, the test and build commands |
| [branch-cleanup.md](branch-cleanup.md) | merged branches and agent worktrees are removed on time, safely | the base branch, the long-lived branches, the rebuildable directories, submodules |
| [todo-only-open.md](todo-only-open.md) | the TODO file holds only open items; closed ones go to archive files | the `paths` globs, the path of the TODO file and of its archive directory |

## Why a copy in the repository

A rule in your own `~/.claude/CLAUDE.md` holds only on your laptop. A colleague who opens the same repository does
not have it, and their agent works by other rules. Claude Code loads every `.md` file under `<repo>/.claude/rules/`
by itself, subdirectories too, so a rule committed there holds for everyone who clones the repository.

- A rule without `paths` frontmatter loads when the session starts.
- A rule with `paths` (such as `clean-code-last.md` and `todo-only-open.md`) loads only when the session reads or edits a file that matches
  one of its globs. A session that touches none of them does not carry it.
- Copy the file, do not symlink it. A symlink that points outside the repository is an external import: it does not
  load until each person approves external imports, and a colleague's clone has no marketplace at that path anyway.

## What a rule needs

- `clean-code-last.md` names the `clean-code` plugin (its three skills) and `utils:self-review` from the `utils`
  plugin. Everyone who works in the repository installs both from this marketplace. Without them the rule still
  says what to do, but the agent does the steps by hand.
- `clean-code-last.md` also asks for a Codex review. Where the team has no Codex CLI, write in the copy which review
  takes its place (for example a review by a fresh agent).
- `branch-cleanup.md` mentions the captain's run branches and Supacode's locked worktrees. Those lines are harmless
  where neither is used; keep them, so the rule stays right when someone starts using them.

## How to bring the rules into a repository

1. **Get the current templates.** The marketplace must be added in Claude Code (see Install in the root
   README). Run `/plugin marketplace update`, then find the templates in its clone:

   ```bash
   jq -r '.[].installLocation' ~/.claude/plugins/known_marketplaces.json |
     while IFS= read -r d; do [ -d "$d/docs/repo-rules" ] && echo "$d/docs/repo-rules"; done
   ```

   It prints one directory per marketplace that carries the templates. Take the one you install the plugins from
   and keep it in a variable for the steps below, in the same shell. Replace the example path with the printed one:

   ```bash
   T="$HOME/.claude/plugins/marketplaces/example-marketplace/docs/repo-rules"
   ```
2. **Look at what the repository already has.** List `.claude/rules/`. A rule of the same name, or one that says the
   same thing under another name, is merged by hand: keep the repository's own decisions, add what the template
   adds, and never overwrite it with a copy. Read the repository's `CLAUDE.md` and its other rules too. Where one
   of them disagrees with a template, settle it before you commit: change the copy, or the other file, so that
   only one instruction is left. Claude Code does not rank two loaded instructions that contradict each other.
3. **Work on a clean branch.** Do not add rules to someone else's branch or to a checkout with their unfinished
   work. Start from the base branch, as the repository's own rules ask.
4. **Copy.** From the repository root:

   ```bash
   mkdir -p .claude/rules
   cp -n "$T/clean-code-last.md" .claude/rules/
   ```

   One `cp` per template you take. `-n` never overwrites: when the file is already there, nothing is copied, and
   step 2 applies. Skip a template the repository does not need (a repository with no TODO file does not need
   `todo-only-open.md`).
5. **Fill in each `<…>` value and each `<!-- … -->` place**, then delete the HTML comments. A placeholder that is
   part of a name format stays, such as `<N>` and `<topic>` in the archive file name of `todo-only-open.md`:
   - `clean-code-last.md`: the `paths` list holds the repository's code directories (source, tests,
     infrastructure, scripts), for example `"backend/**"`, `"frontend/src/**"`, `"scripts/**"`. Name the real test
     and build commands where the template says "the repository's test command" and "build", and the logger the
     code uses.
   - `branch-cleanup.md`: the base branch (`master`, `main` …) and every branch that must never be deleted, such as
     a deploy branch. Add the repository's own rebuildable directories (`.venv`, `build`, `.next` …) to the list
     that a worktree may hold. Say whether `--force` is ever allowed (only with submodules).
   - `todo-only-open.md`: the path of the TODO file and of its archive directory, if they are not
     `docs/plans/TODO.md` and `docs/plans/done/`, in the text and in the `paths` list.
6. **Write the copy in the language of the repository's docs.** A Bulgarian repository gets a Bulgarian copy, and
   the copy of `todo-only-open.md` names the archive section of the TODO file in Bulgarian too. Commands, paths,
   branch names and skill names stay exactly as they are. Keep the date in the title: it says which version of the
   rule the copy is.
7. **Check that nothing is left to fill in:**

   ```bash
   grep -nE '<[a-z][^>]*>|<!--' .claude/rules/*.md
   ```

   It prints nothing when every value is filled in. A name-format placeholder that stays (step 5) is still printed;
   read each hit.
8. **Check that Claude Code loads it.** Open a new session in the repository and run `/context all`: the rules
   without `paths` are in the "Memory files" list. To see `clean-code-last.md` load, ask the session to open a
   file in one of its `paths`, then run `/context all` again. `/memory` lists the memory files and opens them. A
   frontmatter that does not parse is ignored silently and the rule loads as if it had no `paths`; `claude --debug`
   shows the error.
9. **Commit only the rules**, as their own commit, for example `docs: repo rules for clean code, branch cleanup and
   the TODO file`, and push the way the repository pushes. Tell the team: the rules hold for them from their next
   session.

To let Claude do it, ask in the repository: "Copy the repo rule templates from the marketplace's
`docs/repo-rules/` into `.claude/rules/` as their README says: fill them in for this repository, write them in the
language of its docs, check them and commit only them."

## Keeping the copies current

A template changes when the rule behind it changes; its title date moves with it. To bring a copy up to date,
compare it with the template after `/plugin marketplace update`, for example
`diff "$T/branch-cleanup.md" .claude/rules/branch-cleanup.md`, port the
changed sentences by hand into the filled-in copy, and update the date in its title. Do not copy the template over
it: that throws away what was filled in.
