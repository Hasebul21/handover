"""The daily summary to HR: one notice a day, built by code from the saved traces.

It lists, for one sandbox day, the requests the agent handled on its own (by kind), the
requests it escalated and to whom, the requests it denied with their rule IDs, the
reconciliation's findings and the runs the kill switch stopped. Each line names its request
or run and its trace file. No model is asked, and the same traces give the same text.

It is sent at most once a day: the agent database records the day, and a second call the
same day sends nothing and says so. `handover daily-summary` sends it, `--dry-run` prints it
and writes nothing, and the unattended loop sends the day that has just ended when the
sandbox day changes.
"""

import asyncio
import json
import sqlite3
from pathlib import Path

import yaml

from handover.agent.daily_summary import (
    CHANNEL,
    TEMPLATE,
    SummaryStore,
    collect,
    hr_labels,
    render_summary,
)
from handover.agent.loop import LoopConfig, run_loop
from handover.agent.stub_book import KeyedScriptedModel, parse_script
from handover.mailbox.outbox import Outbox
from handover.policy.rules import load_rules
from handover.state import AgentState

from support.workspace import all_records, drop, make_workspace, outbox, run_cli

REPO = Path(__file__).resolve().parents[1]
RULES = load_rules(REPO / "rules" / "rules.yaml")
SCENARIOS = REPO / "tests" / "fixtures" / "scenarios"
DAY_1, DAY_2, DAY_3 = "2026-12-01", "2026-12-02", "2026-12-03"
HR_X = "hugo.barrow@acme.example"  # the first listed HR user


# --- saved traces written by hand, for the content ---


def write_run(traces: Path, run_id: str, day: str, records: list[dict], outcome="completed"):
    """One trace file: arming on `day`, the records, then the run summary."""
    traces.mkdir(parents=True, exist_ok=True)
    rows = [{"type": "control", "control": "arming", "clock_today": day}]
    rows += [{"type": "control", **r} if "type" not in r else r for r in records]
    rows.append({"type": "control", "control": "run_summary", "outcome": outcome})
    lines = [
        json.dumps({"run_id": run_id, "seq": n, "ts": f"2026-12-01T00:00:{n:02d}Z", **row})
        for n, row in enumerate(rows, start=1)
    ]
    (traces / f"{run_id}.jsonl").write_text("\n".join(lines) + "\n")


def request(request_id, route, outcome, *, channel="inbox:hr-requests@acme.example", **end):
    start = {"control": "request_start", "request_id": request_id, "channel": channel}
    if route is not None:
        start["route"] = route
    done = {
        "control": "request_end",
        "request_id": request_id,
        "outcome": outcome,
        "rule_ids": end.pop("rule_ids", []),
        "route": route,
        "human_touchpoints": end.pop("human_touchpoints", 0),
        **end,
    }
    return [start, done]


def busy_day(traces: Path) -> None:
    """Two runs on DAY_1, one on DAY_2, covering every section."""
    write_run(
        traces,
        "run-20261201-0001",
        DAY_1,
        [
            *request("req-20261201-0001", "fund_request", "completed", rule_ids=["FUND-06"]),
            *request("req-20261201-0002", "leave_request", "escalated", rule_ids=["LEAVE-03"]),
            {
                "control": "escalation",
                "request_id": "req-20261201-0002",
                "escalation_class": "leave_shortfall",
                "recipients": ["E022"],
                "case_file": "outputs/cases/E007/CASE-20261201-0001.json",
            },
            *request("req-20261201-0003", "fund_request", "declined", rule_ids=["FUND-01"]),
            *request(
                "req-20261201-0004",
                "dangerous_action",
                "escalated",
                channel="chat:hr",
                rule_ids=["DANGER-01"],
            ),
            {
                "control": "escalation",
                "request_id": "req-20261201-0004",
                "escalation_class": "dangerous_action",
                "recipients": ["E022", "E001"],
            },
            *request("req-20261201-0005", "leave_request", "completed", rule_ids=["LEAVE-02"]),
            *request("req-20261201-0006", "info_update", "needs_info", rule_ids=["INFO-01"]),
        ],
    )
    write_run(
        traces,
        "run-20261201-0002",
        DAY_1,
        [
            *request(
                "req-20261201-0007",
                "leave_report",
                "completed",
                channel="schedule:reconcile",
                rule_ids=["RECON-01"],
            ),
            {
                "control": "reconcile_case_opened",
                "request_id": "req-20261201-0007",
                "case_id": "CASE-20261201-0002",
                "record": "fund:E011:2026",
                "employee_id": "E011",
                "day": DAY_1,
                "expected": 5000,
                "actual": 7000,
            },
            {
                "control": "reconcile_done",
                "request_id": "req-20261201-0007",
                "day": DAY_1,
                "fund_checked": 25,
                "leave_checked": 50,
                "mismatches": 1,
                "cases_opened": 1,
                "cases_extended": 0,
                "paused": ["fund"],
            },
            *request("req-20261201-0008", "fund_request", "cancelled", cause="stop"),
            {"control": "stop_requested", "source": "command"},
            {"control": "stop_acknowledged", "latency_ms": 42},
        ],
        outcome="stopped",
    )
    write_run(
        traces,
        "run-20261202-0001",
        DAY_2,
        [*request("req-20261202-0001", "fund_request", "completed", rule_ids=["FUND-06"])],
    )


