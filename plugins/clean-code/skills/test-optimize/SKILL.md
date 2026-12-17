---
name: test-optimize
description: Use when asked to make the tests of a repository faster or leaner without weakening them, e.g. "/clean-code:test-optimize", "optimize the tests", "the tests are slow", "merge asserts that share a setup", "run the tests in parallel", "less test code, same coverage". Covers unit, integration and e2e suites in any language (vitest, jest, pytest, Playwright, JUnit, Kotest, XCTest, shell). Not for writing the tests of a new feature, and not for running e2e on a deployed environment (e2e-use-cases).
---

# Test optimize

Less test code and a shorter run, with every use case still covered and every check still able to fail. Time and
lines are the goal; the checks are the invariant. Each change is proved, not argued.

What real passes showed: runs 2 to 10 times faster, test code 7 to 18 % shorter. The time sat in fixed waits, timers
and suites that ran one after the other, far more than in repeated setup. A pass that cuts much more code than that is
read again, check by check, before anyone believes it.

## Hard rules

1. **Product code stays untouched.** Only test code, test config, fixtures, mocks, the scripts that run the tests and
   the test docs.
   A wait that only a product change can shorten (a timeout that is not configurable): propose the smallest seam
   (a setting with the same default) and a test that the default behaviour is unchanged, and make it only after the
   owner's yes. A product bug you find goes to the owner and the TODO file, not into this branch.
2. **No check is lost.** A test is dropped only with a row in the "dropped → proved by" table that names the test
   which fails for the same fault. Checks are merged only when none of them changes state that another one reads, in
   any order.
3. **A flaky test is fixed, never retried.** No retry options, no `--retries`, no loop that reruns a failing command
   until it passes. A time limit that gets tight under load is faked, made to wait for its condition, or raised for
   that test with the reason.
4. **Not done until every proof gate below is green.** "Coverage is the same" alone proves nothing: coverage counts
   lines that ran, not asserts that would fail.
5. **Work in a worktree of your own**, never in the main checkout: another session or the owner's installed tool may
   run from it.

## Steps

### 1. The use cases come first (entry gate)

The list of use case IDs is what the pass must keep. Find the repository's description of its functionality as use
cases, usually `docs/testing/*.md`, and the map from each test to its use case IDs (IDs in test names, or a coverage
table).

- **They exist:** read them whole. Their steps, expected results and negative cases are fixed for this pass: add to
  them, never rewrite them to fit the current code. A use case that the code contradicts goes to the report.
- **They are missing or partial:** write them first (the file shape of `e2e-use-cases`, step 1), from the code and the
  docs: one file per area or role, one heading per use case with an ID (two letters for the area plus a number), who
  does it, the steps, what is expected, the negative cases. Then put the use case IDs into the names of the tests that
  check them, or write the map. Commit this alone, before any optimization.
- **Audit:** for each use case, check its expected results and negative cases against the asserts that exist today.
  Write the gaps down as a separate list. Filling them is the owner's call, not part of this pass; a gap is never
  hidden by the optimization.

### 2. Baseline, written down before any change

