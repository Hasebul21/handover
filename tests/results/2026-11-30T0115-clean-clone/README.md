# A clean clone to the first finished request

Saved on 2026-11-30, Asia/Dhaka. The repository was cloned from GitHub into an empty folder, with an empty `uv` package cache (`UV_CACHE_DIR` set to a new folder). No key was used. The commit was `22f47815`, the latest pushed commit.

| Step | Time |
|---|---|
| `git clone https://github.com/Hasebul21/handover.git` | 41 s |
| `uv sync` | 7 s |
| `cp .env.example .env`, `rules check`, `sandbox seed`, drop the S-FUND-01 email, `run --once --model stub` | 5 s |
| Total, clone to the first finished request | 53 s |

The run printed `requests handled: 1`. The clone time depends on the network. The offline eval of all 139 rows (`uv run handover eval --model stub`) is a separate step and took about a minute on the same laptop with other jobs running. `uv run handover verify` takes about three minutes (155 to 184 seconds in five runs, and 177.1 seconds in the devcontainer, [`tests/results/2026-11-30T0100-devcontainer/`](../2026-11-30T0100-devcontainer/README.md)).

The earlier figure of 39 seconds to a finished offline eval ([`tests/results/2026-11-28-step8/`](../2026-11-28-step8/README.md)) was measured on 53 scenario rows.
