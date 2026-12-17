---
name: e2e-use-cases
description: Use when asked to describe a product's functionality as use cases in docs/testing, to cover every use case with end-to-end tests, or to run e2e against a deployed test or production environment and clean up the test data after, e.g. "/clean-code:e2e-use-cases", "write the use cases", "e2e for every use case", "run the e2e on test and prod", "clean the test data after the prod run". Not for making existing tests faster (test-optimize).
---

# e2e for every use case, on test and on production

The product's functionality is written down as use cases with IDs, every use case has an end-to-end check, and the
same checks run against the test environment and against production, leaving production as it was. A green e2e run
is not the end: a pass by hand in a real browser follows.

## Hard rules

1. **Starting this skill is the owner's yes for production.** The owner who starts it, or starts the session or run
   that it is part of, has decided that its production run may go. No second question is asked. On production run
   only the use cases that the docs tag `[prod: read]`, `[prod: own data]` or `[prod: partial: <last step>]`, the last
   no further than its step; `[prod: no]` never runs there.
2. **On production only the run's own data is written.** A row is the run's own only when it carries the run's unique
   prefix in a field that users cannot set or copy (the e-mail of an account the run created, a column only the server
   writes), or belongs to an account whose such field carries the prefix, checked in the same statement (`owner_id IN
   (SELECT id FROM users WHERE email LIKE 'e2e-<run id>-%')`), never through a stored id. An id alone is no proof: an
   id above some start value also catches real users' rows, and some databases reuse a deleted row's id (SQLite and D1
   without `AUTOINCREMENT`). The accounts themselves are deleted last. A real user's data is never edited, reset or
   deleted, also through an admin screen. Fixed test accounts that the docs name may be used: what the run makes with
   them carries the run's prefix, and the cleanup removes that, never the accounts; a row that cannot carry the prefix
   is made with a temporary account instead. The run id is letters and digits only: `_` and `%` are `LIKE` wildcards.
3. **The cleanup runs on every way out** (pass, failure, exception, Ctrl-C) and is then checked. A killed process
   skips it, so the run's register survives the process, and the next start cleans and checks before anything else.
4. **Every e2e check names its use case, and every use case names its checks.** A check without a use case gets one
   written first; a use case without a check is a listed gap.
5. **The test runs against the version that is deployed.** It reads the deployed version (a health or version
   endpoint, a deploy tag) and refuses to report on another one.

## Steps

### 1. Use cases in `docs/testing`

One file per area or role (`docs/testing/use-cases.md` while it is small). Per use case: a heading `ID. Title` with
two letters for the area plus a number, the role, preconditions, steps, what is expected, the negative cases, and tags:

- `[e2e]` covered by an automated check; `[manual]` checked by hand only, with the reason;
- `[writes]` it writes data; `[smoke]` part of the short check after every deploy;
- `[prod: read]`, `[prod: own data]` or `[prod: no]`, with the reason for `no` (it writes another user's data, sends
  real mail or messages, costs money, uses up a shared limit). `[prod: partial: <last step>]` runs on production up to
  the named step and no further.

Write them from the routes, the endpoints, the screens and the docs, for every role, not only from the tests that
exist. Existing use cases are not rewritten to fit the code: a contradiction goes to the report. A section at the top
names the environments, their addresses and the test accounts of each (where their passwords live, never the
passwords), and the rule for production.

Self-review the file with `utils:self-review` against the code: every route and screen has a use case.

### 2. The map and the gaps

A map from each e2e check to its use case IDs and back: IDs in the test titles (`PB1 — sign in with e-mail`) plus a
table in `docs/testing/e2e-coverage.md` for checks whose title cannot carry them. For each use case, compare its
expected results and negative cases with the asserts of its checks. List the gaps: use cases with no check, expected
results or negative cases that no assert checks, checks with no use case.

### 3. The e2e tests

- **The address is an argument** (`BASE_URL` or `--base-url`), required, never written in a test. Production needs a
  second, explicit flag as well (`--allow-prod`); an address that is neither the test environment nor production is
  refused.
- **Accounts:** the test environment uses its seed accounts and the run's own accounts; production uses the run's
  temporary accounts (`e2e-<run id>-<role>@<test domain>`) or the fixed test accounts that the docs name.
