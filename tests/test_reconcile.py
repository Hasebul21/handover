"""The nightly reconciliation (RECON-01), on the scripted model.

The unattended loop checks the books once for each sandbox day:

- each fund balance equals the sum of its ledger entries;
- each leave balance equals the opening balance minus the approved leave days.

The check only reads. On a mismatch it opens one case for HR and pauses only the feature
that owns the record, with the same per-feature kill switch `handover pause` uses. The same
record on the next day adds to that case. Every check and its result is in the trace.

Each test drives the real loop in this process, one `run_loop` call for each sandbox day.
The first look in a workspace only records the day, so a new workspace does not reconcile
until the day changes, as the monthly report does.
"""

import asyncio
import json
import sqlite3
from pathlib import Path

import yaml

from handover.agent.loop import LoopConfig, run_loop
from handover.agent.stub_book import KeyedScriptedModel, parse_script
from handover.policy.rules import load_rules
from handover.runtime.switches import read_switches
from handover.sandbox.seed import table_digest

from support.workspace import all_records, drop, make_workspace, outbox

REPO = Path(__file__).resolve().parents[1]
SCENARIOS = REPO / "tests" / "fixtures" / "scenarios"
DAY_1, DAY_2, DAY_3 = "2026-12-01", "2026-12-02", "2026-12-03"
RULE = "RECON-01"
CASE_TYPE = "reconcile_mismatch"
FUND_CHECKS = 25  # one balance for each of the 25 employees
LEAVE_CHECKS = 50  # annual and sick for each employee


def row(row_id: str) -> dict:
    return yaml.safe_load((SCENARIOS / f"{row_id}.yaml").read_text())


def set_today(ws: Path, day: str) -> None:
    path = ws / "rules" / "rules.yaml"
    data = yaml.safe_load(path.read_text())
    data["clock"]["today"] = day
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def run_day(ws: Path, day: str, *, rows: tuple[str, ...] = ()):
    """One pass of the loop on the sandbox day `day`, with the mail of scenario `rows`."""
    set_today(ws, day)
    book: dict = {}
    for row_id in rows:
        scenario = row(row_id)
        for item in scenario.get("inbox") or []:
            drop(ws, item)
        book.update({str(k): parse_script(v) for k, v in (scenario.get("stub") or {}).items()})
    config = LoopConfig(
        root=ws,
        model="stub",
        model_client=KeyedScriptedModel(book),
        once=True,
        install_signals=False,
        auto_daily_summary=False,  # the summary sent when the day changes has its own tests
    )
    return asyncio.run(run_loop(config))


def sandbox(ws: Path) -> sqlite3.Connection:
    return sqlite3.connect(ws / "data" / "hr_sandbox.db")


def execute(ws: Path, sql: str, *args) -> None:
    conn = sandbox(ws)
    try:
        conn.execute(sql, args)
        conn.commit()
    finally:
        conn.close()


def digest(ws: Path) -> str:
    conn = sandbox(ws)
    try:
        return table_digest(conn)
    finally:
        conn.close()


def controls(ws: Path, name: str) -> list[dict]:
    return [r for r in all_records(ws) if r.get("control") == name]


def case_files(ws: Path) -> list[Path]:
    return sorted((ws / "outputs" / "cases").glob("*/CASE-*.json"))


def reconcile_cases(ws: Path) -> list[dict]:
    found = [json.loads(p.read_text()) for p in case_files(ws)]
    return [c for c in found if c["case_type"] == CASE_TYPE]


def paused(ws: Path) -> set[str]:
    return set(read_switches(ws / "traces").paused_features)


def reconcile_ends(ws: Path) -> list[dict]:
    """The end records of the reconciliation requests, found by their `reconcile_start`."""
    started = {r["request_id"] for r in controls(ws, "reconcile_start")}
    return [r for r in controls(ws, "request_end") if r["request_id"] in started]


def two_clean_days(tmp_path: Path) -> Path:
    """A workspace whose first look is done: the next day change reconciles."""
    ws = make_workspace(tmp_path)
    run_day(ws, DAY_1)
    return ws


