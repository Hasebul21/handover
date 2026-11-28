# Tour, submission set, live model

Run ID `2026-11-29T0305-evidence-tour`. Commit `a3e8314`, rules hash `2209dd31...`, model `anthropic/claude-haiku-5.5`, started on 2026-11-29 at 03:05, Asia/Dhaka (UTC+6). The header is in `header.json`.

`handover tour --set submission --model live` ran in a clean clone of the commit, with the real loop and the live model. The tour printed 19 scenes and no failure. `handover evidence` reads these traces for the second column of [`tests/results/EVIDENCE.md`](../EVIDENCE.md).

| File | What it holds |
|---|---|
| `traces/run-*.jsonl` | the 12 runs of the tour, each with its `.head` anchor and its observation folder. `handover trace verify` accepts all 12 |
| `traces/control-tour-*.jsonl` | the tour's own control trace, one `tour_scene` record per scene |
| `mailbox-outbox/` | the 17 messages the runs wrote |
| `tour-output.txt` | what the tour printed, including the real stop in scene E (88 ms for run `run-20261129-0012`) |

The 12 requests ended `completed` 6, `escalated` 4, `declined` 1 and `cancelled` 1. The cancelled request is the one the tour's stop cut.

What is not in these traces: scene C7 (S-REPORT-03) runs in a separate sandbox on the scripted model, so it leaves no trace here. The tour sandbox adds simulated latency to some reads (`tour/sandbox.yaml`), so the seconds per request are not live-system speed.

The rules differ from the final live eval (`7164732a...`) only in the wording of replies: plain-word labels for the dangerous action, the approver role, the personal field names and the leave reason category, and the text of TPL-05, TPL-08, TPL-09 and TPL-10. An earlier run of this set, at commit `52f2391`, was deleted before it was committed, because a later wording change altered the rules hash.
