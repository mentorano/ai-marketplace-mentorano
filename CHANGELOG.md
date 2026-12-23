# Changelog

What changed in each plugin, newest version first. The root
[`README.md`](README.md) says what each skill is for and how to start it; this
file keeps the history.

## 3amigos

### 0.11.1

The table "Choosing the panel" is checked again after Claude Opus 5.6: the two technical rows and a note on where Opus
is not first. The panels themselves do not change.

### 0.10.0

The Gemini fallback through Vertex AI sends cost labels with every request, so Cloud Billing can split the
spend: `app` (the git repository the panel runs in), `feature` (`3amigos`), `env` (`dev`) and `user`
(the login name on the computer). The key fallback sends none, the Gemini API has no labels.

### 0.9.1

The setup counts a Gemini model as available through `agy` only when its id also has the configured
effort, as the panel does. The plugin description names the setup skill.

### 0.9.0

The second Gemini model is `gemini-4-argon` again, not `gemini-4-carbon`: Argon is on all three
paths (`agy`, Vertex, the key, where Google routes it to Carbon), so a machine with `agy` only
keeps its Gemini vote. The defaults are now `setup_defaults: 0.9.0`. Fixes from a review of the
panel runs of 12.–16.12.2026: `tally.py` refuses a stdout redirected into its own `tally.json`
(the shell wrote the summary over the file), and `SKILL.md` describes both outputs of
`tally.py`; the Gemini status line has the note `agy unavailable` when `agy`'s model list fails
or it is not logged in, and `gemini.log` names "Eligibility check failed" for the model list
too; a REST hop that ends `bad-json` or breaks the contract keeps its decoded answer text and
`finishReason` in `gemini-<model>.raw.json`, with the credential cut out, and logs a documented
`finishReason` (any other value as `unknown`). The REST fallback moved to `gemini_rest.py`.

### 0.8.0

Each voter's model and effort come from the config: `codex.model`, `codex.effort`,
`opus.effort`, `fable.effort` (the `effort` of the Agent call, the Fable stand-ins included) and,
as before, `gemini.model`, `gemini.model_fallback`, `gemini.effort`. New defaults: Codex
`gpt-6.3-astra` at `medium` (was `gpt-6-astra`), Opus at `high`, Fable at `medium`, Gemini
`gemini-4-neon` then `gemini-4-carbon` at `medium` (was Carbon then Argon at `high`; Argon is
deprecated; 0.9.0 brings Argon back as the second model). `panel.py --effort` now overrides `codex.effort` for one run only, and the env var
`AMIGOS_CODEX_MODEL` is gone. A user config written by an older setup gets the missing model and
effort keys from these defaults once, at the first `panel.py` read, plus `setup_defaults: 0.8.0`;
values already there stay, and a config with `setup_defaults` is never filled again.
`/3amigos:3amigos-setup` asks for the models and efforts (question 7) and has a short path for
them alone (`/3amigos:3amigos-setup models …`, "change the models of the amigos").

### 0.7.0

The voters may search the web: `panel.py` starts Codex with `--search`, and the
`agy` prompt no longer forbids it. The Gemini fallback (Vertex or key) sends no search tool,
and `--deadline` still caps the external voters (Codex and Gemini).

### 0.6.2

The setup finds what the project already uses for Gemini with one script,
`scripts/project_scan.py`: `git grep` over the text files and a search of the `.env*` files,
binary files skipped, so a repository with many gigabytes of media takes seconds, and no
`.env` file name appears in a shell command for a safety hook to block. It also finds a
Vertex project id that code passes with no env assignment, offers the `gcloud` default
project, and the setup report says which Gemini model answered and through which backend
(`Gemini answers: <model> through <backend>`).

### 0.6.0