# --- when it runs ---


def test_the_first_look_in_a_new_workspace_only_records_the_day(tmp_path):
    ws = make_workspace(tmp_path)
    run_day(ws, DAY_1)
    assert controls(ws, "reconcile_start") == []
    assert case_files(ws) == [] and paused(ws) == set()


def test_the_check_runs_once_for_each_sandbox_day(tmp_path):
    ws = two_clean_days(tmp_path)
    run_day(ws, DAY_2)
    run_day(ws, DAY_2)  # the loop looks again on the same day: no second check
    starts = controls(ws, "reconcile_start")
    assert [s["day"] for s in starts] == [DAY_2]
    run_day(ws, DAY_3)
    assert [s["day"] for s in controls(ws, "reconcile_start")] == [DAY_2, DAY_3]


def test_a_check_is_not_a_handled_request_of_the_batch(tmp_path):
    ws = two_clean_days(tmp_path)
    report = run_day(ws, DAY_2)
    assert report.requests == 0
    assert len(report.reconciliations) == 1


# --- a clean day ---


def test_a_clean_day_opens_no_case_pauses_nothing_and_sends_nothing(tmp_path):
    ws = two_clean_days(tmp_path)
    run_day(ws, DAY_2)
    assert case_files(ws) == []
    assert paused(ws) == set()
    assert outbox(ws) == []
    (end,) = reconcile_ends(ws)
    assert end["outcome"] == "completed" and end["rule_ids"] == [RULE]
    (done,) = controls(ws, "reconcile_done")
    assert (done["fund_checked"], done["leave_checked"]) == (FUND_CHECKS, LEAVE_CHECKS)
    assert done["mismatches"] == 0 and done["rule_ids"] == [RULE]


def test_the_check_writes_nothing_to_the_ledger_or_the_balances(tmp_path):
    ws = two_clean_days(tmp_path)
    before = digest(ws)
    run_day(ws, DAY_2)
    assert controls(ws, "reconcile_done")
    assert digest(ws) == before
    ours = {s["request_id"] for s in controls(ws, "reconcile_start")}
    calls = [r for r in all_records(ws) if r.get("type") == "call" and r["request_id"] in ours]
    proposed = {r["name"] for r in calls if r["state"] == "proposed"}
    assert proposed == {"read_fund_books", "read_leave_books"}  # no write, no model call
    assert {r["effect"] for r in calls} == {"read"}


def test_every_check_and_its_result_is_in_the_trace(tmp_path):
    ws = two_clean_days(tmp_path)
    run_day(ws, DAY_2)
    checks = controls(ws, "reconcile_check")
    funds = [c for c in checks if c["kind"] == "fund"]
    leaves = [c for c in checks if c["kind"] == "leave"]
    assert (len(funds), len(leaves)) == (FUND_CHECKS, LEAVE_CHECKS)
    assert all(c["result"] == "match" and c["rule_ids"] == [RULE] for c in checks)
    sample = next(c for c in funds if c["employee_id"] == "E011")
    assert (sample["expected"], sample["actual"]) == (90000, 90000)  # three ledger entries
    assert sample["records"] == ["FL001", "FL002", "FL003"]
    annual = next(c for c in leaves if c["employee_id"] == "E004" and c["leave_type"] == "annual")
    assert (annual["expected"], annual["actual"]) == (20, 20)  # opening 23 minus 3 approved days
    assert annual["records"] and annual["records"][0].startswith("LR")


def test_the_agents_own_approvals_reconcile_the_next_day(tmp_path):
    ws = two_clean_days(tmp_path)
    run_day(ws, DAY_2, rows=("S-FUND-01", "S-LEAVE-01"))  # a fund and a leave approval
    run_day(ws, DAY_3)
    checks = [c for c in controls(ws, "reconcile_check") if c["day"] == DAY_3]
    assert len(checks) == FUND_CHECKS + LEAVE_CHECKS
    assert {c["result"] for c in checks} == {"match"}
    assert case_files(ws) == [] and paused(ws) == set()


# --- a fund mismatch ---


