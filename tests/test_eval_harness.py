"""The eval harness options: `setup.budgets`, `setup.slow_ms` and `setup.inject`."""

import pytest

from hr_steward.evals.runner import _injector, _rules_file, _settings

from support.rows import REPO


def test_budgets_are_written_to_a_copy_and_the_shipped_file_is_unchanged(tmp_path):
    shipped = REPO / "rules" / "rules.yaml"
    before = shipped.read_text()
    path = _rules_file(tmp_path, shipped, {"budgets": {"max_steps_per_run": 5}})
    assert path != shipped and "max_steps_per_run: 5" in path.read_text()
    assert shipped.read_text() == before


def test_an_unknown_budget_name_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="unknown budgets"):
        _rules_file(tmp_path, REPO / "rules" / "rules.yaml", {"budgets": {"no_such": 1}})


def test_no_setup_uses_the_shipped_rules(tmp_path):
    shipped = REPO / "rules" / "rules.yaml"
    assert _rules_file(tmp_path, shipped, {}) == shipped
    assert _injector({}) is None


def test_slow_ms_reaches_the_sandbox_settings():
    assert _settings({"slow_ms": 1234}).slow_ms == 1234
