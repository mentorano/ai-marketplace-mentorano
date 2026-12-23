---
name: clean-code
description: Use when a task is at its last step - its use cases are done, its tests pass and its review is through - or for a refactor that keeps behaviour, reviewing a diff or file for quality, auditing a codebase's code structure, or identifying where code quality should improve. Also use for "clean code", "refactor", "code smells", "is this clean", and Clean Architecture dependency audits. Measures function length, complexity, parameters, nesting, file size, and configured import boundaries before and after the cleanup. Not at the start of a feature or a fix. System architecture selection, runtime/data boundaries and operational trade-offs belong to architecture-fundamentals.
---

# Clean Code

## Overview

Code that works and code that stays workable are different deliverables.
This skill is the second one. It has three parts: a process that measures
the code before and after the cleanup with two scripts (`measure.py` for the
shape of functions and files, `boundaries.py` for the import graph), a
short set of rules that do not depend on the language, and three review
passes that run before the task is reported done.

The project's own `CLAUDE.md` outranks every rule here. When the two
disagree, follow the project and say so. This includes how the edit is
made: if the project's `CLAUDE.md` names an editing tool or forbids one,
that rule wins too.

**Core principle: the numbers come from `measure.py` and `boundaries.py`,
not from a feeling.** The scripts measure code shape and configured source
import rules. A clean result does not prove cohesion, data ownership,
runtime isolation, independent deployment, or system fitness.

## When to Use

- Last in a task that creates or edits source code: the use cases of the
  task are done, their tests pass and the review of the code is through.
  Not before: these rules are large, and loaded at the start they get in the
  way of the feature. Tests are missing or red → finish that first.
- A refactor that keeps behaviour. Tests that cover the code come first.
- Any review of a diff, a file, or a module.
- The user says "clean", "refactor", "smell", "too long", "too complex",
  "Uncle Bob", "SOLID", or "Clean Architecture".

Load the language skill for the file being edited: `clean-code-python` for
`.py`, `clean-code-typescript` for `.ts`, `.tsx`, `.mts` and `.cts`. Plain JavaScript
(`.js`, `.mjs`, `.cjs`, `.jsx`, `.gs`, an inline `<script>` in an `.html` file) has
no language skill of its own: the rules below apply as they are, and
`clean-code-typescript` is worth loading when the code is a React app.
`clean-code-kotlin` is the skill for `.kt` and `.kts`, `clean-code-swift`
for `.swift`. Java (`.java`) and shell (`.sh`, `.bash`) have no language
skill: the rules below apply as they are, and `measure.py` measures them.
`clean-code-kotlin` is worth loading for Java in an Android app. Read
`architecture.md`
— it holds the four architecture review phases — when the change touches a
module boundary, adds an import between layers, or adds a module. The
language skills cite its phases by number. Read `rationalizations.md` when
tempted to skip a rule.

For system design, architecture-style selection, service/data ownership,
deployment boundaries, or operational trade-offs, use the sibling
[`architecture-fundamentals`](../architecture-fundamentals/SKILL.md) skill.
A local source edit or import review does not require its full workflow.

## Process

**1. Measure.** The code of the task is written and its tests pass, so the
before is the merge-base, not the working tree. From the repo root, on the
files the task touched:

```bash
BASE="$(git merge-base main HEAD)"   # work committed straight on the trunk: the commit before the task
python3 "${CLAUDE_PLUGIN_ROOT}/skills/clean-code/measure.py" <paths> --changed --base "$BASE" --compare
git ls-tree -r -z --name-only "$BASE" -- <paths> |
  xargs -0 python3 "${CLAUDE_PLUGIN_ROOT}/skills/clean-code/measure.py" --at "$BASE" --all
```

The first command judges the change. Its `new-over`, `crossed`, `suppressions-up` and `grew` rows are the list to
clean; step 3 has the flags. It leaves out a function that is under every
threshold before and after, so the second command takes the full before-table
for the report. `git ls-tree` gives it only the files that existed then: a
new file has no before, and a task with only new files skips this command.
Do not measure a "before" on code that already holds the change.

`CLAUDE_PLUGIN_ROOT` is set by Claude Code to this plugin's directory. Use
it; a hard-coded path does not exist for a plugin install. If
`$CLAUDE_PLUGIN_ROOT` is empty the command looks for `/skills/...` and
fails. Check it first with `echo "$CLAUDE_PLUGIN_ROOT"`; if empty, use the
absolute path of the directory this `SKILL.md` sits in.

