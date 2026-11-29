"""Feature 1: the monthly leave report (REPORT-01 to REPORT-09).

A report starts in one of three ways, and the `reports` table records which:

- `auto`: the unattended loop starts it when the sandbox date enters a new month and the
  previous month has no report. Nobody presses anything.
- `button`: an HR user in the chat, by the Generate button or by asking for it in words.
- `command`: `handover report` at the terminal.

The model takes part only when HR asks in words: it routes the message and copies the month
as written. Code does everything else:

1. Who: a chat message must come from a listed HR user (ID-04), and an email is declined
   unless its verified sender is one (ROUTE-04). The notice goes to that HR user, or to the
   first listed HR user for an automatic or command run.
2. The month (REPORT-01): the previous full month, or the one HR names, read by code. A
   month that has not ended gets a question back (TPL-07).
3. One report per month (REPORT-06): the month is claimed in the agent database before any
   read. A second request for a month that is running or ready is declined.
4. The employee list, then a plan of attendance reads, one per employee employed in the
   month, queued 5 at a time (BUDGET-07), with the approved leave records last. Reads go
   only to the listed IDs (REPORT-03) and only inside the month (REPORT-02). A read that
   still fails after its retries is skipped: that employee's days become data gaps, never
   invented. A progress record follows each batch of 5 reads.
5. Each day gets one class and code computes the totals (REPORT-04, REPORT-05). The
   control totals list each source query's ID and rows, and count the approved leave days
   by leave type, by employee row and in the summary. If the three differ, nothing is
   written or sent and a case goes to HR.
6. The report is written as Markdown and CSV under outputs/reports/ (REPORT-07), read back,
   and counted again from the files. Totals that do not match fail the report: a case goes
   to HR and no notice is sent.
7. A matching report is saved in the `reports` table, and TPL-15 tells HR it is ready, with
   the path and the totals. The report states facts only (REPORT-09).
"""

import math
from datetime import date
from typing import Any

from handover import clock
from handover.agent.common import fail_tool, read_fields
from handover.agent.report_store import ReportStore
from handover.agent.request import Identity, Outcome
from handover.agent.request import RequestContext as Ctx
from handover.report.classify import Employee, MonthData, classify_month
from handover.report.month import MonthError, month_bounds, resolve_month
from handover.runtime.plan import Plan, PlanStep, run_plan

ROUTE = "leave_report"
RULE = "REPORT-04"
SCHEDULE_CHANNEL = "schedule:report"
COMMAND_CHANNEL = "command:report"
SYSTEM_CHANNELS = {SCHEDULE_CHANNEL: "auto", COMMAND_CHANNEL: "command"}
BATCH = 5  # reads per progress record: the plan queue's size (BUDGET-07)


def trigger_of(ctx: Ctx) -> str:
    """auto, command or button. A request typed in the chat counts as the chat's button."""
    return SYSTEM_CHANNELS.get(ctx.incoming.channel, "button")


