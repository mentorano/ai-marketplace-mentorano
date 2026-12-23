# clean-code

Rules and measurement for clean code in Python and TypeScript, packaged as
nine Claude Code skills and two scripts: one for the shape of functions and
files, one for the import boundaries between modules. The shape script also
measures plain JavaScript files, the inline scripts of HTML pages, Kotlin
(Android, Gradle scripts), Swift (iOS, macOS), Java and bash scripts.
Terraform, SQL, Dockerfiles, Makefiles and CSS are not measured; the
section "Languages left out" says why.

Robert C. Martin's answer for agents is rules plus tool gates. The
constitution in `unclebob/swarm-forge` makes every pack install his CRAP,
DRY and mutation tools and forbids home-grown proxies, and the roles after
the coder run them as handoff gates: in the six-pack the `cleaner` runs
CRAP (10 or below) then DRY, and the `hardender` runs mutation, then CRAP
and DRY again. This plugin takes the measurement idea at a smaller scale
and inside one agent: it measures function length, cyclomatic complexity,
parameters, nesting depth and file size, and the imports that cross a
module boundary the wrong way, before it edits and after, and the
after-numbers may not be worse. That is the floor under the Boy Scout Rule,
which asks for cleaner, not merely no worse.

## Install

```bash
/plugin marketplace add mentorano/ai-marketplace-mentorano
/plugin install clean-code@ai-marketplace-mentorano
```

## Skills

| Skill | Loads when | Carries |
|---|---|---|
| `clean-code` | the code of a task works, its tests pass and its review is through; a refactor, a review, and a code-structure or Clean Architecture dependency audit | the process, the audit mode, the language-agnostic rules, three review passes, `architecture.md`, `rationalizations.md`, `measure.py`, `boundaries.py` |
| `architecture-fundamentals` | system architecture decisions or reviews, service/data boundaries, style selection and operational trade-offs | prioritized characteristics, coupling and data ownership, contextual style comparison, risks, ADRs and fitness functions; references based on Richards and Ford's second edition |
| `clean-code-python` | with `clean-code`: `.py` files, FastAPI, SQLAlchemy, Pydantic, pytest | Python shape of the rules, FastAPI layer defaults, per-layer smells |
| `clean-code-typescript` | with `clean-code`: `.ts` / `.tsx`, React, hooks, Vite, vitest | TypeScript shape of the rules, React layer defaults, per-layer smells |
| `clean-code-kotlin` | with `clean-code`: `.kt` / `.kts`, Android, Compose, coroutines, Gradle Kotlin scripts, Kotest | Kotlin shape of the rules, Android layer defaults, per-layer smells |
| `clean-code-swift` | with `clean-code`: `.swift`, SwiftUI, Swift concurrency, TCA, XCTest | Swift shape of the rules, SwiftUI and TCA layer defaults, per-layer smells |
| `clean-code-logging` | fix, audit or standardize application logs | Python JSON/GCP, readable browser console output, short fixed messages, named trailing values, stability ordering, privacy and runtime checks |
| `test-optimize` | faster or leaner tests without weaker testing: shared setups, parallel runs, shorter waits | use cases as the invariant, baseline and profile, merge and table rules, seven proof gates (use case IDs, executed tests, coverage, check-by-check review, mutations, a 10-run stress of the whole set, dropped-test table) |
| `e2e-use-cases` | use cases in `docs/testing`, e2e for each, runs on the test environment and production | use case file shape and tags, the e2e to use case map, the address as an argument, the run's own data, a register of what the run creates, cleanup on every exit and a row-by-row check, production only for the use cases tagged for it, the pass by hand after green e2e |

The project's own `CLAUDE.md` outranks every rule in the skills. The
language skills carry only what a linter cannot check; a rule that ruff,
typescript-eslint, `tsc --strict`, detekt, Android Lint, the Swift compiler or
SwiftLint enforces names the tool and stops.

## Architecture fundamentals skill

Run `/clean-code:architecture-fundamentals` with the decision or system to
review. For example:

```text
/clean-code:architecture-fundamentals Review checkout service and data boundaries; report only.
/clean-code:architecture-fundamentals Compare a modular monolith and coarse services for this product.
```

The skill starts from business drivers and available evidence, compares
feasible designs, and records costs, uncertainty, and verification. It
covers deployment, data, runtime, and team constraints beyond source
imports. A local refactor stays in clean-code. Similar domain models in
independent contexts need a coupling analysis before shared extraction.
Before an ADR or a review is handed over, the skill self-reviews it with
`utils:self-review` against the drivers and the evidence; that pass is not
the architecture review itself.

The source review covers all 27 chapters of *Fundamentals of Software
Architecture*, second edition (2025). The skill uses original synthesis,
not copied book content or universal style scores. Chapter anchors,
verified corrections, and adaptation limits are in
[`references/sources.md`](skills/architecture-fundamentals/references/sources.md).
The existing measurement thresholds and scripts remain unchanged.

## Logging skill

Run `/clean-code:clean-code-logging` to inspect and fix the current repository.
Add a path to limit the scope. Add `audit` for a report without edits:

```text
/clean-code:clean-code-logging
/clean-code:clean-code-logging backend frontend
/clean-code:clean-code-logging backend audit
```

