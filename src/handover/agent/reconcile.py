"""The nightly reconciliation (RECON-01): do the books add up?

The unattended loop starts this request once for each sandbox day, when the day changes.
Nobody presses anything, and no model is asked: code made the request, so code knows its
route (ROUTE-01). It runs under the report feature's route, which already reads HR data and
saves cases, and it only reads:

1. Read every fund balance row with its ledger entries, and every leave balance row with its
   opening balance and the approved leave records (`read_fund_books`, `read_leave_books`).
2. Check two sums, in code. A fund balance row's spent total must equal the sum of the
   employee's ledger entries for the year. A leave balance must equal the opening balance
   minus the approved leave days of the year. Each check and its result is one trace record.
3. For each mismatch, open one case for HR that names the employee, the expected and the
   actual values and the records involved, and pause only the feature that owns the record,
   with the same per-feature kill switch that `handover pause` sets (STOP-02). A fund record
   pauses fund. A leave record pauses leave. Every other feature keeps running.
4. A record that mismatched on an earlier day and still does is added to its case as one more
   dated observation, so one problem stays one case.

The check writes nothing to the ledger or the balances, and it sends no notice. HR finds the
case in `outputs/cases/`, and a person closes it and resumes the feature.
"""

from dataclasses import dataclass, field
from typing import Any

from handover.agent.common import fail_tool
from handover.agent.reconcile_store import CHANNEL, ReconcileStore
from handover.agent.request import Identity, Outcome
from handover.agent.request import RequestContext as Ctx
from handover.runtime.switches import FEATURE_RULE, read_switches, set_feature
from handover.runtime.trace import format_ts

RULE = "RECON-01"
CASE_TYPE = "reconcile_mismatch"
ROUTE = "leave_report"  # the report feature's route and tool list, which already read HR data
FEATURES = {"fund": "fund", "leave": "leave"}  # the feature that owns each kind of record
UNITS = {"fund": "cents", "leave": "days"}

__all__ = ["CHANNEL", "RULE", "Check", "fund_checks", "handle_reconcile", "leave_checks"]


@dataclass(frozen=True)
class Check:
    """One balance and the records behind it."""

    kind: str  # fund or leave
    employee_id: str
    year: int
    leave_type: str | None
    expected: int  # what the records add up to
    actual: int  # what the balance row says
    records: tuple[str, ...]  # the ledger entries or leave records involved
    facts: dict[str, Any] = field(default_factory=dict)  # opening, approved days, limit

    @property
    def key(self) -> str:
        """The record this check is about. The same key on a later day is the same problem."""
        parts = [self.kind, self.employee_id, str(self.year)]
        return ":".join(parts + ([self.leave_type] if self.leave_type else []))

    @property
    def matches(self) -> bool:
        return self.expected == self.actual


def fund_checks(books: dict[str, Any]) -> list[Check]:
    """A balance row's spent total against the sum of its ledger entries, in cents. An entry
    for an employee and year that has no balance row is a mismatch against zero."""
    entries: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for entry in books["entries"]:
        entries.setdefault((entry["employee_id"], int(entry["fund_year"])), []).append(entry)
    rows = {(b["employee_id"], int(b["fund_year"])): b for b in books["balances"]}
    checks = []
    for employee_id, year in sorted(set(rows) | set(entries)):
        held = entries.get((employee_id, year), [])
        row = rows.get((employee_id, year))
        checks.append(
            Check(
                kind="fund",
                employee_id=employee_id,
                year=year,
                leave_type=None,
                expected=sum(int(e["amount_cents"]) for e in held),
                actual=int(row["spent_cents"]) if row else 0,
                records=tuple(e["ledger_id"] for e in held),
                facts={"limit_cents": int(row["limit_cents"])} if row else {"balance_row": "none"},
            )
        )
    return checks