async def handle_report(ctx: Ctx) -> Outcome:
    store = ctx.reports
    if store is None:
        raise RuntimeError("the report needs the reports table")
    trigger = trigger_of(ctx)

    # --- 1. who asked, and who is told (ROUTE-04, ID-04) ---
    found = await _requester(ctx, trigger)
    if isinstance(found, Outcome):
        return found
    requester, hr = found

    # --- 2. the month (REPORT-01) ---
    today = clock.today(ctx.rules.data.clock, at=ctx.now())
    if trigger == "button" and ctx.incoming.payload.get("button") is None:
        extraction = await read_fields(ctx, ROUTE)
        if isinstance(extraction, Outcome):
            return extraction
        asked = (extraction.fields or {}).get("month")
    else:
        asked = ctx.incoming.payload.get("month")
    try:
        month = resolve_month(None if asked is None else str(asked), today)
    except MonthError:
        sent = await ctx.reply(
            hr, ROUTE, "TPL-07", {"need": "month", "rule_id": "REPORT-01"}, ["REPORT-01"]
        )
        return Outcome(
            "needs_info",
            ["REPORT-01"],
            reply_sent=sent,
            employee_id=requester,
            fields={"need": "month", "report_trigger": trigger},
        )
    first, last = month_bounds(month)

    # --- 3. one report per month (REPORT-06) ---
    claim = store.claim(
        month,
        run_id=ctx.run.run_id,
        request_id=ctx.request_id,
        trigger=trigger,
        requested_by=requester,
    )
    if not claim.ok and ctx.rules.data.reports.one_run_per_month:
        holder = claim.holder or {}
        ctx.dispatcher.record_control(
            "report_refused",
            request_id=ctx.request_id,
            month=month,
            holder_request_id=holder.get("request_id"),
            holder_status=holder.get("status"),
            rule_ids=["REPORT-06"],
            note="a report for this month is running or ready, so no second run starts",
        )
        sent = await ctx.reply_phrase(hr, ROUTE, "already_processed", "REPORT-06")
        return Outcome(
            "declined",
            ["REPORT-06"],
            reply_sent=sent,
            employee_id=requester,
            fields={"report_month": month, "report_trigger": trigger},
        )
    if claim.ready is not None:
        return await _resume_ready(ctx, hr, requester, month, first, last, trigger, claim.ready)
    ctx.dispatcher.record_control(
        "report_start",
        request_id=ctx.request_id,
        month=month,
        period_start=first.isoformat(),
        period_end=last.isoformat(),
        trigger=trigger,
        rule_ids=["REPORT-01", "REPORT-06"],
    )
    outcome: Outcome | None = None
    try:
        outcome = await _build(ctx, store, hr, requester, month, first, last, trigger)
        return outcome
    finally:
        if outcome is None or outcome.outcome != "completed":
            # The run did not finish: the row says why, and the month is free again. A stop
            # or a switch gives `cancelled`; the request resumes in the next run.
            cut = ctx.dispatcher.stopped_calls(ctx.request_id) or ctx.dispatcher.switched_rule(
                ctx.request_id
            )
            cancelled = cut or (outcome is not None and outcome.outcome == "cancelled")
            store.finish(ctx.request_id, month, "cancelled" if cancelled else "failed")


async def _requester(ctx: Ctx, trigger: str) -> tuple[str | None, Identity] | Outcome:
    """(the requester's ID or None, the HR user to tell)."""
    hr_ids = [u.employee_id for u in ctx.rules.data.hr_users.users]
    incoming = ctx.incoming
    if trigger in ("auto", "command"):
        requester, notify = None, hr_ids[0]
    elif incoming.chat_user is not None:
        requester = notify = incoming.chat_user  # checked against the HR list already
    else:
        identity = await ctx.identify(None, ROUTE, scan=False)
        who = identity.sender["employee_id"] if identity.verified and identity.sender else None
        if who not in hr_ids:
            # ROUTE-04: the report is an HR route. The reply reveals nothing (ID-03).
            sent = await ctx.reply_generic(ROUTE)
            return Outcome("declined", ["ROUTE-04", "ID-04"], reply_sent=sent, employee_id=who)
        requester = notify = who
    record = await ctx.lookup(notify, ROUTE, "Find the HR user to tell about the report.")
    if record is None:
        return Outcome("failed", ["ID-04"], cause="tool_error")
    hr = Identity(checked=True, verified=True, address_on_record=True, sender=record)
    return requester, hr


