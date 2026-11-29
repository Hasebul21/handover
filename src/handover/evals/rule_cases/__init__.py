"""The rule case table: for each rule ID, one case that must fire and one that must stay quiet.

A case calls the code that decides the rule and returns the ID of the rule that decided,
or `NONE` when no rule stopped or changed the input. A "fire" case must return its own
rule ID. A "quiet" case must return what it names in `expect`, which is never its own
rule ID, so the case proves that the same code path ran and chose differently.

How a case reaches the decision (`via`):

- `hook`: the policy hook for the rule, called directly with a built call context.
- `function`: the pure function or class that owns the rule, called directly.
- `request`: a whole request through the real loop, dispatcher and hooks on the scripted
  stub model. Used where the rule is decided inside a feature handler that needs the
  sandbox. The deciding rule is the first rule of the request's `request_end` record, or
  the rule of a denied call.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml

NONE = "none"
SHIPPED_RULES = Path(__file__).resolve().parents[4] / "rules" / "rules.yaml"

Kind = Literal["fire", "quiet"]
Via = Literal["hook", "function", "request"]


@dataclass(frozen=True)
class Case:
    rule_id: str
    kind: Kind
    name: str
    via: Via
    run: Callable[[], str]
    expect: str = NONE  # a quiet case: the result it must give instead of its own rule ID


_CASES: list[Case] = []


def fires(rule_id: str, *, via: Via):
    """Register a case that must return `rule_id`."""

    def register(run: Callable[[], str]) -> Callable[[], str]:
        _CASES.append(Case(rule_id, "fire", run.__name__, via, run))
        return run

    return register


def quiet(rule_id: str, *, via: Via, expect: str = NONE):
    """Register a case that must return `expect`, which is not `rule_id`."""
    if expect == rule_id:
        raise ValueError(f"{rule_id}: a quiet case cannot expect its own rule ID")

    def register(run: Callable[[], str]) -> Callable[[], str]:
        _CASES.append(Case(rule_id, "quiet", run.__name__, via, run, expect))
        return run

    return register


def rule_ids(rules_file: Path = SHIPPED_RULES) -> list[str]:
    """Every rule ID in the rules file, in file order."""
    data = yaml.safe_load(rules_file.read_text(encoding="utf-8"))
    return list(data["rule_index"])


def all_cases() -> list[Case]:
    # Importing a group module registers its cases. The imports are written out so that
    # no module is imported by name at run time.
    from handover.evals.rule_cases import (  # noqa: F401
        budget,
        daily,
        dedupe,
        explain,
        fund_info,
        leave,
        meeting,
        reconcile,
        report,
        routing,
        safety,
    )

    return list(_CASES)


def coverage(rules_file: Path = SHIPPED_RULES) -> tuple[list[str], list[str]]:
    """The rule IDs that have both cases and the rule IDs that lack one or both."""
    kinds: dict[str, set[str]] = {}
    for case in all_cases():
        kinds.setdefault(case.rule_id, set()).add(case.kind)
    ids = rule_ids(rules_file)
    both = [r for r in ids if kinds.get(r) == {"fire", "quiet"}]
    return both, [r for r in ids if r not in both]


def coverage_line(rules_file: Path = SHIPPED_RULES) -> str:
    """The line the test output and the eval report print, then any rule that lacks a case."""
    both, missing = coverage(rules_file)
    line = f"rules with both cases: {len(both)} of {len(both) + len(missing)}"
    if missing:
        line += "\nrules without both cases: " + ", ".join(missing)
    return line


def run_case(case: Case) -> tuple[bool, str]:
    """Run one case. Returns whether it passed and the result it gave."""
    result = case.run()
    wanted = case.rule_id if case.kind == "fire" else case.expect
    return result == wanted, result