- **The register:** the run id and its prefix are written to the run's register before the first write, and every id
  the run creates (accounts, rows, files) right after its creation. A crash between a create and its register line
  leaves a row that only the prefix or the run account finds, so the cleanup and the verify search by both, not by the
  register alone. One register per environment, where every machine that runs against it finds it (a table or a
  bucket of the environment; the main checkout's git-ignored `tmp/` only when one machine runs it), with a lease: a
  run holds it while it works and renews it.
- **Side effects:** mail goes to an outbox or a test mailbox on the test environment. On production a check that would
  send mail or messages, charge money or use up a shared limit runs only when that effect is proved blocked or
  redirected for the run's accounts (a test domain that the mail provider drops, a sandbox key), else it is
  `[prod: no]` or `[prod: partial]`.
- **Indirect writes:** before the first production run, and again whenever the schema or the code on those paths has
  changed since the last check, read the schema and the code paths that the run's writes and its cleanup reach: `ON
  DELETE CASCADE` and `SET NULL` to rows of other users, triggers, background jobs, counters and leaderboards. A path
  that would change another user's data makes that use case `[prod: no]`.
- **Isolation:** each test signs in with its own browser context and creates what it needs; parallel workers get
  their own run accounts.
- New and changed use cases get their checks in the same change.

### 4. The run against an environment

1. **Start.** Check the deployed version. Take the environment's lease; when another run holds a live lease, wait or
   stop, never clean its data. When an earlier run's register is still open and its lease has expired, run its cleanup
   and verify first; when rows carrying an earlier run's prefix are left with no register, stop and report them. On
   production take a restore point where the database has one (a bookmark, a snapshot, a backup id) and print the
   restore command. Take the snapshot of the tables the run writes to: per row, the primary key and a hash of the row,
   for the rows that are not the run's. Open the register before the first write.
2. **e2e,** the test environment first; production only after the test environment is green.
3. **The pass by hand,** in a real browser, one at a time, with the run's accounts, as each role would use the product:
   every use case on the test environment, on production the ones its tags allow. New features of the deploy are
   walked explicitly. Results and screenshots go to `tmp/manual-test/<date>-<env>/results.md`. A green e2e does not
   replace it, and the owner's own acceptance does not replace it either.
4. **Cleanup,** in a `finally`, a trap or the runner's global teardown that also covers the pass by hand: delete what
   the register lists and what the condition of hard rule 2 finds, each delete with that condition, in foreign-key
   order, the run's accounts last; print counts; close the register and release the lease only after verify.
5. **Verify.** Nothing of the register, the prefix or the run accounts is left (fixed test accounts stay, without the
   run's rows). Compare the snapshot row by row: a row that differs is real users' activity only when the product's
   own history (an audit log, a change table) shows a change by someone who is not the run and no write by the run.
   Any other difference, and every difference where no such history exists, is reported to the owner at once with the
   restore point.

### 5. Report

A table per use case ID and environment: e2e ✓ / ✗ / partial up to which step / not run, from the reporter's list of
checks that actually ran (a skipped, filtered or expected-to-fail check is not ✓); the pass by hand with the same
statuses; not on production with the reason. Then the version tested, the cleanup counts and the verify result per
environment, the gaps of step 2 and the bugs found, each with an ID. A failure on production goes to the owner at
once; rolling back is the owner's call.

## Rationalizations

| Thought | Reality |
|---|---|
| "The cleanup runs at the next start" | A killed run would leave its rows in production until then. Clean on every way out, and also at the next start from the register. |
| "Every row with an id above the start is ours" | Real users create rows during the run. Only the condition of hard rule 2 says what is the run's. |
| "The test domain drops the mail" | Prove it for this provider, or the case is `[prod: no]` or `[prod: partial]` before the send. A bounce is still a sent message. |
| "Counts are the same, so production is unchanged" | An update keeps the count. Compare the other rows one by one, by key and hash. |
| "The admin test edits the first user in the list" | That is a real person. Edit only an account of the run. |
| "e2e is green, everything works" | e2e sees what its asserts check. The pass by hand finds the rest (a voice, a real e-mail, a layout). |
| "This feature has no use case, I just add a test" | Write the use case first; the test names it. |

## Red flags: stop

- A production URL in a test file or a default value.
- A delete or update whose condition is not the one of hard rule 2.
- A production run of a use case tagged `[prod: no]`.
- A cascade or trigger from the run's rows to another user's rows.
- A report that says "works" for a use case that ran on neither environment.