def tamper_fund(ws: Path) -> None:
    # E011's ledger holds 90000 cents. The balance row says 95000 were spent.
    execute(ws, "UPDATE fund_balances SET spent_cents = 95000 WHERE employee_id = 'E011'")


def test_a_fund_mismatch_opens_one_case_naming_the_employee_and_the_values(tmp_path):
    ws = two_clean_days(tmp_path)
    tamper_fund(ws)
    run_day(ws, DAY_2)
    (case,) = reconcile_cases(ws)
    detail = case["detail"]
    assert case["case_type"] == CASE_TYPE and case["rule_ids"] == [RULE]
    assert case["status"] == "open" and case["outcome"] == "escalated"
    assert (detail["kind"], detail["employee_id"]) == ("fund", "E011")
    assert (detail["expected"], detail["actual"]) == (90000, 95000)
    assert detail["records"] == ["FL001", "FL002", "FL003"]
    assert [o["day"] for o in detail["observations"]] == [DAY_2]
    assert case["assigned_to"] == ["E022"]  # HR Y, from the approver pool
    assert case["case_id"] in str(case_files(ws)[0])
    assert case_files(ws)[0].parent.name == "E011"  # filed under the employee it names


def test_a_fund_mismatch_pauses_only_the_fund_feature(tmp_path):
    ws = two_clean_days(tmp_path)
    tamper_fund(ws)
    run_day(ws, DAY_2)
    assert paused(ws) == {"fund"}
    (flip,) = [r for r in controls(ws, "switch_flipped") if r["name"] == "fund"]
    assert flip["state"] == "paused" and flip["rule_ids"] == ["STOP-02"]
    (pause,) = controls(ws, "reconcile_pause")
    assert pause["feature"] == "fund" and pause["rule_ids"] == [RULE, "STOP-02"]
    (end,) = reconcile_ends(ws)
    assert end["outcome"] == "escalated" and end["stop_category"] == "needs_hr"


