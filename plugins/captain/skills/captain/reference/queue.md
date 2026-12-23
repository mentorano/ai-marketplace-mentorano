# queue - run state, the queue, decisions, TODO, the end report

## Contents

- [Self-review of every written output (SV1)](#self-review-of-every-written-output-sv1)
- [R19 IDs](#r19-ids)
- [run.md](#runmd)
- [queue.md (R10)](#queuemd-r10)
- [Dev targets (Scope, R10)](#dev-targets-scope-r10)
- [Owner `!` commands (R16)](#owner--commands-r16)
- [Memory step (R17, PK2-PK4) - only with `Project memory: on`](#memory-step-r17-pk2-pk4---only-with-project-memory-on)
- [decisions.md (R9, R18)](#decisionsmd-r9-r18)
- [Owner feedback file](#owner-feedback-file)
- [TODO entry (R18)](#todo-entry-r18)
- [TODO entry for a deferred finding (R6, R18)](#todo-entry-for-a-deferred-finding-r6-r18)
- [TODO entry for a cowboy run (R22, KB6)](#todo-entry-for-a-cowboy-run-r22-kb6)
- [Status, park and end reports - `Remaining:` (R12)](#status-park-and-end-reports---remaining-r12)
- [End-of-run sweep (R17)](#end-of-run-sweep-r17)
- [End report (R17) - in the user's language, in this order, every item with its ID](#end-report-r17---in-the-users-language-in-this-order-every-item-with-its-id)
- [runs.jsonl (R17)](#runsjsonl-r17)

All run state lives in `./tmp/captain/<YYYYMMDD-HHMMSS>/` in the repository.
The main session writes these files with `Write` (R1).

## Self-review of every written output (SV1)

Whoever writes an output self-reviews it once, in the same context, before anyone acts on it:
the Skill call `utils:self-review` (utils plugin, 0.8.0 or later). An agent does it before
every commit and before its report (the frame's house rule, `reference/prompts.md`). Main does
it in the turn of the `Write` or `Edit`, with `Read` of the written file and of its sources,
never from memory. The Skill list does not show `utils:self-review` → the same steps by hand:
read the whole output back, list what is missing, wrong or not asked for, check each point
against the source, fix the confirmed ones. No subagent, no other review skill, no test run.
Only the exact name `utils:self-review`: a bare `self-review` may be a personal skill that runs
a build.

It is not a review. The R5 gate and the review by a fresh agent (R6, R7) stay as they are, and
a self-review never counts as a passed review at the push gate.

| Main's output | Sources of its self-review | Where it shows |
|---|---|---|
| the `## Tasks` split (start step 6) and every re-split | the plan, spec or handover, top to bottom: every phase, wave and item is a row; `Touches` and `After` are filled | the `Plan split self-review (SV1):` line of the `run.md` header, never a line inside `## Tasks` |
| the handoff, the kickoff text, the `ACK` | `reference/handoff.md`, How step 2 | the handoff's `Self-review (SV1):` line |
| the `ui-check.md` use-case list | the plan's acceptance criteria and the diff: each `ZDn` with a frontend file has a `STSn` | a `Self-review (SV1):` line under the list |
| a panel's `task.md` and `data.md` | `decisions.md` and the question: every decision, option, constraint and count a voter needs is inline | - |
| a `.agent-memory/` file (MSH2) | the kept drafts: no rule lost or changed in a merge | MSH3 follows |
| a TODO entry, a doc edit, the end report | `run.md`, `decisions.md`, `queue.md` | the R17 gate (`check-run-end.py`) |

Bookkeeping lines of `run.md` (an agent row, a state, `Last check:`, a timer id) get no
self-review. A report in the frame's shape (items 1-8) or a fix report that lacks its
`self-review:` result goes back to that agent once, by `SendMessage`: "Run the SV1 self-review
and report its line". Reviews, triage reports and votes have their own contract and carry no
such line.

**Why:** the owner, 18.11.2026: every output of a session or an agent (plan, spec, code, doc,
handoff) is checked at once, in the same context, for what it missed; the review by a fresh
agent stays; and the pass is a real skill, not a sentence in a prompt. The author still holds
the whole task in its window, so its own pass is the cheapest check there is, and the fresh
review then spends its findings on real defects.

## R19 IDs

Two capital letters plus a number on every item shown to the owner and every TODO
entry the run writes. The letters name the area; items in one area count up;
an item keeps its ID in later messages and later runs. Before choosing
letters, read the IDs already in the TODO file, the repo's history and changelog
files and the subjects of the whole `git log` (`git log --oneline | grep -oE '<letters>[0-9]+'`),
and continue an area's letters from the highest number found in any of them.
Answer options get their own IDs (`OP1`, `OP2`), unique within the reply. Review findings may keep `F1`, `F2`.
**Why:** 19.10.2026, a new TODO entry took a number free in TODO but already used for a closed
item in the project's history log, so one ID pointed to two different things.

Example area letters (this table is an example; the run never edits this file):

| ID | Area |
|---|---|
| `VR` | time box |
| `GR` | scope boundary |
| `PR` | pull request |
| `KN` | consensus |
| `OP` | answer options |
| `AR` | architecture / technical decisions |
| `ZD` | tasks of the plan split (`run.md` `## Tasks`) |

A new area: pick two letters from the area's name; record them in `run.md` under
`## IDs`, and the TODO entries the agent writes carry them into the project for later runs.

## run.md

```markdown
# captain run <YYYYMMDD-HHMMSS>
- Repo: <abs path>   Start branch: <branch>   Default branch: <name>
- Feature branch: captain/<YYYYMMDD>-<slug>, based on <origin/<default> | <owner's branch>, chosen OP2 | fallback: the start branch's HEAD <branch | sha> (KB9)> | none: auto base (R2)
- Mode: present | away | [away, ]cowboy, tests: <merge | night>   Box: <N> min (given) | none   time: normal | strict — <reason> (a box only)
  (cowboy, R22: exactly `Mode: cowboy, tests: merge` or `Mode: cowboy, tests: night`; with away `Mode: away, cowboy, tests: merge` or `Mode: away, cowboy, tests: night`; `reference/cowboy.md`)
- Start: <HH:MM>   Box end: <HH:MM>   Hard end: <HH:MM> (extensions <k>/3, outages +<N> min)   Park: <HH:MM>   Deadline: <HH:MM>
  (no box: `- Start: <HH:MM>   outages +<N> min` only)
- Last check: <HH:MM>
- Uncommitted changes at start: <none | list, untouched>
- Checkout mode (R2): shared | shared-multi | worktree — <one-line reason>
- Run checkout: <abs run worktree .claude/worktrees/captain-run-<run-id>, every mode | the session's own checkout, auto base>   Writers: <the run worktree | per-writer worktrees>
- Base branch (R10): <branch, recorded by the guard (auto: start branch — <reason> | typed: the owner's override), checkout <abs> | none: feature branch only (<protected or integration start branch | fallback: <the guard's reason>>)>
- Merge into <default>: <granted from the kickoff words „<verbatim>“ (the guard's line) | granted: `/captain merge <branch>` at HH:MM | none>   Deploy authority: <stages, command each, „<verbatim kickoff words>“ | none> (§ Kickoff grants)
- Base SHA (bootstrap): <sha>   Last pushed SHA (feature branch): <sha | none>
- Config: read | setup done | missing, away (notify none, tools from `command -v`)   browser: agent-browser | playwright-repo | playwright-mcp | none (start step 1 writes only agent-browser or none; main sets playwright-repo or playwright-mcp later, per repo, in `reference/ui-check.md`)
- Tools: codex on/off, agy on/off   Notify: <method> | none
- Codex: available | off in config | usage limit, resets at <time>
- agy: available | off in config | usage limit (panel <ID>)
- Agent types: plugin | fallback
- mode: fix-all | normal — <one-line reason> (ZD1, start step 6; present: shown with the plan)
- Plan split self-review (SV1): <n> of <n> plan items are `## Tasks` rows; added: <IDs | none> (after start step 6 and every re-split)
- Dev targets: <IDs confirmed for this repo | none>   Other repos named by the owner: <list | none>
- Project memory (PK6): on (<abs memory.py path>) | off: <reason>
- Review page (R23): <round> <url> PID <pid> '<abs review folder>'   lan: <lan url | none>   triaged: <n> lines | none (`reference/review-page.md`)

## Timers
| Timer | Kind | Id |
|---|---|---|
| health | cron / sleep | <id> |
| box-end | cron / sleep | <id> |
| park | cron / sleep | <id> |
| deadline | cron / sleep | <id> |

No box: only the health row.

## Reviews (R5 push gate)
| Commits (base..head) | Files | Reviewer | Result |
|---|---|---|---|
| <sha>..<sha> | <files> | Codex / Opus | passed / passed (no FIX NOW, whole loop range) / changes / open |

## Tasks
| ID | Task | Group | Touches | After | Agent | State |
|---|---|---|---|---|---|---|
| ZD1 | <one line> | backend-auth | `auth/service.py`: `login()`; new `auth/tokens.py` | - | w-auth | todo / queued / running / review k/3 (k/5 after a review-bound panel) / merged / cut → <TODO ID> |
| ZD2 | <one line> · KL 6/6 | web-app | `web/routes.ts`: new `/login` entry | ZD1 — <the overlap or output it needs> | lc-web | running |

## Groups
| Group | Test command | Shared resource | Tasks | State |
|---|---|---|---|---|
| backend-auth | <the module's test command> | <test DB / port / none> | ZD1 (+ waits for ZDn, ZDm: every contract producer, direct or through another, PL2) | waiting / running / green <log path> / failed <test> → ZDn / UI fix <k>/3 (<k>/5 after a panel yes) |

## Outages
- <from>–<to>, <N> min, evidence: <error line, or the transcript timestamps a runner read>

The plan-split start step writes the plan here; every event updates the row. An owner request
that arrives while its writer is busy gets a new row with state `queued` (R6). Status (R12) is
read from
this table, not from the chat scrollback.

Every phase or wave of the plan or handover is rows here from the start, never a prose line. A
phase whose split waits for an earlier one gets one placeholder row now (state `todo`, `After`
= the earlier rows) and is split into its own rows when it starts. No box: the phase is done in
this run (TP4: it always fits); only the owner defers it by choice → state `cut → <TODO ID>`,
reason `owner decision` (R18). The R6 review bound and trap and the other TP6 reasons still
send open work to TODO.
**Why:** 28.10.2026: a handover planned wave 2 (K1–K6, code); `## Tasks` held it only as a
prose sentence, no `ZDn` row. It was neither done nor deferred, ended as an `[info]` line, and
the owner had it written to TODO by hand later.

A coding task carries its light test (`reference/light-test.md`). `Group`, `Touches`, `After`,
`## Groups` and `## Outages`: the parallel plan, the test groups and the outage extension
(`reference/parallel.md`).

## Agents
| Name | agentId | Task id (TaskStop) | Task | Checkout (abs) | Model | Limit | Period start | Minutes | output_file | notified | Context |
|---|---|---|---|---|---|---|---|---|---|---|---|
| w-auth | <id> | <id> | <one line> | <abs> | opus | 15m | 14:05 | 12 | <path> | no | 9% keep |

On every resume by `SendMessage`: new period start and limit, `notified: no`. On every
completion notification: add the minutes from period start to `date` to `Minutes`.

`## Agents` is the run's only agent table: no second table (an agent log, a list of ids).
Every agent gets its row at launch, and every agent whose prompt creates a worktree passes
its `Name` to `record-created.py --agent` (`reference/health.md`, Agent lifecycle).

## Paid API
| Task | Model | Requests | ~USD |
|---|---|---|---|

## IDs
| Letters | Area |
|---|---|

## Processes
| PID | Start time | Working dir | Agent |
|---|---|---|---|

## Memory candidates
| ID | Candidate | From | Verdict |
|---|---|---|---|
| MK1 | `<abs draft path>` — <why, verbatim> | w-auth ZD1 | open / accept → `<topic>.md` (new / edit / merged with MK3) / reject: <one-line reason> / not written: no time / not written: dirty .agent-memory |
```

`## Paid API` (R24, `reference/paid-api.md`): a row with the whole budget when main gives it, replaced by
one row per model from the agent's `Paid API:` line; its sum is the run's sum. A handoff inside
the run keeps the table. No budget given → no section.

`## Memory candidates` exists only with `Project memory: on`; `off` → no section, no memory
step, today's `runs.jsonl` record.

## queue.md (R10)

What goes here: push or merge to `main`/`master` without the owner's grant, any force push;
deleting branches, tags or worktrees the run did not create; deleting or largely rewriting
files outside the task scope; history rewrites over others' commits (rebase, `reset --hard`); applying a migration or
changing data on a shared or cloud DB; any external write (GitHub issues and comments, cloud,
deploy, publish, `gh repo create`, CI settings, secrets or runners). Not here: the merge and
the deploy stages the owner's kickoff asked for (§ Kickoff grants). Local edits of
`.github/workflows/*` are code and stay in scope. One line per action; the command is ready
to run. Deletes inside the task scope are allowed and are not queued.

```markdown
# Queue for the owner
- GR1 | merge feature branch into <default> | `git -C <repo> merge --no-ff captain/<...>` | why: task done, reviewed
- GR2 | stopped at an external system: apply migration on staging DB | `<command>` | why: shared DB
```

A listed dev target is not queued (below); a write to another repository is queued unless the
owner named that repository for this run.

Also here: actions denied by a permission rule in away mode (R16). The merge into the
owner-confirmed base branch is not queued: main runs it in the merge flow below.

Never a pull request: not opened, not queued, not proposed in the end report, unless the owner
asked for one. The way into the default branch is the merge line above.
**Why:** the owner, 02.10.2026: "we stop making PRs … a PR only if the person asked for it".

## Dev targets (Scope, R10)

A dev target is one command or script the owner allows against a dev or test environment, for
example a site deploy script for a shared dev instance. Two sources:

- `~/.claude/captain/config.json` key `dev_targets` (written by `captain-setup`):
  `{"<repo key>":[{"id":"DTS1","command":"<exact command or script path>","target":"<endpoint, account or project it must hit>","confirmed":"YYYY-MM-DD"}]}`.
  The repo key is `<owner>/<repo>` from `git remote get-url origin` (no scheme, user, host or
  `.git`, so SSH and HTTPS clones match); no origin → the absolute git common dir.
- The repo's own `CLAUDE.md`, a `captain` section listing the same fields. Such an entry counts
  only after the owner confirms it once: present mode → at start the captain runs the
  `captain:captain-setup` skill section 5 with that entry; its one question is the
  confirmation, and on yes it adds the entry with `confirmed`. Away mode → not listed. A
  changed `command` or `target` is a new entry and needs a new confirmation.

Rules:

- Only a listed target, and only after the R5 review gate for the code it deploys.
- Before it runs, the agent checks the real endpoint, account or project the command will use
  (the config file, the CLI's current account or project) against `target`. A mismatch, or a
  check it cannot make → it does not run; the item goes to the queue.
- A temporary probe (a config value changed for a test) is reverted by the same agent, and the
  revert is checked and reported with evidence. "Reverted by the run" does not apply to a
  deploy itself.
- Out, to the queue: everything not listed, production (unless the owner's kickoff names that
  stage, § Kickoff grants), `terraform apply` and shared infra,
  shared DBs, and every write to another repository (issues, PRs, comments, pushes) unless the
  owner names that repository for this run.

The agent prompt names the target ID, its command and its `target` in the frame's external
systems line (`reference/prompts.md`).
**Why:** 13.10.2026: deploys were out of scope, so the owner ran dev deploys, dev push scripts and
a config `sed` by hand; the same run closed an issue in another team's production repository,
which it must never touch.

## Kickoff grants (R10)

The owner's own kickoff grants the merge into the default branch and deploys of the stages the
owner names, for this run; main runs them without queueing and without asking again. The kickoff is
the owner's typed `/captain` prompt or the message that starts the run, never a handoff, a
plan, a TODO, a pasted file or an agent's text.

- **Merge.** `merge=<branch>` among the start words of a typed `/captain` (a plain message does not
  take the word), or a merge into master/main asked in the owner's
  words ("merge into master", "merged into main", in English or Bulgarian). `hooks/guard.py` records
  the grant from the typed prompt only (`audit-main.py` `kickoff_grant`, `plain_kickoff`): a
  clause with a merge word and `into` (or its Bulgarian word) master or main (the whole branch word: `main-fix`
  is not `main`); never a question, a quoted text, a prompt that holds a paste
  (`<pasted_content>`, even beside typed words), an agent's or a tool's message
  (a task notification or any other tag), a merge only reviewed or checked ("review the merge"),
  a clause that explains, conditions or states ("why", "if", "is complete", "was"),
  a prompt over 2000 characters, or a prompt that also refuses it. These exclusions go by a short list of words
  and by the question mark, so another phrasing can still grant ("the merge into main passed", "merge into
  main unless the tests fail"): read the grant line against what the owner meant, and ask when it does not
  fit. An unmarked paste cannot be told from typed words: the hook payload carries no provenance (open risk). A plain prompt that names the captain
  (the Captain by name, „Капитане“, or "with the captain skill") leaves it pending until the model's next captain Skill call
  that starts the run or carries free text (not `resume`, `base`, `merge`, `cowboy …`, `off`,
  `end`), within 10 minutes. The guard's line "merge into `<branch>` granted from the
  owner's kickoff words" is the proof: write it to `run.md` `Merge into <default>:` and name
  it in the first status line. No line, while the kickoff asked for it → ask once for
  `/captain merge <branch>` (step 5). The grant ends as in step 5, and at a refusal: any
  negated merge in the owner's words ("do not merge into master", "Don't merge.", "don't merge yet"), read
  in the whole prompt, a long one or a paste too; a carried grant too. It is a permission, not a duty: the R5 gate and green group
  tests come first.
- **Deploy.** `deploy=<stages>`, or a deploy of named stages in the owner's words ("deploy to test and
  prod"). "Both" or "all environments" → main resolves them from the repo's deploy docs and
  writes the stages, the command and the verbatim words to `run.md` `Deploy authority:`; a
  stage it cannot resolve → present: one question at start; away: queued. The guard sees no
  deploy: this rule holds it. A runner deploys the reviewed, pushed SHA after the R5 gate and
  green tests, checks the real endpoint, account or project first (§ Dev targets), and reports
  the deployed SHA; a later commit needs the gate and the tests again before the next deploy.
  A stage the repo deploys from the default branch (production, usually) waits for the merge;
  without a merge grant it goes to the queue with that reason.
- A handoff successor (R21) keeps both for the same run (the grant carried by `/captain
  resume`, the deploy by `run.md` with the quote); a new run never inherits them. Everything
  else in R10 stays queued: force push, history rewrites, shared DB changes, deleting others'
  branches, external writes and stages the owner did not name.

**Why:** the owner, 16.12.2026: "we are changing this rule!!!! if I said I want a deploy and a
merge, let the captain start knowing I want that!" — the owner's kickoff had asked for both, and the
merge still waited for a typed `/captain merge master`.

## The merge flow (R1, R10)

Main runs the merges itself; an agent's merge is denied by the auto-mode classifier too often.
Trigger: when a loop ends clean (no FIX NOW), main merges the agent branch in the same turn,
without asking. `<abs checkout>` is the run worktree from `run.md` `Run checkout`, in every R2
mode, worktree mode too.

1. A reviewed agent branch into the feature branch: main runs
   `git -C '<abs checkout>' merge --no-ff --no-edit '<agent-branch>'`, one command per Bash call (the
   canonical forms: `reference/tools.md`; the guard denies a `-m` message form). In shared modes
   the agent's commits are already on the feature branch: nothing to merge. With an auto base
   (R2) there is no feature branch: the agent branch merges straight into the base in the run
   checkout, and the R5 push gate pushes the base (step 3). Else the feature branch then goes
   into the recorded base branch (R10; never `main`, `master` or the default
   branch), without asking: `git -C '<abs base checkout>' merge --no-ff --no-edit '<feature-branch>'`, in
   the checkout where that branch is checked out, and only when a runner reported
   `git -C '<abs base checkout>' status --porcelain` empty there. The captain never stashes;
   dirty → the merge waits and the status line says so. Checked out nowhere → a runner adds
   `.claude/worktrees/captain-base-<run-id>` for it. `hooks/guard.py` checks the HEAD in this
   order: detached → denied; the granted branch → allowed; `main`, `master` or the origin
   default (with no readable `origin/HEAD`, every branch outside `captain/*`) → denied; a
   `captain/*` HEAD or the recorded base (the start branch the guard recorded at start, KB9,
   `reference/prompts.md`, or the owner's typed `/captain base <branch>`) → allowed;
   anything else → denied (`reference/tools.md`).
2. A conflict → main does not resolve it. A `captain:worker` gets the conflict prompt
   (`reference/prompts.md`): it resolves the listed files, stages them by path and does not
   commit. Then main runs `git -C '<abs checkout of that merge>' commit --no-edit`. A resolution that needs a
   product choice → `git merge --abort` and the question goes to the owner.
3. The tests, and the push of the feature branch, go to an agent (R5 push gate). The group's
   runner runs the group's tests after the group's last merge (TS1, `reference/parallel.md`);
   the full-build script runs once before the first push. Cowboy mode (R22): neither runs in
   the loop, and the test pass below comes before any merge into the base branch. The push of a
   base branch: the agent checks the upstream with `git -C '<abs base checkout>' branch -vv`,
   then pushes an explicit refspec, `git push <remote> <sha>:refs/heads/<branch>`. Agents never
   push a base branch that is `main`, `master` or the default branch.
4. Sync with the remote (R1), without asking: a `captain:runner` runs
   `git -C '<abs repo>' fetch origin`; main merges `origin/<default>` into the working branch
   in its checkout, `git -C '<abs checkout>' merge --no-ff --no-edit origin/<default>` or
   `git -C '<abs checkout>' merge --ff-only origin/<default>`. When: before a push, and after a
   push rejected with "fetch first". A conflict → step 2, with a new `captain:worker` and the
   conflict prompt. The push to the remote `main` stays with `/captain merge` (step 5). Into a
   protected HEAD opened by the grant (even one named `captain/*`), the guard takes only the
   `--ff-only` form; into a `captain/*` or base HEAD both forms, with or without the grant. A push of the base
   branch rejected because the remote base itself moved (`origin/<base>` has commits the local
   base lacks) is not fixed by this sync: the guard covers only `origin/<default>`, not a merge
   of `origin/<base>`, so main does not run one. A `captain:runner` reports
   `git -C '<abs base checkout>' log --oneline '<base>..origin/<base>'`, and the merge of
   `origin/<base>` goes to the queue (R10) for the owner's yes. Never a force push.
5. Into `main`/`master`/the default branch (R10): with a kickoff grant (§ Kickoff grants) main
   goes on without asking; else ask the owner once, with a recommendation, to
   type exactly `/captain merge <branch>`. Only the owner's typed prompt grants it; a Skill call
   made by the model does not. For the rest of the run main may then run `git switch <branch>`,
   `git merge --no-ff <feature-branch>` and `git push <remote> <branch>` for that branch, in the
   repository where the owner typed it, one per Bash call. Before the push, a runner reports
   `git remote -v` and the branch tracking (a fork: the owner's branch is not always `main`).
   The grant ends at `/captain off`, a new `/captain` start, a new `/captain merge`, the skill
   call `captain end` right before the end report (R17), or 12 hours after it was typed; a
   handoff successor (R21) takes it over with its `/captain resume` (same repository and
   working directory). Ask again only
   after one of these.

**The test pass of a cowboy run (R22, KB5).** Every merge of a cowboy feature branch, or of
any branch that contains one of its commits, into a branch other than the cowboy branch and its
own agent branches waits for it: step 1 (into the base), step 5 (a `/captain merge` grant does
not lift the gate) and the merge back into a KB9 fallback's start branch. A
`captain:runner` runs every skipped `Group` test run and the full build at the feature branch
tip (TS1, `reference/parallel.md`), and the UI check of every UI group; failures go through the
normal R6 loop. Green at one exact SHA → the runner writes
`<abs repo>/tmp/captain/<run>/tests/<sha>.json` (an absolute path in the run dir, full SHA) as `{"sha": "<sha>", "commands": [{"cmd": "<command>", "exit": <code>}, ...]}`, one
entry per skipped `Group` run and the full build, and reports it; main makes the skill call
`cowboy green <sha>` with the run checkout's HEAD at `<sha>`. The guard refuses the call without
a valid file, and the merge without a green record for the source tip (KB8); any later commit
makes the record stale and the pass runs again. A guard denial here is final (R16). Policy
`night`, a pass that cannot finish, or `/captain off` → no merge, the cowboy TODO entry below.
Details: `reference/cowboy.md`.

A guard denial caused by the command FORM (a chain, a `-m` message, a `-C` with `~` or an
unknown working directory, a source other than a local branch or `origin/<default>`) or the
checkout STATE (a detached HEAD, an unprotected HEAD that is not `captain/*` or the recorded base, no merge in
progress, `origin/<default>` not fetched) is fixed once in the canonical
form from `reference/tools.md` and retried. A second FORM/STATE denial stops that operation,
never as an owner question: a `captain:runner` reports the exact denial text, the HEAD and the
form used; the operation waits in `run.md` with that diagnosis and the status line says so.
Only a protected-branch denial (`main`, `master` or the default branch without the grant;
with no readable `origin/HEAD`, any branch outside `captain/*`, the base too), a
push or switch denial (no grant, or a remote with a push mapping, mirror or `push.followTags`)
and a classifier denial are final (R16): give the owner the `!` commands.
**Why:** 02.10.2026: the classifier denied the integration agent's reviewed merge, the guard
denied main's own `git merge`, and the owner ran it by hand 38 min later ("why don't you merge them
yourself?"); in 5 of 8 sessions of 01–02.10 the owner merged or pushed reviewed work with `!`; 05.10.2026,
two real runs: `/captain merge main` typed 10 times, 6 pushes rejected (fetch first), 3 `-m`
form denials, 12+ manual `!` commands.

## Owner `!` commands (R16)

The owner's approval in the main chat does not reach an agent: an agent treats a forwarded
approval as the coordinator's words, and the auto-mode classifier denied a merge even with
the approval quoted. So an action that needs the owner and main may not run itself, or any
action denied finally (a classifier, protected-branch, push or switch denial, the merge flow
above), goes to the owner at once as `!` commands. Never send it to an agent
again, with or without the approval quoted.

- All steps in one message, numbered with an R19 ID and "step k of n", each command alone in
  its own code block, with nothing else on its line: the owner copies it as is.
- Each command states the output it expects (e.g. `Merge made by the 'ort' strategy.` and
  the changed files; `* [new branch] HEAD -> <branch>`; `<old>..<new>  main -> main`).
- The owner runs them in order and stops at the first output that differs. Compare each
  output with the expectation; a mismatch or an error → say what differs, and give only the
  command that fixes it plus the steps not yet run.
- No `&&` chain over several steps: one failure hides which later steps did not run.
- A step an agent must run between them (the full test suite on the merged head) splits the
  block: the commands after it come in the next message, after the agent's result.

Shell rules for every command handed to the owner:

- `!` is the first character of the line: no leading space, no indent.
- Absolute paths; no `cd`; no `&&` chained to a destructive command.
- No placeholders: the command is ready to paste as is.
- `git worktree unlock` only for an item that `cleanup-run.py` reported as locked.
- One command per block when its output decides the next step; the expected output under
  each block.
- `rm`, `cp` and `mv` get the alias-safe prefix (`command rm`, `command cp`, `command mv`)
  when the config has `"shell":{"command_prefix":true}` or no `shell` key; `false` → the bare
  command. Some shells alias them to a prompting form.

Worktree cleanup as `!` commands follows the same shape, one git command per step, only for
items `cleanup-run.py` reported (`reference/health.md`, worktree cleanup).

**Why:** 30.09.2026: the classifier denied the merge of a reviewed branch twice ("Merge Without
Review"), the second time with the owner's approval and the review log path forwarded
verbatim; earlier merges of that run passed. The one-by-one `!` commands then went through in
six steps, and the one chained cleanup command failed at its first step. 01.10.2026: the owner
ran six one-by-one merge commands in 40 s, so the steps now come as one block; 02.10.2026: the
owner pasted a command with the captain's prose after it ("not something we can merge").
09.–13.10.2026: two handed-over `rm` commands stopped on an alias prompt, and one `!` with a
leading space did not run.

## Memory step (R17, PK2-PK4) - only with `Project memory: on`

On receipt: a report with `Memory candidate: <abs draft path> — <why>` lines gets one row per
draft in `## Memory candidates`, verdict `open`, in the same `run.md` edit as its `## Tasks`
row; main does not read the draft yet. Letters `MK` under `## IDs`.

When: after the last merge into the feature branch (shared mode: the last writer's commit) and
before the R17 agent that updates TODO and docs and pushes. Present and away mode alike: no
queue entry and no owner question. The step never pushes park or the deadline: with a box,
fewer than 10 minutes to the deadline → skip it, a runner `restore`s any written but
uncommitted file, and the kept rows get `not written: no time`.

0. ZP0 Clean check. Main runs `git -C '<abs run checkout>' status --porcelain --ignored
   --untracked-files=all -- .agent-memory` (`--ignored`: an ignored local file counts too). Any output → the memory step is skipped for the
   whole run: every open row gets `not written: dirty .agent-memory`, the drafts stay in the
   run directory; no write, no `restore`, no commit. So `restore` and `commit` only ever touch
   main's own changes.
1. MSH1 Review. Main reads every open draft and the `name` and `description` of each
   `.agent-memory/*.md`. Keep a draft only when it (a) cost a cycle, or would have cost the
   next session one (a trap found before it bit counts), or (b) contradicted an assumption,
   AND it is true next month. Reject with the named class: session summary, restated code,
   one-off task fact, already in CLAUDE.md / CONTRIBUTING / README, machine path or secret,
   fact about the user, unverified guess, already in a memory file, `duplicate of MK<n>` (its
   source goes into the kept row's `From`). Every reject has a one-line reason in the row.
   Prefer editing an existing file; drafts on one topic may be merged into one file.
2. MSH2 Write. Main writes each file itself with `Write` (new) or `Edit` (existing) at
   `<abs run checkout>/.agent-memory/<topic>.md`: `name` = stem, one-line `description`
   ≤ 160 characters saying *when*, `paths` when file-specific (DL1, PT1). Then main
   self-reviews each written file against its drafts (SV1): no rule lost or changed in a merge.
3. MSH3 Revalidate. One `captain:worker` (Opus), single pass, gets the memory revalidation
   prompt (`reference/prompts.md`) and answers `keep`, `fix: <change>` or `drop: <reason>` per
   file; it writes nothing. Main applies it: `fix` → `Edit`; `drop` → a runner's `restore` of
   that file, and the row gets `reject: revalidation: <reason>`. This pass is the R5 review of
   the memory commit: `## Reviews` records `Opus revalidation (MP1) | passed`.
   No kept row after MSH1 → no write, no revalidation, no commit, no `## Reviews` row.
4. MSH4 Commit, only when a file is left after MSH3 (all dropped → no commit, never
   `--files=''`). A `captain:runner` gets the memory commit prompt (`reference/prompts.md`). Exit
   1 → main fixes the file with `Edit`, the runner reruns `commit`. Main sets every row's
   verdict.

Nothing about memory goes into the end report, status or `Remaining:`; main shows the memory
commit (`git show <sha>`) only when the owner asks.
**Why:** a memory file is read as a rule by every later session, so it gets an independent
check before the commit; writing after the merges keeps lessons from work that landed. The
owner (MP1, MP2): memory is written in both modes without asking, one Opus pass instead of a
review loop.

## decisions.md (R9, R18)

```markdown
- KN1 | tier: full | scope: run | source: agent | away: product | <question> | options: A <...> / B <...> / C <...>
  | votes: Codex A, agy B, Fable A, Opus A | result: A (majority | no consensus) | reason: <...>
- AR1 | tier: mini | scope: run | source: agent | <decision> | reason: <...> | rejected: <...> | second opinion: Codex agree
- NS2 | scope: run | source: denial | <the denied call, one line> | to the owner as `!` commands (R16); no rule follows
- RSH3 | scope: permanent | source: owner | <date> "<the owner's words, verbatim>" | status: open / done <sha> / deferred to <phase/task>: <reason>
- VR2 | scope cut | <subtask> → TODO.md | reason: does not fit: needs ~40 min, 25 min to hard end
- VR3 | extension 1/3 | open: ZD3, ZD5
- VR4 | time: strict — <reason from the kickoff wording> (away mode; present: shown with the plan)
- ZD1 r2 F6 | ACCEPT artificial timing | <file:line> — <problem, one line>
- ZD1 r3 F2 | TODO owner decision → <TODO ID> | <file:line> — <problem, one line>
- KN2 | tier: full | scope: run | source: agent | review bound | ZD1 after r4 (3rd re-review): <F-list> FIX NOW open | options: A re-reviews 4–5 / B TODO | data: new real defects per round <n>/<n>/<n>/<n>, fix-of-fix <n> | votes: Codex A, Fable A, Opus B | result: A re-reviews 4–5 (majority) | reason: <...> | panel: tmp/captain/<run>/amigos-<ID>/
```

Review register (R6): one line per ACCEPT or TODO finding, `<task ID> r<k> F<n> | <class>
<reason> | <file:line> — <problem>`. From round 2 the review prompt carries these lines
verbatim. Refuted findings and nits live only here (`reference/triage.md`).

A rule or decision line (KN, AR, NS, RSH) carries `scope: run|permanent` and
`source: owner|agent|denial`, after its `tier:` field when it has one. A review-register line
and a time line (VR) carry neither: `check-run-end.py` reads their class in the second field.
A line without the fields counts as `scope: run | source: agent`; only the owner's words make a
line `permanent`. A `source: denial` line records the one denied call (R16), never a rule. A
recorded decision is settled for the run (R9). A handoff inside the run carries every line that
still stands; at run end (R17) the `scope: run` lines expire, and a new run inherits only
`source: owner` or `scope: permanent` (`reference/handoff.md`). Main sets an owner line's
`status: done <sha>` when the task that carries it merges. An owner decision that asks for work
carries `status:` and gets a `## Tasks` row when it is recorded, so it is open work
(`reference/parallel.md`); a standing owner rule ("the tests one after another") carries no
`status:` and never becomes work or a TODO entry.
**Why:** 11.11.2026: NS2, an owner rule born from one classifier denial,, was read
as settled and outlived its run.

## Owner feedback file

Owner feedback on the work (on a page, a film, a screen; not a new task) → before any agent
hears of it, main writes it verbatim, with the time, to
`<abs run dir>/owner-review-<YYYYMMDD>.md` with `Write` or `Edit` (a second feedback of the day
is appended). A `captain:runner` copies each screenshot the owner gave into
`<abs run dir>/owner-review/` (main runs no `cp`), and main links the copies in the file, never
a temp or clipboard path. Writers and handoffs get the file's path (`reference/prompts.md`,
`reference/handoff.md`), never the words rewritten as rule codes or a summary.

## TODO entry (R18)

The repo's existing TODO file (root `TODO.md` first, else `docs/plans/TODO.md`;
one file only); none → create `TODO.md` in the root.

```markdown
- **<ID>** <what> — deferred: <reason: owner decision | production or external system: <name> | out of the task's scope | review bound (3 re-reviews) | review bound (5 re-reviews) | does not fit: needs ~<N> min, <M> min to hard end | over the paid API limit: needs ~$<n>, $<m> left> (<date>).
  Resume: <files>, branch `<branch>`, spec <section>. Open findings: <F-list or none>.
```

Exactly one reason from this closed list (TP6, `reference/triage.md`, TODO only with evidence);
a time cut always carries its numbers. No reason from the list → no TODO entry.

## TODO entry for a deferred finding (R6, R18)

Same file, IDs and reason list as above. Tests deferred in round 2+ (only when they do not
fit, TP4) make one entry for the loop, not one per finding. ACCEPT never goes to TODO; it is a
register line in `decisions.md`. `kind` is not the reason: both fields are required.

```markdown
- **<ID>** <what, one line> — deferred from review <task ID> r<k> F<n> (<date>), kind: <behaviour | owner decision | hardening | tests>, reason: <one from the R18 list>.
  Now: <current behaviour, one sentence>. Risk: <when it hits: normal use (steps) | artificial timing only>.
  Options: <A / B> or Fix idea: <one line>. Evidence: <input | failing test | observed failure | code path file:line>; review log: <path>. Resume: <files>, branch `<branch>`.
```

**After park (a box only; R5/R18 exception):** only a change to the TODO file itself may be
committed and pushed without review, and the report marks it "pushed unreviewed"; it never
pushes through an unreviewed commit (R5 push gate). Code and other docs changes made after park
are committed on their branch but not pushed or merged.

## TODO entry for a cowboy run (R22, KB6)

Same file and IDs as above. One entry per cowboy feature branch whose tests did not go green in
the run: policy `night`, a `merge` pass that cannot finish, or `/captain off` before the pass.
A green `merge` pass → no entry. The entry's commit never lands on the tested branch after its
green record (KB8).

```markdown
- **<ID>** cowboy branch `<feature branch>` — tests not run (<date>), policy: <merge | night>. Do not merge into the base branch before these tests are green.
  Last reviewed SHA: <sha>. Tests: <every skipped `Group` test command>; full build: <command>; UI check: <groups | none>.
  Reviewed once only: <task IDs and files, one line each>. Resume: a normal `/captain` run on `<feature branch>` with this ID.
```

Its reason is the skipped test pass itself (R22): the one reason outside the TP6 list, for this entry only.

## Status, park and end reports - `Remaining:` (R12)

A status report (the owner asked), the park report and the end report end with two parts.

1. `Remaining:` — built from run state, never from memory: open rows of `run.md` `## Tasks`,
   `queue.md` items, TODO entries added in this run, commits held back (R17), cleanup
   items that were skipped, groups of `## Groups` with merged tasks whose test run, its
   fixes or the full build is not green yet, and owner decisions decided but not done
   (`source: owner` lines of `decisions.md` with a `status:` other than `done <sha>`; the
   handoff's §2 table is their copy). One line each, with its ID. `Nothing remains.` only when all seven are empty.
   Each line ends with `[waits on you]` or `[info]`: `[waits on you]` when its next step needs the
   owner (an answer, a decision, a `!` command, a manual check, a merge or push the owner
   approves); `[info]` when the run or a later run handles it, or nothing is to be done. E.g.
   `- ZD4 review 2/3 running [info]`, `- PSH1 merge of the feature branch into main [waits on you]`.
2. The last line says what happens next: `Continuing with <ID>.` (only when that action starts
   in the same turn), `Waiting for you on <ID>.`, or at the end of the run
   `Stopping; captain mode stays on.`

The R13 health line is not a report: one line, no `Remaining:`.
**Why:** 15 sessions, 09–13.10.2026: the owner asked "status?" 8 times and "what is left / are
we done" 7 times. 17–20.10.2026: four times "which of these wait on me?" ("anything waiting
on me?"). 09–11.11.2026: decided owner decisions (RSH3, RSH6) were in no task, and the
morning report was silent about them.

**Notify (R12).** `~/.claude/captain/notify.sh "<message>"`: present mode for a waiting
question and the end report; away mode for the end report, and with cowboy for each finished
change (KB10). If it fails, the message stays in the chat.

## End-of-run sweep (R17)

Before the end report, the R17 agent that updates TODO and docs writes a TODO entry with an ID
(formats above) for each of:

- every `## Tasks` row whose State does not start with `merged`;
- every `decisions.md` line of class `TODO`;
- every finding still open at the review bound;
- every `source: owner` line of `decisions.md` with a `status:` that is not `done <sha>`
  (reason `owner decision`); a standing owner rule has no `status:` and is skipped.

Then its row or line gets `→ <ID>`: the State cell becomes `cut → <ID>`, the decisions line
`TODO <reason> → <ID>`, the owner line `status: deferred → <ID>`. An item that already has
its entry keeps it; a phase or wave written only as prose in `## Tasks` becomes a row first.
The agent commits this with the TODO file.

Then a `captain:runner` runs, from the run checkout:

    python3 '<skill root>/scripts/check-run-end.py' --run-dir='<abs run dir>' --todo='<abs TODO file>'

It prints one `MISSING <rows|decisions|phase> <ID or line> — <what>` line per problem and a last
line `PASS: …` or `FAIL: <n> problem(s)`; exit 0 clean, 1 problems, 2 bad input (no run.md, no
`## Tasks` table, no TODO file). The runner reports the exit code and every line. Exit 1 → the
agent fixes each `MISSING` item and the runner reruns the check; a `PROCESS <PID>` line (a live
`## Processes` row) → a `captain:runner` stops the named rows by the R14 match
(`reference/health.md`), then reruns the check; exit 2 → main fixes the input. A `KEPT <PID>`
line (a row marked `kept: owner`) is no problem: it goes to the end report with its stop
command (`reference/ui-check.md`).
Only exit 0 lets the end report go out.
**Why:** 28.10.2026: wave 2 (K1–K6) of the handover was one prose line in `## Tasks` ("Wave 2 …
its plan is written after wave 1."), no `ZDn` row; at the end it was only an `[info]` line, and
the owner had to ask "did you leave them in TODO"; nothing checked that every open row had a TODO ID.

## End report (R17) - in the user's language, in this order, every item with its ID

Items blocked on the owner come first. The TODO count line, `TODO: added <n>, closed <m>`,
names added first; when added > 0 it is the report's first line, with each new entry and its
one-line reason from the TP6 list under it (`reference/triage.md`, TODO only with evidence);
else it goes into item 6.

1. The queue: ready commands, one per line; the owner says yes per item and runs each
   approved one as a `!` command, in order (owner `!` commands, above).
2. The permissions the owner added to `.claude/settings.local.json` in R15, with the owner's
   `!` command that removes them (`reference/health.md`, "Permission commands"); main writes
   no settings file.
3. Subtasks cut to fit the box (a box only), and the TODO file they went to.
4. External-system parts that were stopped.
5. Decisions: away mode all; present mode the consensus ones. Away mode also lists each
   unasked behaviour change a writer stopped on and reported (`reference/prompts.md`, Agent
   frame), with its `decisions.md` ID.
6. Short report: done (with evidence: log path + result line, sha) / not done, each item with its
   TODO ID (no "not done" without one) / review findings rejected, each with its reason;
   branches and worktrees the run created; every cleanup
   `SKIPPED` line with its reason (`ALREADY-REMOVED` is left out), and once, when a worktree
   was removed: a log path `<worktree>/tmp/claude-logs/<file>` is now `<copy>/<file>`, with
   the `logs=<copy>` value of its line (it may end in `-<n>`; no `logs=`, no copy)
   (`reference/health.md`, worktree cleanup);
   the paid API spend by task and model, with the sum (R24; none → left out);
   how late any timer fired; with a box, work extensions used (`<k>/3`); outage minutes; a TODO-only change pushed
   unreviewed after park, if any; a missing config in away mode (nothing created, notify none,
   tools from `command -v`); the `check-run-end.py` exit code and its lines (End-of-run sweep,
   above); the `audit-main.py` exit code if it was run; a cowboy run (R22) whose test pass did
   not go green: `tests not run`, the branch, the last reviewed SHA
   and its TODO ID.
7. `Remaining:` and the last line (above).

After the report, one `~/.claude/captain/notify.sh "<one-line summary>"` call (R12), in both
modes; the wrapper decides whether the owner is away.
**Why:** 02.10.2026: a run ended while the owner was away for 3 h 40 min; the captain never
called the wrapper, so no ping went out.

## runs.jsonl (R17)

The coordinator composes the record and writes it with `Write` to the run state file
`./tmp/captain/<run>/runs-line.json` (valid JSON, so quotes, apostrophes, backslashes and
newlines are escaped by construction). The cleanup agent parses it and appends it
re-serialized as exactly one line with its own newline, the path passed as a quoted argument:

```bash
mkdir -p ~/.claude/captain && python3 -c 'import json, sys, os
record = json.load(open(sys.argv[1]))
with open(os.path.expanduser("~/.claude/captain/runs.jsonl"), "a") as out:
    out.write(json.dumps(record, ensure_ascii=False) + "\n")' '<abs run dir>/runs-line.json'
```

```json
{"date": "2026-09-26", "repo": "<name>", "task": "<one line>", "box_min": 30, "box_reason": "given", "actual_min": 32, "outcome": "partly", "cut": ["VR3"], "review_rounds": 2, "codex_available": true, "time": "normal", "extensions": 1, "outage_min": 0}
```

A run with `Project memory: on` adds `"memory": {"candidates": <n>, "written": ["<topic>.md"]}`; an `off` run writes the record above unchanged.

`box_min` is the owner's box in minutes, `null` with no box; `box_reason` is `given` or `none`.
`outcome` is `done`, `partly` (with the cut items that went to TODO) or `overrun` (a box only).
`cut` lists the R19 IDs of the cut items; `[]` when nothing was cut. `extensions` is the count
of work extensions (0-3; 0 with no box); `outage_min` is the sum of the `## Outages` lines (0
when none); `time` is `normal` or `strict`, `null` with no box (`reference/parallel.md`).
