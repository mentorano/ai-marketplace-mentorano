# 3amigos: reference

## Tool traps

The Codex traps below were verified on 05.10.2026 with codex-cli 0.153.

- **Inline all of the data into the prompt.** `panel.py` does this, so the voter never has
  to read files itself.
- **The model is pinned:** Codex `codex.model` of the config (default `gpt-6.3-astra`, effort
  `codex.effort`, default `medium`). Change it deliberately in the config or the defaults,
  never by a CLI default drifting. The env var `AMIGOS_CODEX_MODEL` is gone since 0.8.0.
- **Codex `-i` swallows the arguments that follow it.** `codex --search exec -i img.png "text"` treats
  the text as a second image path. Pass the prompt on stdin with `-` instead:
  `codex --search exec ... -i img.png - < prompt.md`.
- **Web search is on.** `panel.py` starts Codex as `codex --search exec …`: the global flag
  goes before `exec`. `agy` may search too (no flag turns it off); it opens a page only with
  the `read_url(*)` rule. The Vertex or key fallback sends no search tool. The `--deadline`
  still caps both external voters. **Why:** 26.11.2026: the owner allowed web for every voter.
- **macOS has no `timeout` command.** `panel.py` kills the whole process group itself. In
  shell, use `perl -e 'alarm 900; exec @ARGV' cmd`.
- **Codex `-o FILE`** writes only the final answer, without the log, so take JSON from there.
- **Long outputs take longer.** For lists of more than about 20 rich items, either give Codex
  `--deadline 900`, or split the list into chunks of 10 and merge the chunks with `tally.py`
  or the synthesizer. Otherwise Codex may miss the default `--deadline 600` and be replaced
  by a Fable stand-in.
- **Images:** Codex has `image_generation`. Use
  `codex --search exec --skip-git-repo-check -s workspace-write -C <dir> -i style-ref.png - < prompt`,
  and tell it in the prompt to save the result as `<name>.png` in the current directory.
  Each image takes about 1 minute and about 25k tokens. Running 3 in parallel works.

### Gemini: `agy` and REST

These were verified on 2026-11-18 with agy 1.5.11.

- **The models are pinned:** Gemini prefers `gemini-4-neon`, then `gemini-4-argon`, with
  effort `medium` (since 0.9.0; before: `gemini-4-carbon`, then `gemini-4-argon`, effort `high`).
  Neon is the newest Gemini 4 text model (18.11.2026); Carbon is the strongest reasoning one.
  Argon stays the second model because it is the one model on all three paths: `agy` lists it,
  Vertex keeps it GA until at least 13.10.2027, and the Gemini API, where Argon is deprecated
  since 15.12.2026, routes it to Carbon [P]. Whether `agy` lists Neon is not verified. They are
  the config defaults in `amigos_config.py`, and the config overrides them. Change them
  deliberately, together with "Choosing the panel".
- **Effort `medium`, not `high`** (16.12.2026): in the runs of 12.–16.12 Carbon at `high` on
  Vertex took 3–8 minutes against Codex's 17–30 s, and missed its hop share in about half of
  the runs with 8 or more items, so the weaker second model answered after 6 lost minutes. The
  tasks were option triage with two other voters, so `medium` was chosen for speed; answer
  quality at `medium` is not measured yet. For a deep design critique the owner may set
  `gemini.effort` to `high` in the config.
- **`agy` has Argon, not Carbon.** On 18.11.2026 `agy models` listed Argon ids and no Carbon id;
  Neon was not out yet. When `agy` does not list Neon, a Gemini vote takes the fallback (Vertex
  or key) with Neon, and without a fallback it drops to Argon through `agy`.
- **The chain is the retry.** One answer walks `agy` (preferred model), the fallback
  (preferred), `agy` (second model), the fallback (second), all within one `--deadline`. A hop
  gets 60 % of the time left when a later hop is still possible, otherwise all of it.
- **The call:** `agy -p <prompt> --model <agy id> --sandbox --print-timeout <budget>s --output-format json`,
  run in the voter's empty work dir.
- **The `agy` id comes from `agy models`:** the id that starts with the model name and ends
  with the effort, for example `gemini-4-argon-high`. An id is never guessed.
- **`-p` does not read stdin.** The prompt is one argument. A prompt over 200 KB skips `agy`
  and goes to the fallback.
- **The prompt is visible in the process list** while `agy` runs. Panel data must hold no
  secrets, as for any external voter.