def leave_checks(books: dict[str, Any]) -> list[Check]:
    """A leave balance against its opening balance minus the approved days, in days."""
    approved: dict[tuple[str, int, str], list[dict[str, Any]]] = {}
    for record in books["records"]:
        key = (record["employee_id"], int(record["leave_year"]), record["leave_type"])
        approved.setdefault(key, []).append(record)
    checks = []
    for row in books["balances"]:
        key = (row["employee_id"], int(row["leave_year"]), row["leave_type"])
        taken = approved.get(key, [])
        days = sum(int(r["working_days"]) for r in taken)
        checks.append(
            Check(
                kind="leave",
                employee_id=row["employee_id"],
                year=int(row["leave_year"]),
                leave_type=row["leave_type"],
                expected=int(row["opening_days"]) - days,
                actual=int(row["remaining_days"]),
                records=tuple(r["leave_id"] for r in taken),
                facts={"opening": int(row["opening_days"]), "approved_days": days},
            )
        )
    return checks


async def handle_reconcile(ctx: Ctx) -> Outcome:
    day = str(ctx.incoming.payload["day"])
    store = ReconcileStore(ctx.claims.state)
    ctx.dispatcher.record_control(
        "reconcile_start",
        request_id=ctx.request_id,
        day=day,
        trigger="auto",
        rule_ids=[RULE],
        note="read only: the check writes nothing to the ledger or the balances",
    )

    fund = await ctx.tool(
        "read_fund_books",
        {},
        "Read every fund balance and its ledger entries.",
        route=ROUTE,
    )
    leave = await ctx.tool(
        "read_leave_books",
        {},
        "Read every leave balance, its opening balance and the approved leave records.",
        route=ROUTE,
    )
    if not (fund.ok and leave.ok):
        return await _unreadable(ctx, "read_fund_books" if not fund.ok else "read_leave_books")

    checks = fund_checks(fund.value) + leave_checks(leave.value)
    for check in checks:
        ctx.dispatcher.record_control(
            "reconcile_check",
            request_id=ctx.request_id,
            day=day,
            kind=check.kind,
            employee_id=check.employee_id,
            year=check.year,
            leave_type=check.leave_type,
            expected=check.expected,
            actual=check.actual,
            unit=UNITS[check.kind],
            result="match" if check.matches else "mismatch",
            records=list(check.records),
            rule_ids=[RULE],
        )
    mismatches = [c for c in checks if not c.matches]

    # The protective step first: it is local and quick, and it holds back the feature whose
    # numbers cannot be trusted whether or not the case file then saves.
    paused: list[str] = []
    for kind in sorted({c.kind for c in mismatches}):
        paused.append(_pause(ctx, FEATURES[kind], [c for c in mismatches if c.kind == kind]))

    opened: list[str] = []
    extended: list[str] = []
    case_file: str | None = None
    for check in mismatches:
        result = await _case(ctx, store, check, day)
        if result is None:
            return await _case_failed(ctx, check)
        action, path = result
        (opened if action == "opened" else extended).append(path)
        case_file = path

    ctx.dispatcher.record_control(
        "reconcile_done",
        request_id=ctx.request_id,
        day=day,
        fund_checked=sum(1 for c in checks if c.kind == "fund"),
        leave_checked=sum(1 for c in checks if c.kind == "leave"),
        mismatches=len(mismatches),
        cases_opened=len(opened),
        cases_extended=len(extended),
        paused=paused,
        rule_ids=[RULE],
    )
    fields = {
        "reconcile_day": day,
        "reconcile_checks": len(checks),
        "reconcile_mismatches": len(mismatches),
    }
    if not mismatches:
        return Outcome("completed", [RULE], fields=fields)
    return Outcome("escalated", [RULE], case_file=case_file, fields=fields)


def _pause(ctx: Ctx, feature: str, records: list[Check]) -> str:
    """Pause one feature with the kill switch `handover pause` sets, and apply it to this
    run now. A feature that is already paused stays paused."""
    traces = ctx.traces_dir
    if traces is None:
        raise RuntimeError("the reconciliation needs the traces folder to pause a feature")
    label, moment, changed = set_feature(traces, feature, True)
    switches = read_switches(traces)
    ctx.dispatcher.apply_switches(switches.paused_features, switches.tools_off)
    ctx.dispatcher.record_control(
        "reconcile_pause",
        request_id=ctx.request_id,
        feature=label,
        changed=changed,
        flipped_at=format_ts(moment),
        records=[c.key for c in records],
        rule_ids=[RULE, FEATURE_RULE],
        note="only this feature is paused, a person resumes it with `handover resume`",
    )
    return label