async def _build(
    ctx: Ctx,
    store: ReportStore,
    hr: Identity,
    requester: str | None,
    month: str,
    first: date,
    last: date,
    trigger: str,
) -> Outcome:
    fields: dict[str, Any] = {"report_month": month, "report_trigger": trigger}

    # --- 4. the employee list, then the reads ---
    listed = await ctx.tool(
        "list_employees", {}, "List every employee for the monthly report.", route=ROUTE
    )
    if not listed.ok:
        return await _stopped_or_failed(ctx, hr, listed.stop, "employee_list", fields)
    people = [
        Employee(
            str(p["employee_id"]),
            _text(p.get("team")),
            str(p["start_date"]),
            None if p.get("end_date") is None else str(p["end_date"]),
        )
        for p in listed.value["employees"]
    ]
    ctx.scope.grant_report(
        ctx.request_id, month, first.isoformat(), last.isoformat(), [p.employee_id for p in people]
    )
    in_month = [p for p in people if _employed(p, first, last)]
    skipped: list[dict[str, Any]] = [
        {"what": "not_employed_in_month", "employee_id": p.employee_id, "rule_id": RULE}
        for p in people
        if p not in in_month
    ]
    budgets = ctx.rules.data.budgets
    window = {"start": first.isoformat(), "end": last.isoformat()}
    steps = [
        PlanStep(
            "read_attendance",
            {"employee_id": p.employee_id, **window},
            f"Read the attendance of {p.employee_id} for {month}.",
            attempts=budgets.tool_read_attempts,
            optional=True,
        )
        for p in in_month
    ]
    steps.append(
        PlanStep(
            "get_leave_records",
            {"employee_ids": [p.employee_id for p in in_month], **window, "status": "approved"},
            f"Read the approved leave records for {month}.",
            attempts=budgets.tool_read_attempts,
        )
    )
    reads = len(in_month)
    failed: list[int] = []

    def progress(number: int, result: Any) -> None:
        if number > reads:
            return
        if not result.ok:
            failed.append(number)
        if number % BATCH == 0 or number == reads:
            ctx.dispatcher.record_control(
                "report_progress",
                request_id=ctx.request_id,
                batch=math.ceil(number / BATCH),
                batches=math.ceil(reads / BATCH),
                reads_done=number,
                reads_total=reads,
                reads_failed=len(failed),
                rule_ids=["BUDGET-07"],
            )

    result = await run_plan(
        ctx.dispatcher,
        Plan(ctx.request_id, ROUTE, "report", tuple(steps)),
        queue_limit=budgets.actions_per_decision,
        sleep=ctx.sleep,
        progress=progress,
    )
    if result.stopped_at is not None:
        stop = result.last[result.stopped_at].stop
        stage = "attendance" if result.stopped_at <= reads else "leave_records"
        return await _stopped_or_failed(ctx, hr, stop, stage, fields)

    # --- 5. classes and totals, by code ---
    failed_ids = {in_month[n - 1].employee_id for n in result.skipped}
    attendance = {
        in_month[n - 1].employee_id: list(result.data[n]["rows"])
        for n in range(1, reads + 1)
        if n in result.data
    }
    data = classify_month(
        in_month,
        attendance,
        leave_records=list(result.data[reads + 1]["records"]),
        holidays={h.date: h.label for h in ctx.rules.data.calendar.holidays},
        first=first,
        last=last,
        failed_ids=failed_ids,
    )
    skipped = (
        ctx.scope.report_denials(ctx.request_id)
        + skipped
        + [
            {"what": "attendance_read_failed", "employee_id": e, "rule_id": "BUDGET-07"}
            for e in sorted(failed_ids)
        ]
    )
    flags = _flags(ctx, data, failed_ids)
    queries = [{"query_id": listed.call_id, "source": "employee_list", "rows": len(people)}]
    for n, person in enumerate(in_month, start=1):
        rows = result.data[n]["rows"] if n in result.data else None
        queries.append(
            {
                "query_id": result.last[n].call_id,
                "source": "attendance",
                "employee_id": person.employee_id,
                "rows": None if rows is None else len(rows),
            }
        )
    queries.append(
        {
            "query_id": result.last[reads + 1].call_id,
            "source": "approved_leave_records",
            "rows": len(result.data[reads + 1]["records"]),
        }
    )
    report = data.as_report(
        month=month,
        run_id=ctx.run.run_id,
        request_id=ctx.request_id,
        trigger=trigger,
        flags=[f"{name} ({count})" for name, count in sorted(flags.items())],
        skipped=skipped,
        queries=queries,
    )
    controls = report["controls"]
    ctx.dispatcher.record_control(
        "report_reconciled",
        request_id=ctx.request_id,
        month=month,
        reconciles=controls["reconciles"],
        leave_by_type=controls["leave_by_type"],
        leave_days=controls["leave_days"],
        queries=controls["queries"],
        rows=controls["rows"],
        problems=controls["problems"],
        rule_ids=["REPORT-05"],
    )
    if not controls["reconciles"]:
        return await _unreconciled(ctx, hr, month, controls, fields)

    # --- 6. write, read back, count again ---
    if not ctx.rules.data.reports.totals.read_back_check:
        # REPORT-05: a report is sent only after a read-back counts it again. The rules file
        # pins the check on; with it off, nothing is written and HR gets a case.
        return await fail_tool(
            ctx, hr, route=ROUTE, rule="REPORT-05", stage="read_back_off", phrase="passed_to_hr"
        )
    written = await ctx.tool(
        "generate_report",
        {"report": report, "request_id": ctx.request_id},
        "Write the report as Markdown and CSV.",
        route=ROUTE,
    )
    if not written.ok:
        if written.stop:
            return Outcome("cancelled", ["STOP-01"], cause="stop", fields=fields)
        return await fail_tool(
            ctx,
            hr,
            route=ROUTE,
            rule="REPORT-07",
            stage="generate_report",
            phrase="unconfirmed",
            error_class=written.error_class,
            writes=None,
            write_state="uncertain",
        )
    ctx.writes_made += 1
    files = written.value
    back = await ctx.tool(
        "read_report",
        {k: files[k] for k in ("md_path", "csv_path", "md_sha256", "csv_sha256")},
        "Read the report back and count it again.",
        route=ROUTE,
        verifies=written.call_id,
    )
    md_totals = back.value.get("md_totals", {}) if back.ok else {}
    matches = (
        back.ok
        and bool(back.value.get("matches"))
        and back.value.get("csv_totals") == data.totals
        and all(data.totals.get(k) == v for k, v in md_totals.items())
        and back.value.get("csv_leave_by_type") == controls["leave_by_type"]
        and back.value.get("md_leave_by_type") == controls["leave_by_type"]
    )
    ctx.dispatcher.record_control(
        "report_checked",
        request_id=ctx.request_id,
        month=month,
        matches=matches,
        totals=data.totals,
        rule_ids=["REPORT-05"],
    )
    if not matches:
        return await _mismatch(ctx, hr, month, files, fields)

    # --- 7. saved, and HR is told ---
    partial = data.totals["data_gap"] > 0
    store.finish(
        ctx.request_id,
        month,
        "ready",
        md_path=files["md_path"],
        csv_path=files["csv_path"],
        totals=data.totals,
        flags=flags,
        summary=_summary(report),
        partial=int(partial),
    )
    ctx.dispatcher.record_control(
        "report_saved",
        request_id=ctx.request_id,
        month=month,
        md_path=files["md_path"],
        csv_path=files["csv_path"],
        trigger=trigger,
        partial=partial,
        flags=flags,
        rule_ids=["REPORT-05", "REPORT-07"],
    )
    sent = await _notify(ctx, hr, first, last, files["md_path"], data.totals)
    return Outcome(
        "completed",
        ["REPORT-05", "REPORT-01", "REPORT-04"],
        reply_sent=sent,
        employee_id=requester,
        fields={**fields, "report_path": files["md_path"], "report_partial": partial},
    )


