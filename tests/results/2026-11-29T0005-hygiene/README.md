# Hackathon hygiene

Run ID `2026-11-29T0005-hygiene`. Saved on November 28, 2026, Asia/Dhaka. These are documents, so the tests read them.

| File | What it holds |
|---|---|
| `pytest-red.txt` | `tests/test_docs_hygiene.py` with no `RUBRIC.md` and no README sections: 7 failed. |
| `pytest-green.txt` | The same tests with them (run together with the plain-doc tests): 13 passed. |
| `pytest-full.txt` | The whole suite, run in a copy of the tree: 2182 passed. |

## What the tests check

- `RUBRIC.md` lists the five published criteria with their weights and a score out of 5 each, the four safety controls, and the where-shown cell of each row. The stated weighted average matches the scores. Every link points at a file that exists.
- The README has "What is stubbed", "Known limits" (with "Who it is for", "What was built" and "What breaks first", at least three numbered limits each with a place to look) and "Why one agent" (at most 220 words, naming the router, the trace, the kill switch and permissions).
