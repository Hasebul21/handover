"""The start-up check: the rules file and the cost limit in .env must agree.

The rules file is the ceiling for the cost cap. RUN_COST_LIMIT_USD may lower it and may never
raise it, so a start with a higher value is refused. Every problem is reported at once.
"""

from dataclasses import dataclass
from pathlib import Path

from hr_steward.env import COST_LIMIT_VARIABLE, DEFAULT_ENV_FILE, read_cost_limit
from hr_steward.policy.rules import Rules, RulesError, effective_cost_cap, load_rules


class StartupError(Exception):
    """The agent must not start. `problems` lists every reason."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = list(problems)
        count = len(self.problems)
        header = f"start-up has {count} problem{'s' if count != 1 else ''}:"
        super().__init__("\n".join([header, *(f"  - {p}" for p in self.problems)]))


@dataclass(frozen=True)
class Startup:
    """A start that passed. `cost_cap_usd` is the cap in force: the lower of the two."""

    rules: Rules
    env_cost_limit_usd: float | None
    cost_cap_usd: float


def load_startup(rules_path: Path | str, env_file: Path | str | None = DEFAULT_ENV_FILE) -> Startup:
    """Validate the rules file and the env limit together, or raise `StartupError`."""
    problems: list[str] = []
    rules: Rules | None = None
    try:
        rules = load_rules(rules_path)
    except RulesError as exc:
        problems += exc.problems
    env_cap, env_problems = read_cost_limit(env_file)
    problems += env_problems
    if rules is not None and env_cap is not None:
        ceiling = rules.data.budgets.cost_cap_usd_per_run
        if env_cap > ceiling:
            problems.append(
                f"{COST_LIMIT_VARIABLE}: {env_cap:g} is higher than "
                f"budgets.cost_cap_usd_per_run ({ceiling:g}) in the rules file. "
                f"The rules file is the ceiling, so set {COST_LIMIT_VARIABLE} "
                f"to {ceiling:g} or lower"
            )
    if problems or rules is None:
        raise StartupError(problems)
    cap = effective_cost_cap(rules.data.budgets.cost_cap_usd_per_run, env_cap)
    return Startup(rules=rules, env_cost_limit_usd=env_cap, cost_cap_usd=cap)
