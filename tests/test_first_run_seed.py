"""A clean clone: `run` builds the synthetic databases when neither exists yet.

The quick start is `uv sync` then `uv run hr-steward run --once --model stub`. Nothing
should need a guess. When only the sandbox database is missing and the agent state is
there, the run still refuses: seeding would replace the state and lose what was done.
"""

import shutil

from support.workspace import REPO, run_cli


def fresh(tmp_path):
    shutil.copytree(REPO / "rules", tmp_path / "rules")
    shutil.copytree(REPO / "config", tmp_path / "config")
    (tmp_path / "mailbox" / "inbox").mkdir(parents=True)
    return tmp_path


def test_a_first_run_seeds_both_databases_and_says_so(tmp_path):
    ws = fresh(tmp_path)
    result = run_cli(ws, "run", "--once", "--model", "stub")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "first run: seeded data/hr_sandbox.db" in result.stdout
    assert (ws / "data" / "hr_sandbox.db").is_file()
    assert (ws / "data" / "agent_state.db").is_file()
    again = run_cli(ws, "run", "--once", "--model", "stub")
    assert again.returncode == 0 and "first run" not in again.stdout


def test_a_missing_sandbox_with_existing_state_still_refuses(tmp_path):
    ws = fresh(tmp_path)
    assert run_cli(ws, "run", "--once", "--model", "stub").returncode == 0
    (ws / "data" / "hr_sandbox.db").unlink()
    result = run_cli(ws, "run", "--once", "--model", "stub")
    assert result.returncode != 0
    assert "hr-steward sandbox seed" in result.stdout + result.stderr
