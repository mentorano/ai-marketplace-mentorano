---
name: test-driven-development
description: Use when implementing any feature or bugfix, before writing implementation code
---

# Test-Driven Development (TDD)

Adapted from the superpowers plugin (MIT), see [`../THIRD-PARTY-NOTICES.md`](../THIRD-PARTY-NOTICES.md).

## Overview

Write the test first, watch it fail, then write the minimal code that makes
it pass.

**Why the order matters:** a test you never saw fail may test nothing. One
written after the code passes at once, and tends to check the cases you
remembered while writing the code, not the ones you forgot.

## When to Use

New features, bug fixes, refactoring and behavior changes. For a refactor
the existing tests are the net: run them first, and add the missing ones
before you move code.

It does not fit a throwaway prototype, generated code or a plain
configuration value. Ask your human partner before you skip it, unless they
already agreed (a spike, for example). A configuration change that changes
behavior is a behavior change.

## When the Code Came First

Sometimes the code is already there: a spike that worked, a session you took
over, a fix found while exploring. Keep the code. Then prove the test the
other way round: write it, take the change out, watch the test fail, put the
change back, watch it pass. Take the change out so that nothing is lost (a
commit first, or the reverse edit), and never discard code you did not write.

For the next behavior, go back to test first.

## Red-Green-Refactor

```dot
digraph tdd_cycle {
    rankdir=LR;
    red [label="RED\nWrite failing test", shape=box, style=filled, fillcolor="#ffcccc"];
    verify_red [label="Verify fails\ncorrectly", shape=diamond];
    green [label="GREEN\nMinimal code", shape=box, style=filled, fillcolor="#ccffcc"];
    verify_green [label="Verify passes\nAll green", shape=diamond];
    refactor [label="REFACTOR\nLocal clean up", shape=box, style=filled, fillcolor="#ccccff"];
    next [label="Next", shape=ellipse];

    red -> verify_red;
    verify_red -> green [label="yes"];
    verify_red -> red [label="wrong\nfailure"];
    green -> verify_green;
    verify_green -> refactor [label="yes"];
    verify_green -> green [label="no"];
    refactor -> verify_green [label="stay\ngreen"];
    verify_green -> next;
    next -> red;
}
```

### RED - Write Failing Test

Write one minimal test showing what should happen.

<Good>
```typescript
test('retries failed operations 3 times', async () => {
  let attempts = 0;
  const operation = () => {
    attempts++;
    if (attempts < 3) throw new Error('fail');
    return 'success';
  };

  const result = await retryOperation(operation);

  expect(result).toBe('success');
  expect(attempts).toBe(3);
});
```
Clear name, tests real behavior, one thing
</Good>

<Bad>
```typescript
test('retry works', async () => {
  const mock = jest.fn()
    .mockRejectedValueOnce(new Error())
    .mockRejectedValueOnce(new Error())
    .mockResolvedValueOnce('success');
  await retryOperation(mock);
  expect(mock).toHaveBeenCalledTimes(3);
});
```
Vague name, tests mock not code
</Bad>

**Requirements:**
- One behavior
- Clear name
- Real code (no mocks unless unavoidable)

### Verify RED - Watch It Fail

```bash
npm test path/to/test.test.ts
```

Confirm:
- Test fails (not errors)
- Failure message is expected
- Fails because feature missing (not typos)

**Test passes?** You're testing existing behavior. Fix test.

**Test errors?** Fix error, re-run until it fails correctly.

### GREEN - Minimal Code

Write simplest code to pass the test.

<Good>
```typescript
async function retryOperation<T>(fn: () => Promise<T>): Promise<T> {
  for (let i = 0; i < 3; i++) {
    try {
      return await fn();
    } catch (e) {
      if (i === 2) throw e;
    }
  }
  throw new Error('unreachable');
}
```
Just enough to pass
</Good>

<Bad>
```typescript
async function retryOperation<T>(
  fn: () => Promise<T>,
  options?: {
    maxRetries?: number;
    backoff?: 'linear' | 'exponential';
    onRetry?: (attempt: number) => void;
  }
): Promise<T> {
  // YAGNI
}
```
Over-engineered
</Bad>