- **stdout is one JSON envelope:** `{"status", "response", "error", "finished_reason"}`. The
  answer is taken from `response`, never from raw stdout: the envelope is the largest JSON
  object there.
- **Failures are fast or exact.** An unknown model fails in under a second: exit 1, "invalid
  model selection". A reached `--print-timeout` is exit 3 with
  `AGY_ERROR: {…"status":"DEADLINE_EXCEEDED"…}` on stderr. The quota error text is not
  observed yet; any `agy` failure goes to the fallback.
- **`agy` is slow and varies.** Two runs of one tiny prompt took 11 s and 121 s. One tiny call
  used about 11k input tokens.
- **Vertex:** REST `generateContent` on `aiplatform.googleapis.com` (location `global`) or
  `aiplatform.<location>.rep.googleapis.com`. The token comes from
  `gcloud auth application-default print-access-token`, then `gcloud auth print-access-token`.
  The body carries cost labels for Cloud Billing: `app` (the repository's name in its `origin` URL, else the main
  checkout's folder, else `unknown`), `feature` (`3amigos`), `env` (`dev`) and `user` (the login name on the
  computer). The key path sends none: the Gemini API has no labels.
- **Key:** REST `generateContent` on `generativelanguage.googleapis.com` with the
  `x-goog-api-key` header. The key comes from the variable named by `key_env`, then from the
  file named by `key_dotenv`. This path is not called for real yet.
- **The token and the key go only into a request header.** Never into a command line, a
  config, a log or a file under `<out>`.
- **An expired `gcloud` login keeps the ADC file.** Every Vertex call then answers HTTP 401,
  and the voter goes on to `agy` with the second model. The report advice follows the
  effective `gemini.fallback` (SKILL.md, report rules): for `vertex`, `gcloud auth login`
  and `gcloud auth application-default login`; for `key`, the variable named by `key_env` or
  the file named by `key_dotenv`, never the key's value.
- **Send `thinkingConfig.thinkingLevel`, never `thinking_budget`.** Carbon answers HTTP 400
  to `thinking_budget`.
- **The answer text** is in `candidates[0].content.parts[].text`. A part also carries a long
  `thoughtSignature`; the voter ignores it.
- **REST is slow sometimes too.** On a normal cloud project Carbon and Argon both answered on
  `global` and `eu`. A tiny prompt took 6–8 s in three of four calls and 81 s in one.

## Choosing the panel

Research of 2026-11-18; the first two rows and the note on Opus checked again on 2026-12-23, after Claude Opus 5.6 (the alias
`opus`). The other rows were not checked again. Marks: [P] = read on a primary page, [S] = secondary or vendor claim,
[A] = assumption. The default panel stays `codex`, `gemini`, `fable`: Opus does the main work
in most sessions, so it is not a default voter. The table says when to swap a voter in.

| Task class | Panel | Why |
|---|---|---|
| Design, architecture, spec critique | `opus` · `codex` · `gemini` | Opus 5.6 leads the AA Intelligence Index v5.1 (21.12.2026): 65, Fable 5.2 62, Codex's Astra 61 (all at `max`), Gemini 4 Neon 59 (`xhigh`) [P]; worth swapping in for Fable here |
| Code-related triage (bugs, findings) | `opus` · `codex` · `gemini` | Opus 5.6 leads Terminal-Bench 4.1 (73%) and FrontierCode-AA 2.0 (51%, Fable 5.2 49%) in AA's runs of 21.12.2026 [P]; Fable 5.2 instead of Gemini only when raw code strength beats diversity [S] |
| Product, UX, naming, creative | default | Gemini leads human preference on Arena (11.11.2026) [P]; Fable strong at creative work [S] |
| Writing in Bulgarian | `gemini` · `opus` · `fable` | No current eval of these models in Bulgarian found [A]; a native speaker checks the text |
| Factual, current events | default | Codex, `agy` and the Claude agents may search the web; the Gemini fallback (Vertex or key) cannot, and Gemini usually answers through it [A] |
| Long inputs | default | Fable 5.2 and Gemini have 1M token windows [S]; no independent cross-provider eval [A] |
| Math, estimates | default | Carbon and Fable 5.2 lead MathArena (13.11.2026) [S] |

- Why three providers: model errors overlap more as models grow stronger, and a judge model
  prefers models like itself (Goel et al. 2025, arXiv 2502.04313 [P]; measured on
  classification, not free text). So keep at least one voter from each provider when the
  task allows it.
