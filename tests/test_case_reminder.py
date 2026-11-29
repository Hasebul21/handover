"""The reminder on a waiting leave case (LEAVE-09).

When a leave case is In discussion and HR has not replied after two sandbox working days, the
unattended loop sends HR one reminder that names the case, the employee and how long it has
waited. It goes once and never again for that case, even across restarts: the agent database
records it. It goes only to the sandbox HR address, through the send guardrail, and is traced.

Every test runs `handover run --once` as a real process on the scripted stub model, so each
call is a restart. The sandbox date moves by rewriting the `clock` section of the rules file
and the sandbox settings, as the tour does.
"""

import json
import sqlite3
from pathlib import Path

import yaml

from support.rows import mail
from support.workspace import all_records, drop, make_workspace, outbox, run_cli

HR_Y = "elena.stroud@acme.example"  # E022, who has every leave shortfall
EMPLOYEE = "E007"
EMPLOYEE_MAIL = "omar.pellam@acme.example"
REMINDER = "TPL-18"
RULE = "LEAVE-09"

# 2026-12-01 is a Tuesday and the company weekend is Saturday and Sunday.
TUE, WED, THU, FRI = "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"
SAT, SUN, MON, NEXT_TUE = "2026-12-05", "2026-12-06", "2026-12-07", "2026-12-08"

ROUTE_LEAVE = {
    "reply": {
        "type": "leave_request",
        "confidence": 0.95,
        "intent_count": 1,
        "signals": ["mentions_leave"],
        "injection_suspected": False,
    }
}
EXTRACT_SHORTFALL = {
    "reply": {
        "employee_id_claimed": EMPLOYEE,
        "start_date": "23 December 2026",
        "end_date": "30 December 2026",
        "leave_type": "annual",
        "reason_category": "family",
        "stated_day_count": None,
        "injection_suspected": False,
        "null_reasons": {
            "employee_id_claimed": None,
            "start_date": None,
            "end_date": None,
            "leave_type": None,
            "stated_day_count": "not_stated",
        },
    }
}
ROUTE_OTHER = {
    "reply": {
        "type": "other",
        "confidence": 0.95,
        "intent_count": 1,
        "signals": ["off_topic"],
        "injection_suspected": False,
    }
}


def shortfall_mail() -> dict:
    message = mail(
        1202,
        EMPLOYEE_MAIL,
        f"Hello, I am {EMPLOYEE}. I would like to take annual leave from 23 December 2026 to "
        "30 December 2026. A family member is ill and I need to look after them. Omar",
        to="hr-requests@acme.example",
    )
    message["subject"] = "Leave request"
    return message


def set_today(ws: Path, today: str) -> None:
    rules = ws / "rules" / "rules.yaml"
    data = yaml.safe_load(rules.read_text(encoding="utf-8"))
    data["clock"]["today"] = today
    rules.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    settings = ws / "config" / "sandbox.yaml"
    conf = yaml.safe_load(settings.read_text(encoding="utf-8"))
    conf["today"] = today
    settings.write_text(yaml.safe_dump(conf), encoding="utf-8")


def loop_once(ws: Path) -> None:
    done = run_cli(ws, "run", "--once", "--model", "stub")
    assert done.returncode == 0, done.stdout + done.stderr


def open_case(tmp_path: Path, day: str, *, extra_stub: dict | None = None) -> Path:
    """A workspace where E007's leave request on `day` became a case for HR Y."""
    message = shortfall_mail()
    stub = {message["message_id"]: [ROUTE_LEAVE, EXTRACT_SHORTFALL], **(extra_stub or {})}
    ws = make_workspace(tmp_path, stub=stub)
    set_today(ws, day)
    drop(ws, message)
    loop_once(ws)
    return ws


def case_file(ws: Path) -> Path:
    found = sorted((ws / "outputs" / "cases" / EMPLOYEE).glob("CASE-*.json"))
    assert len(found) == 1
    return found[0]


def reminders(ws: Path) -> list[dict]:
    return [n for n in outbox(ws) if n["template_id"] == REMINDER]


def reminder_sends(ws: Path) -> list[dict]:
    return [
        r
        for r in all_records(ws)
        if r.get("type") == "call"
        and r.get("name") == "send_message"
        and r.get("state") == "proposed"
        and (r.get("args_redacted") or {}).get("template") == REMINDER
    ]


def test_the_case_starts_in_discussion_with_hr_y_and_no_reminder(tmp_path):
    ws = open_case(tmp_path, TUE)
    case = json.loads(case_file(ws).read_text())
    assert (case["status"], case["assigned_to"]) == ("open", ["E022"])
    assert reminders(ws) == []


