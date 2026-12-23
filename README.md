# ai-marketplace-mentorano

A Claude Code plugin marketplace for tools that read the state of a repository —
what work is in flight, who moved it, how far each piece got — and keep its
code clean.

What changed in each version is in [`CHANGELOG.md`](CHANGELOG.md).

## Install

```bash
/plugin marketplace add mentorano/ai-marketplace-mentorano
/plugin install 3amigos@ai-marketplace-mentorano
/plugin install bgm-stress@ai-marketplace-mentorano
/plugin install branch-board@ai-marketplace-mentorano
/plugin install captain@ai-marketplace-mentorano
/plugin install cc-safety-net@ai-marketplace-mentorano
/plugin install clean-code@ai-marketplace-mentorano
/plugin install narrated-video@ai-marketplace-mentorano
/plugin install project-memory@ai-marketplace-mentorano
/plugin install utils@ai-marketplace-mentorano
```

To work on the marketplace itself, point Claude Code at a local clone instead:

```bash
/plugin marketplace add <path-to-your-clone>
```

### Default branch moved to `master`

On 2026-12-03 the default branch moved from `main` to `master`, and `main` was
deleted. A clone made before that date still tracks `origin/main`, so its
updates fail. Claude Code keeps its own clone of each marketplace in
`~/.claude/plugins/marketplaces/<marketplace-name>/`. Fix that clone, and any
other clone of this repository, once:

```bash
git fetch --prune origin
git branch -m main master
git branch -u origin/master master
git remote set-head origin -a
git pull --ff-only
```

If `git branch -m` says that `master` already exists, run `git switch master`
and `git branch -d main` instead. Then run `/plugin marketplace update` and
restart Claude Code.

## Which skill for what

The last column gives the slash command, words that start the skill, or says
that it loads by itself. A skill with a slash command also starts when you ask
for it in your own words. The captain is the one exception: it starts only
when you name it.

| Skill | Use it for | How to start it |
|---|---|---|
| `3amigos:3amigos` | Independent second opinions: a brainstorm, a shortlist, a keep/cut triage of many items | `/3amigos:3amigos <task>`, "3amigos", "convene the amigos" |
| `3amigos:3amigos-setup` | Choose the default panel, the Gemini fallback and each voter's model and effort | `/3amigos:3amigos-setup`, `/3amigos:3amigos-setup models codex=gpt-6.3-astra:medium opus=high` |
| `bgm-stress:bgm-stress` | Stress marks for Bulgarian text from the public bgmstress model, on a CPU, offline | "stress-mark this with the local model", "bgmstress" |
| `branch-board:branch-board` | A status page of a repository's recent branches | "what branches are in flight", "who is on what" |
| `captain:captain` | A coding run where this session coordinates background agents | `/captain:captain [<timebox>] [away]` |
| `captain:captain-setup` | Notifications, tools and dev targets for the captain, once before the first run | `/captain:captain-setup` |
| `clean-code:clean-code` | Rules and measurements for the cleanup of working code, a review or an audit | loads by itself after the code works, its tests pass and its review is through; "is this clean", "audit this module" |
| `clean-code:clean-code-python` | The Python / FastAPI shape of the rules | loads with `clean-code` on `.py` files |
| `clean-code:clean-code-typescript` | The TypeScript / React shape of the rules | loads with `clean-code` on `.ts` / `.tsx` files |
| `clean-code:clean-code-kotlin` | The Kotlin / Android shape of the rules | loads with `clean-code` on `.kt` / `.kts` files |
| `clean-code:clean-code-swift` | The Swift / SwiftUI shape of the rules | loads with `clean-code` on `.swift` files |
| `clean-code:clean-code-logging` | Fix or audit logs: Python JSON for GCP, TypeScript browser console | `/clean-code:clean-code-logging [audit]` |
| `clean-code:architecture-fundamentals` | System architecture decisions and reviews, ADRs, fitness functions | `/clean-code:architecture-fundamentals <system or decision>` |
| `clean-code:test-optimize` | Faster, leaner tests with proof that no use case or check is lost | `/clean-code:test-optimize`, "optimize the tests" |
| `clean-code:e2e-use-cases` | Use cases in `docs/testing` and e2e for each, on test and production, cleaned up after | `/clean-code:e2e-use-cases`, "e2e tests by use case" |
| `narrated-video:tutorial-video` | A narrated tutorial, demo or walkthrough video of a web app | "make a tutorial video of this app" |
| `narrated-video:pitch-video` | A narrated pitch, presentation, trailer or explainer video | "make a pitch video of this game" |
| `narrated-video:video-review` | Watch a video in a local page, comment on it, rebuild from the comments | "review this video", "rebuild from the comments" |
| `project-memory:memory-init` | Set up or repair committed project memory in `.agent-memory/` | `/project-memory:memory-init` |
| `project-memory:memory-defrag` | Merge, split and trim the project memory files | `/project-memory:memory-defrag` |
| `utils:brainstorming` | Talk a feature through to a design spec in `docs/plans/`, then build straight from it | "let's design X", "brainstorm", "write a spec" |
| `utils:bg-claude-rc` | A new background session with Remote Control, to go on from a phone | "start a new claude in the background" |
| `utils:new-session-tab` | A handover prompt, its self-review, and a new session in a new terminal tab | "write a handover prompt and start a new session" |
| `utils:one-by-one` | Go through findings or open points one at a time, every decision closed | "go through them one by one" |
| `utils:review-page` | A local page to show visible work, or to accept deployed changes | "review page", "show it on a page", "acceptance checklist" |
| `utils:self-review` | One pass over an output you just wrote, before anyone acts on it | "self review", "check that nothing was missed" |
| `utils:share-artifact` | Share claude.ai artifacts with people by email | "share this artifact with <emails>" |
| `utils:systematic-debugging` | Find the root cause of a bug or a failing test before any fix | "fix this bug", "the test fails" |
| `utils:test-driven-development` | A failing test first, then the code, for every feature or fix | "implement X with TDD" |
| `utils:writing-skills` | Write or change a skill with a red test first | "write a skill", "edit this skill" |