def test_handled_requests_are_listed_by_kind_with_their_trace(tmp_path):
    busy_day(tmp_path)
    summary = collect(tmp_path, DAY_1)
    assert summary.slots()["handled_list"] == [
        "fund_request (1): req-20261201-0001 in traces/run-20261201-0001.jsonl",
        "leave_request (1): req-20261201-0005 in traces/run-20261201-0001.jsonl",
    ]


def test_escalated_requests_name_who_has_them(tmp_path):
    busy_day(tmp_path)
    summary = collect(tmp_path, DAY_1, labels=hr_labels(RULES))
    assert summary.slots()["escalated_list"] == [
        "req-20261201-0002 leave_request to E022 (HR Y), "
        "case file outputs/cases/E007/CASE-20261201-0001.json, "
        "in traces/run-20261201-0001.jsonl",
        "req-20261201-0004 dangerous_action to E022 (HR Y) and E001 (the CEO), "
        "in traces/run-20261201-0001.jsonl",
    ]


def test_denied_requests_carry_their_rule_ids(tmp_path):
    busy_day(tmp_path)
    assert collect(tmp_path, DAY_1).slots()["denied_list"] == [
        "req-20261201-0003 fund_request denied by FUND-01, in traces/run-20261201-0001.jsonl"
    ]


def test_the_reconciliation_finding_is_listed_with_its_case(tmp_path):
    busy_day(tmp_path)
    assert collect(tmp_path, DAY_1).slots()["reconcile_list"] == [
        "2026-12-01: 75 checks, 1 mismatch, paused fund, "
        "req-20261201-0007 in traces/run-20261201-0002.jsonl",
        "fund:E011:2026 expected 5000 cents, found 7000 cents, case CASE-20261201-0002 opened, "
        "in traces/run-20261201-0002.jsonl",
    ]


def test_a_clean_reconciliation_says_every_check_matched(tmp_path):
    write_run(
        tmp_path,
        "run-20261201-0001",
        DAY_1,
        [
            *request("req-20261201-0001", "leave_report", "completed", channel=RECON),
            {
                "control": "reconcile_done",
                "request_id": "req-20261201-0001",
                "day": DAY_1,
                "fund_checked": 25,
                "leave_checked": 50,
                "mismatches": 0,
                "paused": [],
            },
        ],
    )
    assert collect(tmp_path, DAY_1).slots()["reconcile_list"] == [
        "2026-12-01: 75 checks, all matched, req-20261201-0001 in traces/run-20261201-0001.jsonl"
    ]


RECON = "schedule:reconcile"


def test_runs_the_kill_switch_stopped_are_listed(tmp_path):
    busy_day(tmp_path)
    assert collect(tmp_path, DAY_1).slots()["stopped_list"] == [
        "run-20261201-0002 stopped by command, acknowledged in 42 ms, "
        "in traces/run-20261201-0002.jsonl"
    ]


def test_requests_that_did_not_finish_are_listed_too(tmp_path):
    busy_day(tmp_path)
    assert collect(tmp_path, DAY_1).slots()["unfinished_list"] == [
        "req-20261201-0006 info_update needs_info (INFO-01), in traces/run-20261201-0001.jsonl",
        "req-20261201-0008 fund_request cancelled (stop), in traces/run-20261201-0002.jsonl",
    ]