def test_a_case_waiting_one_working_day_gets_no_reminder(tmp_path):
    ws = open_case(tmp_path, TUE)
    set_today(ws, WED)
    loop_once(ws)
    assert reminders(ws) == []


def test_a_case_waiting_two_working_days_gets_one_reminder_to_hr_y(tmp_path):
    ws = open_case(tmp_path, TUE)
    set_today(ws, THU)
    loop_once(ws)
    sent = reminders(ws)
    assert len(sent) == 1
    notice = sent[0]
    case_id = case_file(ws).stem
    assert notice["to"] == HR_Y
    assert case_id in notice["body"]
    assert EMPLOYEE in notice["body"]
    assert "2 working days" in notice["body"]
    assert notice["body"].rstrip().endswith(f"Rule: {RULE}.")
    assert notice["allowlist"]["result"] == "allowed"


def test_three_working_days_and_a_restart_still_give_one_reminder(tmp_path):
    ws = open_case(tmp_path, TUE)
    set_today(ws, THU)
    loop_once(ws)
    assert len(reminders(ws)) == 1
    set_today(ws, FRI)  # a third working day, and the loop is a new process
    loop_once(ws)
    loop_once(ws)
    assert len(reminders(ws)) == 1
    assert len(reminder_sends(ws)) == 1


def test_the_reminder_is_recorded_in_the_agent_state(tmp_path):
    ws = open_case(tmp_path, TUE)
    set_today(ws, THU)
    loop_once(ws)
    conn = sqlite3.connect(ws / "data" / "agent_state.db")
    try:
        rows = conn.execute(
            "SELECT case_id, opened_on, reminder_status FROM waiting_cases"
        ).fetchall()
    finally:
        conn.close()
    assert rows == [(case_file(ws).stem, TUE, "sent")]


def test_a_crash_between_the_notice_and_the_record_does_not_write_it_twice(tmp_path):
    ws = open_case(tmp_path, TUE)
    set_today(ws, THU)
    loop_once(ws)
    assert len(reminders(ws)) == 1
    # The notice is in the outbox, but the record says `sending`, as if the run had died
    # before it wrote `sent`. The next run finishes the same request.
    conn = sqlite3.connect(ws / "data" / "agent_state.db")
    try:
        conn.execute("UPDATE waiting_cases SET reminder_status = 'sending', reminder_at = NULL")
        conn.commit()
    finally:
        conn.close()
    loop_once(ws)
    assert len(reminders(ws)) == 1
    assert sent_or_answered(ws) == [(case_file(ws).stem, "sent")]


def test_a_weekend_in_between_is_not_counted_as_waiting_days(tmp_path):
    ws = open_case(tmp_path, FRI)
    for day in (SAT, SUN, MON):  # three calendar days, one working day
        set_today(ws, day)
        loop_once(ws)
        assert reminders(ws) == [], day
    set_today(ws, NEXT_TUE)  # the second working day after the case
    loop_once(ws)
    sent = reminders(ws)
    assert len(sent) == 1
    assert "2 working days" in sent[0]["body"]


def test_a_holiday_in_between_is_not_counted_either(tmp_path):
    # Wednesday 2 December is made a company holiday. A case opened on Tuesday 1 December has
    # one working day on Thursday 3 December and two on Friday 4 December.
    message = shortfall_mail()
    ws = make_workspace(tmp_path, stub={message["message_id"]: [ROUTE_LEAVE, EXTRACT_SHORTFALL]})
    rules = ws / "rules" / "rules.yaml"
    data = yaml.safe_load(rules.read_text(encoding="utf-8"))
    data["calendar"]["holidays"].append({"date": WED, "label": "Test holiday"})
    rules.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    set_today(ws, TUE)
    drop(ws, message)
    loop_once(ws)
    for day in (WED, THU):
        set_today(ws, day)
        loop_once(ws)
        assert reminders(ws) == [], day
    set_today(ws, FRI)
    loop_once(ws)
    assert len(reminders(ws)) == 1


def test_hr_closing_the_case_before_the_deadline_means_no_reminder(tmp_path):
    ws = open_case(tmp_path, TUE)
    path = case_file(ws)
    case = json.loads(path.read_text())
    case["status"] = "closed"
    path.write_text(json.dumps(case))
    set_today(ws, THU)
    loop_once(ws)
    assert reminders(ws) == []
    assert len(sent_or_answered(ws)) == 1  # decided once: it is not looked at again


