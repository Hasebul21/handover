"""`hr-steward rules check`: the start-up checks, run from the shell.

It checks the rules file and the cost limit in .env together. Every test names its env file,
so none of them reads the real .env of the machine that runs them.
"""

import shutil
from pathlib import Path

import pytest
import yaml

from hr_steward.cli import main
from hr_steward.env import COST_LIMIT_VARIABLE
from hr_steward.policy.rules import load_rules

SHIPPED = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"
HASH = load_rules(SHIPPED).sha256


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    monkeypatch.delenv(COST_LIMIT_VARIABLE, raising=False)


def env_file(tmp_path: Path, text: str = "") -> Path:
    path = tmp_path / "test.env"
    path.write_text(text)
    return path


def check(rules: Path, env: Path) -> int:
    return main(["rules", "check", "--file", str(rules), "--env-file", str(env)])


def broken(tmp_path: Path, change) -> Path:
    data = yaml.safe_load(SHIPPED.read_text())
    change(data)
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return path


def test_a_good_file_exits_zero_and_prints_the_version_and_hash(tmp_path, capsys):
    assert check(SHIPPED, env_file(tmp_path)) == 0

    out = capsys.readouterr().out
    assert "rules ok" in out
    assert "2026-11-27.1" in out
    assert HASH in out


def test_a_bad_file_exits_one_and_prints_every_problem(tmp_path, capsys):
    def two_faults(data):
        data["fund"]["yearly_limit"] = "lots"
        data["recipients"]["mode"] = "open"

    assert check(broken(tmp_path, two_faults), env_file(tmp_path)) == 1

    captured = capsys.readouterr()
    assert "fund.yearly_limit" in captured.err
    assert "recipients.mode" in captured.err
    assert "refusing to start" in captured.err
    assert "rules ok" not in captured.out


def test_a_missing_file_exits_one(tmp_path, capsys):
    assert check(tmp_path / "nope.yaml", env_file(tmp_path)) == 1

    assert "nope.yaml" in capsys.readouterr().err


# --- the cost cap ---


def test_with_no_env_limit_the_rules_cap_is_the_cap(tmp_path, capsys):
    assert check(SHIPPED, env_file(tmp_path)) == 0

    assert "cost cap: 2 USD per run (rules file 2, RUN_COST_LIMIT_USD not set)" in (
        capsys.readouterr().out
    )


def test_an_env_limit_equal_to_the_rules_cap_starts(tmp_path, capsys):
    assert check(SHIPPED, env_file(tmp_path, "RUN_COST_LIMIT_USD=2.0\n")) == 0

    assert "cost cap: 2 USD per run (rules file 2, RUN_COST_LIMIT_USD 2)" in capsys.readouterr().out


def test_a_lower_env_limit_is_the_cap_in_force(tmp_path, capsys):
    assert check(SHIPPED, env_file(tmp_path, "RUN_COST_LIMIT_USD=0.5\n")) == 0

    assert "cost cap: 0.5 USD per run (rules file 2, RUN_COST_LIMIT_USD 0.5)" in (
        capsys.readouterr().out
    )


def test_an_env_limit_above_the_rules_cap_refuses_to_start(tmp_path, capsys):
    assert check(SHIPPED, env_file(tmp_path, "RUN_COST_LIMIT_USD=10\n")) == 1

    captured = capsys.readouterr()
    assert "RUN_COST_LIMIT_USD: 10 is higher than budgets.cost_cap_usd_per_run (2)" in captured.err
    assert "refusing to start" in captured.err
    assert "rules ok" not in captured.out and "cost cap" not in captured.out


def test_a_bad_env_value_refuses_to_start(tmp_path, capsys):
    assert check(SHIPPED, env_file(tmp_path, "RUN_COST_LIMIT_USD=lots\n")) == 1

    assert "RUN_COST_LIMIT_USD: must be a positive number" in capsys.readouterr().err


def test_rules_problems_and_the_env_problem_are_printed_together(tmp_path, capsys):
    rules = broken(tmp_path, lambda d: d["fund"].update(yearly_limit="lots"))

    assert check(rules, env_file(tmp_path, "RUN_COST_LIMIT_USD=lots\n")) == 1

    err = capsys.readouterr().err
    assert "fund.yearly_limit" in err and "RUN_COST_LIMIT_USD" in err


def test_the_model_key_in_the_env_file_is_never_printed(tmp_path, capsys):
    text = "MODEL_API_KEY=planted-secret-value\nRUN_COST_LIMIT_USD=10\n"

    check(SHIPPED, env_file(tmp_path, text))

    captured = capsys.readouterr()
    assert "planted-secret-value" not in captured.out + captured.err


def test_the_process_environment_is_checked_as_well(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(COST_LIMIT_VARIABLE, "7")

    assert check(SHIPPED, env_file(tmp_path)) == 1

    assert "RUN_COST_LIMIT_USD: 7 is higher" in capsys.readouterr().err


# --- the defaults: rules/rules.yaml and .env in the folder the command runs in ---


def test_the_default_files_are_rules_slash_rules_dot_yaml_and_dot_env(
    tmp_path, monkeypatch, capsys
):
    (tmp_path / "rules").mkdir()
    shutil.copy(SHIPPED, tmp_path / "rules" / "rules.yaml")
    (tmp_path / ".env").write_text("RUN_COST_LIMIT_USD=1.25\n")
    monkeypatch.chdir(tmp_path)

    assert main(["rules", "check"]) == 0

    assert "cost cap: 1.25 USD per run" in capsys.readouterr().out


def test_the_default_dot_env_can_stop_the_start(tmp_path, monkeypatch, capsys):
    (tmp_path / "rules").mkdir()
    shutil.copy(SHIPPED, tmp_path / "rules" / "rules.yaml")
    (tmp_path / ".env").write_text("RUN_COST_LIMIT_USD=10\n")
    monkeypatch.chdir(tmp_path)

    assert main(["rules", "check"]) == 1

    assert "RUN_COST_LIMIT_USD" in capsys.readouterr().err


def test_a_missing_dot_env_is_fine(tmp_path, monkeypatch, capsys):
    (tmp_path / "rules").mkdir()
    shutil.copy(SHIPPED, tmp_path / "rules" / "rules.yaml")
    monkeypatch.chdir(tmp_path)

    assert main(["rules", "check"]) == 0
