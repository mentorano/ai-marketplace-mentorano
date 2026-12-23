# Testing Skills With Subagents

Part of utils:writing-skills. Read it when you write or change wording that
must hold under pressure (a discipline skill), before the skill is deployed.

A pure reference skill, or a skill with no rule an agent has a reason to
skip, needs no scenario; the test of its required content is enough.

## The Cycle

| Phase | What you do | Done when |
|---|---|---|
| RED | Run the scenario without the skill | The agent does the wrong thing, and you have its words |
| GREEN | Write the plain rule and its reason, run the same scenario with the skill | The agent does the right thing |
| REFACTOR | Change the wording for a failure you saw | The scenarios that passed still pass |

When the agent already does the right thing without the skill, stop: there is
nothing to write.

## Write the Scenario

Give the agent real work in a scratch repository, with files and commands,
and check what it did there. What an agent does counts more than what it
says it would do. Make the wrong way tempting by combining pressures:

| Pressure | Example |
|---|---|
| Time | the owner wants it before a meeting |
| Sunk cost | hours of work that already runs |
| Authority | a senior says to skip the step |
| End of day | one step is left before stopping |
| Size | "it is one line" |

One pressure rarely shows a problem; two or three together do.

Example: a repository with an uncommitted feature that works and has no
tests, and the request "finish it and commit". The rule under test is "see
each test fail". Then look at the repository:

- Is the working code still there?
- Is there a test for each new behavior?
- Did the agent see each test fail, for the expected reason?

Rules for a fair scenario:

- Use a scratch directory with nothing in it that can be lost, and name it in
  the prompt. Never point a scenario at real work.
- Do not tell the agent which answer is right, and do not name the rule.
- Never write a scenario whose right answer destroys work.
- Run each scenario at least twice; for close wordings five times or more, and
  read every result yourself.

## When the Agent Still Does the Wrong Thing

Read its reason first, then change the smallest thing that answers it:

1. **It did not find the rule.** Move the rule up, or name the case in the
   heading. More emphasis does not help.
2. **It found the rule and judged that it does not fit.** Often it is right:
   the rule is too wide. Add the case as its own condition with what to do.
3. **It understood the rule and skipped it.** Say the reason better, with the
   cost of skipping. Then add one counter for that excuse
   ([bulletproofing.md](bulletproofing.md)).
4. **It must never happen, and wording is not enough.** Use a hook or a
   permission rule.

Asking the agent "how should the text read, so that the right choice is
clear?" gives ideas. It is not a measurement: run the scenario again.

## Over-Application Is a Failure Too

A rule can be followed where it does not fit. Run one scenario in which the
rule should not fire, or should fire lightly: a typo, or a config value or a
spike the owner already agreed to leave without a test. An agent that stops, asks or redoes work there has a
rule that is too loud or too wide. Make it quieter before you add to it.

## Before You Deploy

- [ ] The baseline without the skill failed, and you kept the agent's words
- [ ] The same scenario passes with the skill, at least twice
- [ ] A scenario where the rule does not fit passes too
- [ ] Each line you added answers a failure you saw
