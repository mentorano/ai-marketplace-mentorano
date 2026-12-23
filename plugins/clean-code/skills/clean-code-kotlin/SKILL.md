---
name: clean-code-kotlin
description: Use when .kt or .kts files are cleaned with the clean-code skill as the last step of a task (its use cases are done, its tests pass and its review is through), or for their refactor, code review or audit; covers Kotlin, Android, Jetpack Compose, coroutines, Flow, Room, a Gradle Kotlin build script, Kotest or JUnit. Not at the start of a feature or a fix. The Kotlin shape of the clean-code rules, with the layer defaults for an Android app and the per-layer smells that no linter catches.
---

# Clean Code — Kotlin and Android

Companion to the `clean-code` skill. That skill owns the process (it runs last,
on working code: measure, clean, measure again, verify, three review passes, report) and
`architecture.md` with the four architecture phases. This one says what the
rules look like in Kotlin and which smell lives in which layer of an
Android app. Rules that the compiler, ktlint, detekt's default rule set or
Android Lint enforce are not repeated here; where one borders a rule, the
rule names the tool and moves on.

The project's `CLAUDE.md` outranks every default here.

## Rules, Kotlin shape

- **`!!` carries a comment that says why the value cannot be null.** A
  value from Java (a platform type) gets its declared Kotlin type at the
  boundary, where the null check lives once. detekt's
  `UnsafeCallOnNullableType` flags `!!` only in a run with type resolution
  (`detektMain`, `detektTest`), not in the plain `detekt` task, and it
  cannot see the platform type.
- **Sealed types, not flags.** Two nullable fields that travel together, or
  a `Boolean` that switches the behaviour, are one `sealed interface` with a
  case per state. A `when` over it has no `else`: the compiler then names
  every place a new case must be handled, and an `else` would hide them.
- **A `data class` for a value, never a `Pair` or `Triple` across a public
  signature.** `first` and `second` say nothing at the call site.
- **Structured concurrency.** A coroutine runs in a scope that some
  lifecycle owns (`viewModelScope`, `lifecycleScope`, a scope the caller
  passes); no `GlobalScope`, no `CoroutineScope(Dispatchers.IO)` created in
  a method and dropped. The dispatcher is injected, so a test can pass a
  `TestDispatcher`. detekt has `GlobalCoroutineUsage` and `InjectDispatcher`
  in its coroutines rule set; check that they are active.
- **Cancellation passes through.** A `catch (e: Exception)` or
  `runCatching { }` around a suspend call also catches
  `CancellationException`, and the code after it runs on in a coroutine
  that is already cancelled (its next suspension throws again). Catch the
  specific exception, or rethrow `CancellationException` first.
- **State goes out read-only.** A `ViewModel` keeps `MutableStateFlow`
  private and exposes `StateFlow` (`asStateFlow()`); the UI collects with
  `collectAsStateWithLifecycle` or inside `repeatOnLifecycle`, so nothing
  collects while the screen is stopped.
- **A composable takes state and events, not a `ViewModel`.** The screen
  composable reads the `ViewModel`; everything below it takes plain values
  and lambdas (state hoisting), so it can be previewed and tested without
  one. A composable is a function: the `lines` threshold applies, and its
  trailing lambdas count toward it. Extract the part that owns its own state
  first.
- **Scope functions do one thing.** One `let`, `apply` or `also` deep, not a
  chain. `x?.let { … } ?: run { … }` is an `if`/`else` written so that the
  `run` also runs when the `let` returns null; write the `if`.
- **An extension function extends a type you do not own with something it
  lacks.** It is not a place to hide a dependency or a side effect that the
  receiver knows nothing about.
- **A build script holds configuration, not logic.** Repeated configuration
  goes into a convention plugin (`build-logic/`), versions into the version
  catalog (`gradle/libs.versions.toml`). `measure.py` measures a task action
  (`doLast { }`) and a `fun`; a branch written straight into a configuration
  block is in no row. Move it into a `fun` or a convention plugin that the
  same block calls, so it still runs at configuration time; `doFirst` and
  `doLast` are for work done when the task runs, and moving configuration
  there changes when it happens.
