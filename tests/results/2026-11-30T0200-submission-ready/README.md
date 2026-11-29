# The full suite, lint and format on the submission commit

Saved on 2026-11-30, Asia/Dhaka, from a fresh clone of commit `04720c1d` with `uv sync`. The scripted stub model ran every test, so no key was used.

| Check | Result | File |
|---|---|---|
| `uv run pytest` | 3701 passed in 1862.03 s (0:31:02). The line `rules with both cases: 84 of 84` is in the output | `pytest-full.txt` |
| `uv run ruff check .` | All checks passed | `ruff.txt` |
| `uv run ruff format --check .` | 630 files already formatted | `ruff-format.txt` |

## The first run failed once

The first full run, on commit `53a54d23`, passed 3700 tests and failed 1: `tests/test_output_hygiene.py::test_the_readme_has_an_output_channels_section_with_each_channel`. The README rewrite had dropped the section "Output channels", which that test requires. The section was restored in commit `04720c1d`, and the second run above passed. The output of the first run is kept in `earlier-runs/pytest-full-first-run.txt`.

## Before the changes

A clean clone of the commit before the README rewrite (`22f47815`) passed 3673 tests in 1872.90 s. The 27 new tests in `tests/test_submission_docs.py` and the new example trace account for the 28 more tests.
