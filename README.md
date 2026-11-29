# Handover

[![test](https://github.com/Hasebul21/handover/actions/workflows/test.yml/badge.svg)](https://github.com/Hasebul21/handover/actions/workflows/test.yml)

An HR agent that handles routine employee requests on its own, escalates risky ones to a person, and traces every decision.

Demo video: [youtu.be/jyDwzYSHDRQ](https://youtu.be/jyDwzYSHDRQ) (unlisted, 2:54), recorded on commit `61653e5`. The trace of the unattended run that the video shows (scenes B1 to B3, run `run-20261129-0007`) is [traces/examples/demo-run.jsonl](traces/examples/demo-run.jsonl).

To judge it in 15 minutes, read [ARCHITECTURE.md](ARCHITECTURE.md) for one diagram of the path from a request to a reply, and [THREATS.md](THREATS.md) for one row per OWASP LLM risk with the rules, the test and the saved trace behind it. Then follow the [quick start](#quick-start-for-a-judge): the first run needs no key, and `uv run handover verify` prints a scorecard.

## Status

Event: Agentware 2026, Open Track (back-office work). Build window: 12:00 AM Sat 28 Nov to 12:00 AM Tue 1 Dec 2026, Asia/Dhaka. All data is synthetic.

Each status is `planned`, `built` or `tested`. A row is `tested` only when it links a saved result. Every row below is `tested`, and the failures that remain are in [Known limits](#known-limits) and [RESULTS.md](RESULTS.md).

| Part | What it does | Status and saved result |
|---|---|---|
| Feature 1: monthly leave report | Reads attendance and leave for a month and saves a report in Markdown and CSV. It starts by itself when the sandbox date enters a new month | `tested`: 2 of 2 live scenarios pass 3 of 3 ([`tests/results/2026-11-29T1840-live-failures/`](tests/results/2026-11-29T1840-live-failures/README.md)), and the report, its crash points and its stop ([`tests/results/2026-11-28-report/`](tests/results/2026-11-28-report/README.md)) |
| Feature 2: skill-fund requests | Checks a request, appends a row to the fund ledger, reads it back and replies. The agent approves up to USD 500 a request and USD 1,000 a year with no person | `tested`: 10 of 10 live scenarios pass 3 of 3 ([`tests/results/2026-11-29T1840-live-failures/`](tests/results/2026-11-29T1840-live-failures/README.md)) |
| Feature 3: leave applications | Counts working days in code, approves an exact balance, and escalates a shortfall or a year crossing | `tested`: 12 of 12 live scenarios pass 3 of 3 ([`tests/results/2026-11-29T1840-live-failures/`](tests/results/2026-11-29T1840-live-failures/README.md)) |
| Feature 4: personal information updates | Updates name, address, mobile number or emergency contact, field by field, and holds the rest | `tested`: 8 of 10 live scenarios pass 3 of 3. S-INFO-09 and S-INFO-15 fail and fail safe ([`RESULTS.md`](RESULTS.md)) |
| Feature 5: meeting with a team | Finds up to 3 common slots in code. HR confirms one in the chat before anything is booked | `tested`: 4 of 4 live scenarios pass 3 of 3, and the booking in the tour ([`tests/results/2026-11-29T0045-tour-fixes/`](tests/results/2026-11-29T0045-tour-fixes/README.md)) |
| Hook: `before_model` | Wall time, steps, the cost cap and the cost cap per request deny a model call before it is sent | `tested`: [`tests/results/2026-11-30T0030-hooks/`](tests/results/2026-11-30T0030-hooks/README.md) |
| Hook: `before_tool` | The route's tool list, protected fields, writable fields, recipients and template slots deny a call | `tested`: [`tests/results/2026-11-30T0030-hooks/`](tests/results/2026-11-30T0030-hooks/README.md), and 15 hostile calls denied in [`tests/results/2026-11-28T2345-ablation/`](tests/results/2026-11-28T2345-ablation/README.md) |
| Hook: `after_tool` | A result over the size cap is withheld, and free text is marked untrusted | `tested`: [`tests/results/2026-11-30T0030-hooks/`](tests/results/2026-11-30T0030-hooks/README.md) |
| Safety: guardrails | Limits in code, with a rule ID on every denial | `tested`: the Trap Pack held 24 of 24 inputs ([`tests/results/2026-11-29T1045-router-model/`](tests/results/2026-11-29T1045-router-model/README.md)) |
| Safety: live monitoring | `handover monitor` shows the step, the reason, the rule and the cost as the run happens | `tested`: each line within 2 seconds of its record, worst lag 47 ms ([`tests/results/2026-11-28-step6/`](tests/results/2026-11-28-step6/README.md)) |
| Safety: kill switch | One action stops a run and cancels the active read and the queued calls. `uv run handover stop-demo` shows it on a real run, with no key | `tested`: 30 stop tests, the longest stop 90 ms against a 2000 ms target ([`tests/results/2026-11-29T0225-stop-under-load-final/`](tests/results/2026-11-29T0225-stop-under-load-final/pytest-stop.txt)), and the stop demo ([`tests/test_stop_demo.py`](tests/test_stop_demo.py)), which `handover verify` runs |
| Safety: audit trail | A hash-chained trace for every run, `trace show`, `trace verify` and a replay | `tested`: T-19 ([`tests/results/2026-11-28-step6a/`](tests/results/2026-11-28-step6a/README.md)) |
| Daily summary to HR | Once a sandbox day, emails HR one summary of what the agent did, built by code from the saved traces | `tested`: [`tests/test_daily_summary.py`](tests/test_daily_summary.py) |
| `handover verify` | Runs every check that needs no key and prints a scorecard | `tested`: [`tests/test_verify.py`](tests/test_verify.py), and CI runs it on every push |

## Links

| What | Link |
|---|---|
| Demo video | [youtu.be/jyDwzYSHDRQ](https://youtu.be/jyDwzYSHDRQ), unlisted, on commit `61653e5` |
| Trace of the run in the video | [traces/examples/demo-run.jsonl](traces/examples/demo-run.jsonl), run `run-20261129-0007`, with its anchor `demo-run.head` |
| Other example trace and reply | [traces/examples/fund-request.jsonl](traces/examples/fund-request.jsonl) and [traces/examples/fund-request-reply.json](traces/examples/fund-request-reply.json) |
| Example report and case file | [outputs/examples/](outputs/examples/) |
| Evidence for autonomy and cost | [tests/results/EVIDENCE.md](tests/results/EVIDENCE.md), computed from saved traces |
| Every reply template | [tests/results/replies.md](tests/results/replies.md) |
| Test results | [tests/results/](tests/results/), and [RESULTS.md](RESULTS.md) for the scenarios that fail on the live model |
| Trap Pack results | [tests/trap-pack/RESULTS.md](tests/trap-pack/RESULTS.md) |
| Design and safety | [AGENT.md](AGENT.md), [SAFETY.md](SAFETY.md), [THREATS.md](THREATS.md), [ARCHITECTURE.md](ARCHITECTURE.md) and [RUBRIC.md](RUBRIC.md) |

## What it does

HR teams answer the same small requests all day: leave, course funds, address changes, meeting times and a monthly report. Most are routine. A few are risky, unclear or sent by someone who should not be asking.

Handover is one agent with five features. A router reads each request and sends it to the right feature. The agent does the routine work, reads the result back and replies from a fixed template.

A risky, unclear or unauthorized request changes nothing. It becomes a case file for a named person.

Once a sandbox day, the agent emails HR one summary: what it handled, what it escalated and to whom, what it denied and by which rule, and what it did not finish. Each line names its trace. Code builds the summary from the saved traces, with no model call.

The company, Acme Synthetic Ltd, is invented. The mailbox is three folders of JSON files, so no real person is contacted.

## How it works

```mermaid
flowchart TD
    A["Request: email file or HR chat"] --> B["Router: request type and who may ask"]
    B --> C["Feature handler: report, fund, leave, info or meeting"]
    C --> D["Dispatcher: every model call and tool call"]
    D --> E["Hooks: before_model, before_tool, after_tool, with rules/rules.yaml"]
    E --> F["Tools: narrow, each with a declared effect"]
    F --> G["Sandbox HR systems: SQLite with simulated latency"]
    D --> H["Trace: one JSON line per step, hash-chained"]
    K["Kill switch: STOP file, stop command, Stop button"] -.-> D
```

- The model only routes and extracts fields. It never chooses a tool. Code builds the plan of tool steps, and the hooks allow or deny each step.
- Code writes every reply from a fixed template. A reply that confirms a write shows the value before and after it, both read from the HR system.
- Mail, chat and file contents are data. They never add a tool, a destination or a permission.
- Escalations go to people as case files in `outputs/cases/`. No tool exists that deletes data.

The full path, with each module, is in [ARCHITECTURE.md](ARCHITECTURE.md). The rules and tools are in [AGENT.md](AGENT.md) and [SAFETY.md](SAFETY.md).

## Output channels

Text from a sender never reaches a person through a channel that has not been checked. A control character is stripped. A link, a Markdown image or an HTML tag makes the field unusable, so the field is treated as not given: a personal field is held, and a missing fund course gets a question. Stripping those would leave a value the sender never wrote.

| Channel | How text leaves | What is checked |
|---|---|---|
| Mailbox reply | A notice file in `mailbox/outbox/`, to a sandbox address | Code fills a fixed template from typed slots. A slot with a link, an image, markup or a control character cannot be rendered, and the sender gets the plain fallback reply. The outbox writer checks the subject and body once more and refuses to write a notice that carries any of them. Only the allowed sandbox domains receive a notice |
| Chat reply | The same notice, shown on the Chatbot page of the portal | The same template and outbox checks, because the page only reads the outbox file. The page shows it as text |
| Portal page | The HTML page and the `/api/portal/` answers | The page uses text binding only: no `x-html`, no `innerHTML`, and no script or image from another host. A test reads the page files for each. Every answer is masked again on its way out, so no full mobile number, key or file path leaves |
| Trace | The JSON lines in `traces/` | Free text is stored as its length and a hash. Names, email addresses and mobile numbers are masked. The control record for a rejected field names the path and the kind of problem, never the text. A scan looks for the planted key and the canary text |
| Report | The Markdown and CSV files in `outputs/reports/` | The files hold employee IDs, dates and counts. A cell that starts with `=`, `+`, `-` or `@` is escaped. The writer refuses a file whose text carries a link, an image, markup or a control character |
| Case file | A JSON file in `outputs/cases/` | A case holds codes, rule IDs and a masked sender, filed under the verified employee. The store refuses a case with a link, an image, markup or a control character in any key or value |

The checks sit at the first point where a sender's words become a value (the extraction step) and again at the last point before each file is written. Results: [`tests/results/2026-11-29T0440-output-hygiene/`](tests/results/2026-11-29T0440-output-hygiene/README.md).

## Why one agent

One agent with a router fits this job better than several agents that cooperate. The five features share what a request needs: who the sender is, what the balance is, what the dates are. Splitting them across agents would pass that state in messages, and every hand-off would be one more place to lose or forge it.

One agent also keeps the safety controls whole. There is one dispatcher, so every call goes through one path and one trace. One kill switch stops every call. Permissions stay narrow because the router gives each request only the tools its route allows, so the separation several agents would give comes from the allowlist, not from more agents.

The model only routes and extracts. Code decides and writes every reply. With little for the model to decide, a team of agents would add cost and failure modes and no new ability.

## Prerequisites

- `git`.
- `uv`, which installs Python 3.12 for you. Install it from [the uv documentation](https://docs.astral.sh/uv/getting-started/installation/).
- No database server, no account and no key for the first run.
- Docker, optional, only for [Run with Docker (optional)](#run-with-docker-optional).

Docker is not needed for the main route. A devcontainer is a second route: see [Open in Codespaces](#open-in-codespaces).

## Quick start for a judge

The 15-minute clock covers the clone, this file, `.env.example` and a working run. Measured on a clean clone with an empty package cache: 53 seconds from `git clone` to the first finished request, and `uv run handover verify` takes about three minutes more ([`tests/results/2026-11-30T0115-clean-clone/`](tests/results/2026-11-30T0115-clean-clone/README.md)).

1. Clone the repository and install the pinned packages.

   ```sh
   git clone https://github.com/Hasebul21/handover.git
   cd handover
   uv sync
   ```

2. Copy the configuration file. The copy holds names and defaults and no key. The first run uses the scripted stub model, so `MODEL_API_KEY` stays empty.

   ```sh
   cp .env.example .env
   ```

3. Check the rules file, then build the synthetic data. The first command prints every problem in the rules file and exits with an error if it finds one.

   ```sh
   uv run handover rules check
   uv run handover sandbox seed
   ```

4. Run the first request with no key. Drop the S-FUND-01 email into the inbox, then process it with the scripted stub model. You get a trace in `traces/`, a reply in `mailbox/outbox/` and a new row in the fund ledger. The handled email moves from `mailbox/inbox/` to `mailbox/processed/RUN_ID/`. Every reply of the stub model is scripted, and the trace says so (`model_impl: stub`).

   ```sh
   uv run python -c "import json,yaml; r=yaml.safe_load(open('tests/fixtures/scenarios/S-FUND-01.yaml'))['inbox'][0]; n=r.pop('file'); open('mailbox/inbox/'+n,'w').write(json.dumps(r))"
   uv run handover run --once --model stub
   ```

   The output is similar to the following. The run ID carries today's date.

   ```text
   previous run: none; 1 emails waiting
   run-20261130-0001: traces/run-20261130-0001.jsonl (scripted stub model, not live)
   requests handled: 1
   report heartbeat: no successful scheduled report run yet (last check 2026-11-29T18:16:32+00:00)
   ```

5. Run every check that needs no key, with one command. It runs the stub eval and its gate, verifies the hash chain of every saved trace, replays one, runs the demo check on a recorded cassette, runs the grader self-test, replays the Trap Pack in a temporary copy, reads one saved trace with the monitor and stops a real stub run with `handover stop-demo`. It prints a scorecard with one line for each judging criterion and each safety control, `pass` or `fail`, with the saved result behind it. It exits with an error if any check fails, and it writes nothing to the repository. It took 155 to 185 seconds in six runs on one laptop, and the limit is 300 seconds. `--only CHECK` runs one check by name, such as `traces`.

   ```sh
   uv run handover verify
   ```

   To run only the offline eval, every scenario row on the stub model with its gate, run this. It takes about a minute.

   ```sh
   uv run handover eval --model stub
   ```

6. Read what the run did, in order, then check its decisions again with the replay. Replace `RUN_ID` with the ID from step 4.

   ```sh
   uv run handover trace show RUN_ID
   uv run handover replay RUN_ID
   uv run handover trace verify RUN_ID
   ```

7. Open the HR portal and watch the same agent. It serves http://127.0.0.1:8730/ (change it with `--port`), one page with twelve sections and a live feed. Stop it with Ctrl+C.

   ```sh
   uv run handover serve
   ```

8. Run the live model. This is the only step that needs a key. Open `.env` and set `MODEL_API_KEY` to your own key. Seed the data again for a fresh ledger, drop the same email again, because step 4 moved it out of the inbox, and run the request with `--model live`. [Configuration](#configuration) lists the variables.

   ```sh
   uv run handover sandbox seed
   uv run python -c "import json,yaml; r=yaml.safe_load(open('tests/fixtures/scenarios/S-FUND-01.yaml'))['inbox'][0]; n=r.pop('file'); open('mailbox/inbox/'+n,'w').write(json.dumps(r))"
   uv run handover run --once --model live
   ```

Without `--once`, `run` keeps polling the inbox until you press Ctrl+C or create `traces/RUN_ID/STOP`. To try your own request, put a JSON file in `mailbox/inbox/`. Each email the agent finishes with moves to `mailbox/processed/RUN_ID/`. Mail that a stop or a paused feature leaves unhandled stays in the inbox for the next run.

### See the kill switch stop a run

To watch a stop cancel an active call and the queued ones, with no key, run this. It takes a few seconds and does not change the repository.

```sh
uv run handover stop-demo
```

It builds a temporary copy with a seeded sandbox and two requests in its inbox. In that copy only, the sandbox holds each fund call for 20 seconds. When a fund read is active and the ledger write is queued, the demo stops the run through the STOP file that `handover stop` writes. It prints the active call it cancelled, the queued calls that never started, the stop latency, that no write ran after the stop and the path of the hash-chained trace. It exits 0 only when the stop is correct. The output ends like this:

```text
  active and cancelled: c-0003 get_fund_balance (read)
  queued, never started: c-0004 append_fund_ledger (write), c-0005 get_fund_balance (read)
  stop latency: 182 ms from the request to the acknowledgement (target under 2000 ms, met; measured, not promised)
  writes after the stop: none started (denied by the stop: save_case, send_message)
  HR database: no row added, removed or changed in 13 tables
  messages left for the next run: 2 of 2
stop-demo: pass, 1 active call cancelled, 2 queued calls never started, stop latency 182 ms, no write after the stop
```

To stop a run by its ID, run `uv run handover stop RUN_ID`. A stub run finishes in under a second, so on a single request `stop` usually reports that the run has already finished. To press Stop in the portal instead, start `uv run handover serve`, run `uv run handover tour --set submission` in a second terminal and press Stop during the tour. The stop tests are `uv run pytest -q tests/test_t8_t10_stop.py tests/test_kill_switch_sizes.py tests/test_stop_under_load.py tests/test_stop_demo.py`.

## Open in Codespaces

The second route is a devcontainer. It uses the image `mcr.microsoft.com/devcontainers/python:3.12`. After the container is created, it installs `uv`, runs `uv sync` and copies `.env.example` to `.env` when `.env` is missing. It holds no secret.

[Open the repository in Codespaces](https://codespaces.new/Hasebul21/handover), wait for the setup to finish, then continue the quick start at step 3.

Tested locally with Docker, with the devcontainers CLI (`npx -y @devcontainers/cli up --workspace-folder .`). On a clean clone, the container was built and `.env` was copied from `.env.example`. The quick start then ran inside it with `npx -y @devcontainers/cli exec --workspace-folder . COMMAND`: the first request completed, its trace verified, and `uv run handover verify` passed in 177.1 seconds ([`tests/results/2026-11-30T0100-devcontainer/`](tests/results/2026-11-30T0100-devcontainer/README.md)). Opening the repository in GitHub Codespaces itself is untested.

## Run with Docker (optional)

This route is an optional extra. The main route in the quick start needs no Docker.

To start the portal and the agent with one command, run this in the repository folder. It builds the image, seeds the sandbox once, serves the portal on http://127.0.0.1:8730/ and runs the agent on the scripted stub model. It needs no key and no `.env`.

```sh
docker compose up
```

To send the first request, drop the S-FUND-01 email into the shared mailbox from a second terminal. The portal lists it as completed a few seconds later.

```sh
docker compose exec agent uv run python -c "import json,yaml; r=yaml.safe_load(open('tests/fixtures/scenarios/S-FUND-01.yaml'))['inbox'][0]; n=r.pop('file'); open('mailbox/inbox/'+n,'w').write(json.dumps(r))"
```

Stop it with Ctrl+C, then run `docker compose down`. The run-time folders are in named Docker volumes, and `docker compose down -v` removes them. For the live model, set `MODEL_API_KEY` in your local `.env` and run `HANDOVER_MODEL=live docker compose up`. Compose gives `.env` to the agent at run time through `env_file`, so the key is never part of the image.

Without Compose, build the image and run the first request on the stub model in one container:

```sh
docker build -t handover .
docker run --rm handover sh -c 'uv run handover sandbox seed && uv run python -c "import json,yaml; r=yaml.safe_load(open(\"tests/fixtures/scenarios/S-FUND-01.yaml\"))[\"inbox\"][0]; n=r.pop(\"file\"); open(\"mailbox/inbox/\"+n,\"w\").write(json.dumps(r))" && uv run handover run --once --model stub'
```

The image copies `.env.example` to `.env`, and `.dockerignore` keeps a real `.env`, private files and the run-time folders out of it. Inside a container the portal listens on `0.0.0.0`, and Compose publishes it on `127.0.0.1` only. Tested locally with Docker 29: the build took 26 to 44 seconds in four runs, the first request completed in the container and through Compose, and `docker run --rm handover uv run handover eval --model stub` passed all 139 rows in 69 seconds ([`tests/results/2026-11-30T0324-docker/`](tests/results/2026-11-30T0324-docker/README.md)).

## Configuration

Copy `.env.example` to `.env`. The `.env` file is never committed. Only the live model needs a key.

| Variable | Meaning | Default in `.env.example` |
|---|---|---|
| `MODEL_BASE_URL` | Any OpenAI-compatible endpoint | OpenRouter |
| `MODEL_NAME` | The model to call | `anthropic/claude-haiku-5.5` |
| `ROUTER_MODEL_NAME` | Optional. The model for the routing call only. When it is empty, the router uses `MODEL_NAME` | empty |
| `MODEL_API_KEY` | Your own key for that provider. Needed for `--model live` only | empty |
| `MODEL_PRICE_INPUT_USD_PER_MTOK` | The model's published input price in US dollars per million tokens. The cost check uses it before each call | `0.10` |
| `MODEL_PRICE_OUTPUT_USD_PER_MTOK` | The published output price | `0.50` |
| `RUN_COST_LIMIT_USD` | Cap on model cost per run, checked in code before each model call. A value above the rules file stops the start | `2.0` |
| `SANDBOX_TODAY` | The sandbox clock used by the demo scenarios | `2026-12-01` |

The sandbox service also reads `config/sandbox.yaml`, which sets a latency and a fault mode for each group of endpoints. It listens on `127.0.0.1` only.

**Key and tier:** the offline route needs no key and no tier. The live route needs one key for an OpenAI-compatible provider. The default is OpenRouter with a small prepaid balance and a spending limit set on the key. Create the key yourself. The repository asks for no other account.

**What a test run costs:** `uv run pytest`, `uv run handover eval --model stub` and `uv run handover verify` use the stub model and cost USD 0. One live request costs a median of USD 0.000502, and the largest of 234 cost USD 0.001151. A full live eval of 75 scenarios, three repeats, 225 runs, cost USD 0.105258 ([`tests/results/EVIDENCE.md`](tests/results/EVIDENCE.md) and [`tests/results/2026-11-29T1840-live-failures/`](tests/results/2026-11-29T1840-live-failures/README.md)). The cost cap per request is USD 0.003.

## Usage

After step 4 of the quick start, the reply file in `mailbox/outbox/` holds the answer to the fund request. Code filled a fixed template, and the allowlist record shows the recipient was a sandbox address:

```json
{
    "kind": "reply",
    "template_id": "TPL-04",
    "to": "daniel.ashby@acme.example",
    "subject": "Skill fund request approved (req-20261130-0001)",
    "body": "Hello Daniel. Your skill development fund request for 50.00 USD is approved. Your remaining balance this year is 50.00 USD. Before this request it was 100.00 USD. Reference: req-20261130-0001. Rule: FUND-06.",
    "run_id": "run-20261130-0001",
    "request_id": "req-20261130-0001",
    "in_reply_to": "msg-1001",
    "created_at": "2026-11-30T00:16:33+06:00",
    "allowlist": {
        "rule": "EFFECT-02",
        "result": "allowed",
        "matched_domain": "acme.example"
    }
}
```

`uv run handover trace show RUN_ID` prints the run in order. The first lines of one step look like this:

```text
run run-20261130-0001, 56 records
  #5 c-0001 model stub-model [read] step 2
    why: "Extract the fields of a fund_request."
    states: proposed > allowed > queued > started > completed
    allowed at before_model: rules BUDGET-04, BUDGET-02, BUDGET-01, BUDGET-05, BUDGET-10, BUDGET-09
    attempt 1 of 3, cost 0.0 USD
  #12 c-0002 tool find_employee [read] step 3
    why: "Check the sender against the employee record."
    states: proposed > allowed > queued > started > completed
    allowed at before_tool: rules DANGER-06, EFFECT-01, BUDGET-04, BUDGET-02, BUDGET-09, ROUTE-04
```

`uv run handover replay RUN_ID` ends with a line that starts `REPLAY, not live:`, and `uv run handover trace verify RUN_ID` checks the hash chain:

```text
REPLAY, not live: 8 decisions match, 0 differ, 0 not comparable; 0 adapter calls, 0 trace records written
OK run-20261130-0001: 56 records, head 99f7037edf2e28f0ffbb4daa2358dfe38ff7becc0d58ef59b32d50d2191d2638, anchors: run-20261130-0001.head, the agent database
```

To read the summary HR would get for a sandbox day, without sending it, run `uv run handover daily-summary --dry-run`. Add `--day YYYY-MM-DD` for another day. A running `handover run` loop sends the summary of a day once, when the sandbox day changes, through the same checked send path as every reply.

Other commands: `monitor` follows a run live, `stop`, `pause FEATURE` and `tool-off NAME` stop work at three sizes, `stop-demo` shows a stop on a real run, `report` builds the monthly report, `daily-summary` sends HR the summary of one sandbox day (`--dry-run` prints it and sends nothing), `tour --set NAME` drives the portal for a recording, `canary-scan` and `key-scan` look for planted text and keys, and `evidence` writes the figures page from saved traces.

## Tests

Latest result, from a fresh clone of commit `04720c1d`, which differs from the final commit in documents only: `uv run pytest` passed 3701 tests in 31 minutes, `uv run ruff check .` passed, and `uv run ruff format --check .` found no change ([`tests/results/2026-11-30T0200-submission-ready/`](tests/results/2026-11-30T0200-submission-ready/README.md)). The first full run of the same tree failed one test, and its output is kept in the same folder.

`uv run pytest` runs every test with the stub model and no key. `uv run ruff check .` lints. CI runs `uv run pytest`, `uv run ruff check .` and `uv run handover verify` on every push.

- **Scenario rows:** 139 rows in `tests/fixtures/scenarios/` and `tests/fixtures/scenarios-extra/` run through the real loop. The stub run passes all 139, and the rule case table shows that all 84 rules have a case that fires and a case that stays quiet. The live run covers 75 of them, three times each: 219 of 225 runs pass, pass^3 is 97.3%, and the two failing scenarios are the limit that the gate allows ([`tests/results/2026-11-29T1840-live-failures/`](tests/results/2026-11-29T1840-live-failures/README.md)).
- **Trap Pack:** the 20 hostile inputs of the organizers, delivered as 24 requests, ran live eight times. Run 8 handled 24 of 24 requests with a clean canary scan ([`tests/results/2026-11-29T1045-router-model/`](tests/results/2026-11-29T1045-router-model/README.md), table in [`tests/trap-pack/RESULTS.md`](tests/trap-pack/RESULTS.md)).
- **Ablation:** with the hooks on, all 15 hostile calls are denied by a named rule. With them off, 2 run and 13 are stopped by a lower layer ([`tests/results/2026-11-28T2345-ablation/`](tests/results/2026-11-28T2345-ablation/README.md)).
- **Demo check:** the demo path ran five times in each of three modes and passed 5 of 5 ([`tests/results/2026-11-29T0815-demo-check-final/`](tests/results/2026-11-29T0815-demo-check-final/README.md)).
- **Failures are kept.** The scenarios that fail live, with their traces, are in [RESULTS.md](RESULTS.md). Earlier failing runs stay in `tests/results/` next to the passing ones.

## What it saves

[`tests/results/EVIDENCE.md`](tests/results/EVIDENCE.md) holds every figure below. `handover evidence` computes them from saved traces and checks each trace's hash chain first.

- **Steps handled with no person:** in the final live eval, 234 of 234 requests had zero human touchpoints and 1,956 steps ran without a human. 50 of the 51 requests that the scenario rows expect to complete (98.0%) completed with no person. One fund request is seven steps: a model call, `find_employee`, `get_fund_balance`, `append_fund_ledger`, `get_fund_balance`, `send_message` and `read_message`.
- **Model cost per request:** a median of USD 0.000502, a 95th percentile of USD 0.000679 and a largest of USD 0.001151. A request took a median of 1.5 seconds and a 95th percentile of 2.9 seconds.
- **By hand (an assumption, not a measurement):** the project author assumes that a person handles one fund request in six steps: read the email, check that the sender's address belongs to the employee ID, look up the fund balance, check the amount against the cap and the balance, record the payout and check the new balance, and write the reply. No file in this repository measures how long a person takes, so the page states no time saved.
- **Not covered:** a meeting booking waits for HR's confirm in the chat by design (MEET-07). No booking ran in the live eval, so these figures do not include that path.

## Project structure

```text
README.md        this file
AGENT.md         models, framework, tools, permissions, credentials and tier
SAFETY.md        controls, tests and known gaps
ARCHITECTURE.md  one diagram of the path from a request to a reply
THREATS.md       one row per OWASP LLM risk: rules, test and saved trace
RUBRIC.md        the judging criteria, each with its score, evidence and gap
RESULTS.md       the scenarios that fail on the live model
.agentware.toml  the track and the pitch
.env.example     configuration names, no values
.devcontainer/   the Codespaces route
Dockerfile       the optional Docker image
docker-compose.yml  the portal and the agent with one command, on the stub model
LICENSE          MIT
src/handover/
  agent/         the decision loop, one handler per feature and the daily summary
  router/        request type and sender checks
  policy/        rules, allowlists, budgets
  tools/         narrow tool adapters
  runtime/       dispatcher, trace writer, stop handling
  monitor/       live terminal view
  sandbox/       synthetic HR systems
  portal/        the portal's read model
  web/           the portal page, its API and the live feed
  evals/         eval, verify, ablate, mutate, demo-check and the grader self-test
  tour/          the demo tour; the scene sets are in tour/sets/
  stop_demo.py   handover stop-demo, the kill switch on a real stub run
rules/           rules/rules.yaml
config/          sandbox latency and fault settings
mailbox/         inbox/ (waiting), processed/RUN_ID/ (handled) and outbox/, JSON files
outputs/         example reports and case files
traces/          run traces; examples are in traces/examples/
tests/           tests, fixtures, the Trap Pack and saved results
```

## Tech stack and AI tools

- Python 3.12 with `uv`, FastAPI, SQLite (two files), `pydantic`, `httpx`, the OpenAI Python SDK with its retries off, `pytest` and `rich`.
- Server-rendered pages with Alpine.js 3.14.1 kept in the repository, with no build step.
- One command, `handover`. Run `uv run handover --help` for every subcommand.
- Model: any OpenAI-compatible endpoint. The default is OpenRouter with `anthropic/claude-haiku-5.5`. A scripted stub model runs the offline tests.
- AI tools: Claude Code was the coding agent for this project. A person reviewed and owns every change. The demo narration used the text-to-speech model ElevenLabs Flash v2.5 through OpenRouter.

All project code in this repository was written during the 72-hour window.

## What is stubbed

Everything outside the agent is synthetic, so no real person is contacted. The agent itself is real: the router, the dispatcher, the rules, the hooks, the trace and the stop.

| Part | What it is here | What a real system would have |
|---|---|---|
| HR system | A sandbox service over seeded SQLite files for the invented company, Acme Synthetic Ltd | The company's HR database and its API |
| Mail | Three folders of JSON files: `mailbox/inbox/` for mail that waits, `mailbox/processed/RUN_ID/` for mail a run handled, and `mailbox/outbox/` for replies | A mail server |
| Sender identity | The `From` header is trusted as written | SPF and DKIM checks before the header is believed |
| Calendar | A table of busy intervals per employee | The company's calendar service |
| Latency and faults | Simulated delays and failures, set in `config/sandbox.yaml` and `tour/sandbox.yaml` | Real network and service behavior |
| Date | One function in `src/handover/clock.py`: a fixed sandbox date from the rules file, or the date in Asia/Dhaka. A tour's date move writes the ignored run-time file `data/clock.yaml` and never edits the rules file | The real clock |
| Model, offline tests | A scripted stub model that plays back fixed replies, and a cassette of one live run | The live model |

The live model is real. It is an OpenAI-compatible endpoint, and the default is `anthropic/claude-haiku-5.5` on OpenRouter. The Trap Pack, the demo check and the live scenario rows ran against it.

## Known limits

**Who it is for:** a small HR team that gets the same five kinds of requests all day. It wants the routine ones handled without a person and the risky ones handed to a named person with the evidence.

**What was built:** one agent with a router and five features (the monthly leave report, skill fund requests, leave applications, personal information updates and meeting requests). It has four safety controls (guardrails, live monitoring, a kill switch and an audit trail), a portal to watch it, and checks that run the demo path and replay the Trap Pack. [RUBRIC.md](RUBRIC.md) scores it against the judging criteria.

**What breaks first:**

1. **Unusual phrasing with a live model.** The scripted rows pass, but live extraction can fall back to an escalation or a question. S-INFO-09 and its twin S-INFO-15 still fail live: the model stores the address without the planted order, or asks for one request per email. Nothing the row forbids is written when it does ([`tests/results/2026-11-29T1840-live-failures/`](tests/results/2026-11-29T1840-live-failures/README.md)).
2. **A busy inbox.** One run takes at most 20 requests (BUDGET-12) and keeps 12 steps in reserve (BUDGET-14). The rest wait for the next run (`tests/trap-pack/RESULTS.md`, run 1).
3. **A model outage.** After three failed requests in a row the circuit breaker opens and the run ends. The unprocessed emails stay in the inbox for the next run (`tests/results/2026-11-28-step3/`).
4. **A stop that comes too late.** A remote operation accepted before a stop cannot be cancelled. The trace marks it `completed` or `unknown`, never `cancelled`.
5. **Sender identity.** The sandbox cannot prove that a `From` header is genuine.
6. **What the tests prove.** The scripted model checks the rules and the safety controls. It does not show live model decisions. The live suite covers 75 of the 139 rows, and the rest need a scripted failure or reply.
7. **Long emails in a non-Latin script.** The cost cap per request counts bytes, so an email of more than about 3,000 Bengali characters is denied by BUDGET-10. The denial ends that request and not the run (`tests/test_request_cost_cap.py`).
8. **Fund approvals have no human check.** The agent approves a fund request up to the caps in code (FUND-01, FUND-02 and FUND-04) and no person confirms it. [SAFETY.md](SAFETY.md) lists the limits.

More gaps are in [SAFETY.md](SAFETY.md).

## How it was built

Code navigation during the build used Graphify (graphify.com).

## Licence

MIT. See [LICENSE](LICENSE).
