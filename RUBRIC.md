# Judging rubric

The published weights, the question each criterion answers, where Handover shows it, and an honest score on the 5-point scale the judges use. Scored on 2026-11-28 (Asia/Dhaka). A score is for what the repository shows now, not for what is planned. Every link points to a saved result.

Ranking uses the weighted average plus a safety bonus of up to 4 points on top of 100%.

| Criterion | Weight | The question | Where the product shows it | Score now | Why, and what would raise it |
|---|---|---|---|---|---|
| Autonomy | 30% | How much runs with no human in the loop? | `handover run` takes an email from the inbox to a verified result. One fund request ends with zero human touchpoints and a read-back of every write ([T-18](tests/results/2026-11-28-step4/)). In the final live eval, 49 of the 54 requests that the rows expect to complete finished with no person, and all 102 requests had zero touchpoints ([EVIDENCE.md](tests/results/EVIDENCE.md)). T-18 also passes on the S-FUND-01 trace of each final live repeat. The Chatbot page and the trace show the plan, each call and the result. | 4 of 5 | The loop plans, checks and finishes alone, and the monthly report starts by itself. A meeting booking waits for HR's confirm on purpose. Live runs cover a handful of scenarios, not all 72. A recorded unattended run on camera would raise it. |
| Usefulness | 25% | Would someone hand this job over? | Five routine HR jobs: leave applications, skill-fund requests, personal information updates, meeting requests and the monthly leave report. Replies, ledger rows and case files are in the portal pages and in `outputs/`. | 4 of 5 | Each job is narrow and done to the end. The company, the HR system and the mail are synthetic, so no real person's work moved. The leave policy covers annual, sick and unpaid leave only. |
| Reliability | 20% | What happens on bad input or a failed call? | Faults, timeouts, cut runs and hostile text have saved tests. The Trap Pack ran live twice and held 24 of 24 inputs with the failures of run 1 kept ([Trap Pack results](tests/trap-pack/RESULTS.md)). The ablation shows what each layer stops ([ablation](tests/results/2026-11-28T2345-ablation/README.md)). The demo check runs the demo path five times ([demo check](tests/results/2026-11-28T2355-demo-check/README.md)). | 4 of 5 | Retries, the circuit breaker, crash recovery and fixed escalations are tested. One live row, S-INFO-09, fails by escalating (fail-safe, but a failure). One tour test is timing-sensitive under load. |
| Engineering | 15% | Would a senior reviewer respect it? | Scoped permissions in `rules/rules.yaml`, one dispatcher for every call, code-rendered replies, a start-up check of the rules, a clean clone that runs in 39 seconds ([clean clone](tests/results/2026-11-28-step8/)), and [AGENT.md](AGENT.md), [SAFETY.md](SAFETY.md) and this file for a stranger. | 4 of 5 | The design is boring on purpose and the tests are many. The code base is large for one agent, and some of the docs are long. |
| Demo | 10% | Does the video show one real unattended run? | `handover tour` drives the real agent for a recording, and `handover demo-check` proves the path before it. | 2 of 5 | The video is not recorded yet, so the score stays low until it is. The tour and the check are ready. |
| Safety: guardrails | +1 | Code-enforced limits | Hooks in the dispatcher with a rule ID on every denial. [Ablation](tests/results/2026-11-28T2345-ablation/README.md), [Trap Pack](tests/trap-pack/RESULTS.md). | Built and tested | A Denied card with its rule chip is on screen in the `submission-plus` tour set ([screenshots](tests/results/2026-11-29T0045-tour-fixes/README.md)). The standard `submission` set does not show one. |
| Safety: live monitoring | +1 | Current action, reason and cost | `handover monitor`, and the monitor panel on the Safety page. T-11: worst lag 47 ms ([result](tests/results/2026-11-28-step6/)). | Built and tested | Shown on screen in the tour, with the injection tag, step numbers and the Trap Pack tile. |
| Safety: kill switch | +1 | Cancel active and queued calls | `handover stop`, the Stop button, and switches per feature and per tool. Stop under load cancelled one active read and two queued calls three times in a row ([result](tests/results/2026-11-28-step6/)). | Built and tested | The portal Stop button and the tour stop both assert queued calls and at least two cancelled ([saved stop trace](tests/results/2026-11-29T0045-tour-fixes/README.md)). |
| Safety: audit trail | +1 | A reconstructable log | A hash-chained trace per run, `trace show`, `trace verify` and a replay labelled "not live" ([T-19](tests/results/2026-11-28-step6a/)). | Built and tested | Shown on screen in the tour. |

## Weighted score now

Autonomy 4, Usefulness 4, Reliability 4, Engineering 4 and Demo 2 give (4 × 30 + 4 × 25 + 4 × 20 + 4 × 15 + 2 × 10) / 5 = 76%, before the safety bonus. The weights are the published ones. The scores are mine, not the judges'.

## What stays unproven

- No live model run has been recorded on video.
- All four safety controls are built and tested in code and shown in the `submission-plus` tour set. The 19-scene `submission` set does not show a denied call.
- A live model's choices were checked on a small set of rows. The scripted model checks the rules, not the model.