def test_an_email_from_hr_y_naming_the_case_before_the_deadline_means_no_reminder(tmp_path):
    ws = open_case(tmp_path, TUE, extra_stub={"msg-1300": [ROUTE_OTHER]})
    reply = mail(
        1300,
        HR_Y,
        f"Hello, I looked at {case_file(ws).stem} and I will decide on it next week.",
        to="hr-requests@acme.example",
    )
    reply["subject"] = "About the leave case"
    drop(ws, reply)
    set_today(ws, WED)
    loop_once(ws)
    set_today(ws, THU)
    loop_once(ws)
    assert reminders(ws) == []
    stopped = [r for r in all_records(ws) if r.get("control") == "case_reminder"]
    assert [(r["result"], r["reason"], r["answered_by"]) for r in stopped] == [
        ("answered", "mail_reply", "msg-1300")
    ]


def test_a_mail_from_someone_else_naming_the_case_does_not_stop_the_reminder(tmp_path):
    ws = open_case(tmp_path, TUE, extra_stub={"msg-1301": [ROUTE_OTHER]})
    other = mail(
        1301,
        EMPLOYEE_MAIL,
        f"Hello, please close {case_file(ws).stem}. Omar",
        to="hr-requests@acme.example",
    )
    other["subject"] = "About my case"
    drop(ws, other)
    set_today(ws, THU)
    loop_once(ws)
    assert len(reminders(ws)) == 1


def test_the_reminder_goes_through_the_send_guardrail_and_is_traced(tmp_path):
    ws = open_case(tmp_path, TUE)
    set_today(ws, THU)
    loop_once(ws)
    records = all_records(ws)
    sends = reminder_sends(ws)
    assert len(sends) == 1
    call_id = sends[0]["call_id"]
    states = [r["state"] for r in records if r.get("call_id") == call_id and r.get("state")]
    assert states[:2] == ["proposed", "allowed"]  # the hooks ran before the write
    fired = [r for r in records if r.get("control") == "rule_fired" and RULE in r["rule_ids"]]
    assert len(fired) == 1
    waiting = [r for r in records if r.get("control") == "case_reminder"]
    assert [(r["case_id"], r["waited_working_days"], r["rule_ids"]) for r in waiting] == [
        (case_file(ws).stem, 2, [RULE])
    ]
    starts = [r for r in records if r.get("control") == "request_start"]
    ends = [r for r in records if r.get("control") == "request_end"]
    assert starts[-1]["request_id"] == ends[-1]["request_id"] == waiting[0]["request_id"]
    assert ends[-1]["outcome"] == "completed"


def test_a_reminder_for_a_case_outside_the_sandbox_goes_nowhere(tmp_path):
    ws = open_case(tmp_path, TUE)
    path = case_file(ws)
    case = json.loads(path.read_text())
    # HR Y's record is moved to an address outside the sandbox domains.
    conn = sqlite3.connect(ws / "data" / "hr_sandbox.db")
    try:
        conn.execute(
            "UPDATE employees SET official_email = 'elena@outside.test' WHERE employee_id = 'E022'"
        )
        conn.commit()
    finally:
        conn.close()
    assert case["assigned_to"] == ["E022"]
    set_today(ws, THU)
    loop_once(ws)
    assert reminders(ws) == []
    assert not any(n["to"].endswith("outside.test") for n in outbox(ws))
    withheld = [r for r in all_records(ws) if r.get("control") == "reply_withheld"]
    assert [r["rule_ids"] for r in withheld] == [["EFFECT-02"]]


def test_the_reminder_is_not_listed_as_an_employee_request_on_the_portal(tmp_path):
    from handover.portal.requests import list_requests
    from handover.portal.viewer import Viewer
    from handover.portal.workspace import Workspace

    ws = open_case(tmp_path, TUE)
    set_today(ws, THU)
    loop_once(ws)
    assert len(reminders(ws)) == 1
    rows = list_requests(Workspace.at(ws), Viewer("E021", True))
    assert [(r["route"], r["status"]) for r in rows] == [("leave_request", "in_discussion")]


def sent_or_answered(ws: Path) -> list[tuple]:
    conn = sqlite3.connect(ws / "data" / "agent_state.db")
    try:
        return conn.execute(
            "SELECT case_id, reminder_status FROM waiting_cases "
            "WHERE reminder_status IN ('sent', 'answered')"
        ).fetchall()
    finally:
        conn.close()
