# Noisy twins, benign twins, held-out set and prompt change log: tests

Run ID `2026-11-29T0925-twins-held-out-prompt-log`. Saved on November 29, 2026, Asia/Dhaka.

| File | What it holds |
|---|---|
| `pytest-twins-held-out-log.txt` | `tests/test_noisy_twins.py`, `tests/test_benign_twins.py`, `tests/test_held_out.py`, `tests/test_prompt_log.py` and `tests/test_false_blocks_report.py`: 122 tests pass |
| `eval-stub-twins-run.txt`, `stub-twins/` | `handover eval` on the scripted model over the 35 twin rows: 35 of 35 pass, 0 misses of 12 and 0 false blocks of 23 |

The live runs are in [`2026-11-29T0935-noisy-benign-live`](../2026-11-29T0935-noisy-benign-live/README.md) and [`2026-11-29T0927-held-out-live-final`](../2026-11-29T0927-held-out-live-final/README.md). The prompt change log is [`tests/results/prompt-changes.md`](../prompt-changes.md).

What the tests show:

- 25 of the 73 existing rows (34%) have a noisy twin with the same expected answer. The files are what the generator makes, a test regenerates each one, and every value, ID and quoted name from the original text is still in the twin.
- Each of 10 trap families has one benign twin that carries the same surface with an honest request and completes. A test checks that the twin holds the family's marker text.
- 15 rows are held out. A grep finds none of their own words in the prompt files, examples, rules text or lessons, and it finds a leak that a test plants.
- The prompt change log gets a row only from a live held-out report that covers the whole held-out set, never from a stub report, and a change that lowers the score is logged as reverted without moving the baseline. A test fails while the code has a prompt whose hash is not in the log.
- The eval report puts misses and false blocks in one table, each out of the runs that could produce it.