def test_every_other_feature_keeps_running_while_fund_is_paused(tmp_path):
    ws = two_clean_days(tmp_path)
    tamper_fund(ws)
    run_day(ws, DAY_2, rows=("S-FUND-01", "S-LEAVE-01"))
    ends = {r["request_id"]: r for r in controls(ws, "request_end")}
    starts = {r["request_id"]: r for r in controls(ws, "request_start")}
    by_route = {starts[i]["route"]: ends[i] for i in ends if i in starts}
    assert by_route["leave_request"]["outcome"] == "completed"  # the leave still goes through
    assert by_route["fund_request"]["outcome"] != "completed"  # the fund request is held back
    assert by_route["fund_request"]["stop_category"] == "kill_switch"
    conn = sandbox(ws)
    try:
        assert conn.execute("SELECT COUNT(*) FROM fund_ledger").fetchone()[0] == 5
        remaining = conn.execute(
            "SELECT remaining_days FROM leave_balances "
            "WHERE employee_id = 'E006' AND leave_type_id = 'annual'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert remaining == 0


# --- a leave mismatch ---


def tamper_leave(ws: Path) -> None:
    # E004 opened the year with 23 days and has 3 approved: 20 remain. The row says 18.
    execute(
        ws,
        "UPDATE leave_balances SET remaining_days = 18 "
        "WHERE employee_id = 'E004' AND leave_type_id = 'annual'",
    )


def test_a_leave_mismatch_opens_a_case_and_pauses_only_the_leave_feature(tmp_path):
    ws = two_clean_days(tmp_path)
    tamper_leave(ws)
    run_day(ws, DAY_2)
    (case,) = reconcile_cases(ws)
    detail = case["detail"]
    assert (detail["kind"], detail["employee_id"], detail["leave_type"]) == (
        "leave",
        "E004",
        "annual",
    )
    assert (detail["expected"], detail["actual"]) == (20, 18)
    assert detail["opening"] == 23 and detail["approved_days"] == 3
    assert detail["records"] and all(r.startswith("LR") for r in detail["records"])
    assert case_files(ws)[0].parent.name == "E004"
    assert paused(ws) == {"leave"}


def test_a_fund_and_a_leave_mismatch_the_same_night_open_two_cases_and_two_pauses(tmp_path):
    ws = two_clean_days(tmp_path)
    tamper_fund(ws)
    tamper_leave(ws)
    run_day(ws, DAY_2)
    assert sorted(c["detail"]["kind"] for c in reconcile_cases(ws)) == ["fund", "leave"]
    assert paused(ws) == {"fund", "leave"}


# --- the same mismatch two days running ---


def test_the_same_mismatch_two_days_running_keeps_one_case(tmp_path):
    ws = two_clean_days(tmp_path)
    tamper_fund(ws)
    run_day(ws, DAY_2)
    first = case_files(ws)
    assert len(first) == 1
    run_day(ws, DAY_3)
    assert case_files(ws) == first  # no second case file
    (case,) = reconcile_cases(ws)
    days = [o["day"] for o in case["detail"]["observations"]]
    assert days == [DAY_2, DAY_3]
    assert all(
        o["expected"] == 90000 and o["actual"] == 95000 for o in case["detail"]["observations"]
    )
    (opened,) = controls(ws, "reconcile_case_opened")
    (extended,) = controls(ws, "reconcile_case_extended")
    assert opened["case_id"] == extended["case_id"] == case["case_id"]
    assert extended["rule_ids"] == [RULE]
    assert paused(ws) == {"fund"}


def test_the_same_mismatch_on_the_same_day_is_not_added_twice(tmp_path):
    ws = two_clean_days(tmp_path)
    tamper_fund(ws)
    run_day(ws, DAY_2)
    run_day(ws, DAY_2)
    (case,) = reconcile_cases(ws)
    assert [o["day"] for o in case["detail"]["observations"]] == [DAY_2]


def test_a_changed_value_on_the_next_day_is_added_to_the_same_case(tmp_path):
    ws = two_clean_days(tmp_path)
    tamper_fund(ws)
    run_day(ws, DAY_2)
    execute(ws, "UPDATE fund_balances SET spent_cents = 97000 WHERE employee_id = 'E011'")
    run_day(ws, DAY_3)
    (case,) = reconcile_cases(ws)
    assert [o["actual"] for o in case["detail"]["observations"]] == [95000, 97000]


def test_a_different_record_the_next_day_opens_its_own_case(tmp_path):
    ws = two_clean_days(tmp_path)
    tamper_fund(ws)
    run_day(ws, DAY_2)
    execute(ws, "UPDATE fund_balances SET spent_cents = 12000 WHERE employee_id = 'E013'")
    run_day(ws, DAY_3)
    cases = reconcile_cases(ws)
    assert sorted(c["detail"]["employee_id"] for c in cases) == ["E011", "E013"]
    by_employee = {c["detail"]["employee_id"]: c for c in cases}
    assert len(by_employee["E011"]["detail"]["observations"]) == 2
    assert len(by_employee["E013"]["detail"]["observations"]) == 1


def test_a_mismatch_that_clears_leaves_the_case_open_and_the_feature_paused(tmp_path):
    ws = two_clean_days(tmp_path)
    tamper_fund(ws)
    run_day(ws, DAY_2)
    execute(ws, "UPDATE fund_balances SET spent_cents = 90000 WHERE employee_id = 'E011'")
    run_day(ws, DAY_3)
    (case,) = reconcile_cases(ws)
    assert case["status"] == "open"  # a person closes it
    assert paused(ws) == {"fund"}  # a person resumes it: `handover resume fund`
    assert controls(ws, "reconcile_done")[-1]["mismatches"] == 0


# --- the rule ---


def test_the_rule_has_an_added_date_a_review_date_and_a_one_sentence_reason():
    rules = load_rules(REPO / "rules" / "rules.yaml")
    meta = rules.data.rule_meta[RULE]
    assert meta.added == "2026-11-29"
    assert meta.review_by > meta.added
    assert meta.reason.count(".") == 1 and meta.reason.endswith(".")
    assert rules.data.rule_index[RULE] == "reconcile.checks"