Into one file in the branch (`docs/testing/test-optimize-<date>.md` or the repository's place for such notes):

- the wall time of each suite and of the whole run as CI or the deploy script runs it: the median of 3 runs;
- the list of test names per suite (the reporter's list output, sorted);
- the lines of test code per suite;
- the coverage per package or module, lines and branches (install the coverage tool without saving it when the
  repository has none);
- the use case IDs that the tests name.

### 3. Profile where the time goes

Sort the files and the tests by duration. Name the cause of the top ones:

| Cause | Typical sign | Fix |
|---|---|---|
| fixed wait, sleep, backoff, real timer | a test that lasts a round number of seconds | wait for the condition; shorten through an existing setting or a fake clock |
| suites or files run one after the other | CPU idle during the run; `fileParallelism: false`, pytest without `-n` or with `-n 0`, Playwright `workers: 1`, serial workspace scripts | run them at once, each with its own ports, home, database and temp dir |
| a process or disk sync per check | spawn, `fsync`, a new browser launched per test | one process or browser per worker; isolation stays per test (a new browser context, a transaction or a fresh schema per test) |
| the same expensive setup per test | `beforeEach` that builds what no test changes | build it once per file or worker (`beforeAll`, a module or session fixture) |

Write a short plan, the biggest win first, show it to the owner in a few lines and go on without waiting.

### 4. Change, one suite at a time, in pieces that can be reviewed alone

- **Waits.** Replace a fixed sleep with waiting for the condition it stood for. A negative check ("no second message
  within 5 s") keeps its whole observation window, real or on a fake clock that drives every timer involved; waiting
  for a condition would pass it at once. Keep at least one test with real time where the time itself is the
  requirement (a timeout, a retry delay).
- **Parallel.** Suites and workspaces at once; files in parallel with their own resources; the worker count of the
  runner; several browsers for e2e. A resource that cannot be split (one shared test environment with limits) keeps
  its suite serial, and the report says why.
- **Merge.** Checks that share a setup and do not influence each other run on that setup once. Pick the first shape
  that fits:
  1. one behaviour's asserts → one test;
  2. different behaviours on a setup no test changes → a read-only fixture built once per file or worker, and short
     tests or a table;
  3. different behaviours on an expensive setup that the checks write to, so no read-only fixture can share it
     (running daemons, a seeded environment, a signed-in browser) → one test whose name carries every use case ID it
     checks, one named step per check. Each check writes only state that no other check reads (its own records, its
     own user), so any order of the steps gives the same results. A setup the checks only read is shape 2, however
     expensive it is.

  In each shape every check runs and every failure is named: soft asserts (`expect.soft`, `pytest-check`,
  `assertAll`, `assertSoftly`); `test.step` names a step but stops at its first failing assert, so it does not replace
  them. A framework with no soft assert keeps the checks apart. The same check with other data becomes a table
  (`it.each`, `@pytest.mark.parametrize`, `@ParameterizedTest`). Copies of a setup become one fixture.
- **Keep apart:** checks where one changes what another reads; tests that need a different start state; two
  tests that guard two implementations of one rule.
- **Drop** only with its row in the "dropped → proved by" table. A test that can never fail (it asserts nothing, or
  its bad input is refused for another reason) is fixed or dropped, and named.

### 5. Proof gates, all of them, every time

1. **Use cases:** the same use case IDs before and after, or more.
2. **Executed tests:** the list of tests that actually ran and the outcome of each (passed, skipped, expected to
   fail), before and after, from the reporter. Every name that is gone is in the tables of gate 7. Every new `skip`,
   `xfail`, `todo`, `only` or file left out of a pattern is undone; one the owner accepts is named in the report.
3. **Coverage:** lines and branches per package, measured the same way, over all suites together, not lower. One suite
   may lose lines only when another suite of the same set still covers them; name each such place.
4. **Check by check:** an agent that did not write the change compares every changed test and every test that uses
   a changed fixture, mock, clock, timeout or config, old against new, assert by assert, and against the use case
   details. Every lost check is restored. The writer's own reading does not count.
5. **The tests still bite:** break the product code on purpose, one place at a time, a temporary edit undone after
   each run and never committed: at least one place per merged group (at least 10), plus a seeded random sample of
   mutations. Run the old and the new tests on each and write down which test failed and on which assert. A fault
   counts only when the expected assert fails; a fault that stops the build or the shared setup is invalid, and is
   replaced by another one. A fault that the old tests catch and the new ones miss is a lost check: restore it. A
   fault that both run past without a failing assert is listed as an old gap.
6. **No flake:** the whole set, all suites at once as CI or the deploy runs it, 10 runs in a row, at least 3 of them
   next to other load (a second test loop, a build). Zero failures. Stressing only e2e is not enough: unit tests with
   real processes or real git time out under the full parallel load. A test that failed 1 in N runs before its fix
   needs at least 3 × N clean runs of its suite after it.
7. **Tables:** "dropped → proved by", and every renamed or merged test (old name → new name).

### 6. Review, then clean code

Self-review with the skill `utils:self-review` (by hand when it is not in the Skill list), then a Codex review of the
diff (the repository's rule names the model and effort); fix the confirmed findings; tests green. Then the clean-code
pass on the changed test code (`clean-code`, the language skill), with "tests are code" as `clean-code` states it: a
test may pass 20 lines only in shape 3 of the merge rule or as the steps of one flow where each step builds on the
last; it is named in the report with one sentence. Elsewhere the read-only part of the setup moves into a fixture
built once per file. Tests again, review again. The proofs hold only for the code they ran on: after the cleanup and
after any later change to test code or test config, run gates 1, 2, 3, 6 and 7 again in full, and gates 4 and 5 for
every test the change touched. The report gives the numbers of that last run.

### 7. Report

Before / after table: time per suite and the whole, lines, test counts, coverage. Then the seven proofs with their
numbers, the two tables, the use case gaps from step 1, the product bugs found, and every point left open, each with
an ID. Close the TODO item with the numbers.

## Rationalizations

| Thought | Reality |
|---|---|
| "Coverage did not drop, so nothing is lost" | Coverage counts executed lines. A dropped assert leaves them executed. Gates 4 and 5 find it. |
| "I merged them carefully myself" | The writer misses its own drops. An independent check-by-check reading found lost checks in real runs. |
| "e2e passed 10 times, the unit tests are fast" | Unit tests with real processes timed out only under the full parallel load, days later. Stress the whole set. |
| "It flakes once in 20, add a retry" | A retry hides the race until production. Fix the wait or the shared resource. |
| "The merged test is over 20 lines, split it" | Split it only behind a read-only fixture built once per file, so the setup is not repeated. Shape 3 of the merge rule and the steps of one flow stay in one test. |
| "A small product change would make this much faster" | Propose it with its seam and its test; make it only after the owner's yes. |
| "These two tests look the same, drop one" | Only with the test that fails for the same fault, named in the table. |
| "Only 10 % less code, I should cut more" | 7 to 18 % is what real passes reached. The time is the win; deeper cuts need the check-by-check reading first. |

## Red flags: stop and look again

- Test count down by more than a third, or code down by more than a quarter.
- A diff in a product file (not a test file) under `src/` or any other product path.
- A new `retry`, `retries`, `flaky` or a raised global timeout.
- A proof gate reported as "skipped", "not needed" or "same as before" without numbers.
- A use case ID that is in the baseline and not in the final list.