The skill keeps each main message fixed and puts named values at the end.
Stable selectors precede outcomes, counts and timing. Free text uses single
quotes in the readable message; JSON fields retain normal JSON encoding.
Python backend logs use JSON suitable for GCP. TypeScript browser logs use
plain console text. Separate references cover Python, TypeScript and GCP,
including library access logs, exceptions, request context and verification.

## The scripts

### `measure.py` — shape

```bash
# everything under the paths
python3 "${CLAUDE_PLUGIN_ROOT}/skills/clean-code/measure.py" backend/app frontend/src

# only files that differ from main, plus untracked
python3 "${CLAUDE_PLUGIN_ROOT}/skills/clean-code/measure.py" backend/app --changed --base main

# same data as JSON, thresholds included
python3 "${CLAUDE_PLUGIN_ROOT}/skills/clean-code/measure.py" backend/app --json

# every function, not only offenders
python3 "${CLAUDE_PLUGIN_ROOT}/skills/clean-code/measure.py" backend/app --all

# the changed files against the merge-base with main, one verdict per function and file
python3 "${CLAUDE_PLUGIN_ROOT}/skills/clean-code/measure.py" backend/app frontend/src --changed --base main --compare

# the same, from the committed files only (another session's uncommitted work stays out)
python3 "${CLAUDE_PLUGIN_ROOT}/skills/clean-code/measure.py" backend/app frontend/src --changed --base main --at HEAD --compare
```

From a checkout of this marketplace, the same script is at
`plugins/clean-code/skills/clean-code/measure.py`.

`--at <ref>` reads the files from a git ref instead of the working tree;
`--compare [<ref>]` reads them a second time at `<ref>`, the merge-base
with `--base` by default, and judges each row: `new-over`, `crossed`,
`grew`, `fixed`, `still-over`, `new` for functions, the same for the
500-line cap plus `suppressions-up` for files, and one `VERDICT` line with
the counts. The files are mirrored into a temporary directory with the
repository layout, and every path prints from the repository root, so the
two sides pair up wherever the command runs from. `revisions.py` does the
mirroring and `compare.py` the verdicts.

Measured files: `.py`, `.ts`, `.tsx`, `.mts`, `.cts` (TypeScript), `.js`,
`.mjs`, `.cjs`, `.jsx`, `.gs` (Google Apps Script, which is JavaScript),
`.html`, `.kt`, `.kts`, `.swift`, `.java`, `.sh`, `.bash` and `.zsh`. A minified `.min.js` is build output
and is left out, and a directory walk skips generated trees: `node_modules`,
`dist`, `build`, `coverage`, `htmlcov`, `_build`, `_site`, `.gradle`,
`.build`, `Pods`, `DerivedData` and the like. It also skips copies of
other people's code: `vendor`, `third_party`, `third-party`, `ThirdParty`,
`bower_components`, and a directory whose name carries a release
(`three-0.170.0`, `jquery-3.7.1-dist`: a name, a dash and a dotted
version). A plain `lib/` is walked: in most repositories it holds the
project's own code. `--at` reaches the same files as the walk. A skipped
directory given by name is measured, and so is a file in one that
`--changed` lists. JavaScript, Kotlin and Swift
follow the TypeScript rules for what a function is and how it is counted.

A wrapper that runs a whole script is its top level, as in a shell script:
a function no function encloses that is called at once (`(() => { … })()`,
`!function () { … }()`), or handed to `$(…)` / `jQuery(…)` or to a
`DOMContentLoaded` or `load` listener of `document` or `window`. It is one
row named `<main>`, judged on cc and depth only; its length is the file
row's job. In a survey of 3 577 JavaScript files all 92 such wrappers were
over 20 lines, 65 over cc 10 and 43 over depth 2: before, each also printed
`grew` on every edit for its length alone. A named function inside it is
still a row of its own; a callback inside it belongs to it.

A function assigned to a property is a row of its own, named by the left
side as written: `Thing.prototype.play`, `module.exports`, `api.seek`,
`el.onclick`, `this.handler`. It is the same thing as an object-literal or
class property, which always were rows; counted inside its enclosing
function, a worse handler could hide behind a smaller one. The survey
found about 3 100 such assignments in 700 of 3 577 JavaScript files, most
of them event handlers (`onclick`, `onmessage`). This changes TypeScript
rows too: `this.handler = () => {}` in a constructor is now its own row,
and the constructor's cc no longer counts its branches. On the first
`--compare` across this change such functions print as `new`, and their
enclosing functions shrink.

Of an `.html` file the script measures each inline `<script>` the browser
runs as JavaScript: no `type`, a JavaScript MIME type such as
`text/javascript`, or `module`. A `src` script has its code in another
file, and a block of any other type (`application/json`,
`application/ld+json`, `importmap`, a template) is data, so neither is
measured. An inline script inside a `<template>` element is measured: it
is JavaScript that runs when the template is stamped into the page. An
event-handler attribute such as `onclick` is not. Each block is parsed on
its own and its rows print with the
`.html` file name and the line in that file. The file row of an `.html`
file counts the lines and suppressions of those inline scripts only, not
the whole file. The 500-line cap comes from a rule about source files; a
page is mostly markup and content, and a built page can carry a data block
of any size, so the whole-file count would flag long pages and say nothing
about the code in them.

