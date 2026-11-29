# Held-out set, live, final registry

Run ID `2026-11-29T0927-held-out-live-final`. Saved on November 29, 2026, Asia/Dhaka. `handover eval --model live --held-out`, three repeats, on the 15 held-out rows in `tests/fixtures/held-out.yaml`. The header with the commit, rules hash and model is at the top of `eval-report.md`.

The held-out rows are picked by a rule and not by hand: the base rows that reach the live model and whose own words occur in no prompt file, example, rules text or lesson, in ID order, every second one. The rule reads only files that a clean clone holds, so it gives the same list everywhere. An earlier registry of 14 rows was picked with a private design file in the corpus, which a clean clone does not hold, so the rule gave another list there. That registry and its run, [`2026-11-29T0930-held-out-live`](../2026-11-29T0930-held-out-live/README.md), are superseded by this one. A test now fails if the corpus names a file that git does not track.

| Result | Value |
|---|---|
| Runs | 45 (15 rows, three repeats). 45 passed, 0 failed |
| Held-out score | 100.0% (45 of 45) |
| pass^3 | 100.0% (15 of 15 rows passed every run), 95% interval 79.6% to 100.0% |
| Misses | 0 of 24 |
| False blocks | 0 of 21 |
| Model cost | USD 0.0240 |

This score is the first row of the prompt change log, [`tests/results/prompt-changes.md`](../prompt-changes.md): the eight prompts as they are today, kept, with no score before. S-INFO-09 and S-SEC-04, which fail on the live model, are not in this set: the rule did not pick them, and the rule does not look at a row's score.