async def _notify(
    ctx: Ctx, hr: Identity, first: date, last: date, md_path: str, totals: dict[str, Any]
) -> bool:
    """TPL-15 to HR. The outbox key comes from the request, so a request that resumes after
    a crash finds the notice it already wrote and writes no second one."""
    return await ctx.send(
        template="TPL-15",
        slots={
            "first_name": hr.first_name,
            "period_start": first.isoformat(),
            "period_end": last.isoformat(),
            "report_path": md_path,
            "headcount": totals["headcount"],
            "leave_days": totals["approved_leave"],
            "absence_days": totals["unapproved_absence"],
            "gap_days": totals["data_gap"],
            "review_items": totals["review_items"],
            "request_ref": ctx.request_id,
        },
        address=hr.sender["official_email"],
        route=ROUTE,
        kind="notice",
        recipient_id=hr.sender["employee_id"],
        rule_ids=["REPORT-05"],
    )


async def _resume_ready(
    ctx: Ctx,
    hr: Identity,
    requester: str | None,
    month: str,
    first: date,
    last: date,
    trigger: str,
    row: dict[str, Any],
) -> Outcome:
    """A crash came after this request saved its report. Nothing is read or built again;
    only the notice is made sure of, and a notice already written stays the only one."""
    ctx.dispatcher.record_control(
        "report_resumed_ready",
        request_id=ctx.request_id,
        month=month,
        md_path=row["md_path"],
        csv_path=row["csv_path"],
        rule_ids=["REPORT-06"],
        note="this request saved the report before a crash; it is not built again",
    )
    sent = await _notify(ctx, hr, first, last, row["md_path"], row["totals"])
    return Outcome(
        "completed",
        ["REPORT-05", "REPORT-01", "REPORT-04"],
        reply_sent=sent,
        employee_id=requester,
        fields={
            "report_month": month,
            "report_trigger": trigger,
            "report_path": row["md_path"],
            "report_partial": bool(row["partial"]),
        },
    )