A `.ts` or `.js` file that does not parse is a broken run, exit 2, so a
script that checks only the exit code sees a real syntax error. An inline
script of an `.html` file that does not parse does not break the run. A
page template is the usual case: `{{ value }}` inside a script is not
JavaScript until the page is rendered, and one such page would otherwise
stop every `--changed` run that includes it. The script is listed in an `UNPARSED` section with its line and the parser's
message, and counted as `unparsed_scripts` in `SUMMARY`, in the `VERDICT`
line and in the JSON, so a report cannot pass it over: its functions are in
no row. The sloppy-mode octal forms (`0755`, `"\033[0m"`) are not errors
for JavaScript: the parser complains but builds the whole tree, so those
files are measured. The TypeScript parser is stricter than a browser or
Node in a few other places, for example an HTML comment line in a legacy
script; such a `.js` file is a broken run too. TypeScript syntax in
JavaScript (a type annotation such as `x: number`, `private`) is checked by a
one-file grammar pass: a `.js` file with it is a broken run, an inline script
with it goes to `UNPARSED`. A `.js` or `.html` file that is not UTF-8 is measured
too, read one character per byte: only the structure counts, an old page
is often cp1251 or latin-1, and a letter of such an encoding stays a
letter, so an identifier still parses. A name with those letters prints in
the wrong letters. With `--compare`, a script
that did not parse on the before side has no before rows, so once it parses
its functions print as `new` or `new-over`; a `BEFORE` line with
`unparsed_scripts` above 0 says that those rows may be old functions.

Python goes through the stdlib `ast`. Everything else goes through
`measure-ts.mjs` and a `typescript` package. The target project's own
package is used when there is one, found in the nearest `node_modules`
above each file, so the parser matches what the project compiles. A plain
JavaScript site or a Python repository with some JavaScript has none, and
TypeScript 7 is the native compiler with no JavaScript API to parse with.
In both cases the script installs `typescript` 5.9.3 once into its own
cache directory and parses with that:

```text
~/.cache/clean-code/typescript-5.9.3/node_modules/typescript
```

`XDG_CACHE_HOME` is honoured, and `CLEAN_CODE_CACHE_DIR` moves the
directory; a relative path is read from the directory the command starts
in. The first run needs `npm` and network access; it prints one line
on stderr that names the package and the directory, installs with
`--ignore-scripts` into a staging directory and renames it into place, so
two sessions that start together do not see a half-written package. An
install that does not finish in 120 seconds is given up. Nothing is written
into the measured repository. The cache is not under the plugin
directory, because a plugin update replaces that directory. If the install
fails the script exits 2 and names the command to run by hand:

```bash
npm install --prefix ~/.cache/clean-code/typescript-5.9.3 --no-save typescript@5.9.3
```

A TypeScript project without its `node_modules` (a fresh worktree) is
parsed with the cached package as well. If a `.ts` file then fails to
parse, the error says that the cached parser read it and names `npm ci`,
because the project's own compiler may accept newer syntax. The files
that go through this parser need `node` on `PATH`; without it the run
stops, as it always did for TypeScript.

Kotlin, Swift and Java go through tree-sitter (`tree_functions.py`, with
the node types per language in `tree_rules.py`), and
bash scripts too (`shell.py`). Python has no parser for them, and the
alternatives measure less or need more: detekt, SwiftLint, PMD and
ShellCheck are toolchains with metrics of their own that count differently,
or none, and a hand-written lexer would get lambdas, string templates,
`when` and heredocs wrong. The script installs `tree-sitter` 0.27.0 and
the grammar a run needs, each once and only when a run first meets a file
of its language: `tree-sitter-kotlin` 1.1.0, `tree-sitter-swift` 0.7.4,
`tree-sitter-java` 0.23.5, `tree-sitter-bash` 0.25.1, `tree-sitter-zsh`
0.64.3. Each is a binary wheel in a directory of its own in the same cache:

```text
~/.cache/clean-code/tree-sitter-0.27.0-cpython-314-darwin-arm64/lib
~/.cache/clean-code/tree-sitter-bash-0.25.1-cpython-314-darwin-arm64/lib
```

A shell project fetches only the core and the bash grammar. A grammar
without a wheel for the platform stops only its own language: the run
exits 2 for a file of that language and names the command for that one
package. A new version of a grammar gets a new directory and leaves the
others in place; the older directory stays unused.

To keep the grammars current, run the maintenance check; it compares each
pin with PyPI and exits 1 when one is behind:

```bash
python3 plugins/clean-code/skills/clean-code/grammar_versions.py
```

A newer grammar may read what the pinned one lists as `UNPARSED`. Raising a
pin is an edit of `GRAMMARS` in `grammars.py`, then the tests and a recount
on real code, and the numbers in this README.

The name carries the Python version and the platform, because the core
package is a compiled extension for one of each. The first run needs
network access and `pip` in the Python that runs the script, or `uv` on
`PATH` when that Python has no `pip` (a uv environment); it prints one line
on stderr, installs into a staging directory with `--only-binary :all:` and
renames it into place, and gives up after 120 seconds. Nothing goes into
the measured repository or the running Python's own packages. If the
install fails the script exits 2 and names the `pip install --target`
command to run by hand.