Gemini is a voter, the default panel is Codex, Gemini and Fable, and the
caller chooses the panel. The panel comes from, in this order: the run's `--panel`, the
project config `<main checkout>/.claude/3amigos.local.json`, the user config
`~/.claude/3amigos/config.json`, the default. `panel.py --show-config` prints the effective
panel and Gemini settings as one JSON line, never a key or a token, and a config error stops
the run before any voter starts. REFERENCE.md "Choosing the panel" says which voters fit which
task. An external voter gets 600 s by default (`--deadline`); Gemini walks `agy` and its
fallback, with the preferred and then the second model, within that one deadline.
`/3amigos:3amigos-setup` detects `agy`, a working `gcloud` login and a Gemini key variable,
asks for the default panel and the Gemini fallback (`vertex`, `key` or `none`), writes one or
both configs and never a secret, then tests each chosen scope with one tiny panel run, in which
Gemini may make up to two paid fallback requests.

## bgm-stress

### 0.1.1

The description says when to use the skill without assuming the reader knows bg-stress, and `--json`
is described by the fields it has.

### 0.1.0

New plugin: stress marks for Bulgarian text from the public `monydochev/bgmstress` model (MIT,
CPU, offline after the first download). `stress.py` runs it through `uv` with the wheel and the
model pinned to one Hugging Face commit, or through `BGM_STRESS_PYTHON`; plain output with the
unsure words on stderr, or `--json`: the part of the bg-stress server's answer that narrated-video reads.

## branch-board

### 0.1.2

The plugin's own description is the same as the marketplace's; nothing else changed.

### 0.1.1

The prose is self-reviewed with `utils:self-review` against the
measured values before the board goes out: every state, count and date in a
sentence equals its field, inference is marked as inference, and every `TODO:`
is answered or left on purpose.

## captain

### 0.40.0

`/captain cowboy away` is valid: cowboy means fast, not that the owner is at the computer, so main no longer asks
which word to drop. Each finished change is shown as a link or a file, with a notification, and nothing waits for a
reaction; product questions go to a 3amigos panel; with the policy `merge` the test pass starts when every task is
done. The merge gate is unchanged. Details: `reference/cowboy.md` (KB10).

### 0.39.1

The review page triage skips the rows of an agent and reads the marks `(removed)` and `(edited)` of
`utils:review-page` 0.14.0: a comment the owner removed is no longer a request.

### 0.39.0

New rule R24: an API billed per request or token needs a budget before the first call, up to $1 a task and
$5 a run; over it the owner decides, and away the run takes a cheaper way or leaves a TODO. No agent makes a
paid call without a budget in its prompt, also from its own scripts; the estimate is measured on 3–5 calls, a script
has a cap in its code, and the spend is in `run.md` and the end report. With it: a question of the
owner gets a short answer, not a study; unclear intent is asked, or away gets the cheapest reversible reading; and a
limit with no words of the owner behind it is marked as an assumption. Details: `reference/paid-api.md`.

### 0.38.0

Every Codex call uses `gpt-6.3-astra` at effort `medium`: reviews and consults too, which ran on
`gpt-6.1-terra` (reviews at `high`). `gpt-6-astra` for creative work is gone; `high` stays for a very
complex creative or research task. A model or an effort the owner names for the task wins.

### 0.37.2

The kickoff grant is named by its rule, R10, in the guard's messages, the comments and
`reference/queue.md`; it carried an ID that another rule of the audit already had. The references agree with each other and
with the guard: which Codex model and effort a vote uses, that a kickoff grant is enough for cowboy's
merge into `main`, and that the guard tells an order from a statement only by a short word list.

### 0.37.1

The audit of main's Bash calls allows `new-session-tab.py --self-review='self-review: …'` (utils
0.11.0) for the handover tab, and `reference/tools.md` names the flag.

### 0.37.0

