"""The start-up check: refuse to start when RUN_COST_LIMIT_USD is higher than the rules file.

The rules file stays the ceiling. .env may only lower the cap, never raise it.
"""

from pathlib import Path

import pytest
import yaml

from hr_steward.env import COST_LIMIT_VARIABLE
from hr_steward.policy.rules import load_rules
from hr_steward.policy.startup import StartupError, load_startup

ROOT = Path(__file__).resolve().parents[1]
SHIPPED = ROOT / "rules" / "rules.yaml"
EXAMPLE = ROOT / ".env.example"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    monkeypatch.delenv(COST_LIMIT_VARIABLE, raising=False)


def env_file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / ".env"
    path.write_text(text)
    return path


def problems_of(rules_path, env_path) -> list[str]:
    with pytest.raises(StartupError) as caught:
        load_startup(rules_path, env_path)
    return caught.value.problems


def test_the_shipped_rules_cap_is_two_dollars_and_has_not_been_raised():
    # The cap in the rules file is the ceiling. Raise it only on purpose.
    assert load_rules(SHIPPED).data.budgets.cost_cap_usd_per_run == 2.0


def test_the_example_env_file_starts_cleanly_with_the_shipped_rules():
    startup = load_startup(SHIPPED, EXAMPLE)

    assert startup.env_cost_limit_usd == 2.0
    assert startup.cost_cap_usd == 2.0


def test_no_env_file_means_the_rules_cap_applies(tmp_path):
    startup = load_startup(SHIPPED, tmp_path / "missing.env")

    assert (startup.env_cost_limit_usd, startup.cost_cap_usd) == (None, 2.0)


def test_an_env_limit_equal_to_the_rules_cap_starts(tmp_path):
    startup = load_startup(SHIPPED, env_file(tmp_path, "RUN_COST_LIMIT_USD=2.0\n"))

    assert startup.cost_cap_usd == 2.0


def test_an_env_limit_below_the_rules_cap_becomes_the_effective_cap(tmp_path):
    startup = load_startup(SHIPPED, env_file(tmp_path, "RUN_COST_LIMIT_USD=0.75\n"))

    assert startup.cost_cap_usd == 0.75
    assert startup.rules.data.budgets.cost_cap_usd_per_run == 2.0  # the file itself is unchanged


def test_an_env_limit_above_the_rules_cap_refuses_to_start(tmp_path):
    problems = problems_of(SHIPPED, env_file(tmp_path, "RUN_COST_LIMIT_USD=10\n"))

    assert len(problems) == 1
    assert problems[0].startswith("RUN_COST_LIMIT_USD:")
    assert "10 is higher than" in problems[0]
    assert "budgets.cost_cap_usd_per_run (2)" in problems[0]
    assert "or lower" in problems[0]


def test_just_above_the_rules_cap_also_refuses(tmp_path):
    assert problems_of(SHIPPED, env_file(tmp_path, "RUN_COST_LIMIT_USD=2.01\n"))


def test_the_process_environment_is_checked_too(tmp_path, monkeypatch):
    monkeypatch.setenv(COST_LIMIT_VARIABLE, "5")

    assert problems_of(SHIPPED, tmp_path / "missing.env")


def test_the_check_follows_the_rules_file_not_a_fixed_number(tmp_path):
    data = yaml.safe_load(SHIPPED.read_text())
    data["budgets"]["cost_cap_usd_per_run"] = 0.5
    rules = tmp_path / "rules.yaml"
    rules.write_text(yaml.safe_dump(data, sort_keys=False))

    assert problems_of(rules, env_file(tmp_path, "RUN_COST_LIMIT_USD=1.0\n"))
    assert load_startup(rules, env_file(tmp_path, "RUN_COST_LIMIT_USD=0.25\n")).cost_cap_usd == 0.25


def test_a_bad_env_value_refuses_to_start(tmp_path):
    problems = problems_of(SHIPPED, env_file(tmp_path, "RUN_COST_LIMIT_USD=lots\n"))

    assert len(problems) == 1 and problems[0].startswith("RUN_COST_LIMIT_USD:")


def test_rules_problems_and_the_env_problem_are_reported_together(tmp_path):
    data = yaml.safe_load(SHIPPED.read_text())
    data["fund"]["yearly_limit"] = "lots"
    rules = tmp_path / "rules.yaml"
    rules.write_text(yaml.safe_dump(data, sort_keys=False))

    problems = problems_of(rules, env_file(tmp_path, "RUN_COST_LIMIT_USD=nonsense\n"))

    assert any(p.startswith("fund.yearly_limit:") for p in problems)
    assert any(p.startswith("RUN_COST_LIMIT_USD:") for p in problems)


def test_a_rules_file_that_cannot_load_is_enough_to_refuse_and_the_env_is_still_read(tmp_path):
    problems = problems_of(tmp_path / "nope.yaml", env_file(tmp_path, "RUN_COST_LIMIT_USD=oops\n"))

    assert any("nope.yaml" in p for p in problems)
    assert any(p.startswith("RUN_COST_LIMIT_USD:") for p in problems)


def test_an_env_limit_cannot_be_compared_when_the_rules_do_not_load(tmp_path):
    problems = problems_of(tmp_path / "nope.yaml", env_file(tmp_path, "RUN_COST_LIMIT_USD=10\n"))

    assert not any(p.startswith("RUN_COST_LIMIT_USD:") for p in problems)


def test_the_error_message_lists_every_problem(tmp_path):
    with pytest.raises(StartupError) as caught:
        load_startup(SHIPPED, env_file(tmp_path, "RUN_COST_LIMIT_USD=10\n"))

    assert "RUN_COST_LIMIT_USD" in str(caught.value)
    assert "1 problem" in str(caught.value)


def test_the_error_never_holds_the_model_key(tmp_path):
    text = "MODEL_API_KEY=planted-secret-value\nRUN_COST_LIMIT_USD=10\n"

    with pytest.raises(StartupError) as caught:
        load_startup(SHIPPED, env_file(tmp_path, text))

    assert "planted-secret-value" not in str(caught.value)
    assert "planted-secret-value" not in repr(caught.value.problems)