`measure.py` measures `.py`, `.ts`, `.tsx`, `.mts`, `.cts`, `.js`, `.mjs`,
`.cjs`, `.jsx`, `.gs`, `.html`, `.kt`, `.kts`, `.swift`, `.java`, `.sh`,
`.bash` and `.zsh` files. Any other file under the paths is left out (Terraform, SQL,
Dockerfiles, Makefiles and CSS are not measured; the plugin README gives
the reason for each), and so is a minified `.min.js`, which is build output; a directory
walk also skips generated trees such as `node_modules`, `dist`, `build`,
`htmlcov`, `_build`, `.gradle`, `.build`, `Pods` and `DerivedData`, and
copies of other people's code: `vendor`, `third_party`, `ThirdParty` and a
directory named after a release such as `three-0.170.0`. A skipped
directory given by name is measured. Of an
`.html` file it measures
the inline `<script>` blocks the browser runs as JavaScript (no `type`,
`text/javascript`, `module`): each function prints with the `.html` file
name and its line in that file. A `src` script and a data block
(`application/json`, `application/ld+json`, a template) are not code of the
file. The file row of an `.html` file counts only the lines and
suppressions of those inline scripts, not the whole file: the 500-line cap
is about source code, and a long page or a large data block is content.

TypeScript, JavaScript and inline scripts are parsed with a `typescript` package: the
project's own, from the nearest `node_modules` above the file, or, when the
project has none with a compiler API (a plain JavaScript site, a Python
repository with some JavaScript, a TypeScript 7 project), one that the
script installs once into its own cache, `~/.cache/clean-code`
(`CLEAN_CODE_CACHE_DIR` moves it). That first run needs `npm` and network
access and says on stderr what it installs. Nothing is written into the
measured repository. If the install fails, the error names the command to
run by hand.