Don't add features, refactor other code, or "improve" beyond the test.

### Verify GREEN - Watch It Pass

```bash
npm test path/to/test.test.ts
```

Confirm:
- Test passes
- Other tests still pass
- Output pristine (no errors, warnings)

**Test fails?** Fix code, not test.

**Other tests fail?** Fix now.

**"Other tests" means the project's suite, not just your file.** A
green run of the test you wrote is not a green suite. Before you call
the change done, run the project's test command (bare `pytest`,
`npm test`, `cargo test` — whatever the repo uses) even when your task
named only one test file. A scope statement in your task bounds the
deliverable, not your verification. Any failure that run shows —
including one you didn't cause — goes in your report by name; a red
test you watched scroll past and didn't mention is a report falsified
by omission.

### REFACTOR - Local Clean Up

After green only, and only names and duplication in the code you just
wrote, without loading the clean-code skills:
- Remove duplication in the new code
- Improve the names you just chose

Keep tests green. Don't add behavior. The full cleanup (structure,
helpers, the clean-code rules) comes once, after the code works and is
reviewed: the repository's Clean Code Last rule, where it has one.

### Repeat

Next failing test for next feature.

## Good Tests

| Quality | Good | Bad |
|---------|------|-----|
| **Minimal** | One behavior. "and" in name? Split it. Only checks on an expensive setup the checks write to (running daemons, a seeded environment, a signed-in browser), where each check writes only state no other check reads, may share one test, by `clean-code:test-optimize`'s merge rule: soft asserts, every check named. Checks that depend on each other stay apart, and a setup the checks only read becomes a shared fixture with separate tests. | `test('validates email and domain and whitespace')` |
| **Clear** | Name describes behavior | `test('test1')` |
| **Shows intent** | Demonstrates desired API | Obscures what code should do |

When writing or changing any test, read [writing-good-tests.md](writing-good-tests.md) for the rules that keep tests honest:
- Name the production change that would make the test fail — before writing it
- Assert on real behavior, never on mock behavior
- Keep test-only code in test utilities, out of production classes
- Understand a dependency's side effects before mocking it

## Where It Usually Slips

- **"Too simple to test."** Simple code breaks too, and its test is short.
- **"I tested it by hand."** Nobody can run that again after the next change.
- **"The test is hard to write."** Often the interface is hard to use. Look at
  the design before you add mocks.
- **"The existing code has no tests."** Cover the part you change, not the file.

## Example: Bug Fix

**Bug:** Empty email accepted

**RED**
```typescript
test('rejects empty email', async () => {
  const result = await submitForm({ email: '' });
  expect(result.error).toBe('Email required');
});
```

**Verify RED**
```bash
$ npm test
FAIL: expected 'Email required', got undefined
```

**GREEN**
```typescript
function submitForm(data: FormData) {
  if (!data.email?.trim()) {
    return { error: 'Email required' };
  }
  // ...
}
```

**Verify GREEN**
```bash
$ npm test
PASS
```

**REFACTOR**
Rename `data` if a better name shows up. Extracting validation for
multiple fields waits for the cleanup after the review.

## Before You Report It Done

- Each new behavior has a test, and you saw it fail for the expected reason
  (the feature was missing, not a typo).
- Edge cases and error paths of the task are covered.
- Tests use real code; a mock stands only for something slow or external.
- The project's suite passes, and its output has no new errors or warnings.

A line you cannot confirm goes into the report as it is.

## When Stuck

| Problem | Solution |
|---------|----------|
| Don't know how to test | Write wished-for API. Write assertion first. Ask your human partner. |
| Test too complicated | Design too complicated. Simplify interface. |
| Must mock everything | Code too coupled. Use dependency injection. |
| Test setup huge | Extract helpers. Still complex? Simplify design. |

## Bugs

A bug fix starts with a test that reproduces the bug. It proves the fix and
keeps the bug from coming back. When no automated test can reproduce it, say
so and give the manual steps that show the fix.
