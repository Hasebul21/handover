"""The shipped rules file, with some budgets changed, for a test of a different rule."""

import tempfile
from pathlib import Path

import yaml

from hr_steward.policy.rules import Rules, load_rules

SHIPPED = Path(__file__).resolve().parents[2] / "rules" / "rules.yaml"
# A test of the run cost cap, the step limit or the queue must not stop at the per-request
# fuses first. These values keep BUDGET-09 and BUDGET-10 out of its way.
WITHOUT_REQUEST_FUSES = {"identical_calls_limit": 20, "cost_cap_usd_per_request": 1000}


def shipped_rules(**budgets: object) -> Rules:
    data = yaml.safe_load(SHIPPED.read_text())
    data["budgets"].update(budgets)
    folder = Path(tempfile.mkdtemp(prefix="rules-"))
    path = folder / "rules.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return load_rules(path)
