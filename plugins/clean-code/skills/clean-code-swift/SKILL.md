---
name: clean-code-swift
description: Use when .swift files are cleaned with the clean-code skill as the last step of a task (its use cases are done, its tests pass and its review is through), or for their refactor, code review or audit; covers Swift, SwiftUI, UIKit, AppKit, Swift concurrency (async/await, actors, Sendable), The Composable Architecture (TCA), XCTest or Swift Testing. Not at the start of a feature or a fix. The Swift shape of the clean-code rules, with the layer defaults for a SwiftUI or TCA app and the per-layer smells that no linter catches.
---

# Clean Code — Swift and SwiftUI

Companion to the `clean-code` skill. That skill owns the process (it runs last,
on working code: measure, clean, measure again, verify, three review passes, report) and
`architecture.md` with the four architecture phases. This one says what the
rules look like in Swift and which smell lives in which layer of a SwiftUI
or TCA app. Rules that the compiler (with strict concurrency checking) or
SwiftLint's default rules enforce are not repeated here; where one borders a
rule, the rule names the tool and moves on.

The project's `CLAUDE.md` outranks every default here.

## Rules, Swift shape

- **No force unwrap outside tests.** `!`, `try!` and `as!` crash where a
  `guard let … else { return }` would have said what was missing. SwiftLint
  flags `force_try` and `force_cast` by default; `force_unwrapping` is
  opt-in, so turn it on.
- **Enums with associated values, not flags.** Two optionals that travel
  together, or a `Bool` that switches the behaviour, are one `enum`. A
  `switch` over the project's own enum has no `default`: the compiler then
  names every place a new case must be handled. A system enum gets
  `@unknown default`.
- **A `struct` unless identity matters.** A class is for something with
  identity or a lifetime (a cache, a connection, an observable model), and
  it is `final` unless it is built to be subclassed.
- **A protocol per seam, not per type.** A protocol earns its place where a
  test or a second implementation swaps the dependency (a network client, a
  clock). One protocol for each class, used once, is indirection.
- **async/await in new code.** A completion handler is wrapped once at the
  boundary (`withCheckedThrowingContinuation`), not passed through layers.
  UI types are `@MainActor`; `DispatchQueue.main.async` inside async code
  is the old answer to the same question: the caller cannot await it, and
  its work runs later, after the current function goes on.
- **Work is cancelled with its view.** Start async work in a view with
  `.task { }`, which SwiftUI cancels when the view goes away, not with a
  `Task { }` in `onAppear`. A long loop calls `try Task.checkCancellation()`.
- **Every escape from the concurrency checks says why.**
  `nonisolated(unsafe)` and `@unchecked Sendable` turn the compiler's
  data-race checks off for one declaration; `@preconcurrency import` turns
  the `Sendable` errors about an older module's types into warnings or
  hides them, depending on the language mode. Each carries a comment that
  says what makes it safe. `measure.py` does not count them, so the review
  does.
- **`try?` drops the error; it carries a reason.** An empty `catch { }` is
  the same drop without the reason. Errors that cross a layer are a typed
  domain error, not the underlying `URLError` or database error.
- **A view's `body` is one function.** It is a computed property, so the
  script measures it with every closure in it. Extract a part into its own
  `View` struct: it gets its own `body`, its own inputs, and SwiftUI can skip
  it when its inputs did not change. A computed property that returns
  `some View` shortens the body but keeps the same dependencies.
- **One owner per piece of state.** The view that creates an observable
  model owns it (`@State` with `@Observable`, `@StateObject` before it); a
  view that receives one does not own it (a plain property, `@Bindable`, or
  `@ObservedObject`). `@State` is `private`.
- **In TCA, effects live in the reducer.** The view sends actions and reads
  state; side effects run in `.run { send in … }` with dependencies taken
  through `@Dependency`, so a `TestStore` can replace them. An action names
  what happened (`saveButtonTapped`), not what to do (`save`).