What counts in Kotlin and Swift, kept the same as for TypeScript:

| | Kotlin | Swift |
|---|---|---|
| a function | `fun` (local and extension functions too), a secondary constructor, an `init` block, a property `get` or `set` with a body | `func`, `init`, `deinit`, a computed property (or its `get` and `set`), a `subscript`, `willSet` and `didSet` |
| not a function | a primary constructor, an interface or abstract `fun` without a body | a protocol requirement |
| a lambda or closure | measured on its own when assigned to a property or when no function encloses it (`val x by lazy { }`); otherwise part of its function | the same; a SwiftUI `body` is one computed property with its closures in it |
| a container | a lambda passed to `describe`, `context`, `group`, `given` or `feature` (and `xdescribe`, `xcontext`), a lambda passed to a supertype constructor (`DescribeSpec({ })`, `Spek({ })`), the `init` block of a class whose supertype is named `…Spec`, and in a `.gradle.kts` script every block except `doFirst` and `doLast`; a lambda assigned to a property (`val pick = { }`) is a function value, measured as everywhere | none |
| cc | `if`, each `when` entry except `else` (an entry with `1, 2 ->` counts once), `for`, `while`, `do-while`, `catch`, `&&`, `\|\|`, `?:` | `if`, `guard`, each comma between conditions, each `case` except `default` (a `case 1, 2:` counts once), `for`, each `where` after `for` or `catch` (a `case … where` is part of its `case`), `while`, `repeat`, `catch`, `?:`, `??`, `&&`, `\|\|` |
| depth | `if`, `when`, `try`, loops; an `if` used as a value counts too, as Kotlin has no ternary | `if`, `guard`, `switch`, `do`, loops |
| params | declared parameters; an extension receiver is none; `set(value)` is one; `it` is none | declared parameters; `$0` is none; a subscript's accessors take the subscript's |
| name | `Type.method`, `Type.Companion.method`, `Int.ext`, `outer.local`, `Type.prop.get` | `Type.method`, `Type.init`, `Type.prop.set`, `Type.prop.didSet`, an extension's methods under the extended type |

A container is what a `describe` block is in TypeScript: it is not
measured, and the lambdas inside it are measured as if it were not there.
So each Kotest or Spek test (`it("adds") { }`, `test("adds") { }`) is a row
of its own instead of one spec-long row. A container inside a function is
still part of that function. A Gradle script is configuration: `android { }`,
`dependencies { }` and `tasks.register("x") { }` give no row, a task action
(`doLast { }`) and a `fun` do. The cost: logic written straight into a
configuration block (`afterEvaluate { if (…) … }`,
`eachDependency { }`) is in no row. Swift has no container: XCTest and
Swift Testing write tests as functions.

A safe call (`?.`) is no branch, as `?.` is none in TypeScript; an else-if
stays at the depth of its `if`. Both grammars lag the compilers. On a large
macOS app the Swift grammar rejected about one file in a hundred that
compiles (regex literals, `nonisolated(unsafe)`, `()` as a value). On four
Android apps (about 500 Kotlin files) the Kotlin grammar rejected 7 files
(`open` as a name, some Compose calls with a trailing lambda); `1.1.0` is
its newest release. A file the grammar cannot read therefore does not break
the run, unlike a `.ts` file. Each region the grammar cannot read is listed
under `UNPARSED` with its line and counted in `unparsed_scripts`; the
function that holds such a region has no row, and every other function of
the file is measured.

Java follows the Kotlin rules, as the two languages share their shape:

| | Java |
|---|---|
| a function | a method with a body (a `default` interface method too), a constructor, a compact record constructor, a `static { }` block, a method of an anonymous class |
| not a function | an abstract or interface method without a body; an instance initializer block `{ }`, which is rare and has no name |
| a lambda | measured on its own when assigned to a field or variable (`Runnable r = () -> { }`) or when no method encloses it; otherwise part of its method |
| cc | `if`, each `case` except `default` (an arrow `case 1, 2 ->` counts once, each colon label `case 1:` once), `for`, enhanced `for`, `while`, `do`, `catch`, `?:`, `&&`, `\|\|` |
| depth | `if`, `switch`, `try`, loops |
| params | declared parameters, varargs too; a compact record constructor takes the record's components |
| name | `Type.method`, `Type.constructor`, `Type.static`, `Type.Inner.method`, `Type.method.run` for a method of an anonymous class in `method` |

On the Android plugins of one repository (22 files, 7 700 lines) the Java
grammar read every file. A Java region it cannot read is still listed under
`UNPARSED` and does not break the run, as for Kotlin and Swift: a grammar
is not the compiler.

Bash and zsh scripts (`.sh`, `.bash`, `.zsh`) are measured this way:

| | shell |
|---|---|
| a function | `name() { }` and `function name { }`; a function defined inside another is `outer.inner` |
| the top level | one row named `<main>`: the statements outside every function, judged on cc and depth only; a script of functions and comments has none |
| cc | `if`, `elif`, each `case` item except `*)`, `for`, `while`, `until`, the `?:` of an arithmetic expansion, `&&` and `\|\|` in a command list and inside `[[ ]]` |
| depth | `if`, `case`, loops; an `elif` stays at the depth of its `if` |
| params | the highest positional parameter the function reads (`$3`, `${3:-x}`); `$@` and `$*` are none, `$10` without braces is `$1` followed by a 0, and `$4` inside a single-quoted `awk` program is not an expansion |

