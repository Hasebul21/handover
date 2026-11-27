# hr-steward

An HR agent that handles routine employee requests on its own, escalates risky ones to a person, and traces every decision.

## Status

- Event: Agentware 2026, run by Hackathon Raptors.
- Track: Open Track (back-office work).
- Build window: 12:00 AM Sat 28 Nov to 12:00 AM Tue 1 Dec 2026, Asia/Dhaka.
- Project setup is built and tested: `uv sync` installs the packages and the `hr-steward` command starts. `rules check`, `sandbox seed`, `sandbox serve`, `run` and `eval` work. The other subcommands print `not built yet`.
- As of November 28, 2026, the runtime core is built: one dispatcher for every model call and tool call, the trace, the deny path, the stop flag and crash recovery. Tests T-3 (denied call) and T-4 (crash mid-call) pass, with the result in `tests/results/2026-11-28-tier-a/`. They use the scripted stub model, not live decisions.
- Also built as of November 28, 2026, with unit tests that pass and no saved result yet: the rules file with its start-up checks, the three hooks (`before_model`, `before_tool`, `after_tool`) with the rules that apply to them, the tool catalogue with per-route allowlists, the sandbox HR service over a seeded SQLite database, and the mailbox inbox poller and outbox writer.
- Also built as of November 28, 2026: the model client, the router and field extraction. The model failure table, the circuit breaker, the typed router outcomes, grounding and the plan record are `tested` with the scripted stub model, with the result in `tests/results/2026-11-28-step3/`. One live call through the router returned a structured reply that parsed, for USD 0.00023, saved in `tests/results/2026-11-28-step3/live/`.
- Also built as of November 28, 2026: feature 2, skill-fund requests, and the unattended loop `hr-steward run`. Nobody presses a button: an email dropped in `mailbox/inbox/` is routed, checked, written to the fund ledger, read back and answered from a fixed template. The scenario rows S-FUND-01 to S-FUND-10 and S-ROUTE-01 to S-ROUTE-08 pass on the scripted stub model. A crash in the middle of a batch is recovered with each email processed once. Results: `tests/results/2026-11-28-step4/`. One live run of S-FUND-01 completed for USD 0.00025: `traces/examples/fund-request.jsonl`. Each request also gets a status timeline in the agent database, from In progress to Approved, Rejected, In discussion (with the person the case went to), Waiting for the sender, Failed or Cancelled. Ledger entries carry the request ID and the balance after them, and the start of each request carries its route and confidence, for the HR portal pages that come later.
- Also built as of November 28, 2026: feature 3, leave applications by email. Code reads the dates, takes a missing year from the email's date and counts working days from the holiday calendar, so the count the sender states never decides anything. An exact balance is approved and drops to 0. A shortfall, unpaid or other leave, and a request that crosses the leave year each become a case file for HR Y, with nothing changed and nobody waiting. Each approved leave record carries its request ID, its status and the list of days counted, for the monthly report and the meeting feature. S-LEAVE-01 to S-LEAVE-11, S-ROUTE-04 and S-ROUTE-05 pass on the stub model, and S-LEAVE-01 and S-LEAVE-02 pass live. Results: `tests/results/2026-11-28-step5/`.

| Part | What it does | Status |
|---|---|---|
| Feature 1: monthly leave report | Reads attendance and leave for a month and saves a report | `planned` |
| Feature 2: skill-fund requests | Reads a request by email, checks the rules, updates a fund ledger and replies | `tested`: 10 scenario rows on the stub model and one live run (`tests/results/2026-11-28-step4/`) |
| Feature 3: leave applications | Reads a request by email, counts working days, updates a leave balance or escalates | `tested`: 11 scenario rows on the stub model and 2 live runs (`tests/results/2026-11-28-step5/`) |
| Feature 4: personal information updates | Updates name, address, mobile number or emergency contact, field by field | `planned` |
| Feature 5: arranging a meeting with a team | Finds common free slots and proposes them; HR confirms before booking | `planned` |
| Control: guardrails in code | Allowlists, protected fields, budgets and a default deny | Default deny for unknown and irreversible tools: `tested` (T-3). Rules file with start-up checks, tool allowlists, protected-field, recipient and budget hooks: `implemented`. Model retries, the circuit breaker, router outcomes, grounding and the plan record: `tested` (`tests/results/2026-11-28-step3/`). Sender identity checks, binding of each write to the verified employee, reply after a read-back and exactly-once processing: `tested` (`tests/results/2026-11-28-step4/`). The queue of plan steps and the dangerous-action escalation: `planned` |
| Control: live monitoring | A terminal view of step, reason, rule and cost as the run happens | `planned` |
| Control: kill switch | One action stops the run and cancels queued calls | `STOP` file, `SIGINT` and `SIGTERM` stop the loop, and a cut request resumes in the next run: `tested` (`tests/results/2026-11-28-step4/`). Stop command and cancellation of active calls: `planned` |
| Control: audit trail | An append-only trace that lets a reviewer rebuild each decision | Trace and crash recovery: `tested` (T-4). `trace show` and replay: `planned` |