- **Tests: one behaviour, a sentence for a name.**
  `@Test("rejects an empty title")` or `func testRejectsAnEmptyTitle()`. A
  TCA feature is tested with a `TestStore`, which by default fails on a
  state change the test did not assert, on an action an effect sent that the
  test did not receive, and on an effect still running at the end. An
  effect that finishes without sending an action passes unseen: assert what
  it did through the test value of its dependency.

## Layer defaults for a SwiftUI or TCA app

The project's `CLAUDE.md` overrides these names, and the app may be split
into SwiftPM targets by feature; the arrows hold either way.

```
Features/<Name>/   one screen: its View and its model (an @Observable view model, or a TCA reducer with State and Action)
Domain/            the value types the app reasons about; no SwiftUI, UIKit or AppKit import
Clients/           network, persistence and system APIs behind a protocol or a TCA dependency client, with live and test values
App/               the composition root: the app entry point that wires the live clients
```

Dependency direction: `Features` import `Domain` and the client
interfaces; `Clients` import `Domain`; `Domain` imports nothing above it;
nothing imports `App`. A view that calls `URLSession` or a database is an
adapter in the wrong folder. A view that reads a wire field
(`dto.created_at`) is Phase 3 in `architecture.md`: map in the client.
When features are SwiftPM targets, the build refuses a cycle, and refuses an
import the target's declared dependencies do not allow only with
`--explicit-target-dependency-import-check error`; a wrong but declared
dependency still builds, so the direction needs review. Inside one target
all files share one module and import nothing from each other, so the
arrows there rest on review too.

| Layer | Smell | How it shows up |
|---|---|---|
| `Features/` view | calls `URLSession`, a database or a file API | Phase 1 in `architecture.md`: the view can no longer be previewed or tested without IO |
| `Features/` view | logic in `body` (`if user.role == .admin && …` deciding what is allowed) | the rule belongs in the model; the view renders its result |
| `Features/` view | starts work with `Task { }` in `onAppear` | the work outlives the view; use `.task { }` |
| `Features/` model | holds a `View`, a `UIViewController` or a UIKit or AppKit type | the model can no longer be tested without the UI |
| `Features/` TCA reducer | calls a client directly instead of through `@Dependency` | a `TestStore` cannot replace it |
| `Clients/` | returns the wire type or throws the transport's error | Phase 3 in `architecture.md`: map at the boundary |
| `Domain/` | imports SwiftUI, UIKit or AppKit | the domain is tied to one UI framework |
| anywhere | a UI type without `@MainActor`, or `DispatchQueue.main.async` in async code | without the annotation the compiler cannot check which thread touches the UI; the dispatch runs later and cannot be awaited |

## Measuring

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/clean-code/measure.py" Sources --changed
```

The script parses `.swift` with tree-sitter, installed once into its own
cache. What counts as a function: `func`, `init`, `deinit`, a computed
property (or its `get` and `set`), a `subscript`, `willSet` and `didSet`,
and a closure assigned to a property or that no function encloses. A
closure passed to a call (a SwiftUI `VStack { }`, `map { }`) belongs to its
function, adds its branches to it and adds no depth, so a SwiftUI `body` is
one function with all its closures, which is the honest reading. XCTest and
Swift Testing write tests as functions, so there is no container.

The grammar lags the compiler: valid Swift it cannot read (regex literals,
`nonisolated(unsafe)`, `()` as a value) is listed under `UNPARSED`, and
the function that holds it has no row. Suppressions counted:
`swiftlint:disable` (with `:next`, `:this`, `:previous`) and
`swift-format-ignore`.

## What not to do

- Do not write a `Utils.swift` or `Helpers.swift`; an extension lives in a
  file named for the type and the job (`Date+ISO8601.swift`).
- Do not add `default` to a `switch` over the project's own enum to make it
  compile; handle the case.
- Do not silence a SwiftLint rule with `swiftlint:disable` without a reason
  after it, and close the region with `swiftlint:enable` or use `:next`.
- Do not mark a type `@unchecked Sendable` to make a concurrency error go
  away; make it an actor, make it immutable, or isolate it to the main
  actor.