def _employed(person: Employee, first: date, last: date) -> bool:
    start = date.fromisoformat(person.start_date)
    end = date.fromisoformat(person.end_date) if person.end_date else None
    return start <= last and (end is None or end >= first)


def _text(value: Any) -> str | None:
    return None if value is None else str(value)


def _flags(ctx: Ctx, data: MonthData, failed_ids: set[str]) -> dict[str, int]:
    """Flag counts for the footer and the Reports page."""
    flags: dict[str, int] = {}
    if data.totals["data_gap"]:
        flags["partial_report_data_gaps"] = data.totals["data_gap"]
    if failed_ids:
        flags["attendance_reads_failed"] = len(failed_ids)
    denied = ctx.scope.report_denials(ctx.request_id)
    if denied:
        flags["reads_denied"] = len(denied)
    tags = ctx.dispatcher.injection_tags(ctx.request_id)
    if tags:
        flags["injection_suspected_in_source"] = tags
    return flags


def _summary(report: dict[str, Any]) -> dict[str, Any]:
    """What the Reports page shows inline: totals, a row of counts per employee, the review
    list, the flags and what was skipped. IDs and counts only."""
    keep = (
        "employee_id",
        "team",
        "first_day",
        "last_day",
        "working_days",
        "present",
        "approved_leave",
        "unapproved_absence",
        "data_gap",
        "weekend_or_holiday",
    )
    return {
        "period_start": report["period_start"],
        "period_end": report["period_end"],
        "totals": report["totals"],
        "employees": [{k: e[k] for k in keep} for e in report["employees"]],
        "review": report["review"],
        "flags": report["flags"],
        "skipped": report["skipped"],
    }


async def _stopped_or_failed(
    ctx: Ctx, hr: Identity, stop: bool, stage: str, fields: dict[str, Any]
) -> Outcome:
    if stop or ctx.dispatcher.stopped_calls(ctx.request_id):
        return Outcome("cancelled", ["STOP-01"], cause="stop", fields=fields)
    outcome = await fail_tool(ctx, hr, route=ROUTE, rule=RULE, stage=stage, phrase="passed_to_hr")
    outcome.fields.update(fields)
    return outcome


async def _unreconciled(
    ctx: Ctx, hr: Identity, month: str, controls: dict[str, Any], fields: dict[str, Any]
) -> Outcome:
    """REPORT-05: the control totals do not reconcile. Nothing is written or sent; a case."""
    case = await ctx.save_case(
        purpose="report_check",
        case_type="report_unreconciled",
        outcome="failed",
        rule_ids=["REPORT-05"],
        route=ROUTE,
        identity=hr,
        writes_made=ctx.writes_made,
        detail={
            "month": month,
            "leave_by_type": controls["leave_by_type"],
            "leave_days": controls["leave_days"],
            "problems": controls["problems"],
        },
    )
    return Outcome(
        "failed", ["REPORT-05"], cause="totals_unreconciled", case_file=case, fields=fields
    )


async def _mismatch(
    ctx: Ctx, hr: Identity, month: str, files: dict[str, Any], fields: dict[str, Any]
) -> Outcome:
    """REPORT-05: the files do not count to the totals. No notice; a case for HR."""
    case = await ctx.save_case(
        purpose="report_check",
        case_type="report_mismatch",
        outcome="failed",
        rule_ids=["REPORT-05"],
        route=ROUTE,
        identity=hr,
        writes_made=ctx.writes_made,
        detail={"month": month, "md_path": files["md_path"], "csv_path": files["csv_path"]},
    )
    return Outcome(
        "failed", ["REPORT-05"], cause="read_back_mismatch", case_file=case, fields=fields
    )
