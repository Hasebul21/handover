# Step 8 results: clean-clone check

Timed with `date` on November 28, 2026, Asia/Dhaka, on a macOS laptop. Each check used a new empty folder.

| Check | Source | uv cache | Steps | Time |
|---|---|---|---|---|
| 1 | The public repository on GitHub, commit `8722935` | warm | `git clone`, `uv sync`, `uv run hr-steward run --once --model stub` | 5 s, but `run` refused: the sandbox database did not exist, so it needed a guess (`hr-steward sandbox seed`) |
| 2 | This repository at `fc060e7`, after the fix | warm | the same three commands | 5 s; `run` seeded both databases and ended cleanly |
| 3 | This repository at `fc060e7` | empty (`UV_CACHE_DIR` set to a new folder), so every package was downloaded | the same three commands, then `uv run hr-steward eval --model stub` | 6 s to the end of `uv sync`, 10 s to the end of `run`, 39 s to the end of `eval` (43 pass, 0 fail) |

## What needed a guess, and the fix

- **The first `run` refused to start in a clean clone.** The quick start installs the packages and runs the agent, but the run stopped with "the sandbox database data/hr_sandbox.db does not exist". Fix: when neither database exists, `run` builds both from the rules file and prints `first run: seeded data/hr_sandbox.db and data/agent_state.db from the rules file`. When the agent state exists and only the sandbox is missing, it still refuses, because seeding would replace the state. Test: `tests/test_first_run_seed.py`. Commit: `fc060e7`.

## Notes

- Check 1 used the public repository as it was. The commits made after `8722935` were not pushed yet, so checks 2 and 3 cloned this repository's `HEAD`, which is what the next push publishes.
- With an empty inbox, the stub run handles 0 requests. The scenario suite in check 3 is the part that exercises the agent.
