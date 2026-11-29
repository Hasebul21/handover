"""Helpers for rule cases that run a whole request on the scripted stub model."""

import copy
from pathlib import Path
from typing import Any

from handover.evals.rule_cases import NONE
from handover.evals.runner import load_rows, run_row_records

REPO = Path(__file__).resolve().parents[4]
SCENARIOS = REPO / "tests" / "fixtures" / "scenarios"
EXTRA_SCENARIOS = REPO / "tests" / "fixtures" / "scenarios-extra"


def scenario(row_id: str) -> dict[str, Any]:
    """A copy of a shipped scenario row. Change the copy, never the file."""
    for row in load_rows(SCENARIOS):
        if row["id"] == row_id:
            return copy.deepcopy(row)
    raise KeyError(row_id)


def extra_scenario(row_id: str) -> dict[str, Any]:
    """A copy of a row from the extra folder. Change the copy, never the file."""
    for row in load_rows(EXTRA_SCENARIOS):
        if row["id"] == row_id:
            return copy.deepcopy(row)
    raise KeyError(row_id)


def variant(
    row_id: str,
    *,
    body: str | None = None,
    sender: str | None = None,
    date: str | None = None,
    subject: str | None = None,
    fields: dict[str, Any] | None = None,
    setup: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A copy of a scenario row with a different mail, extraction or setup.

    `fields` replaces keys in the scripted extraction (the second scripted reply). The
    copy keeps the row's expectations, which a case never reads: it reads the records.
    """
    row = scenario(row_id)
    mail = row["inbox"][0]
    for key, value in (("body", body), ("from", sender), ("date", date), ("subject", subject)):
        if value is not None:
            mail[key] = value
    if fields:
        extraction = row["stub"][mail["message_id"]][1]["reply"]
        extraction.update(fields)
        for key, value in fields.items():
            if key in extraction.get("null_reasons", {}):
                extraction["null_reasons"][key] = None if value is not None else "not_stated"
    if setup is not None:
        row["setup"] = {**(row.get("setup") or {}), **setup}
    row["id"] = f"{row_id}-case"
    return row


def run(row: dict[str, Any]) -> list[dict]:
    """The trace records of a row run once through the real loop."""
    _, records = run_row_records(row, REPO)
    return records


def decided_by(records: list[dict], request: int = 0) -> str:
    """The rule that decided a request: the first rule of its `request_end` record.

    A request that ended with no rule gives `NONE`. A request that never ended gives `NONE`.
    """
    ends = [r for r in records if r.get("control") == "request_end"]
    if request >= len(ends):
        return NONE
    rules = ends[request].get("rule_ids") or []
    return rules[0] if rules else NONE


def outcome_of(records: list[dict], request: int = 0) -> str | None:
    ends = [r for r in records if r.get("control") == "request_end"]
    return ends[request].get("outcome") if request < len(ends) else None


def denied_by(records: list[dict]) -> list[str]:
    """The rule of every denied call, in order."""
    return [
        str(r.get("policy_rule"))
        for r in records
        if r.get("type") == "call" and r.get("state") == "denied"
    ]


def request_decision(row: dict[str, Any]) -> str:
    """Run a row and return the rule that decided its first request."""
    return decided_by(run(row))
