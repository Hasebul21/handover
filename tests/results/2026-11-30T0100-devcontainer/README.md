# The devcontainer, tested locally with Docker

Saved on 2026-11-30, Asia/Dhaka. Docker 29.3.0 on an Apple silicon laptop (arm64), `@devcontainers/cli` 0.91.0. The container ran Debian 13 with Python 3.12.16. The scripted stub model ran every command, so no key was used.

1. A clean clone of the repository, with `.devcontainer/devcontainer.json` committed, was built with `npx -y @devcontainers/cli up --workspace-folder .`. It ended with `"outcome":"success"` (`devcontainer-up.txt`).
2. The `postCreateCommand` installed `uv` (0.13.10) with `pipx`, ran `uv sync` and copied `.env.example` to `.env`. Inside the container, `cmp .env .env.example` matched and `MODEL_API_KEY` was empty.
3. `npx -y @devcontainers/cli exec --workspace-folder . ...` ran quick start steps 3 and 4 and the trace commands: `rules check` and `sandbox seed` (the same seed digest as on the host), the S-FUND-01 request with `handover run --once --model stub` (1 request handled, 1 reply in `mailbox/outbox/`), `trace verify` (OK, 56 records) and `replay` (8 decisions match, 0 differ).
4. `uv run handover verify` passed all 7 checks in 177.1 seconds (`verify-in-container.txt`). The limit is 300 seconds.

Not tested: opening the repository in GitHub Codespaces itself. The Codespaces route reads the same `devcontainer.json`, but it was not opened there.