- Opus 5.6 is not first everywhere: Astra leads Terminal-Bench-Science (83% against 78%) and FrontierPhysics by a point,
  and Opus 5.6 is under Opus 5.5 on AA-Briefcase, long knowledge work (AA, 21.12.2026 [P]). It hallucinates less than
  Opus 5.5 on AA-Omniscience (31% against 50% [P]).
- The scores are at the highest effort of each model; the panel runs lower ones (the config defaults), so they rank the
  models, not the panel.
- Score gaps of a few points are inside the noise; the table is a default, not a rule.

Review this table when a provider releases a new model; the model ids in the config defaults (`amigos_config.py`) and in the effective config change with it.

## Config

- Two files: the user config `~/.claude/3amigos/config.json` and the project config
  `<main checkout>/.claude/3amigos.local.json` (local, not committed).
- Precedence: the run's `--panel`, then the project config, then the user config, then the
  defaults. A project value wins over a user value, key by key.
- A linked worktree reads the main checkout's project config.
- Only `panel.py` reads and merges the configs. `panel.py --show-config` prints the effective
  config as one JSON line, with the source of each value and never a key or a token.
- The `3amigos:3amigos-setup` skill writes both files. Without a config the panel runs with
  the defaults: the default panel, `agy` only, fallback `none`.
- Models and efforts: `codex.model`, `codex.effort` (`low` … `xhigh`), `opus.effort` and
  `fable.effort` (the `effort` of the Agent call: `low` … `max`), `gemini.model`,
  `gemini.model_fallback`, `gemini.effort` (`low` … `high`). Opus and Fable have no model key:
  the Agent `model` takes only the aliases `opus` and `fable`.
- `setup_defaults` names the plugin version whose defaults the setup wrote
  (`DEFAULTS_VERSION` in `amigos_config.py`, equal to the plugin version that last changed a
  default). A user config without it, written by an older setup, gets the missing model and
  effort keys once, at the first `panel.py` read, and then `setup_defaults`; values already
  there stay. A config with `setup_defaults` is never filled again, so a later change of the
  defaults leaves it alone. The project config is never filled.

## Task template: triage

Write the task in the owner's language. `panel.py` appends the data under an
`=== DATA ===` header.

```
You are one of three independent experts (<role>) voting on <product/goal>.
Below, DATA holds <N> items and <the frame they are sorted into>.
For EVERY item decide: "<option1>" | "<option2>" | "<option3>" (+ field <x> for <option1>).
Be strict: <expectation, e.g. a large share is cut>.
Write in the user's language. Return ONLY valid JSON, no markdown:
{"items":[{"id":"...","verdict":"...","<x>":"... or null","reason":"one sentence"}]}
items must contain exactly <N> entries.
```

Run it with `--require items=<N>`, then `tally.py --list items --id id --fields verdict,<x>`.
`verdict` must be the first field: it alone decides the item's kind.

## Task template: ideas

```
You are one of three independent experts (<roles>). Context: <product, audience, goal, deadline>.
Task: <what to propose>, with requirements: <concrete, compelling, realistic, ...>.
For each <object> in DATA give ONE proposal. / Propose up to <K> new <things>.
Write in the user's language. Return ONLY valid JSON matching the schema: {"<key>":[{...fields...}]}
<key> must contain exactly <N> entries.
```

The synthesizer never sees who wrote an answer. The main thread copies the ok answers, in a
random order, to `<dir>/blind/A.json`, `B.json`, `C.json` and writes the mapping to
`<dir>/labels.json`, for example `{"A": "codex", "B": "opus", "C": "fable"}`. The synthesizer's
prompt names only the files in `<dir>/blind/`, says not to read any other file, and asks for:

- one merged proposal per object;
- `basis`: which label or labels the proposal came from;
- `alternatives`: the strongest rejected alternative, with its label;
- a `summary` of 5–8 lines: the strongest proposals and where the answers disagreed.

After the merge, the main thread replaces the labels with the authors from `labels.json`.

## Origin

The panel grew out of captain's earlier full consensus (captain `reference/consensus.md`): parallel
voters, a runner that does not vote, a stand-in voter when a voter fails, and failures
counted as missing votes. Here the stand-in is Fable, and a tool that misses its deadline
counts as failed, so the panel never waits on a slow tool. Since 3amigos 0.5.0 captain runs
its full consensus through this panel: its lettered options become the triage `verdict`
(SKILL.md, "Called from captain"). Since 0.6.0 Gemini is a voter, the default panel is
Codex, Gemini and Fable, and the caller chooses the panel.