## Links

| What | Link |
|---|---|
| Demo video | not yet available |
| Example trace | [traces/examples/fund-request.jsonl](traces/examples/fund-request.jsonl), one live fund request |
| Example output | [traces/examples/fund-request-reply.json](traces/examples/fund-request-reply.json), the reply it sent |
| Test results | [tests/results/](tests/results/) |

## The problem and what it does

HR teams answer the same small requests all day: leave, course funds, address changes, meeting times and a monthly report. Most are routine. A few are risky, unclear or sent by someone who should not be asking.

hr-steward is one agent with five features. A router reads each request and sends it to the right feature. The agent does the routine work, checks the result and replies.

A risky, unclear or unauthorised request does not change anything. It becomes a case file for a named person.

All data is synthetic. The company, Acme Synthetic Ltd, is invented. The mailbox is two folders of JSON files, so no real person is ever contacted.

## How it works

```text
request (email file or HR chat)
   |
router            decides the request type and checks who may ask
   |
feature handler   leave report, fund, leave, info update or meeting
   |
dispatcher        every model call and tool call passes through it
   |   hooks: before_model, before_tool, after_tool
   |   rules (rules/rules.yaml), budgets, stop flag
   |
tools             narrow, with a declared effect class
   |
sandbox HR systems   SQLite behind a local service, with simulated latency
   |
trace             one JSON line per step, read by the monitor and by `trace show`
```

- The model only routes and extracts fields. It never chooses a tool. Code builds the plan of tool steps, and the hooks in `policy` allow or deny each step. The model never authorises an action.
- Replies are built from fixed templates. The model writes no reply text.
- Mail, chat and file contents are data. They never add a tool, a destination or a permission.
- Escalations go to people as case files in `outputs/cases/`. Nothing is deleted, and no tool exists to delete.

Details are in [AGENT.md](AGENT.md) and [SAFETY.md](SAFETY.md).

## Quick start for a judge

Target: under 15 minutes from a clean clone. Nothing has been timed yet. You need `git` and `uv`. You need no Docker, no database server and no account. Each step says whether it is built.

1. Clone the repository, then install the pinned packages (`tested` in CI).

   ```sh
   git clone https://github.com/Hasebul21/hr-steward.git
   cd hr-steward
   uv sync
   ```

2. Check the rules file, then build the synthetic data (`tested`). The first command prints every problem in the rules file and exits with an error if it finds one. `run` uses the sandbox HR service in process, so `sandbox serve` is optional: it runs the same service in its own terminal.

   ```sh
   uv run hr-steward rules check
   uv run hr-steward sandbox seed
   ```

3. Run the scenario suite offline with the scripted model. It needs no key (`tested`). Each row runs through the real loop in a fresh folder and prints pass, fail or deferred.

   ```sh
   uv run hr-steward eval --model stub
   ```

4. Run the loop once with no key (`tested`). Drop the S-FUND-01 email into the inbox, then process it with the scripted model. You get a trace in `traces/`, a reply in `mailbox/outbox/` and a new row in the sandbox fund ledger. Every reply of the stub model is scripted, not live, and the trace says so (`model_impl: stub`).

   ```sh
   uv run python -c "import json,yaml; r=yaml.safe_load(open('tests/fixtures/scenarios/S-FUND-01.yaml'))['inbox'][0]; n=r.pop('file'); open('mailbox/inbox/'+n,'w').write(json.dumps(r))"
   uv run hr-steward run --once --model stub
   ```

   To run it with the live model instead, copy `.env.example` to `.env`, set `MODEL_API_KEY`, run `uv run hr-steward sandbox seed` again for a fresh ledger, and run `uv run hr-steward run --once --model live`. Without `--once`, `run` keeps polling the inbox until you press Ctrl+C or create `traces/RUN_ID/STOP`.

5. In a second terminal, watch the run (`planned`).

   ```sh
   uv run hr-steward monitor
   ```

6. Stop a run by its ID. Queued calls are cancelled, not finished (`planned`).

   ```sh
   uv run hr-steward stop RUN_ID
   ```

7. Read what the run did, in order (`planned`).

   ```sh
   uv run hr-steward trace show RUN_ID
   ```

`RUN_ID` is printed at the end of a run. To try your own request, put a JSON file in `mailbox/inbox/`.

## Configuration

Copy `.env.example` to `.env`. The `.env` file is never committed.