The owner's kickoff grants the merge into the default branch and the deploys the owner names (R10,
`reference/queue.md` § Kickoff grants). The start words `merge=<branch>` and `deploy=<stages>` of a typed
`/captain` (`/captain 1h merge=master deploy=test,prod`), or the same asked in the owner's own words ("merged into
master and deployed to test and prod"), in the `/captain` prompt or in the plain message that
names the captain and starts the run: main merges and deploys after the R5 gate and green
tests, without queueing and without asking for `/captain merge`. The guard records the merge
grant only from the typed prompt (a plain kickoff stays pending until the model's next captain
Skill call, within 10 minutes) and says so in one line; a question, a quote, a negation, a
`/captain resume` or a prompt over 2000 characters grants nothing, and "do not merge into master"
ends a live grant. `audit-main.py` replays the same grants. Deploys are held by the rule: the
stages, commands and the owner's verbatim words go to `run.md`, a production stage that deploys from the
default branch waits for the merge. Force push, history rewrites, shared DBs and unnamed
external writes stay queued.

### 0.36.0

Captain's own Codex votes run on `gpt-6.3-astra` at effort `medium` (the owner's choice,
16.12.2026): a mini-consensus opinion and the full consensus without 3amigos, which ran Codex at
`high` before. Reviews and consults stay on `gpt-6.1-terra`.

### 0.35.1

A full-consensus panel no longer passes `--effort high`: each voter runs at the effort of the
3amigos config (Codex `codex.effort`, the Opus and Fable Agent calls `opus.effort` and
`fable.effort`), and captain passes another effort only when the owner asked for one for the task.

### 0.35.0

A handoff (R21) sweeps what the old session still holds open before its owner line
(`reference/handoff.md` § Sweep): it stops its subagents that sent their final report but are
still listed as running, and its own background tasks (the `## Timers` ones stay for the
successor). A runner stops the run's leftover processes by the R14 match, but not one the run
still uses: the server of a review page whose round is open, or a process of an agent that has
not reported. Anything else that runs, such as another session's browser or your own `!`
command, is listed with whose it is and left alone. The owner line then says "nothing of this session is running", or
names what is left.

### 0.34.1

The cleanup allow rule names the marketplace clone instead of the versioned plugin cache,
`Bash(python3 '<clone>/plugins/captain/skills/captain/scripts/cleanup-run.py' --run-dir=*)`
(`<clone>` is the marketplace's `installLocation` in `~/.claude/plugins/known_marketplaces.json`,
for example `~/.claude/plugins/marketplaces/ai-marketplace-mentorano` written out), and the runner calls
the script there: you add the rule once and it survives every update. Claude Code has no hook on
a plugin install or update, so nothing could renew a versioned rule. Since `*` matches any text,
`cleanup-run.py` refuses a `--run-dir` that is not `<git toplevel>/tmp/captain/<YYYYMMDD-HHMMSS>`
with its `created.jsonl` and `run.md`, a `..` segment and any unknown or abbreviated argument. A
0.34.0 rule can be removed.

### 0.34.0

A run never asks about the `cleanup-run.py` permission and never writes it. One
allow rule in your `~/.claude/settings.json`,
`Bash(python3 '<skill root>/scripts/cleanup-run.py' --run-dir=*)`, covers the cleanup with and
without `--include-run-checkout` in every run. The start reads that file; when the rule is
missing it shows one `!` command that backs the file up and adds the rule with `jq`, and the run
goes on (without the rule the cleanup call just prompts). `/captain:captain-setup` shows the same
command. The rule names one captain version, so the line comes back once after each update.
Before, the run wrote two per-run rules into `.claude/settings.local.json`; in auto mode the
classifier denied that write, since an agent may not widen its own permissions. The plan's
permissions of start step 3 now go the same way: the owner gets one `!` command for
`.claude/settings.local.json`, and main writes no settings file.

### 0.33.0

No prompt forbids the web. Codex reviews, consults and votes run as
`codex --search exec …` and may check claims about external platforms, libraries and tools
against their official docs, with the source URL; agy and the Fable and Opus agents get the same
line. The `timeout` of each call still caps it, and a timeout retry keeps web search on.

### 0.32.0

The coord plugin is gone and captain no longer defers to its global
hooks: if you once ran coord's `install-hooks.sh`, delete `kickoff-on-clear.py` and
`handoff-at-boundary.py` from `~/.claude/hooks/` and their entries from `~/.claude/settings.json`,
or both kickoff hooks race for the same file after `/clear`.