async def _case(ctx: Ctx, store: ReconcileStore, check: Check, day: str) -> tuple[str, str] | None:
    """Open the case for this record, or add today's finding to the case it already has.
    Returns ("opened" or "extended", the case file), or None when the file did not save."""
    observation = {
        "day": day,
        "run_id": ctx.run.run_id,
        "request_id": ctx.request_id,
        "expected": check.expected,
        "actual": check.actual,
    }
    known = store.case_for(check.key)
    if known is not None and ctx.cases.get(known["owner"], known["case_id"]) is not None:
        path = await ctx.extend_case(
            case_id=known["case_id"],
            owner=known["owner"],
            observation=observation,
            route=ROUTE,
        )
        if path is None:
            return None
        ctx.dispatcher.record_control(
            "reconcile_case_extended",
            request_id=ctx.request_id,
            case_id=known["case_id"],
            record=check.key,
            employee_id=check.employee_id,
            day=day,
            expected=check.expected,
            actual=check.actual,
            case_file=path,
            rule_ids=[RULE],
        )
        return "extended", path
    detail: dict[str, Any] = {
        "kind": check.kind,
        "record_key": check.key,
        "employee_id": check.employee_id,
        "year": check.year,
        "expected": check.expected,
        "actual": check.actual,
        "difference": check.actual - check.expected,
        "unit": UNITS[check.kind],
        "records": list(check.records),
        "first_seen": day,
        "paused_feature": FEATURES[check.kind],
        "changes_balance": False,
        "observations": [observation],
        **check.facts,
    }
    if check.leave_type:
        detail["leave_type"] = check.leave_type
    path = await ctx.save_case(
        purpose=f"reconcile:{check.key}",
        case_type=CASE_TYPE,
        outcome="escalated",
        rule_ids=[RULE],
        route=ROUTE,
        identity=None,
        writes_made=0,
        detail=detail,
        file_under=check.employee_id,
    )
    if path is None:
        return None
    case_id = (ctx.last_case or {})["case_id"]
    store.remember_case(check.key, case_id, check.employee_id)
    ctx.dispatcher.record_control(
        "reconcile_case_opened",
        request_id=ctx.request_id,
        case_id=case_id,
        record=check.key,
        employee_id=check.employee_id,
        day=day,
        expected=check.expected,
        actual=check.actual,
        case_file=path,
        rule_ids=[RULE],
    )
    return "opened", path


async def _unreadable(ctx: Ctx, tool: str) -> Outcome:
    """A read failed, so nothing was checked. That is not a mismatch: nothing is paused. The
    request ends failed with a case for HR, and the next sandbox day checks again."""
    if ctx.dispatcher.stopped_calls(ctx.request_id):
        return Outcome("cancelled", ["STOP-01"], cause="stop")
    return await fail_tool(
        ctx,
        Identity(checked=True),
        route=ROUTE,
        rule=RULE,
        stage=f"reconcile:{tool}",
        phrase="passed_to_hr",
    )


async def _case_failed(ctx: Ctx, check: Check) -> Outcome:
    """The case file did not save or read back. The feature stays paused, the failure is in
    the trace, and the request ends failed. The next sandbox day checks again."""
    if ctx.dispatcher.stopped_calls(ctx.request_id):
        return Outcome("cancelled", ["STOP-01"], cause="stop")
    ctx.dispatcher.record_control(
        "reconcile_case_failed",
        request_id=ctx.request_id,
        record=check.key,
        employee_id=check.employee_id,
        rule_ids=[RULE],
        note="the case could not be saved or read back; the feature stays paused",
    )
    return Outcome("failed", [RULE], cause="tool_error", fields={"write_state": "none"})