Shell scripts keep most of their code at the top level: in a survey of 30
repositories, 77 % of the bash lines sat outside functions. So the top
level is a row of its own, `<main>`, as shellmetrics names it. Its lines are
the lines of its statements, its params the highest `$N` the script reads.
Only cc and depth are judged against the thresholds: the length of a script
is the file row's job (500 lines), and a script's positional arguments are
its command line, not a parameter list. In the survey a `<main>` row was
over cc 10 in 34 % of 352 bash scripts and over depth 2 in 11 %; judged on
length too, 66 % would have been flagged, mostly for length alone. Python
and JavaScript have no such row: their top level is mostly definitions.

A zsh script is measured with the same rules through `tree-sitter-zsh`: a
`.sh` or `.bash` file whose shebang names zsh (also through `env`), and a
`.zsh` file without a bash shebang. In zsh `$10` is the tenth parameter, and
`repeat N { }` is a loop. In the same survey 232 `.sh` files were zsh
scripts (9 300 lines); the bash grammar failed on 61 % of them on zsh
expansions such as `${(k)x}`, the zsh grammar on 4 %. A script without a suffix (`.githooks/pre-push`, `gradlew`) is
not measured either: telling it apart takes reading every suffix-less file
of a walk, and the survey found 15 such scripts, half of them generated
`gradlew` wrappers and test stubs. Of the bash scripts 4 % hold a region the
grammar cannot read (`exec 3<>/dev/tcp/…`, some nested expansions); such a
region is listed under `UNPARSED`, and the rest of the file is measured.

Suppressions: in Kotlin `@Suppress` (also with a use-site target: `@file:Suppress`, `@get:Suppress`), `@SuppressWarnings`
(detekt and ktlint 1.x suppress only through these), `@SuppressLint`
(Android lint), `//noinspection` (Android Studio) and the older
`ktlint-disable` comment; detekt has no comment form. In Swift
`swiftlint:disable` with its `:next`, `:this` and `:previous` forms, and
`swift-format-ignore`. `swiftlint:enable` ends a suppression and is not
one. In Java `@SuppressWarnings`, `@SuppressLint`, `@SuppressFBWarnings`,
`//noinspection`, `NOPMD` and `CHECKSTYLE:OFF` (or `CHECKSTYLE.OFF`). In
shell `# shellcheck disable=`, also after other keys of the same directive
(`# shellcheck shell=bash disable=SC2034`).

It never skips a language silently.

| Measure | Default | Flag | Source |
|---|---|---|---|
| lines per function | 20 | `--max-lines` | Clean Code ch. 3, "Small!": functions "should hardly ever be 20 lines long"; the Sparkle functions he holds up were two to four |
| cyclomatic complexity | 10 | `--max-cc` | McCabe 1976 and NIST SP 500-235 §2.5; Clean Code sets no number. Also the floor under the CRAP ≤ 10 gate every `swarm-forge` pack runs |
| parameters | 3 | `--max-params` | Clean Code ch. 3, "Function Arguments": more than three "requires very special justification" |
| nesting depth | 2 | `--max-depth` | Clean Code ch. 3, "Blocks and Indenting": indent level "not greater than one or two" |
| lines per file | 500 | `--max-file-lines` | Clean Code ch. 5, "Vertical Formatting": files typically 200 lines, upper limit 500 |
| suppressions | counted | — | Clean Code ch. 17, G4 "Overridden Safeties"; the reason on the line is the ESLint and typescript-eslint convention |

Every default except complexity is a ceiling Clean Code states, mapped onto
the script's counting: a function's lines run from its `def` or signature
to its last line, blanks and docstrings included; depth starts at 0 in the
function body and adds one per nested block, so depth 2 is the book's "one
or two" indent levels; `self` and `cls` are not parameters. Complexity is
McCabe's number, not his; the book gives none. A project that wants slack
sets the flags in its `CLAUDE.md`.

Complexity is the same definition for both languages: one plus each `if` /
`elif` / `else if`, each loop (a Python comprehension counts), each
`except` / `catch`, each `and` / `or` / `&&` / `||` / `??`, each conditional
expression, each `case`. Exit code is 0 whenever the measurement ran; the
numbers are the verdict.

CRAP itself is Savoia and Evans (Agitar, 2007) with a standard threshold of
30; it equals cyclomatic complexity only at full coverage, which is why 10
is the floor under Uncle Bob's gate. McCabe exempted a large `case`
statement that answers one question, and the `swarm-forge` cleaner says the
same; the script counts every arm, so a flat eleven-arm `match` alone
crosses 10. That is a finding to explain in the report, not to split into
helpers that take booleans the caller already knew.

Suppressions counted: `# noqa` and `# type: ignore` in Python, in comments
only; `eslint-disable`, `@ts-ignore`, `@ts-expect-error` and `as any` in
TypeScript, by text match, so a string that mentions `eslint-disable`
counts. JavaScript and inline HTML scripts count the same three comments
but not `as any`, which is TypeScript syntax and in JavaScript only occurs
in prose. Three other definitions differ slightly between the languages: a
Python `case _` counts as a case while a TypeScript `default:` does not;
each `if` filter inside a Python comprehension adds one; `with` blocks add
nesting depth in Python and have no TypeScript counterpart.