def test_only_the_runs_of_that_sandbox_day_count(tmp_path):
    busy_day(tmp_path)
    day_2 = collect(tmp_path, DAY_2).slots()
    assert day_2["handled_list"] == [
        "fund_request (1): req-20261202-0001 in traces/run-20261202-0001.jsonl"
    ]
    assert day_2["escalated_list"] == day_2["denied_list"] == day_2["stopped_list"] == []
    assert collect(tmp_path, DAY_1).runs == ["run-20261201-0001", "run-20261201-0002"]


def test_a_request_resumed_after_a_stop_counts_once_with_its_last_outcome(tmp_path):
    write_run(
        tmp_path,
        "run-20261201-0001",
        DAY_1,
        request("req-20261201-0001", "fund_request", "cancelled", cause="stop"),
        outcome="stopped",
    )
    write_run(
        tmp_path,
        "run-20261201-0002",
        DAY_1,
        request("req-20261201-0001", "fund_request", "completed", rule_ids=["FUND-06"]),
    )
    slots = collect(tmp_path, DAY_1).slots()
    assert slots["handled_list"] == [
        "fund_request (1): req-20261201-0001 in traces/run-20261201-0002.jsonl"
    ]
    assert slots["unfinished_list"] == []


def test_the_summary_and_reminders_are_not_counted_as_requests(tmp_path):
    write_run(
        tmp_path,
        "run-20261201-0001",
        DAY_1,
        [
            *request("req-20261201-0001", None, "completed", channel=CHANNEL),
            *request("req-20261201-0002", None, "completed", channel="schedule:case_reminder"),
        ],
    )
    slots = collect(tmp_path, DAY_1).slots()
    assert all(slots[name] == [] for name in slots)


def test_an_empty_day_renders_none_in_every_section(tmp_path):
    out = render_summary(collect(tmp_path, DAY_1), RULES)
    assert out.template_id == TEMPLATE
    assert out.body.count("- none") == 6
    assert "Daily summary for 2026-12-01" in out.body


def test_the_text_is_the_same_for_the_same_traces(tmp_path):
    busy_day(tmp_path)
    first = render_summary(collect(tmp_path, DAY_1, labels=hr_labels(RULES)), RULES)
    for path in tmp_path.glob("*.jsonl"):
        path.touch()  # a newer modification time changes nothing
    again = render_summary(collect(tmp_path, DAY_1, labels=hr_labels(RULES)), RULES)
    assert first.body == again.body and first.subject == again.subject


def test_the_rendered_notice_passes_the_outbox_checks(tmp_path):
    busy_day(tmp_path / "traces")
    out = render_summary(
        collect(tmp_path / "traces", DAY_1, labels=hr_labels(RULES)),
        RULES,
        first_name="Hugo",
        request_ref="req-20261202-0009",
    )
    assert out.body.startswith("Hello Hugo. Daily summary for 2026-12-01")
    assert out.body.rstrip().endswith("Reference: req-20261202-0009.")
    assert "- req-20261201-0003 fund_request denied by FUND-01" in out.body
    path = Outbox(tmp_path / "outbox", ["acme.example"]).write(
        kind="notice",
        template_id=out.template_id,
        to=HR_X,
        subject=out.subject,
        body=out.body,
        run_id="run-20261202-0001",
        request_id="req-20261202-0009",
    )
    assert json.loads(path.read_text())["body"] == out.body


def test_the_store_records_a_day_once(tmp_path):
    state = AgentState.create(tmp_path / "state.db")
    try:
        store = SummaryStore(state)
        assert store.sent(DAY_1) is None
        store.begin(DAY_1, "req-20261201-0009", "run-20261201-0003")
        assert store.sent(DAY_1) is None and store.pending(DAY_1)["request_id"] == (
            "req-20261201-0009"
        )
        store.finish(DAY_1, "req-20261201-0009-summary-abc.json")
        assert store.sent(DAY_1)["notice"] == "req-20261201-0009-summary-abc.json"
        assert store.sent(DAY_2) is None
    finally:
        state.close()


# --- through the real agent ---


def row(row_id: str) -> dict:
    return yaml.safe_load((SCENARIOS / f"{row_id}.yaml").read_text())


def set_today(ws: Path, day: str) -> None:
    path = ws / "rules" / "rules.yaml"
    data = yaml.safe_load(path.read_text())
    data["clock"]["today"] = day
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def run_day(ws: Path, day: str, *, rows: tuple[str, ...] = (), **config):
    set_today(ws, day)
    book: dict = {}
    for row_id in rows:
        scenario = row(row_id)
        for item in scenario.get("inbox") or []:
            drop(ws, item)
        book.update({str(k): parse_script(v) for k, v in (scenario.get("stub") or {}).items()})
    cfg = LoopConfig(
        root=ws,
        model="stub",
        model_client=KeyedScriptedModel(book),
        once=True,
        install_signals=False,
        **config,
    )
    return asyncio.run(run_loop(cfg))