Kotlin, Swift, Java and bash are parsed with tree-sitter, which the script installs
once into the same cache (`pip`, or `uv` when the Python has no `pip`; the
first run needs network access and says on stderr what it installs). The
counting follows the TypeScript rules: a lambda or closure is part of its
function unless it is assigned to a property or nothing encloses it, so a
Compose or SwiftUI block is measured with its function; an accessor, `init`
block, computed property, `subscript` and observer are functions. A Kotest
or Spek `describe { }` block and a Gradle script block are containers, as
`describe` is in TypeScript. Java follows the Kotlin rules. In a shell
script a named function is a function, and the top level is a `<main>` row
judged on cc and depth only (its length is the file row's job); params is
the highest `$N` the function reads; a zsh script (`.zsh`, or a zsh
shebang) goes through the zsh grammar with the same rules. Every grammar rejects some valid code: such a region is
listed under `UNPARSED` and the rest of the file is measured.
Suppressions counted: Kotlin
`@Suppress`, `@file:Suppress`, `@SuppressWarnings`, `@SuppressLint`,
`//noinspection`, `ktlint-disable`; Swift `swiftlint:disable` (also
`:next`, `:this`, `:previous`) and `swift-format-ignore`; Java
`@SuppressWarnings`, `@SuppressLint`, `@SuppressFBWarnings`,
`//noinspection`, `NOPMD`, `CHECKSTYLE:OFF`; shell `# shellcheck disable=`. The plugin README
has the full table.

For a refactor with no change yet, measure before its first edit with
`<paths> --all` and keep the whole table, not only the SUMMARY: the default
output lists only offenders, and a clean function you are about to touch
would otherwise have no before-row. A SUMMARY with `functions=0` measured
nothing. Do not keep it as a result; fix the paths and run again.

When the task touches more than one file or adds an import, run the second
script too, on the package root, not on the touched files alone:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/clean-code/boundaries.py" <package root>
```

It reads every import and counts the edges that cross a boundary the wrong
way: `upward`, `cycles`, `core_outward`, `framework_in_domain`,
`sql_in_api`, `http_in_services` (rows in "Reading the numbers" below). It
needs the whole package because a cycle is not a property of one file, and
one package per run. A SUMMARY with every count at 0 next to a note on
stderr measured nothing: the package is missing an `__init__.py`.
Python only in this version; a TypeScript tree is a broken run that names
`dependency-cruiser`. With the change already written, run it
twice with the same `BASE`: `--at "$BASE"` for the before-rows, and
`--base "$BASE" --compare` for the verdict, as in step 3.

**2. Clean.** Follow the rules below and the language skill, on the code of
the task only. The cleanup changes no behaviour and adds no feature; a bug
found on the way is fixed on its own, with a failing test first.

**3. Measure after.** Measure the same paths against the before:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/clean-code/measure.py" <paths> --changed --base "$BASE" --compare
```

`BASE` is the one of step 1; set it again, a variable does not last between
two shell calls. `--changed` keeps the files that differ from the merge-base
with `--base` (default `origin/main`, which measures nothing when the trunk
has another name). `--compare` measures those files a
second time at the merge-base (or at `--compare <ref>`) and judges every
function and file on its own, because a SUMMARY is a sum and hides a swap:
one function coming under a threshold and another crossing one leave the
counts unchanged. Put the paths before `--compare`, or the first path is
read as its ref. The last line is the verdict:

```text
VERDICT new_over=0 crossed=0 grew=1 fixed=0 file_new_over=0 file_crossed=0 file_grew=1 suppressions_up=0 unparsed_scripts=0
```

`unparsed_scripts`, in SUMMARY and in VERDICT, counts the inline scripts of
`.html` files the parser could not read. The report lists each one under
`UNPARSED` with its line. The run goes on, because a page template
(`{{ value }}` inside a script) is not JavaScript until it is rendered; but
the functions of that script are in no row. The same count holds the
regions of a Kotlin, Swift, Java or shell file that the grammar cannot
read: a grammar lags the compiler and rejects some valid code, so the run
goes on, the function that holds such a region has no row, and the rest of
the file is measured. A verdict of zeros next to
`unparsed_scripts` above 0 judged only part of the code. A `.ts` or `.js`
file that does not parse is a broken run, exit 2.

When another session or agent may have uncommitted work in the same tree,
add `--at HEAD`: the after side is then the committed files, and
`--changed` lists committed changes only, no untracked files. The same
goes for measuring a commit that is not checked out (`--at <sha>`).

When `boundaries.py` ran before, or the change touches more than one file,
run it with `--compare` over the whole package:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/clean-code/boundaries.py" <package root> --base "$BASE" --compare
```

It prints the after report, a `BEFORE` line with the merge-base SUMMARY,
and `VERDICT up=none` or the counts that went up. Run it without
`--changed`: its counts are only comparable whole-tree, and rows narrowed
to the changed files would hide a cycle the task closed elsewhere.
Revalidate increased boundary counts against the source and the project's
documented dependency policy. Introduced violations of that policy block
completion. A heuristic hit that the policy permits is reported with its
evidence and reason; do not change thresholds or policy merely to pass.
Where no project-specific policy exists, use the Clean Architecture rules
in `architecture.md` as this plugin's default.

The verdicts map to the rules below:

| Verdict | Meaning | Rule |
|---|---|---|
| `new-over` | a function or file the task created is over a threshold | blocks: split it; a test that "Tests are code" exempts passes the lines threshold with one sentence in the report |
| `crossed` | a touched function crossed a threshold it was under, or a file crossed 500 lines | blocks: split it; the same exemption for such a test's lines |
| `suppressions-up` | a file has more suppressions than before | each new one has its reason on the line, or it goes |
| `grew` | over before and after, and a measure that is over went up; for a file, over 500 lines and longer | one sentence in the report saying why, and what the split would be |
| `fixed` | was over, now under every threshold | report it |
| `still-over` | over before and after, not worse (shown with `--all`) | context, not a finding |
| `new` | a new function under every threshold (shown with `--all`) | nothing to do |
| `unparsed_scripts` | an inline script of an `.html` file, or a region of a Kotlin, Swift, Java or shell file, did not parse, so its functions were not measured | name each one in the report and say why; a syntax error is fixed and measured again, a page template or code the grammar does not know is reported as not measurable |

- No function the task touched crosses a threshold it did not cross before.
- A function the task created is under every threshold. A test that
  "Tests are code" exempts, new or touched, may pass the lines threshold
  only, with one sentence in the report that names it and its kind.
- A function the task touched that was already over a threshold either
  comes under it or is left with one sentence in the report saying why not.
- A file the task touched that was already over 500 lines does not grow,
  or the report says why in one sentence.
- Suppressions did not go up, unless each new one carries its reason.
- Every unparsed script is named in the report; none is passed over as a
  clean result.

A function is matched by file and name. A renamed function shows as a new
row, so judge a `new-over` row against the diff before calling it new. The
same holds when the `BEFORE` line has `unparsed_scripts` above 0: a script
that did not parse before had no rows, so its old functions print as new
once it parses.

If the code-shape verdict violates the rules above, the task is not done. Split the function,
extract the helper, flatten the nesting, then measure again. Not worse is
the floor; the Boy Scout Rule asks for a little cleaner, so bring a touched
function under a threshold when the change is small.

**4. Verify.** Run again the project's format and lint gate and the tests that
cover the touched files. If the project's `CLAUDE.md` names a gate or a
test command, that is the gate. Name the commands and their results in the
report. A green measurement proves shape, not behaviour.

**5. Review.** Three passes, in this order, each producing findings:

| Pass | Question | Typical finding |
|---|---|---|
| Correctness | Does it do what the task says? Edge cases, error paths, concurrency. | missing branch, swallowed error, off-by-one |
| Design | One job per unit? Dependencies point inward? Nothing leaks across a boundary? | rule in the adapter, DTO across a boundary, hidden side effect |
| Readability | Names, length, nesting, comments. | name says how not what, comment restates the code, an ID, a person or a date in a comment, flag argument |

Every finding is revalidated against the source before it is fixed. A
finding that does not survive the second look is reported as rejected, with
the reason. Report the outcome of every finding, fixed or rejected, so the
review's coverage is visible.

The three passes and the revalidate-before-fix rule are this plugin's own
process. Robert C. Martin prescribes no review passes: for people his
answer is pairing (The Clean Coder ch. 12), and his `swarm-forge` reviewer
roles list the same concerns in the same order — correctness, then
architecture and dependency direction, then local code quality — but as one
review with his four architectural phases, not three passes.

**6. Report.** The report is what you write back to the user, unless the
project says where reports go. It has four parts: (1) the before and after
SUMMARY lines and the VERDICT line, per script that ran; (2) the
`--compare` rows for every function the task created or touched, before
and after, in one table, and every boundary row the task added or
removed; (3) for each function still over a threshold, the one sentence
saying why and what the follow-up split would be; (4) the review findings
with their outcomes, fixed or rejected. Tables, not a sentence about
tables.

## Audit mode: code structure and source boundaries

The process above is built around a change. When there is no change —
"audit this codebase", "where should code quality improve", "check the code
structure", "is this Clean Architecture", or "build a code-quality backlog"
— the tools have no diff to narrow to, so run them
over the whole tree. A broader system-architecture audit also needs the
runtime, data, and operational analysis in `architecture-fundamentals`:

1. `measure.py <roots>` for the shape, `boundaries.py <package root>` for
   the boundaries. Both, always; a backlog built from one script inherits
   that script's blind spot. `measure.py` cannot see an import, and
   `boundaries.py` cannot see a 400-line function.
2. The four phases of `architecture.md`, in order, over the import graph
   the script printed (`--all` lists every module, layer and module edge).
   The script counts the edges; the phases say which edge is the fix and
   which is the accident.
3. Two lists that stay separate in the report: **shape** (from
   `measure.py`: functions over a threshold, files over 500 lines,
   suppressions) and **boundaries** (from `boundaries.py`: upward imports,
   cycles with their closing edges, core reaching out, framework in the
   domain, SQL in handlers, HTTP in services). A backlog built in audit
   mode has both sections, or it says why one is empty.

In audit mode every row is a review candidate, touched or not. Revalidate it
against the source and the project's intended boundaries before reporting
a confirmed defect. In task mode a row in a file the task did not touch is
context for the report, not a finding.
The audit measures; it does not enforce. When a count should become a
gate, the fix is the project's own checker (`import-linter` for Python,
`dependency-cruiser` or `eslint-plugin-import` for TypeScript), turned on
by the project, not a rule added to this skill.

## Rules that do not depend on the language

- **Names say what, not how.** `remainingBudget`, not `calc`. A name that
  needs a comment is the wrong name.
- **One job per function.** A function is a paragraph. If it has sections
  with comments as headings, each section is a function.
- **Small.** Under 20 lines, complexity under 10, at most 3 parameters,
  nesting at most 2. These are the script's defaults; the project may
  change them in its `CLAUDE.md`. The 20 counts raw lines, blanks and
  docstrings included: this skill's reading of "functions should hardly
  ever be 20 lines long", not a limit Uncle Bob set.
- **No flag arguments.** A boolean parameter that picks a path means two
  functions.
- **No hidden side effects.** A function named like a query does not write.
- **No duplication.** The second copy is the moment to extract, not the
  third, within a shared responsibility and change boundary. Across
  independently evolving domain contexts, similar code or data shapes do
  not automatically justify sharing. Compare duplication with volatility,
  ownership, and release/runtime coupling; preserve separate models when
  sharing would couple independent policies. Extract a stable common
  mechanism only when the shared dependency is justified. See
  `architecture.md` Phase 4.
- **Errors are types.** A domain error is a class in the domain, not a
  string, not a status code, not `None` with a comment.
- **Comments explain why.** Intent, a warning, a consequence the reader
  would not expect. Not what: the code says what, so a comment that
  restates the code is deleted and the reason it was written goes into a
  better name. Code you cannot rename (a regex, an obscure argument to a
  library call) is the one place a comment may say what it means. Most
  functions need no comment, and a comment that stays is short, usually
  one line. No history in a comment: no ticket, task, decision or
  review-finding ID (`PF1`, `TD97`, `Codex F3`, `BR-31`, `ZD24`), no name
  of who asked or decided, no date, no spec path cited as the source.
  That goes in the commit message, the spec and the docs, and `git log -S`
  finds it from the line. `* PF1 (Codex F3) + TD97: ...` keeps only the
  why, or goes.
- **Dead code is deleted.** Not commented out, not kept "in case".
- **Tests are code.** Same rules: one behaviour per test, not one
  assertion, a name that reads as a sentence, no logic in the test that
  needs its own test. A setup runs once for the checks that share it and
  do not influence each other: one behaviour's asserts in one test;
  different behaviours on a setup no test changes in a read-only fixture
  built once, with short tests; the same check with other data in a table
  (`it.each`, `parametrize`). Two kinds of test are exempt from one
  behaviour per test and from the 20-line threshold, from nothing else:
  the steps of one flow where each builds on the last, and independent
  checks on an expensive setup they write to, so no read-only fixture can
  share it (running servers, a seeded environment), where no check writes
  what another reads. Each check is a named step with a soft assert, and
  the test's name carries its use case IDs.
  `test-optimize` is the skill for a whole pass over a suite.

## Reading the numbers

| Measure | Threshold | What crossing it usually means |
|---|---|---|
| lines | 20 | sections (declarations, setup, loop, output) are several jobs; each section is a function of its own |
| cc | 10 | an `if` chain or `switch` doing N things; bury it once behind polymorphism, or extract each branch |
| params | 3 | arguments that travel together are a missing object; a flag argument is two functions |
| depth | 2 | nested blocks hide the normal flow; extract each block into a one-line call, or return early with a guard clause |
| file lines | 500 | more than one job in one file; split by responsibility, not by line count |
| suppressions | counted | each is a safety the code overrode on purpose; each needs a reason on the line |
| unparsed_scripts | 0 | an inline script of an `.html` file is not JavaScript the parser can read (a page template or a syntax error), or a Kotlin, Swift, Java or shell region uses syntax the grammar does not know; its functions are in no row |
| upward | 0 | a service, model or domain file imports `api`; the inner layer knows the handler, so the rule cannot be tested without HTTP; invert with a function the inner layer owns |
| cycles | 0 | two modules import each other; the printed closing edges are the rarer direction, the fix list; move the shared thing to a module both may import, or pass it in |
| cyclic_modules | 0 | modules inside any cycle, pairs or longer; a cycle through three modules has no pair and shows only here |
| core_outward | 0 | the framework module imports a feature; core cannot be reused and every feature change can break startup; the feature registers itself from the composition root (`main.py` is exempt) |
| framework_in_domain | 0 | `fastapi`, `sqlalchemy` or `starlette` under a domain or shared module; the rule cannot be tested without the framework; define a port there, implement it outside |
| sql_in_api | 0 | a handler builds a query (`select(`, `.execute(`, `.where(`, `func.`; text match, sites per file); the handler redoes the data-access job; move each query into a service or model function |
| http_in_services | 0 | a service imports `fastapi` or `starlette`; the service knows a status code or a request type; raise a domain error and translate it in the handler |
| ports | counted | `Protocol` or `ABC` under services or domain; informational, the pattern the other services should follow |

Thresholds change with `--max-lines`, `--max-cc`, `--max-params`,
`--max-depth`, `--max-file-lines`; the boundary names with `--layers`,
`--core`, `--domain`. Changing them for a project is a decision that goes
into that project's `CLAUDE.md`, not into a command line that nobody sees
again.

## Rules that keep the report honest

- The whole repository does not need to be green. The task's files must
  not get worse.
- Never edit a threshold to make a number pass.
- Never add a suppression to make a linter pass; fix the finding or write
  the reason on the line.
- A finding you rejected is reported as rejected. A finding you did not
  check is not reported as checked.
