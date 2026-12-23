# When a Rule Is Skipped Under Pressure

Part of utils:writing-skills. Use it when the baseline failure is a
discipline failure (the agent knows the rule and skips it under pressure) and
the plain rule with its reason still fails the pressure scenario.

Use only the piece that answers a failure you saw. Current models over-apply
stacked emphasis, so a skill that carries every tool below is worse than a
plain one. The examples show the forms; they are not text to copy.

**Scope:** this toolkit is for discipline failures — an agent that knows the rule and skips it under pressure. For wrong-shaped output or omitted elements, prohibition-based bulletproofing backfires; use the forms in Match the Form to the Failure instead.

### Name the Case the Agent Met

Say what to do in it, instead of repeating the rule louder:

<Bad>
```markdown
NEVER skip the failing test. No exceptions!
```
</Bad>

<Good>
```markdown
When the code came before its test, take the change out, watch the test fail,
and put the change back. A test that passed at once has not proved anything.
```
</Good>

### Answer the Excuses You Heard

Capture rationalizations from baseline testing (see `testing-skills-with-subagents.md`). An excuse the agents really made goes in the table, never an imagined one:

```markdown
| Excuse | Reality |
|--------|---------|
| "Too simple to test" | Simple code breaks. Test takes 30 seconds. |
| "I'll test after" | Tests passing immediately prove nothing. |
| "Tests after achieve same goals" | Tests-after = "what does this do?" Tests-first = "what should this do?" |
```

### List the Signs

Make it easy for an agent to notice that it is skipping the rule:

```markdown
## Signs you are skipping the test

- Code before test
- "I already manually tested it"
- "Tests after achieve the same purpose"

Each of these means: go back and watch the test fail.
```

### Update SDO for Violation Symptoms

Add to description: symptoms of when you're ABOUT to violate the rule:

```yaml
description: use when implementing any feature or bugfix, before writing implementation code
```