### `boundaries.py` — boundaries

```bash
# the whole package; point it at the package root, a subtree has incomplete cycles
python3 "${CLAUDE_PLUGIN_ROOT}/skills/clean-code/boundaries.py" backend/app

# rows from the files that differ from main; cycles still over the whole package
python3 "${CLAUDE_PLUGIN_ROOT}/skills/clean-code/boundaries.py" backend/app --changed --base main

# every module, layer and module edge, then the rows
python3 "${CLAUDE_PLUGIN_ROOT}/skills/clean-code/boundaries.py" backend/app --all

# the project's own names for the layers, the framework modules and the pure modules
python3 "${CLAUDE_PLUGIN_ROOT}/skills/clean-code/boundaries.py" backend/app --layers api,services,models,schemas,domain,parsers --core core,shared --domain domain,shared,parsers
```

`--at` and `--compare` work as for `measure.py`. With `--compare` the
report is the after side, followed by a `BEFORE` line with the SUMMARY at
the before ref and `VERDICT up=none` or the rule counts that went up, such
as `VERDICT up=upward:0->1`.

`measure.py` sees a function; it never reads an `import`, so a long handler
that builds several queries is green for it, and so are two modules
that import each other. `boundaries.py` reads every import with the stdlib
`ast` and places every file at (module, layer) from its path:
`app/billing/api/users.py` is module `billing`, layer `api`;
`app/api/users.py` in a flat layout is module `app`, layer `api`; a
directory that is no layer name is layer `root`, reported, never dropped.
Every import is then an edge between two places, and the measures count the
edges that point the wrong way. One package per run, with an `__init__.py`
in the root and in every directory under it: without the top one the files
land under a lower root, no import names it, and the script says so on
stderr next to a SUMMARY of zeros. Python only in this version; a
TypeScript file is a broken run that names `dependency-cruiser`.