- **Tests: one behaviour, a sentence for a name.**
  `` fun `rejects an empty title`() ``, not `test3`. Coroutine code runs
  under `runTest` with the dispatcher the class takes.

## Layer defaults for an Android app

The project's `CLAUDE.md` overrides these names, and the app may be split
into Gradle modules by feature; the arrows hold either way.

```
ui/<feature>/   the screen composable, its ViewModel and its UiState; the ViewModel turns domain values into UiState
domain/         optional use cases and the app's own model types; plain Kotlin, no android.* import
data/           repositories and their sources: Room DAOs and entities, the HTTP service and its DTOs, the mappers to domain types
di/             the Hilt or Koin modules that wire the live implementations
```

Dependency direction: `ui` imports `domain` (or `data`'s repository
interfaces when there is no domain layer); `domain` imports nothing above
it and nothing from Android; `data` implements the interfaces and imports
no `ui`. A Room entity or a DTO that reaches a composable is Phase 3 in
`architecture.md`: the mapper belongs in `data`. When the layers are Gradle
modules, the build refuses an import that the module's declared
dependencies do not allow, and a cycle; a wrong but declared dependency
(`domain` on `ui`) still builds, so the direction needs review or a check.
Inside one module a package rule needs Konsist, ArchUnit or a detekt rule
(`architecture.md`, Automated checks).

| Layer | Smell | How it shows up |
|---|---|---|
| `ui/` composable | calls a repository, a DAO or the HTTP service | Phase 1 in `architecture.md`: the composable can no longer be previewed or tested without IO |
| `ui/` composable | takes a `ViewModel` below the screen level | the child cannot be previewed; pass the state and the lambdas |
| `ui/` ViewModel | holds an `Activity`, a `View` or a context tied to the screen | leaks the screen after a configuration change; the `Application` context of an `AndroidViewModel` does not, but an injected class that wraps the platform API keeps the ViewModel testable |
| `ui/` ViewModel | exposes `MutableStateFlow` or `MutableLiveData` | any caller can write the screen state |
| `ui/` | reads a Room entity or DTO field (`entity.created_at`) | Phase 3 in `architecture.md`: map in `data` |
| `domain/` | imports `android.*` or a framework type | the domain can no longer be tested on the JVM alone |
| `data/` | catches `Exception` around a suspend call without rethrowing `CancellationException` | the coroutine keeps running after its screen is gone |
| anywhere | `Dispatchers.IO` written into a class | a test cannot control the thread or the clock |

## Measuring

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/clean-code/measure.py" app/src/main --changed
```

The script parses `.kt` and `.kts` with tree-sitter, installed once into
its own cache. What counts as a function: `fun` (local and extension ones
too), a secondary constructor, an `init` block, an accessor with a body,
and a lambda assigned to a property or that no function encloses. A
lambda passed to a call (a Compose `Column { }`, `map { }`) belongs to its
function, adds its branches to it and adds no depth, so a long Compose
tree is one long function, which is the honest reading.

A Kotest or Spek block (`describe`, `context`, `group`, `given`,
`feature`, a spec's constructor lambda, the `init` of a `…Spec` class) is
a container: each test inside it is its own row, named after its call and
title (`it("adds two numbers")`). In a `.gradle.kts` script every block is
a container except `doFirst` and `doLast`. Valid Kotlin that the grammar
cannot read (`open` as a name, some calls with a trailing lambda) is
listed under `UNPARSED`, and the function that holds it has no row.

## What not to do

- Do not write a `Utils.kt` or `Helpers.kt`; a top-level function lives in
  the file of the type it serves, or in a file named for its job.
- Do not add an `else` to a `when` over a sealed type to make a warning go
  away; handle the new case.
- Do not silence a detekt rule with `@Suppress` without a reason after it;
  the measurement counts each `@Suppress`.
- Do not fix a leak by making a `ViewModel` field nullable and clearing it;
  remove the reference.