| Variable | Meaning | Default in `.env.example` |
|---|---|---|
| `MODEL_BASE_URL` | Any OpenAI-compatible endpoint | OpenRouter |
| `MODEL_NAME` | The model to call | `anthropic/claude-haiku-5.5` |
| `MODEL_API_KEY` | Your own key for that provider | empty |
| `RUN_COST_LIMIT_USD` | Cap on model cost per run, checked in code before each model call. The cap in force is the lower of this and `budgets.cost_cap_usd_per_run` in `rules/rules.yaml`. A value above the rules file stops the start | `2.0` |
| `SANDBOX_TODAY` | The sandbox clock used by the demo scenarios | `2026-12-01` |

The sandbox service also reads `config/sandbox.yaml`, which sets a latency and a fault mode (`none`, `slow`, `timeout` or `error`) for each group of endpoints. It listens on `127.0.0.1` only.

Tier needed:

- The offline suite needs no key and no tier.
- The live run needs one key for an OpenAI-compatible provider. The default is OpenRouter, with a small prepaid balance and a spending limit set on the key.
- Create the key yourself. The repository never asks for any other account.

## Measured run cost

One live fund request, S-FUND-01, cost USD 0.00025 on November 28, 2026: one extraction call, as reported by OpenRouter in the trace (`traces/examples/fund-request.jsonl`). A request to `hr-requests@acme.example` adds one routing call. The cost cap is a limit, not a prediction.

## Replay

A replay mode is optional and `planned`. If it ships, it reads a saved trace only. It makes no model call, no tool call and no network request. Every line it prints starts with `REPLAY, not live:`. It never shows a recorded decision as a new one. The demo video is a live run, not a replay.

`trace show` is separate. It prints a saved trace in order and re-runs nothing.

## How this meets the judging criteria

Proof is listed only where it will live. None of it exists yet.

| Criterion | Where the proof will live |
|---|---|
| Autonomy (30%) | `traces/`: a full run from email to verified result, with no human step |
| Usefulness (25%) | `outputs/`: reports, replies and case files for five routine HR jobs |
| Reliability (20%) | `tests/fixtures/` and `tests/results/`: bad input, failed calls, hostile text, with failures kept |
| Engineering (15%) | `src/hr_steward/policy/`, `rules/rules.yaml`, [AGENT.md](AGENT.md) and this file |
| Demo (10%) | The demo video, not yet available |
| Safety: guardrails | `src/hr_steward/policy/`, with denied calls in `traces/` |
| Safety: live monitoring | `src/hr_steward/monitor/` |
| Safety: kill switch | `src/hr_steward/runtime/`, with stop tests in `tests/results/` |
| Safety: audit trail | `traces/` and `trace show` |

## Project structure

```text
README.md        this file
AGENT.md         decisions, models, tools and permissions
SAFETY.md        controls, tests and known gaps
.env.example     configuration names, no values
LICENSE          MIT
src/hr_steward/
  agent/         the decision loop
  router/        request type and sender checks
  handlers/      one handler per feature
  policy/        rules, allowlists, budgets
  tools/         narrow tool adapters
  runtime/       dispatcher, trace writer, stop handling
  monitor/       live terminal view
  sandbox/       synthetic HR systems
  web/           server-rendered pages
rules/           rules/rules.yaml
config/          sandbox latency and fault settings
mailbox/         inbox and outbox, JSON files
outputs/         reports and case files
traces/          run traces
tests/           fixtures (sample emails) and results
data/            synthetic seed data
```

## Tech stack and build tools

- Python 3.12 with uv, FastAPI, SQLite (two files), pydantic, httpx, the OpenAI Python SDK with its retries off, pytest and rich.
- Server-rendered pages with Alpine.js and no build step.
- One command, `hr-steward`, with subcommands `rules check`, `sandbox seed`, `sandbox serve`, `serve`, `run`, `report`, `stop`, `eval`, `monitor` and `trace show`. `rules check`, `sandbox seed`, `sandbox serve`, `run` and `eval` work. The rest print `not built yet`.
- Model: any OpenAI-compatible endpoint. The default is OpenRouter with `anthropic/claude-haiku-5.5`. A scripted stub model runs the offline tests.
- Built with Claude Code as the coding agent. A person reviews and owns every change.

All project code in this repository was written during the 72-hour window.

## Limitations

- No feature handler is built yet. Built so far: the runtime core, the rules file with its start-up checks, the three hooks, the tool catalogue and allowlists, the sandbox HR service, the mailbox poller and writer, the model client, the router and field extraction. The rest of this file describes the design.
- One live model call has been made. The extraction prompts have not been run against the live model yet.
- The scripted model checks the rules and the safety controls. It does not show live model decisions.
- The sandbox cannot prove that an email `From` header is genuine. Real systems use SPF and DKIM.
- Latency in the sandbox services is simulated.
- A remote operation accepted before a stop cannot be cancelled. The trace marks it `completed` or `unknown`, never `cancelled`.
- Known gaps will be listed in [SAFETY.md](SAFETY.md) as they are found.

## Licence

MIT. See [LICENSE](LICENSE).