| Measure | Rule | Definition | Source |
|---|---|---|---|
| `upward` | 0 | an import from `services`, `models` or `domain` to `api` | Clean Architecture ch. 22, the Dependency Rule |
| `cycles` | 0 | pairs of modules that import each other; the rarer direction is printed as the closing edges, the fix list | Clean Architecture ch. 14, the Acyclic Dependencies Principle |
| `cyclic_modules` | 0 | modules inside any cycle, pairs or longer (the strongly connected components of the module graph); a cycle through three modules has no pair and shows only here | ch. 14 |
| `core_outward` | 0 | an import from a `--core` module (`core`, `shared`) to a feature module; `main.py` is the composition root and is exempt | ch. 22; `architect.prompt` Phase 2 |
| `framework_in_domain` | 0 | `fastapi`, `sqlalchemy` or `starlette` imported under a `--domain` module or layer (`domain`, `shared`, `parsers`; `parsers` is also a default layer so a feature's `parsers/` counts) | ch. 22; `architect.prompt` Phase 2 |
| `sql_in_api` | 0 | files under `api/` with a statement that contains `select(`, `.execute(`, `.where(` or `func.`; text match inside each statement, sites per file, so one query over three lines is one site and a `SELECT 1` health probe is not the same row as a dozen queries | `architect.prompt` Phase 1; `clean-code-python` layer table |
| `http_in_services` | 0 | `fastapi` or `starlette` in the `ast` imports of a file under `services/`; imports, not text, because a comment that mentions `HTTPException` is not a finding | ch. 22; `clean-code-python` layer table |
| `ports` | counted | `Protocol` or `ABC` classes under `services/` or `domain/`; informational, the pattern the other services should follow | ch. 11 (DIP) |

Core modules and the package root are outside the cycle graph, because
their outward edges are already `core_outward`. The names come from the
project: `--layers`, `--core`, `--domain`, with the defaults from
`clean-code-python`, and the project's `CLAUDE.md` carries the flags the
same way it carries the thresholds. The script measures and stops there:
enforcement is `import-linter` (Python) and `dependency-cruiser` or
`eslint-plugin-import` (TypeScript), turned on by the project, as Clean
Architecture ch. 34 has Simon Brown say — let the tool enforce what the
folders only suggest.

## Sources

The skills carry no citations, so the rules stay short. This table says
where each rule comes from.

| Rule | Source |
|---|---|
| Names say what, not how | Clean Code ch. 2 "Use Intention-Revealing Names"; ch. 17 G20 "Function Names Should Say What They Do" and N2 "Choose Names at the Appropriate Level of Abstraction" |
| One job per function; sections are functions | Clean Code ch. 3 "Do One Thing", "Sections within Functions", the Stepdown Rule; ch. 17 G30 |
| No flag arguments | Clean Code ch. 3 "Flag Arguments"; ch. 17 F3; Fowler, bliki "FlagArgument" |
| No hidden side effects | Clean Code ch. 3 "Have No Side Effects", "Command Query Separation" (Meyer) |
| No duplication within a shared responsibility; evaluate cross-context sharing | Clean Code ch. 3 DRY, ch. 12 "No Duplication", ch. 17 G5; Clean Architecture ch. 16 and `architecture.md` Phase 4 distinguish independently changing concepts. Fundamentals of Software Architecture 2e ch. 7, 20 and 27 add the ownership, volatility and coupling trade-offs; the main skill now makes that boundary explicit |
| Errors are types | Clean Code ch. 7 "Use Exceptions Rather Than Return Codes", "Don't Return Null" |
| Comments explain why; what only for code you cannot rename; no IDs, names or dates | Clean Code ch. 4 "Good Comments", "Bad Comments", "Journal Comments", "Attributions and Bylines"; blog "Necessary Comments" (2017) |
| Dead code is deleted | Clean Code ch. 4 "Commented-Out Code"; ch. 17 C5, F4, G9 |
| Tests are code, one behaviour | Clean Code ch. 9 "Single Concept per Test"; sentence names: Dan North, "Introducing BDD"; no logic in tests: Meszaros, "Conditional Test Logic"; real dependencies: blog "When to Mock" (2014); one setup for the checks that share it: Meszaros, "Shared Fixture"; a long test of several checks is his "Eager Test" smell, accepted only on an expensive setup that no fixture can share |
| Reading the numbers | Clean Code ch. 3 "Argument Objects", "Switch Statements", "Blocks and Indenting"; ch. 17 G23; guard clauses: Fowler, "Replace Nested Conditional with Guard Clauses" |
| Architecture phases | `swarm-forge` `swarmforge/roles/architect.prompt` (six-pack, four-pack); Clean Architecture ch. 22, 23 |
| Vocabulary, dependency rule, boundaries | Clean Architecture ch. 17, 19, 22; DIP ch. 11 (stable concretions tolerated); ch. 20 for the framework-free request model; Clean Code ch. 8 for the map that may not cross |
| Automated checks | `architect.prompt`; Clean Architecture ch. 14 (no cycles), ch. 34 (Simon Brown: let the compiler enforce) |
| Boundary measures, audit mode | `architect.prompt` Phases 1 and 2; Clean Architecture ch. 14 (acyclic dependencies), ch. 22 (dependency rule), ch. 34 (let the tool enforce); the two greps of `clean-code-python` that became `sql_in_api` and `http_in_services` |
| Three review passes, revalidate before fix | this plugin. He prescribes no passes: for people his answer is pairing (The Clean Coder ch. 12), and his `swarm-forge` reviewer roles (`adversaries`, `squad`) run one review in the same concern order |
| Boy Scout floor | Clean Code ch. 1 "The Boy Scout Rule"; The Clean Coder ch. 1 |
| Python rules and layers | Google Python Style Guide; FastAPI docs; SQLAlchemy asyncio docs; ruff docs; `fastapi-best-practices` |
| TypeScript rules and layers | react.dev; TanStack Query docs and TkDodo; typescript-eslint docs; `labs42io/clean-code-typescript`; `bulletproof-react` |
| Kotlin rules and layers | Android Developers "Guide to app architecture" and "Coroutines best practices"; Kotlin docs (sealed classes, scope functions); Jetpack Compose docs (state hoisting); detekt rule docs |
| Swift rules and layers | The Swift Programming Language (concurrency); Apple SwiftUI docs (state and data flow, `task`); Point-Free's TCA docs; SwiftLint rule directory |

## Sample output

On a codebase that grew without these rules, expect roughly half of the
functions over at least one threshold. That is the starting point, not a
failure: the plugin exists to stop the numbers getting worse and to bring
touched files under the line one task at a time.

The `branch-board` plugin in this marketplace was written before these
rules and shows the same picture at a smaller scale:

```text
$ python3 plugins/clean-code/skills/clean-code/measure.py plugins/branch-board/skills/branch-board
FUNCTIONS over threshold (lines>20 cc>10 params>3 depth>2): 10 of 21
  lines    cc  params  depth  where
    311    73       0      5  plugins/branch-board/skills/branch-board/collect.py:229 main   [lines cc depth]
     98    23       2      2  plugins/branch-board/skills/branch-board/collect.py:129 parse_plan   [lines cc]
     66    28       1      4  plugins/branch-board/skills/branch-board/render.py:55 parse   [lines cc depth]
     57    16       2      4  plugins/branch-board/skills/branch-board/render.py:310 build   [lines cc depth]
     49    13       0      2  plugins/branch-board/skills/branch-board/board.py:108 main   [lines cc]
     46    20       1      3  plugins/branch-board/skills/branch-board/board.py:60 render_branch   [lines cc depth]
     35    10       1      3  plugins/branch-board/skills/branch-board/collect.py:92 strip_fences   [lines depth]
     12     5       1      3  plugins/branch-board/skills/branch-board/collect.py:345 main.in_window   [depth]
     24     3       3      1  plugins/branch-board/skills/branch-board/collect.py:21 git   [lines]
     23    10       1      1  plugins/branch-board/skills/branch-board/render.py:131 render_record   [lines]
FILES over 500 lines or with suppressions: 1 of 3
  lines  suppr  file
    543      0  plugins/branch-board/skills/branch-board/collect.py
SUMMARY functions=21 over_lines=9 over_cc=6 over_params=0 over_depth=6 files=3 over_file_lines=1 suppressions=0
```

A TypeScript test file used to show one `anonymous` row per top-level
`describe(() => { ... })` block, measured as one long function that owned
every `it()` inside it. Since 0.4.0 a `describe` block is a container and
is not measured; each `it`, `test` and hook is measured on its own and
named after its call and title, such as `it("adds numbers")`.

## Tests

```bash
./run-tests.sh
```

`tests/test_measure.py` measures fixtures with known numbers on both
languages and exercises `--changed` against a scratch git repository.
`tests/test_measure_js.py` does the same for a JavaScript fixture under
every JavaScript extension and for an HTML fixture with two inline scripts,
a JSON data block, a template block and a `src` script, and checks which
blocks count as code, the line each row prints, the `UNPARSED` listing, and
a legacy script and a cp1251 page.
`tests/test_typescript_cache.py` runs the first-use install with a stub
`npm` and an empty cache directory: one install, none on the second run,
nothing written into the measured directory, and the message when `npm` is
missing or the install fails. No test reaches the real `npm`.
`tests/test_boundaries.py` writes scratch packages that break one boundary
each — an upward import, a two-module cycle, a cycle through three modules,
`select(` in a handler, `fastapi` in a service, `sqlalchemy` under
`shared`, a port, and a clean tree — and asserts the SUMMARY counts and the
printed closing edges. The
TypeScript tests use the `typescript` package at `CLEAN_CODE_TS_PACKAGE`
when that variable is set, and otherwise the repository's own
`node_modules/typescript`, pinned in the root `package.json` as a
test-only dependency and installed by `npm ci` in the repository root;
`run-tests.sh` runs `npm ci` once by itself when it is missing. Without
either, or without `node`, they skip with one line that names both options.
`tests/test_revisions.py` builds scratch git repositories and checks
`--at` (uncommitted and untracked files stay out, `--changed` lists
committed changes only) and every `--compare` verdict, for both scripts.
`tests/test_measure_kotlin_swift.py` and `tests/test_measure_java_shell.py`
measure Kotlin, Swift, Java and shell fixtures with hand-computed rows,
the containers, the regions a grammar cannot read and the first-use
install of the grammars, faked by copying the cache `run-tests.sh` fills
once in `tmp/clean-code-cache`.
`tests/test_skills.py` checks every `SKILL.md` frontmatter.

## Languages left out

The rules of this plugin are about code: a function that does one thing,
few branches, few parameters, shallow nesting, a file a reader can hold.
A language without functions and branches gives these measures nothing to
count, and a file-size row alone duplicates what its own linter or its
conventions already keep in check.

**Terraform** is a description of infrastructure, not a program. It has no
functions: a module is the unit of reuse, and its "parameters" are input
variables that a reader looks up by name, not by position. Block nesting is
set by the provider's schema, not by the author. `for_each`, `count`,
`dynamic` blocks and conditional expressions are the closest thing to
branches; in the survey (129 files, 7 800 lines in three repositories) they
appeared about 140 times, nearly all one-liners, and no source gives a
threshold for them. A file-size row was considered and left out: the largest
file had 376 lines and the median 38, because Terraform is already split by
convention (`main.tf`, `variables.tf`, `outputs.tf`, one file per concern),
and the files held no scanner suppression to count (`tflint-ignore`,
`checkov:skip`, `tfsec:ignore`, `trivy:ignore`). What does go wrong in
Terraform is caught by `terraform validate`, `terraform fmt -check`,
`tflint` (deprecated syntax, unused declarations, provider rules) and
`checkov` or `trivy` (security). A walk skips `.terraform`, the modules and
providers `terraform init` fetches.

**SQL** in the survey (4 800 lines) was mostly table definitions and
migrations: data, not control flow. The 9 files with functions or triggers
are written in a dialect (PL/pgSQL) that needs its own grammar. `sqlfluff`
lints the SQL around a function, and reads its `$$ … $$` body as a string;
`plpgsql_check` checks the body. **Dockerfiles** are a linear build recipe with no
functions or branches; `hadolint` checks them. **Makefiles** hold targets
and macros (`define`, `$(call …)`) in Make's own language, and their recipes
are shell lines in a Make wrapper that the bash grammar cannot read as
scripts; `checkmake` checks them. **CSS** is declarations: its conditional
rules (`@media`, `@supports`) and the newer `@function` hold no control flow
of the kind these measures count; size and duplication are `stylelint`'s
job.

## Not in this version

Coverage-weighted CRAP, mutation testing, and cross-file duplicate
detection. Each needs a tool turned on in the target repo first. The
TypeScript import graph for `boundaries.py`: it needs the project's path
aliases and a layer vocabulary for a React app, and `dependency-cruiser`
already does the job there. Kotlin, Swift and Java imports for
`boundaries.py`: their module boundaries are build modules (Gradle modules,
SwiftPM targets, Xcode frameworks), where the build refuses an import the
declared dependencies do not allow (SwiftPM only with
`--explicit-target-dependency-import-check error`), and a cycle; a wrong
but declared dependency still builds and needs review. Inside one Swift module all files
share the module and import nothing from each other, so there is no import
to read. Package-level rules inside a Gradle module belong to
Konsist, ArchUnit or detekt rules in the project. Enforcement of the boundary counts: the script
measures, the project's `import-linter` or `dependency-cruiser` gates.
