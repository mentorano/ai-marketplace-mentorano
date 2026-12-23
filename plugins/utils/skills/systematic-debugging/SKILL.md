---
name: systematic-debugging
description: Use when encountering any bug, test failure, or unexpected behavior, before proposing fixes
---

# Systematic Debugging

Adapted from the superpowers plugin (MIT), see [`../THIRD-PARTY-NOTICES.md`](../THIRD-PARTY-NOTICES.md).

## Overview

Find the root cause before you fix anything. Diagnostic output and a small
change that tests a hypothesis are part of the search; take them out again. A fix of the symptom hides the
problem and often makes a new one, and a guess that happens to work teaches
nothing about the next failure.

Use it for any technical issue: a failing test, a production bug, unexpected
behavior, a slow path, a broken build, an integration problem. It helps most
where guessing is tempting: under time pressure, after a fix that did not
work, or when you do not fully understand the system yet.

Scale it to the problem. When the error message names the cause and you can
confirm it in the code, phases 1 to 3 take a minute. Still confirm it.

## The Four Phases

Each phase feeds the next, so finish one before you start the other.

### Phase 1: Root Cause Investigation

Before any fix:

1. **Read Error Messages Carefully**
   - Don't skip past errors or warnings
   - They often contain the exact solution
   - Read stack traces completely
   - Note line numbers, file paths, error codes

2. **Reproduce Consistently**
   - Can you trigger it reliably?
   - What are the exact steps?
   - Does it happen every time?
   - If not reproducible → gather more data, don't guess

3. **Check Recent Changes**
   - What changed that could cause this?
   - Git diff, recent commits
   - New dependencies, config changes
   - Environmental differences

4. **Gather Evidence in Multi-Component Systems**

   When the system has several components (CI → build → signing, API → service → database),
   add diagnostic output before you propose a fix:
   ```
   For each component boundary:
     - Log what data enters component
     - Log what data exits component
     - Verify environment/config propagation
     - Check state at each layer

   Run once to see where it breaks,
   find the failing component from that evidence,
   then investigate that component
   ```

   **Example (multi-layer system):**
   ```bash
   # Layer 1: Workflow
   echo "=== Secrets available in workflow: ==="
   echo "IDENTITY: $([ -n "${IDENTITY:-}" ] && echo SET || echo UNSET)"

   # Layer 2: Build script
   echo "=== Env vars in build script: ==="
   printenv IDENTITY >/dev/null 2>&1 && echo "IDENTITY in environment" || echo "IDENTITY not in environment"

   # Layer 3: Signing script
   echo "=== Keychain state: ==="
   security list-keychains
   security find-identity -v

   # Layer 4: Actual signing
   codesign --sign "$IDENTITY" --verbose=4 "$APP"
   ```

   **This reveals:** Which layer fails (secrets → workflow ✓, workflow → build ✗)

   Remove the temporary diagnostics before the commit.

5. **Trace Data Flow**

   When the error is deep in the call stack, see `root-cause-tracing.md` in this directory for the complete backward tracing technique.

   **Quick version:**
   - Where does bad value originate?
   - What called this with bad value?
   - Keep tracing up until you find the source
   - Fix at source, not at symptom

### Phase 2: Pattern Analysis

**Find the pattern before fixing:**

1. **Find Working Examples**
   - Locate similar working code in same codebase
   - What works that's similar to what's broken?

2. **Compare Against References**
   - If implementing pattern, read reference implementation in full
   - Understand the pattern fully before applying

3. **Identify Differences**
   - What's different between working and broken?
   - List every difference, however small
   - Don't assume "that can't matter"

4. **Understand Dependencies**
   - What other components does this need?
   - What settings, config, environment?
   - What assumptions does it make?

### Phase 3: Hypothesis and Testing

**Scientific method:**

1. **Form Single Hypothesis**
   - State clearly: "I think X is the root cause because Y"
   - Write it down
   - Be specific, not vague

2. **Test Minimally**
   - Make the smallest possible change to test hypothesis
   - One variable at a time
   - Don't fix multiple things at once

3. **Verify Before Continuing**
   - Did it work? Yes → Phase 4
   - Didn't work? Take the change out and form a new hypothesis

4. **When You Don't Know**
   - Say "I don't understand X"
   - Ask for help
   - Research more

### Phase 4: Implementation

**Fix the root cause, not the symptom:**

1. **Create Failing Test Case**
   - Simplest possible reproduction
   - Automated test if possible
   - One-off test script if no framework
   - Have it before the fix
   - Use the `utils:test-driven-development` skill for writing proper failing tests

2. **Implement Single Fix**
   - Address the root cause identified
   - One change at a time
   - No "while I'm here" improvements
   - No bundled refactoring

3. **Verify Fix**
   - Test passes now?
   - No other tests broken?
   - Issue actually resolved?
   - Run the repository's whole test suite and read its output, then `utils:self-review` of the fix, before claiming success

4. **If the fix does not work**
   - Take it out, go back to Phase 1 and use what the failure showed.
   - After three failed fixes, question the architecture before a fourth. Signs: each
     fix shows new shared state or coupling in another place, needs a large refactoring,
     or makes a new symptom elsewhere. Ask whether the pattern itself is sound, and
     discuss it with your human partner. That is no longer a wrong hypothesis but a
     wrong design.

## Signs You Are Guessing

Go back to Phase 1 when you notice one of these:

- you try a change to see whether it works, or several at once;
- you list fixes before you traced where the bad value comes from;
- you skip the failing test and plan to check by hand;
- you adapt a reference you read only in part;
- your human partner asks "is that not happening?" or "will it show us…?": you assumed
  something you did not check.

## Quick Reference

| Phase | Key Activities | Success Criteria |
|-------|---------------|------------------|
| **1. Root Cause** | Read errors, reproduce, check changes, gather evidence | Understand what fails and why |
| **2. Pattern** | Find working examples, compare | Identify differences |
| **3. Hypothesis** | Form theory, test minimally | Confirmed or new hypothesis |
| **4. Implementation** | Create test, fix, verify | Bug resolved, tests pass |

## When There Is No Root Cause in the Code

If the evidence shows that the issue is environmental, timing-dependent or external:

1. Document what you investigated
2. Implement appropriate handling (retry, timeout, error message)
3. Add monitoring/logging for future investigation (a log line that stays follows `clean-code:clean-code-logging` at the cleanup step)

Check first that the investigation is complete: "no root cause" is more often a layer nobody looked at.

## Supporting Techniques

These techniques are part of systematic debugging and available in this directory:

- **`root-cause-tracing.md`** - Trace bugs backward through call stack to find original trigger
- **`defense-in-depth.md`** - Add validation at multiple layers after finding root cause
- **`condition-based-waiting.md`** - Replace arbitrary timeouts with condition polling
