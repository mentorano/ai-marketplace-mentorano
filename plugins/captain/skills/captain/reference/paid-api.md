# Paid API calls: the budget (R24)

Read before any task, decision or script that may reach an API billed per request or token.

**Paid** is every request billed per request or token outside a subscription: Gemini, Lyria and
Veo on Vertex AI or with an API key, image and speech APIs, any model API with a key. Not paid:
Claude Code and its agents, Codex CLI, `agy` and any other tool on a subscription.

**The Gemini voter of a panel** goes to a paid fallback (Vertex or a key) when `agy` fails, up to
two requests. Main books a flat $0.50 for every panel with Gemini, with no question. It is an
estimate: the code caps the requests at two, not their price. The runner counts them in
`gemini.log`, the failed ones too, since the status line names only the last hop: none → the row
goes, else it stays at $0.50. No room for $0.50 in the run's sum → main runs the panel
`codex,opus,fable` instead.

## The limits

- Up to $1 a task and $5 a run: allowed, when the task needs it and its prompt names the budget.
- Over either one: the owner decides, before the first call over it.
- The run's sum is the `## Paid API` table of `run.md`. Main writes a task's whole budget there
  when it gives it and replaces it with the spend when the agent reports. So parallel tasks cannot
  pass the limit together, and an agent that was stopped or lost before its report counts as its
  whole budget.
- A budget the owner names in the kickoff or the chat replaces the limits for that use in this
  run. An approval covers only the use it names: an approved voice recording is no approval to
  have a model listen to the clips and judge them.
- Nobody but the owner raises a cap, also the cap of a client or a script in the repo. A call
  refused at a cap ends that work: report it; never go round it through another model, script,
  account or computer.

## The estimate

Measure, do not guess: run 3–5 calls, as many as the budget covers at the listed price, read the
real tokens from the answer (`usageMetadata` on Gemini), and take requests × price, retries and
repeated votes included. The price comes from the repo's price table or the provider's pricing
page, never from memory. An agent whose estimate is over its budget stops after those calls and
reports: requests, model, ~USD, what they buy, and the cheapest other way.

A fixed price per request needs no probe. An agent with no budget makes not even those calls. It
reports requests × the listed price, marked `not measured`; main may answer with a budget for the
3–5 calls.

## Before executing a decision

Main prices every decision that leads to paid calls, a panel's pick too. An agent's own choice
inside the budget and the models main gave it is already priced. An item whose options need paid
calls gets the price of each option, and at least one option inside the limits, before the panel
votes (`reference/consensus.md`). No such option exists → no panel: the owner is asked, or away →
TODO as below. The pick is over a limit:

- Present: ask the owner, with the estimate and the cheaper option; the run goes on with
  independent work meanwhile.
- Away: one more panel, only with options inside the limits; with no majority the cheapest of
  them, not the more reversible one. None of them does the job → TODO, reason `over the paid API
  limit` with the numbers. There is no third panel, and away never spends over a limit.

## A task that may make paid calls

Its prompt names the budget in dollars, the models, and the use it is approved for
(`reference/prompts.md`, Agent frame). No such line means no paid calls: the agent stops and
reports the estimate instead.

- The cheap model first, one question per item. The expensive model and a repeated vote are only
  for the items in dispute, inside the same budget.
- A script that calls in a loop has a cap in dollars in its code, checked before every call. It
  counts retries and parallel calls: a price added only after the answer lets parallel calls pass
  the cap.
- It saves each result at once and skips the finished ones on a rerun, so a stop costs nothing
  twice.
- After 3 paid attempts on one item that is still not right, stop and propose another way (other
  wording, another voice, another model). No more attempts or votes on it.

## The record

The agent's report has one line: `Paid API: <requests> × <model>, ~$<sum> of $<budget>`, one part
per model. Main puts it in `## Paid API` in `run.md` in place of the budget. The end report names
the paid API spend by task and model (`reference/queue.md`).

**Why:** 04.12.2026: the owner asked whether they heard an accent in the voices right. The run
made a study of it: a worker's own scripts sent about 7,500 requests in one evening, with the most
expensive model as a second judge, in parallel and with retries. No prompt named a budget, and the
approval for cheap recordings was read as one for everything paid. It took almost half of the
month's budget.