### 0.31.0

The review page comes from `utils:review-page` (utils 0.9.0); without it the
owner gets one chat line per item with its screenshot paths.

### 0.30.0

Visible work the owner must see — screens, dialogs, texts, several items at once —
goes to a local review page instead of the chat (R23, `reference/review-page.md`). A runner
takes the screenshots at the owner's sizes, builds the page from a `sections.json` with
`build.py` and serves it on 127.0.0.1 with `serve.py` (standard library only;
`--lan` adds a link with a random key for the owner's phone on the same network);
the owner comments per section (`ok`, `change`, `question`) into `comments.jsonl` in the run
directory, and a worker triages those comments for the coordinator, who turns them into fixes
and answers. Yes/no and permission questions stay in the chat. The page is never published or
committed.

### 0.29.0

Full consensus runs on the effective 3amigos panel, with Gemini as a voter
(`reference/consensus.md`). The coordinator classes each decision itself and passes the panel
with `--panel`: technical decisions (design, architecture, spec critique, code triage) go to
Opus, Codex and Gemini; product, scope, UX, naming and creative ones to Codex, Gemini and
Fable; anything else to the 3amigos "Choosing the panel" table or the default. The run's choice
wins over the project and user configs, and `decisions.md` records it as
`panel: <class> — <panel>`. Each external voter gets its own runner, so a missing voter's Fable
stand-in starts as soon as that voter ends; the external voters get min(600 s, park − 5 min),
600 s with no box. Only Codex is ever dropped (off in the config or at its usage limit); an
`agy` usage limit seen once adds `--no-agy` to every later panel of the run, and Gemini then
runs on its fallback.

### 0.28.0

Every author self-reviews its output before anyone acts on it (SV1): the skill
`utils:self-review` (utils 0.8.0 or newer; without it the same steps by hand), in the same
context, with no subagent and no test run. An agent does it before every commit and before its
report, whose item 2 carries the `self-review:` result. The main session does it for what it
writes itself: the handoff first (against `decisions.md`, `run.md` and `queue.md`, with a
`Self-review (SV1):` line the successor looks for), the plan split, the UI use-case list, a
panel's task file. It never counts as a review at the push gate; the review by a fresh agent
stays.

### 0.19.0

The status line also shows the share of tasks done (`7 of 12 tasks done (58%)`), and
each `Remaining:` line says whether it waits on the user (`[waits on you]`) or is only
information (`[info]`).

### 0.18.0

A fresh writer takes the next task when the last one left the writer's context at 30% of the
window or more (20% before).

### 0.17.0

The run plans the most parallel work after the spec (`reference/parallel.md`), writers run no
tests and a runner tests each service or module group once after its last merge, the time box is
informative (hard end at +30%, up to three more +30% while work is open, plus the length of a
network outage; `strict` keeps an exact end for timed creative tasks), a TODO entry needs
evidence and one concrete reason, and the `experiment` writer duel is gone.

### 0.16.0

The captain keeps the lessons its workers paid for, when the project-memory plugin
is installed and the run checkout has a working `.agent-memory/` layout. A worker writes each
lesson as a draft file in the run directory and names it in a `Memory candidate:` line; the
coordinator reviews the drafts against the project-memory write trigger, writes the kept ones
into `.agent-memory/` itself, one Opus agent revalidates them, and a runner checks them with
`memory.py` and commits them alone. Without the plugin or without `.agent-memory/` the captain
behaves exactly as before.

### 0.15.0

`scripts/successor-tab.py` is a thin wrapper around `utils:new-session-tab` (utils
0.3.0 or newer must be installed; without it the script prints the install command and the
handoff falls back to `/clear`).

### 0.12.0

A reviewed agent branch is merged at once, without asking, into the run's feature branch and
into a base branch the user confirmed by typing `/captain base <branch>` (never `main`, `master`
or the default branch, which stay gated by `/captain merge <branch>`).

### 0.11.0

The successor tab can be a cmux tab.

### 0.10.0

The captain runs the merges itself: `git merge --no-ff` of a reviewed agent branch,
`git merge --abort`, and `git commit --no-edit` after an agent resolved the conflicts. The
auto-mode classifier denied agents' reviewed merges too often. `hooks/guard.py` checks these
live: one command per call, never a detached HEAD or `main`, `master` or the origin default
branch.

### 0.9.0

`context_threshold` may also be a percentage such as `45%` of the model's context window, which
Claude Code reports per model.

### 0.8.0

The successor can start in a new terminal tab instead of `/clear`:
`/captain:captain-setup` asks for `successor_terminal`, `supacode`, `cmux` or `none`. Without the
key, a session that runs in Supacode gets a Supacode tab, one that runs in cmux a cmux tab, and any
other gets `/clear`; it is a per-user setting, since another laptop may use another terminal.

### 0.7.0

The captain hands the run to a fresh session at a task or merge
boundary once its own context reaches `context_threshold` (default 250k, set in
`/captain:captain-setup`): it writes a self-contained handoff and a kickoff, you
type `/clear`, then `/captain resume` (R21, `reference/handoff.md`).

## clean-code

### 0.12.0

`clean-code` and the four language skills run last: when the use cases of the task are done, their tests pass and the
review is through. Before, their descriptions loaded them at the first edit of any source file, against the repository
rule "clean code last". The process measures the finished change against the merge-base, cleans without changing
behaviour, and measures again; a refactor, a review and an audit start as before.

### 0.11.1

The plugin's own description is the same as the marketplace's; nothing else changed.

### 0.11.0

New skill `e2e-use-cases`: the functionality written as use cases in `docs/testing` (tags for
e2e, writes, smoke and what may run on production), a map from each e2e check to its use case
and back, e2e tests that take the environment's address as a required argument, and a run
that writes only what its register lists, cleans up on every exit and from the register at the
next start, and compares the other rows one by one.
Starting the skill is the owner's yes for the production run, which covers only the use cases
tagged for production; a pass by hand in a browser follows a green e2e, before the cleanup.

New skill `test-optimize`: makes the tests of a repository faster and leaner without
weakening them. The use cases in `docs/testing` are the invariant and are written first when
they are missing; then a baseline, a profile of where the time goes, merges of asserts that
share a setup, tables, fixtures, parallel suites and shorter waits, with product code
untouched. Seven proof gates close the pass, run again after the clean-code pass: the same
use case IDs, the same executed tests, coverage of the whole set not lower, a check-by-check
comparison by an agent that did not write the change, deliberate faults run against the old
and the new tests, ten runs of the whole set under load, and the table of dropped tests with
the test that proves each. `clean-code` "Tests are code" now says that a setup runs once for
the checks that share it, through one test, a read-only fixture or a table, and that two
kinds of test may pass 20 lines: the steps of one flow, and independent checks on an
expensive setup no fixture can share, each a named step with a soft assert. The compare
rules let such a test stand with one sentence in the report.

### 0.10.0

The top level of a shell script is a `<main>` row judged on
complexity and depth only, zsh scripts (`.zsh` or a zsh shebang) go through
their own grammar, each tree-sitter grammar installs on its own when a run
first needs it, and `grammar_versions.py` compares the grammar pins with
PyPI. In JavaScript a wrapper that runs a whole script is its `<main>` row
too, and a function assigned to a property is a row named by its target.

### 0.9.0

`measure.py` also measures Java (`.java`, by the Kotlin rules) and bash
scripts (`.sh`, `.bash`: named functions; a zsh script gets its file row
only), reads `.mts` and `.cts` as TypeScript and `.gs` as JavaScript, and
treats Kotest and Spek blocks and Gradle script blocks as containers. A
Kotlin region the grammar cannot read is now listed as `UNPARSED` like a
Swift one, not a broken run. A walk skips vendored copies (`vendor`,
`third_party`, a directory named after a release such as
`three-0.170.0`), and `--at` walks the same way. Terraform, SQL,
Dockerfiles, Makefiles and CSS stay unmeasured; the plugin README says why.
New language skills: `clean-code-kotlin` and `clean-code-swift`.

### 0.8.0

`measure.py` measures Kotlin (`.kt`, `.kts`) and Swift
(`.swift`) with the same metrics, verdicts and `--compare` as the other
languages, through tree-sitter installed once into the clean-code cache. A
Kotlin file that does not parse is a broken run; a Swift region the grammar
cannot read is listed as `UNPARSED` and the rest of the file is measured.

### 0.7.2

A comment carries no history: no ticket, task, decision or
review-finding ID, no name of who asked or decided, no date and no spec path.
That belongs in the commit message, the spec and the docs. Most functions need
no comment, and the one that stays is usually one line.

### 0.7.1

An ADR or an architecture review is self-reviewed with
`utils:self-review` before it is handed over, and TypeScript syntax in a
JavaScript file (a type annotation, `private`) is an error: such a `.js` file
is a broken run and such an inline HTML script is listed as `UNPARSED`; two
inline scripts on one HTML line count that line once.

## narrated-video

### 0.11.0

`tts.py` and `transcribe.py` send cost labels with every Vertex AI request, so Cloud Billing can split the
spend: `app` (the git repository they run in), `feature` (`narrated-video`), `env` (`dev`) and `user`
(the login name on the computer). The Gemini API (an API key) has no labels and gets none.

### 0.10.1

The docs, help texts and warnings speak of stress marks, not only of bg-stress, since the bgm-stress
plugin may have given them. `languages.md` had the stress of one common particle wrong; it is
stressed like its verb homograph. The stress cache is kept when the source
changes; delete it to have the lines marked again. The order of the stress sources and the key rule are
written as the code has them.

### 0.10.0

A Bulgarian line needs no server any more: when no bg-stress server (`BG_STRESS_URL`) and no
bg-stress plugin are set up, the stresses come from the bgm-stress plugin's local model. The
stress cache records which source answered, the logs name it, the model's unsure words become
checks, and the author's marks move word by word when the model writes numbers as words. What 0.8.0 to 0.9.2 added is in
[`plugins/narrated-video/README.md`](plugins/narrated-video/README.md).

## project-memory

### 0.1.2

The defragmenter self-reviews before its report: every rule a removed line carried is in a
file that stays or is named under **Removed**.

## utils

### 0.15.1

`writing-skills` names what its testing reference holds now.

### 0.15.0

`test-driven-development`, `systematic-debugging` and `writing-skills` say their rules once, at normal volume, with the
reason. Current models over-apply capitals and "no exceptions". The old text told them to delete working code that came
before its test; now the code stays, and the test is proved by taking the change out and putting it back. The order of
work, the four debugging phases and the checks stay. `writing-skills` starts with a plain rule and adds a counter only
for a failure a scenario showed.

### 0.14.0

`review-page`: a tester agent, authors, and comments that can be taken back. When the page has working
behaviour to test, or when the owner says to test everything, a separate agent (Opus, effort medium, the
prompt in `tester-prompt.md`; on the page "🤖 AI Mentoranov") tests the sections on the local app and writes its progress on the page;
the session checks its findings, fixes the true ones and writes the outcome there too. Such comments go
through the new `say.py`, carry their author and their own words, and never count as the owner's answer in
the menu, the counter, the filter or `comments.py`. The owner removes any comment ("✕", with "Undo" for
a few seconds) and edits their own ("✎"). Removals and edits are new rows of `comments.jsonl`, so
`--since` still counts lines, and a comment changed after it was read is `[new]` with `(removed)`,
`(edited)` or `(restored)`. The page refreshes itself every 5 seconds, in both modes; a bar runs in a section
while the agent tests it, and a shrinking one shows how long "Undo" stays. After a new
build an open page reloads by itself, once nothing the owner writes can be lost. A section can
say what was tested and what was not (`tested`, `not_tested`), and the skill orders the page for the owner:
first what needs their opinion, then the session's own choices, then what is put off.

### 0.13.1

The plugin description names `new-session-tab`; that skill explains `HANDSHAKE-FILE` fully, and the
hook's text says that a subagent is checked after a write of any file.

### 0.13.0

Four skills adapted from the superpowers plugin (MIT, notice in
`plugins/utils/skills/THIRD-PARTY-NOTICES.md`), so superpowers can be turned off:
`brainstorming`, `systematic-debugging`, `test-driven-development` and `writing-skills`. The
spec goes to `docs/plans/` and is the last document before the code: no implementation plan,
and the spec gets a short part for the builder (the files touched, the five inputs most likely to
break the change, each with its test). The spec is self-reviewed before the builder check. The
visual companion is gone; mockups go on a `review-page`. TDD keeps only a local clean up after
green; the full cleanup comes after the reviews. Checks on one expensive setup may share a test by
`clean-code:test-optimize`'s merge rule. A test of an agent document's required content counts as
its red test. Verification is the repository's whole test suite plus `self-review`; no pull
request unless one is asked for. Not copied: writing-plans, executing-plans,
subagent-driven-development (captain covers it), using-git-worktrees and the skills nobody used.

### 0.12.0

Every writer subagent runs its self-review in its own context: a `SubagentStop` hook applies the
Stop check to the subagent's own transcript, so a subagent that changed any file or made a commit
with no result line after its last change is sent back once. Its final report
(`SubagentHandback`) counts as text; the result line may stand on its own line (after a list
number or a topic ID), after a sentence end as captain's report item 2 asks
(`… commit 2e11ec1. self-review: 0 findings, …`), carry a note (`self-review (manual): …`) or say
`self-review: no files`. A message from the coordinator (`SendMessage` to a running subagent)
starts a new turn. In the main session too, a change after the review needs a new review before
the commit. Replayed on the 300 newest subagent transcripts of the owner's laptop: 15 would have
been sent back once. Not checked live: whether the subagent is sent back before or after its
caller already got the report.

### 0.11.0

The self-review of a handover, a spec, a plan or a commit can no longer be skipped quietly.
`new-session-tab.py` opens no tab for a prompt (other than a slash command) without
`--self-review='self-review: <n> findings, <m> fixed, <k> rejected, <d> decisions'`, the result
line of the `utils:self-review` pass on the prompt file (`FAILED NO-SELF-REVIEW` before any tab).
The plugin now has hooks (`hooks/self_review_hooks.py`): after a `handover-*.md` or `handoff-*.md`
is written, one line of context asks for the pass at once; and a Stop check of the main session
does not let a turn end once when it wrote a spec, a plan or a handover with no result line after
the last write, or made a commit with no result line anywhere in the turn (the pass comes before
the commit; a merge's plain `--no-edit` and `--dry-run` are no commit, a failed call counts for
nothing). The result line is a line of its own; `self-review: skipped <reason>` lets the turn end,
and a second stop always ends. The turn starts at the owner's last prompt, by the transcript's
`promptSource` and `origin` fields; the Stop event's `last_assistant_message` is read too. A
subagent's work is not checked. A broken hook stays silent and never blocks.

### 0.10.0

`review-page` gets an accept mode (`"mode": "accept"`): after a deploy the owner tests the
live changes section by section with steps and TEST or PROD links, marks each `Works`,
`Problem` or `question`, and sees a counter and a filter of what is still
`Not tested`; `Works` grants nothing.

### 0.9.0

New skill `review-page`.

### 0.8.0

New skill `self-review`. The `new-session-tab` handover prompt is self-reviewed with
`utils:self-review` before the tab opens.

### 0.6.0

New skill `share-artifact`.

### 0.5.0

The `new-session-tab` tab reads a copy of the prompt whose first step asks the new
session to send `STARTED <name> pwd=<dir>` to the session that opened it
(`--reply-to`, else that session's own name from `claude agents --json`),
and the skill waits up to three minutes for that message, also after a
hand-pasted fallback. A slash-command prompt runs unwrapped.

### 0.4.0

New skill `one-by-one`.

### 0.3.0

New skill `new-session-tab`.