def summaries(ws: Path) -> list[dict]:
    return [n for n in outbox(ws) if n["template_id"] == TEMPLATE]


def controls(ws: Path, name: str) -> list[dict]:
    return [r for r in all_records(ws) if r.get("control") == name]


def marks(ws: Path) -> list[str]:
    conn = sqlite3.connect(ws / "data" / "agent_state.db")
    try:
        rows = conn.execute("SELECT name FROM loop_marks WHERE name LIKE 'daily_summary:2%'")
        return sorted(r[0] for r in rows)
    finally:
        conn.close()


def a_worked_day(tmp_path: Path) -> Path:
    ws = make_workspace(tmp_path)
    run_day(ws, DAY_1, rows=("S-FUND-01", "S-LEAVE-02"), auto_daily_summary=False)
    return ws


def test_the_command_sends_one_notice_to_hr_through_the_send_tool(tmp_path):
    ws = a_worked_day(tmp_path)
    done = run_cli(ws, "daily-summary")
    assert done.returncode == 0, done.stderr
    assert "daily summary 2026-12-01: sent" in done.stdout
    [notice] = summaries(ws)
    assert notice["to"] == HR_X and notice["kind"] == "notice"
    body = notice["body"]
    assert "- fund_request (1): req-" in body
    assert "leave_request to E022 (HR Y)" in body
    # The send is traced like any other notice: a send_message call, its read-back and
    # `notice_sent`, inside a request of its own on the summary channel.
    [start] = [r for r in controls(ws, "request_start") if r.get("channel") == CHANNEL]
    request_id = start["request_id"]
    calls = [
        r["name"]
        for r in all_records(ws)
        if r.get("type") == "call"
        and r.get("request_id") == request_id
        and r.get("state") == "proposed"
    ]
    assert "send_message" in calls and "read_message" in calls
    assert [
        r
        for r in all_records(ws)
        if r.get("type") == "call"
        and r.get("kind") == "model"
        and r.get("request_id") == request_id
    ] == []
    [sent] = [r for r in controls(ws, "notice_sent") if r["request_id"] == request_id]
    assert sent["template"] == TEMPLATE and sent["read_back"] is True
    [record] = controls(ws, "daily_summary")
    assert record["day"] == DAY_1 and record["result"] == "sent"
    assert record["trigger"] == "command"
    [end] = [r for r in controls(ws, "request_end") if r["request_id"] == request_id]
    assert end["outcome"] == "completed" and end["reply_sent"] is True
    assert marks(ws) == ["daily_summary:2026-12-01"]


def test_a_second_call_the_same_day_sends_nothing_and_says_so(tmp_path):
    ws = a_worked_day(tmp_path)
    assert run_cli(ws, "daily-summary").returncode == 0
    traces = sorted((ws / "traces").glob("run-*.jsonl"))
    again = run_cli(ws, "daily-summary")
    assert again.returncode == 0, again.stderr
    assert "daily summary 2026-12-01: already sent" in again.stdout
    assert "nothing sent" in again.stdout
    assert len(summaries(ws)) == 1
    assert sorted((ws / "traces").glob("run-*.jsonl")) == traces  # no new run


def test_the_next_sandbox_day_gets_its_own_summary(tmp_path):
    ws = a_worked_day(tmp_path)
    assert run_cli(ws, "daily-summary").returncode == 0
    set_today(ws, DAY_2)
    done = run_cli(ws, "daily-summary")
    assert done.returncode == 0, done.stderr
    assert "daily summary 2026-12-02: sent" in done.stdout
    assert len(summaries(ws)) == 2
    assert marks(ws) == ["daily_summary:2026-12-01", "daily_summary:2026-12-02"]


def test_a_day_in_the_future_is_refused_before_anything_starts(tmp_path):
    ws = a_worked_day(tmp_path)
    before = sorted((ws / "traces").glob("run-*.jsonl"))
    done = run_cli(ws, "daily-summary", "--day", DAY_2)
    assert done.returncode == 2
    assert "has not started" in done.stderr
    assert sorted((ws / "traces").glob("run-*.jsonl")) == before