## Plugins

### 3amigos

A one-round panel of three independent experts, chosen from Codex, Gemini, a
Claude Opus agent and a Claude Fable agent (default: Codex, Gemini and Fable).
Each voter answers the same task as JSON. One non-voting Opus synthesizer then
merges the answers by majority and agreement, and keeps who said what. A voter
that fails is replaced by a Fable stand-in. Everything the panel produces is a
proposal; it never deletes or overwrites anything. Not for code review.

Run `/3amigos:3amigos-setup` once: it writes the panel and the Gemini fallback
(`vertex`, `key` or `none`) to `~/.claude/3amigos/config.json` or to the
project's `.claude/3amigos.local.json`, never a secret. A run's `--panel` wins
over both. Each voter's model and effort come from the config too (defaults:
Codex `gpt-6.3-astra` medium, Opus high, Fable medium, Gemini `gemini-4-neon`
then `gemini-4-argon`, medium); `/3amigos:3amigos-setup models …` changes only those. See
[`plugins/3amigos/skills/3amigos/SKILL.md`](plugins/3amigos/skills/3amigos/SKILL.md).

### bgm-stress

Stress marks for Bulgarian text from the public
[`monydochev/bgmstress`](https://huggingface.co/monydochev/bgmstress) model (MIT): one neural
network reads the whole sentence and marks every word of two or more syllables, on a CPU, offline
after the first download. `stress.py` runs it through `uv` with the wheel and the model pinned to
one Hugging Face commit (or through `$BGM_STRESS_PYTHON`), keeps the author's mark on a word marked
once, writes numbers as words, and lists the words the model was unsure of. `--json` prints the text and its
words in the form narrated-video reads; that plugin uses it when no bg-stress server is set up. See
[`plugins/bgm-stress/skills/bgm-stress/SKILL.md`](plugins/bgm-stress/skills/bgm-stress/SKILL.md).

### branch-board

A live status page for a repository's recent branches: what exists, who moved
it, how far it got, what it touches, and what its own plan documents say the
goal is. Every number on the page comes from a command the page names, and
**`BOARD.md` is the source of truth**:

```
git ──collect.py──▶ board.json ──board.py──▶ BOARD.md ──render.py──▶ board.html ──▶ Artifact
      measurement                 skeleton      ▲ you write the prose here
```

```bash
S=plugins/branch-board/skills/branch-board
python3 $S/collect.py <repo> --days 7 > board.json   # git and gh -> measurements
python3 $S/board.py board.json --out BOARD.md        # measurements -> markdown
#   fill in one TODO per branch — the only place judgement is allowed
python3 $S/render.py BOARD.md --out board.html       # markdown -> page
```

Publish `board.html` with the Artifact tool; republishing the same path keeps
the URL. Commit `BOARD.md`: its diff between two runs shows what moved. The
page and the `BOARD.md` skeleton are in English. "Landed" comes from
`merge-base --is-ancestor` or a merged PR, so squash merges are caught when
`gh` works, and the page says so when it cannot tell. See
[`plugins/branch-board/skills/branch-board/SKILL.md`](plugins/branch-board/skills/branch-board/SKILL.md).

### captain

<a href="https://mentorano.github.io/ai-marketplace-mentorano/captain/">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="site/captain/banner-en-dark.png">
    <img src="site/captain/banner-en-light.png" width="100%" alt="How the captain works: one session coordinates background agents, every push is reviewed, risky actions wait for the owner. Click to open the infographic.">
  </picture>
</a>

A coordinator for coding runs. The main session coordinates and does only light
work: reads, git inspection, notes, and the merges of reviewed agent branches.
It splits the work and hands it to background agents in their own git
worktrees. Every agent branch is reviewed (Codex by default, Opus as the
fallback) before it is merged or pushed; reviewed commits are pushed to the
run's feature branch and to a base branch you confirmed. Other outward actions
— deploys, shared databases, production, merges into `main`, `master` or the
default branch — wait for you in a queue. No pull requests unless you ask; a dev
or test target you listed in the config is the one outward exception.
In conversation the coordinator is called
the Captain („Капитана“, address form „Капитане“, also „Капитан Петров“).

How to use it:

1. Once: `/captain:captain-setup`. It asks how to notify you (`msg-notify`,
   your own command or none), your quiet hours, whether to notify only when you
   are away, and which successor terminal to use, and finds `codex` and `agy`.
2. Once: add the cleanup allow rule to `~/.claude/settings.json`; the setup and
   the first run show the `!` command. It names the marketplace clone, so it
   survives updates:
   `Bash(python3 '<clone>/plugins/captain/skills/captain/scripts/cleanup-run.py' --run-dir=*)`.
3. Start a run: `/captain:captain [<timebox>] [away]`, e.g. `/captain:captain 30m`
   or `/captain:captain 1h away`, or "start the captain for 30 minutes". Plain
   `/captain` works when no other command has that name.
4. During the run: `/captain merge <branch>` allows a merge into `main`,
   `master` or the default branch; `/captain base <branch>` names a base branch
   that reviewed work merges into at once; `/captain off` ends captain mode.
5. When the context fills up, the captain writes a handoff and opens a
   successor in a new tab (Supacode or cmux), or asks you for `/clear` and
   `/captain resume`.

Each status and end report ends with a `Remaining:` list that says what waits on
you (`[waits on you]`) and what is only information (`[info]`). Visible work goes to
a local review page (`utils:review-page`), and hard decisions go to a 3amigos
panel. An API billed per request has a budget: over $1 a task or $5 a run the captain
asks you first. The plugin ships four agent types: `captain:worker`, `captain:deep`,
`captain:light-coder` and `captain:runner`. The hook `hooks/guard.py` keeps the
main session from doing agent work while captain mode is on. See
[`plugins/captain/skills/captain/SKILL.md`](plugins/captain/skills/captain/SKILL.md).

### cc-safety-net

Mentorano's fork of
[kenryu42/cc-safety-net](https://github.com/kenryu42/cc-safety-net) (MIT), at
[mentorano/cc-safety-net](https://github.com/mentorano/cc-safety-net): a
PreToolUse hook that blocks destructive commands and access to secret files.
Install it instead of `cc-safety-net@cc-marketplace`, not next to it. The fork
changes three things: a quoted heredoc written through `command cat` or
`env cat` stays text; `git diff`, `log`, `show`, `status` and `blame` may name
the policy file as a pathspec; and in a subdirectory or a linked worktree the
project policy is read from the nearest `.cc-safety-net/` up to the repository
root.

The entry is pinned to a commit `sha` on the fork's `main`. To take a new
upstream release, merge it into the fork's `main` with a merge commit, run
`bun run check`, push, and move the `sha`. Never rebase or force-push the fork's
`main`: a fresh install could no longer fetch the pinned commit.

### clean-code

Clean Code and Clean Architecture rules plus two scripts, so a verdict comes
from a command, not from taste. The skill runs last: the use cases are done, the
tests pass, the review is through. The agent then measures against the
merge-base, cleans, and measures again.

- `measure.py` measures function length, complexity, parameters, nesting and
  file size for Python, TypeScript, JavaScript (also inline HTML scripts),
  Kotlin, Swift, Java and shell scripts.
- `boundaries.py` measures the import graph: dependency direction, cycles
  between modules, framework types in the domain, SQL in handlers.
- `--compare` measures the same files again at the merge-base and gives a
  verdict per function, file and boundary rule. An audit mode runs both over a
  whole tree.

The language skills load with `clean-code`, for their files. `clean-code-logging`,
`architecture-fundamentals`, `test-optimize` and `e2e-use-cases` start by their slash commands. See
[`plugins/clean-code/README.md`](plugins/clean-code/README.md) for the
thresholds, the rules and a sample run.

### narrated-video

Narrated videos of web apps and games with a synthetic voice-over, in three skills.
`tutorial-video` records the app with Playwright while it waits for each narrated line;
`pitch-video` drafts and times the voice first, then fits slides, recordings with the app's own
sound, motion scenes and stills to it; `video-review` is a local page for comments on a video,
which the agent turns into a new version. Gemini TTS speaks, through `GEMINI_API_KEY` or Vertex
AI; the tools are `ffmpeg`, Node with Playwright and Python with `numpy`. Bulgarian lines are
stress-marked first, by a bg-stress server when one is set up, else by the bgm-stress plugin's
local model. See [`plugins/narrated-video/README.md`](plugins/narrated-video/README.md).

### project-memory

Committed project memory: durable rules about the code — traps, verification
recipes, unstated invariants, settled decisions — in `.agent-memory/`, one topic
per markdown file, committed and reviewed with the code. A committed symlink
`.claude/rules/project-memory -> ../../.agent-memory` lets Claude Code load
them as native rules. Only the main session writes memory; subagents end their
reports with `Memory candidate:` lines.

Run `/project-memory:memory-init` once per repository (it never commits). A
`SessionStart` hook speaks only when the layout is broken or the memory is due
for a defragment; then run `/project-memory:memory-defrag` and review its diff.
Review `.agent-memory/` like CLAUDE.md. See
[`plugins/project-memory/README.md`](plugins/project-memory/README.md).

### utils

Small helpers for working with Claude Code.

- `brainstorming` asks one question at a time until it knows what you want and
  why, lays out the approaches, and writes a design spec to
  `docs/plans/YYYY-MM-DD-<topic>-design.md`, with a short part for the builder
  (the files touched and the five inputs most likely to break the change). After
  your approval the work goes straight from the spec to red tests and code; there
  is no separate implementation plan.
  See [`plugins/utils/skills/brainstorming/SKILL.md`](plugins/utils/skills/brainstorming/SKILL.md).
- `bg-claude-rc` starts an empty background session in the repository's git
  root with Remote Control on, named `<repo-slug>-<YYYYMMDD>-rc<N>`, and prints
  its link. Needs `jq`.
  See [`plugins/utils/skills/bg-claude-rc/SKILL.md`](plugins/utils/skills/bg-claude-rc/SKILL.md).
- `new-session-tab` writes a handover prompt to
  `./tmp/handover-<topic>-<date>.md` and opens a Supacode or cmux tab with a new
  session that starts from it. It reports `TAB-OK` only after a shell ran in the
  tab, and waits for the new session's `STARTED` message (a slash-command prompt
  sends one only if that command does).
  See [`plugins/utils/skills/new-session-tab/SKILL.md`](plugins/utils/skills/new-session-tab/SKILL.md).
- `one-by-one` takes one item at a time and asks about every point that changes
  behaviour; a new choice found while fixing becomes the next question.
  See [`plugins/utils/skills/one-by-one/SKILL.md`](plugins/utils/skills/one-by-one/SKILL.md).
- `review-page` serves a local page with one section per item and its
  screenshots, on 127.0.0.1 and with `--lan` for your phone. You comment per
  section (`ok`, `change`, `question`) and say "done"; the session reads the
  comments and turns them into fixes. You can remove any comment and edit your
  own. A separate tester agent checks the working behaviour first and writes its
  progress on the page, marked as its own. In accept mode you test deployed changes
  and mark each `Works` or `Problem`. The page is never published and grants no
  merge or push.
  See [`plugins/utils/skills/review-page/SKILL.md`](plugins/utils/skills/review-page/SKILL.md).
- `self-review` reads an output you just wrote back against its sources,
  revalidates each finding, fixes only the confirmed ones and reports each
  outcome. It runs no tests and does not replace a review by a fresh agent.
  See [`plugins/utils/skills/self-review/SKILL.md`](plugins/utils/skills/self-review/SKILL.md).
- `share-artifact` opens each artifact's Share dialog in your Chrome through a
  background agent and invites only the addresses not yet invited, as Commenter
  unless you ask otherwise. It never makes an artifact public or removes anyone.
  See [`plugins/utils/skills/share-artifact/SKILL.md`](plugins/utils/skills/share-artifact/SKILL.md).
- `systematic-debugging` finds the root cause before any fix: read the error,
  reproduce, trace the data back, one hypothesis at a time, a failing test, one
  fix, then the whole suite and a self-review.
  See [`plugins/utils/skills/systematic-debugging/SKILL.md`](plugins/utils/skills/systematic-debugging/SKILL.md).
- `test-driven-development`: no product code without a failing test first; after
  green only a local clean up of the new code, the full cleanup comes after the
  reviews.
  See [`plugins/utils/skills/test-driven-development/SKILL.md`](plugins/utils/skills/test-driven-development/SKILL.md).
- `writing-skills` applies the same cycle to skills: a test of the skill's
  required content first, and a pressure scenario for wording that must change
  how an agent behaves.
  See [`plugins/utils/skills/writing-skills/SKILL.md`](plugins/utils/skills/writing-skills/SKILL.md).
- These four are adapted from the superpowers plugin (MIT); see
  [`plugins/utils/skills/THIRD-PARTY-NOTICES.md`](plugins/utils/skills/THIRD-PARTY-NOTICES.md).
  With them installed, the superpowers plugin can be turned off:
  `claude plugin disable superpowers@claude-plugins-official --scope user`.

## Repository rules for other projects

Some rules must hold for everyone who works in a repository, not only for you:
when the clean-code skills run (after the code works and is reviewed), how
merged branches and agent worktrees are cleaned up, and that the TODO file
holds only open items. [`docs/repo-rules/`](docs/repo-rules/README.md) has one
template per rule. Copy them into a repository's `.claude/rules/`, fill them in
for that repository and commit them; Claude Code then loads them for everyone
who clones it. The README there gives the steps, what to fill in per template,
how to check that the rules load, and how to keep the copies current.

## Tests

```bash
./run-tests.sh
```

One suite per plugin area, all listed in `run-tests.sh`. The collector suite builds real throwaway repositories — squash
merges, refs deleted behind the clone's back, plans full of fenced blocks — and
asserts on the JSON. The pipeline suite asserts that the markdown really is the
source: a value edited in `BOARD.md` reaches the page, and the renderer never
reaches back into the JSON. The measure and boundaries suites measure fixtures
with known numbers and scratch packages that each break one boundary. The
revisions suite builds scratch repositories and checks `--at` and every
`--compare` verdict of both scripts. The skills suite checks every `SKILL.md`
frontmatter and the two manifests. The bg-claude-rc suite runs
`start.sh` against a stub `claude` and a temporary `HOME`, so it starts nothing.
The bgm-stress suite stubs the model run, plus one live run of the
real model through `uv` that skips when `uv` is not installed.
The new-session-tab suite runs `new-session-tab.py` against stub `supacode`,
`cmux` and `claude` binaries, so it opens no tab.
The captain suite checks the skill's text — every rule
R1–R24 with its `Why:` line, the budget of `SKILL.md`, the required CLI
strings and forbidden flags in the reference files, the web-search line in every
review prompt — and runs `audit-main.py` over small synthetic transcripts.
Those checks prove the text is there, not that the model follows it.

The TypeScript tests need `node` and the `typescript` package. They look for
it at `CLEAN_CODE_TS_PACKAGE`, then at `node_modules/typescript` in the repo
root, and skip with one line when neither is there. The root `package.json`
pins it as a test-only dependency: `npm ci` in the repo root installs it, and
`run-tests.sh` runs `npm ci` once by itself when it is missing. TypeScript 7
ships without the JavaScript compiler API that `measure-ts.mjs` loads, so the
pin stays on 5.x.

The Kotlin, Swift, Java and shell tests parse through tree-sitter.
`run-tests.sh` installs the core and each grammar once into
`tmp/clean-code-cache`; without network access those tests skip.

The narrated-video tests need `numpy`: when `python3` lacks it, `run-tests.sh`
re-runs itself under `uv run --no-project --with numpy`, and without `uv` it
says on stderr that those tests will skip.

```bash
BB_COLLECT=<path-to-another-collect.py> ./run-tests.sh
```

runs the same suite against another copy of the collector. That is how the suite
was shown to be red before the fixes it pins down. A test that has never failed
proves nothing.

## Layout

```
.claude-plugin/marketplace.json    the marketplace manifest
plugins/<name>/
  .claude-plugin/plugin.json       the plugin manifest
  skills/<name>/SKILL.md           the skill itself
  skills/<name>/*.py               scripts the skill runs
run-tests.sh                       runs every suite in tests/
tests/                             fixtures build real git repos; stubs fake `gh`
CHANGELOG.md                       what changed in each plugin version
docs/repo-rules/                   rule templates to copy into other repositories
```

## License

MIT, copyright Mentorano Ltd. See [`LICENSE`](LICENSE).
