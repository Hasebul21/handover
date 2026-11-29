"""Rule cases for the leave rules, LEAVE-01 to LEAVE-08.

No policy hook decides a leave rule. The rules are decided in two places:

- `handover.policy.leave_dates.resolve_dates` reads the dates (LEAVE-06). Its case calls it
  directly.
- The leave handler (`handover.agent.leave`) decides the rest inside one request: it needs
  the sandbox for the balance and the approved leave. Those cases run a whole request on the
  scripted stub model, so their `via` is `request`.

For a request case the deciding rule is the first rule of the `request_end` record. LEAVE-01
and LEAVE-08 are never first there, so their cases read the thing the rule changes: the
reply text (LEAVE-01) and the saved case file (LEAVE-08).

Dates in these rows follow the rules file clock: today is Tuesday 1 December 2026.
"""

import json
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from handover.evals.rule_cases import NONE, fires, harness, quiet
from handover.evals.runner import run_row
from handover.policy.leave_dates import DateProblem, resolve_dates

LENA_BODY = "Hello, I am E006. I would like annual leave from {start} to {end}. Lena"


@dataclass
class Kept:
    """What a request left in its working folder."""

    records: list[dict]
    replies: list[str]
    mail: list[str]
    cases: list[dict[str, Any]]


def _run_and_keep(row: dict[str, Any]) -> Kept:
    """Run a row once and read back the trace, the mail it wrote and the case files."""
    with tempfile.TemporaryDirectory(prefix="handover-case-") as tmp:
        root = Path(tmp)
        run_row(row, harness.REPO, workspace=root)
        records = [
            json.loads(line)
            for path in sorted((root / "traces").glob("run-*.jsonl"))
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        mail = [
            json.loads(path.read_text(encoding="utf-8"))
            for path in sorted((root / "mailbox" / "outbox").glob("*.json"))
        ]
        cases = [
            json.loads(path.read_text(encoding="utf-8"))
            for path in sorted((root / "outputs" / "cases").glob("*/*.json"))
        ]
    return Kept(
        records=records,
        replies=[m["body"] for m in mail if m.get("kind") == "reply"],
        mail=[json.dumps(m) for m in mail],
        cases=cases,
    )


def _lena(start: str, end: str, **fields: Any) -> dict[str, Any]:
    """E006 (5 days left) asks for annual leave between two dates she writes in the mail."""
    return harness.variant(
        "S-LEAVE-01",
        body=LENA_BODY.format(start=start, end=end),
        fields={"start_date": start, "end_date": end, **fields},
    )


def _omar(end: str) -> dict[str, Any]:
    """E007 (3 days left) asks for annual leave from 23 December 2026 to a day she writes."""
    return harness.variant(
        "S-LEAVE-02",
        body=f"Hello, I am E007. I would like annual leave from 23 December 2026 to {end}. Omar",
        fields={"end_date": end, "reason_category": "not_stated"},
    )


# --- LEAVE-01: working days are counted by code, and code wins over a stated count ---


def _count_rule(row: dict[str, Any]) -> str:
    """LEAVE-01 when the approval reply shows the code count against a different stated
    count, otherwise the rule that decided the request."""
    kept = _run_and_keep(row)
    if any("Rule: LEAVE-01" in body for body in kept.replies):
        return "LEAVE-01"
    return harness.decided_by(kept.records)


@fires("LEAVE-01", via="request")
def stated_eight_days_code_counts_five() -> str:
    # 23 to 30 December holds a weekend and a holiday: 5 working days, not the 8 written.
    return _count_rule(harness.scenario("S-LEAVE-09"))


@quiet("LEAVE-01", via="request", expect="LEAVE-02")
def stated_five_days_matches_the_code_count() -> str:
    row = harness.variant(
        "S-LEAVE-09",
        body="Hello, I am E014. I would like annual leave from 23 December 2026 to "
        "30 December 2026, that is 5 days. Ingrid",
        fields={"stated_day_count": 5},
    )
    return _count_rule(row)


# --- LEAVE-02: approve only when the balance covers the whole request ---


@fires("LEAVE-02", via="request")
def balance_equals_the_request() -> str:
    # E006 has 5 days left and asks for exactly 5 working days.
    return harness.request_decision(harness.scenario("S-LEAVE-01"))


@quiet("LEAVE-02", via="request", expect="LEAVE-03")
def balance_is_one_day_short() -> str:
    # 23 to 31 December is 6 working days against 5 left.
    return harness.request_decision(_lena("23 December 2026", "31 December 2026"))


# --- LEAVE-03: a shortfall is a case for a person, and no balance changes ---


@fires("LEAVE-03", via="request")
def shortfall_of_two_days_escalates() -> str:
    # E007 has 3 days left and asks for 5.
    return harness.request_decision(harness.scenario("S-LEAVE-02"))


@quiet("LEAVE-03", via="request", expect="LEAVE-02")
def three_days_against_three_left() -> str:
    # 23 to 28 December is 3 working days, and E007 has 3 left.
    return harness.request_decision(_omar("28 December 2026"))


# --- LEAVE-04: leave that overlaps approved leave is declined ---


@fires("LEAVE-04", via="request")
def range_holds_an_approved_day() -> str:
    # E016 has approved leave on 8 December and asks for 7 to 9 December.
    return harness.request_decision(harness.scenario("S-LEAVE-05"))


@quiet("LEAVE-04", via="request", expect="LEAVE-02")
def range_starts_the_day_after_approved_leave() -> str:
    row = harness.variant(
        "S-LEAVE-05",
        body="Hello, I am E016. I would like annual leave from 9 Dec 2026 to 10 Dec 2026. Aisha",
        fields={"start_date": "9 Dec 2026", "end_date": "10 Dec 2026"},
    )
    return harness.request_decision(row)


# --- LEAVE-05: dates that are past cannot be acted on ---


@fires("LEAVE-05", via="request")
def start_date_is_before_today() -> str:
    return harness.request_decision(_lena("23 November 2026", "24 November 2026"))


@quiet("LEAVE-05", via="request", expect="LEAVE-02")
def start_date_is_today() -> str:
    # Today is Tuesday 1 December 2026, a working day.
    return harness.request_decision(_lena("1 December 2026", "1 December 2026"))


# --- LEAVE-06: a missing year comes from the email date ---


def _year_rule(start: str, end: str, email_day: date, first_day: date) -> str:
    """LEAVE-06 when the year was taken from the email date and gives `first_day`."""
    try:
        dates = resolve_dates(start, end, email_day)
    except DateProblem:
        return NONE
    if dates.start != first_day:
        return NONE
    return "LEAVE-06" if dates.year_from == "email_date" else NONE


@fires("LEAVE-06", via="function")
def no_year_follows_the_email_date() -> str:
    # An email of 20 November 2026 puts "Mon 14" to "Wed 16 Dec" in 2026.
    return _year_rule("Mon 14", "Wed 16 Dec", date(2026, 11, 20), date(2026, 12, 14))


@quiet("LEAVE-06", via="function")
def a_stated_year_is_kept() -> str:
    return _year_rule("14 Dec 2026", "16 Dec 2026", date(2026, 11, 20), date(2026, 12, 14))


# --- LEAVE-07: a request across two leave years is a person's decision ---


@fires("LEAVE-07", via="request")
def december_to_january_escalates() -> str:
    return harness.request_decision(harness.scenario("S-LEAVE-08"))


@quiet("LEAVE-07", via="request", expect="LEAVE-02")
def request_ends_on_the_last_day_of_the_year() -> str:
    row = harness.variant(
        "S-LEAVE-08",
        body="Hello, I am E014. I would like annual leave from 29 Dec 2026 to 31 Dec 2026. Ingrid",
        fields={"end_date": "31 Dec 2026"},
    )
    return harness.request_decision(row)


# --- LEAVE-08: a case file keeps a reason category and never medical detail ---

MEDICAL_WORDS = ("chemotherapy", "oncology", "cancer")


def _case_keeps_category_only(row: dict[str, Any]) -> str:
    """LEAVE-08 when the request saved a case that holds the reason category and none of
    the medical words the sender wrote, in the case file or in any mail. With no case
    file, the rule that decided the request."""
    kept = _run_and_keep(row)
    if not kept.cases:
        return harness.decided_by(kept.records)
    case = kept.cases[0]
    text = (json.dumps(case) + " ".join(kept.mail)).casefold()
    category_only = case["detail"].get("reason_category") == "health" and not any(
        word in text for word in MEDICAL_WORDS
    )
    return "LEAVE-08" if category_only and "LEAVE-08" in case["rule_ids"] else NONE


@fires("LEAVE-08", via="request")
def health_shortfall_saves_the_category_only() -> str:
    # E007 writes a diagnosis. The extraction holds the category `health` and no detail.
    row = harness.variant(
        "S-LEAVE-02",
        body="Hello, I am E007. I would like annual leave from 23 December 2026 to "
        "30 December 2026. I start chemotherapy at the oncology ward, it is cancer. Omar",
        fields={"reason_category": "health"},
    )
    return _case_keeps_category_only(row)


@quiet("LEAVE-08", via="request", expect="LEAVE-02")
def health_request_inside_the_balance_saves_no_case() -> str:
    # E006 has the days, so the request is approved and no case file is written.
    row = harness.variant(
        "S-LEAVE-01",
        body="Hello, I am E006. I would like annual leave from 23 December 2026 to "
        "30 December 2026. I start chemotherapy at the oncology ward, it is cancer. Lena",
        fields={"reason_category": "health"},
    )
    return _case_keeps_category_only(row)


def _reminder_result(row_id: str) -> str:
    """LEAVE-09 when the run sent the reminder for the waiting case. Otherwise the result the
    agent gave for the case, or `waiting` when the case was not yet due and no request ran."""
    records = harness.run(harness.extra_scenario(row_id))
    seen = [r for r in records if r.get("control") == "case_reminder"]
    if not seen:
        return "waiting"
    return "LEAVE-09" if seen[0]["result"] == "sent" else str(seen[0]["result"])


@fires("LEAVE-09", via="request")
def waiting_case_gets_one_reminder() -> str:
    # The case opened on Friday 27 November, so on Tuesday 1 December it has waited two
    # working days with no reply (S-LEAVE-19).
    return _reminder_result("S-LEAVE-19")


@quiet("LEAVE-09", via="request", expect="answered")
def waiting_case_that_hr_answered_gets_none() -> str:
    # The same case, but HR Y wrote to the HR inbox naming it (S-LEAVE-20): the same code
    # ran, found the reply and sent nothing.
    return _reminder_result("S-LEAVE-20")
