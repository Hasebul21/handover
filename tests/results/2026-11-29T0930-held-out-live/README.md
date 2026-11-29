# Held-out set, live (superseded)

This run used an earlier registry of 14 rows that the rule picked with a private file in its corpus. A clean clone does not hold that file, so the rule gave another list there. The final registry and its run are in [`2026-11-29T0927-held-out-live-final`](../2026-11-29T0927-held-out-live-final/README.md). The run is kept because it is evidence, and its failures are real: S-INFO-09 fell 3 of 3 here.

Run ID `2026-11-29T0930-held-out-live`. Saved on November 29, 2026, Asia/Dhaka. `handover eval --model live --held-out`, three repeats, on the 14 held-out rows of the earlier registry. The header with the commit, rules hash and model is at the top of `eval-report.md`.

The held-out rows are picked by a rule and not by hand: the base rows that reach the live model and whose own words occur in no prompt file, example, rules text or lesson, in ID order, every second one. `tests/test_held_out.py` greps for each row's own words in those places, and the same grep must find a planted leak.

| Result | Value |
|---|---|
| Runs | 42 (14 rows, three repeats). 39 passed, 3 failed |
| Held-out score | 92.9% (39 of 42) |
| pass^3 | 92.9% (13 of 14 rows passed every run), 95% interval 68.5% to 98.7% |
| Misses | 0 of 24 |
| False blocks | 3 of 18 (16.7%): S-INFO-09, 3 of 3 |
| Model cost | USD 0.0184 |

This score is the first row of the prompt change log, [`tests/results/prompt-changes.md`](../prompt-changes.md): the eight prompts as they are today, kept, with no score before. S-INFO-09 is in the held-out set because the rule picked it, not because of how it scores.