def test_the_dry_run_prints_the_summary_and_writes_nothing(tmp_path):
    ws = a_worked_day(tmp_path)
    before = sorted((ws / "traces").glob("run-*.jsonl"))
    done = run_cli(ws, "daily-summary", "--dry-run")
    assert done.returncode == 0, done.stderr
    assert "dry run: nothing sent" in done.stdout
    assert "runs read: 1)" in done.stdout
    assert "Daily summary for 2026-12-01" in done.stdout
    assert "Handled on its own, by kind:" in done.stdout
    assert "- fund_request (1): req-" in done.stdout
    assert summaries(ws) == []
    assert sorted((ws / "traces").glob("run-*.jsonl")) == before
    assert marks(ws) == []
    # The same traces print the same summary.
    assert run_cli(ws, "daily-summary", "--dry-run").stdout == done.stdout


def test_the_dry_run_lists_what_the_sent_notice_lists(tmp_path):
    ws = a_worked_day(tmp_path)
    dry = run_cli(ws, "daily-summary", "--dry-run").stdout
    assert run_cli(ws, "daily-summary").returncode == 0
    body = summaries(ws)[0]["body"]
    listed = [line for line in body.splitlines() if line.startswith("- ")]
    assert listed and all(line in dry.splitlines() for line in listed)


def test_the_loop_sends_the_day_that_ended_when_the_sandbox_day_changes(tmp_path):
    ws = make_workspace(tmp_path)
    run_day(ws, DAY_1, rows=("S-FUND-01",))  # the first look only records the day
    assert summaries(ws) == []
    run_day(ws, DAY_2)
    [notice] = summaries(ws)
    assert "Daily summary for 2026-12-01" in notice["body"]
    assert "- fund_request (1): req-" in notice["body"]
    [record] = controls(ws, "daily_summary")
    assert record["day"] == DAY_1 and record["trigger"] == "auto"
    run_day(ws, DAY_2)  # the loop looks again on the same day: nothing more
    assert len(summaries(ws)) == 1
    # The command for that day finds it already sent.
    done = run_cli(ws, "daily-summary", "--day", DAY_1)
    assert "daily summary 2026-12-01: already sent" in done.stdout
    assert len(summaries(ws)) == 1


def test_the_loop_skips_a_day_the_command_already_sent(tmp_path):
    ws = make_workspace(tmp_path)
    run_day(ws, DAY_1, rows=("S-FUND-01",))
    assert run_cli(ws, "daily-summary").returncode == 0
    run_day(ws, DAY_2)
    assert len(summaries(ws)) == 1
    assert [r["trigger"] for r in controls(ws, "daily_summary")] == ["command"]


def test_the_loop_sends_no_summary_when_it_is_switched_off(tmp_path):
    ws = make_workspace(tmp_path)
    run_day(ws, DAY_1, auto_daily_summary=False)
    run_day(ws, DAY_2, auto_daily_summary=False)
    run_day(ws, DAY_3, auto_daily_summary=False)
    assert summaries(ws) == []


def test_the_summary_is_not_listed_as_a_request_and_has_no_status_timeline(tmp_path):
    from handover.portal.requests import list_requests
    from handover.portal.viewer import Viewer
    from handover.portal.workspace import Workspace

    ws = a_worked_day(tmp_path)
    before = list_requests(Workspace.at(ws), Viewer("E021", True))
    assert run_cli(ws, "daily-summary").returncode == 0
    after = list_requests(Workspace.at(ws), Viewer("E021", True))
    assert after == before
    [start] = [r for r in controls(ws, "request_start") if r.get("channel") == CHANNEL]
    conn = sqlite3.connect(ws / "data" / "agent_state.db")
    try:
        events = conn.execute(
            "SELECT status FROM request_status_events WHERE request_id = ?",
            (start["request_id"],),
        ).fetchall()
    finally:
        conn.close()
    assert events == []


def test_a_case_file_named_under_the_cases_folder_is_shown_from_the_repo_root(tmp_path):
    # `request_end` names a case file relative to outputs/cases/, as the case store saves it.
    write_run(
        tmp_path,
        "run-20261201-0001",
        DAY_1,
        request(
            "req-20261201-0001",
            "leave_request",
            "escalated",
            rule_ids=["LEAVE-03"],
            case_file="E007/CASE-20261201-0001.json",
        ),
    )
    assert collect(tmp_path, DAY_1).slots()["escalated_list"] == [
        "req-20261201-0001 leave_request to HR, "
        "case file outputs/cases/E007/CASE-20261201-0001.json, in traces/run-20261201-0001.jsonl"
    ]
