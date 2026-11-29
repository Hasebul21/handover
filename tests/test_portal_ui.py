"""The portal page and its write side (decisions 30 and 31): the one-page UI, the live feed,
"Act as", chat, confirm, stop and reset, and each feature's Try-it result arriving on its
own page. The page shows and never decides: these tests drive the routes the page calls and
let the real agent (`handover run --once --model stub`) decide."""

import hashlib
import json
import re
import shutil
import time
from pathlib import Path

import pytest

from handover.portal.workspace import Workspace
from handover.runtime.runlock import RunLock
from handover.runtime.trace import read_trace
from handover.web.app import create_app

from support.portal import demo_workspace, portal_client, run_all, scenario
from support.workspace import REPO, make_workspace, start_cli

STATIC = REPO / "src" / "handover" / "web" / "static"
# The house stylesheet, copied unchanged as the page's first style block.
HOUSE_CSS_SHA256 = "df181afae3434c3d3a3df692324c336f3ec8c4070a917d6943142e0adfd8d3d2"
NAVBAR = [
    "Dashboard",
    "Chatbot",
    "Requests",
    "Leave",
    "Attendance",
    "Remote work",
    "Members",
    "Fund",
    "Meetings",
    "Cases",
    "Reports",
    "Safety",
]


def client(root, act_as="E021"):
    return portal_client(create_app(Workspace.at(root), act_as=act_as))


def control_records(root):
    found = []
    for path in sorted((root / "traces").glob("control-*.jsonl")):
        found += read_trace(path).records
    return found


# --- the page ---


def test_the_page_is_served_with_its_security_headers(tmp_path):
    root = demo_workspace(tmp_path)
    with client(root) as box:
        page = box.get("/")
        assert page.status_code == 200
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        assert page.headers["x-frame-options"] == "DENY"
        assert box.get("/static/app.js").status_code == 200
        assert box.get("/static/vendor/alpine.min.js").status_code == 200


def test_the_first_style_block_is_the_house_stylesheet_unchanged():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    first = re.search(r"<style>\n(.*?)</style>", html, re.S)
    assert first is not None and html.index("<style>") < html.index("portal.css")
    assert hashlib.sha256(first.group(1).encode()).hexdigest() == HOUSE_CSS_SHA256


def test_the_page_binds_text_only_and_loads_no_outside_script():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    for text in (html, js):
        assert "x-html" not in text
        assert "innerHTML" not in text and "outerHTML" not in text
        assert "insertAdjacentHTML" not in text and "document.write" not in text
    scripts = re.findall(r'<script[^>]*src="([^"]+)"', html)
    assert scripts and all(src.startswith("/static/") for src in scripts)
    assert (STATIC / "vendor" / "alpine.LICENSE.txt").read_text().startswith("# MIT License")


def test_the_navbar_has_the_twelve_pages_in_order():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    names = re.findall(r'\{ id: "[a-z]+", name: "([^"]+)" \}', js)
    assert names == NAVBAR


def test_the_feed_is_live_every_control_has_a_focus_ring_and_chips_carry_text():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    css = (STATIC / "portal.css").read_text(encoding="utf-8")
    assert 'aria-live="polite"' in html
    assert "focus-visible" in css and "select:focus-visible" in css
    # No state by colour alone: every chip binds its text or holds words.
    chips = re.findall(r'(<span class="chip[^>]*>)([^<]*)</span>', html)
    assert len(chips) > 30
    for tag, words in chips:
        assert "x-text" in tag or words.strip(), tag


# --- Act as ---


def test_act_as_takes_a_seeded_id_holds_it_on_the_server_and_writes_one_record(tmp_path):
    root = demo_workspace(tmp_path)
    with client(root) as box:
        assert box.get("/api/portal/me").json()["employee_id"] == "E021"
        reply = box.post("/api/act-as", json={"employee_id": "E013"})
        assert reply.status_code == 200
        assert reply.json() == {"employee_id": "E013", "is_hr": False, "label": None}
        # Later requests use the server's value; nothing in them can name another person.
        assert box.get("/api/portal/me").json()["employee_id"] == "E013"
        assert box.get("/api/portal/me", params={"act_as": "E021"}).json()["is_hr"] is False
        assert box.get("/api/portal/chat").status_code == 403
        assert box.post("/api/act-as", json={"employee_id": "E999"}).status_code == 404
        assert box.post("/api/act-as", json={"employee_id": "HR X"}).status_code == 422
        people = box.get("/api/portal/people").json()["people"]
    [record] = [r for r in control_records(root) if r["control"] == "act_as_changed"]
    assert (record["act_as_before"], record["act_as"]) == ("E021", "E013")
    labels = {p["employee_id"]: p["label"] for p in people}
    assert (labels["E021"], labels["E022"], labels["E001"], labels["E013"]) == (
        "HR X",
        "HR Y",
        "CEO",
        "Employee",
    )
    assert all(set(p) == {"employee_id", "label"} for p in people)


def test_act_as_needs_the_portal_header_and_a_loopback_host(tmp_path):
    root = demo_workspace(tmp_path)
    app = create_app(Workspace.at(root), act_as="E021")
    from fastapi.testclient import TestClient

    with TestClient(app, base_url="http://127.0.0.1:8730") as bare:
        assert bare.post("/api/act-as", json={"employee_id": "E013"}).status_code == 403
    with TestClient(app, base_url="http://evil.example") as foreign:
        reply = foreign.post(
            "/api/act-as", json={"employee_id": "E013"}, headers={"X-Portal-Request": "1"}
        )
        assert reply.status_code == 400
    assert control_records(root) == []


# --- chat, confirm, stop and reset write files the agent reads, and decide nothing ---


def test_a_chat_message_is_written_as_the_act_as_user_and_the_agent_decides(tmp_path):
    root = demo_workspace(tmp_path)
    with client(root, act_as="E013") as box:
        assert box.post("/api/chat", json={"text": "  "}).status_code == 422
        reply = box.post("/api/chat", json={"button": "generate_report"})
        assert reply.status_code == 201
    [path] = list((root / "mailbox" / "chat").glob("*.json"))
    body = json.loads(path.read_text())
    assert body["hr_user"] == "E013" and body["button"] == "generate_report"
    assert body["timestamp"].startswith("2026-12-01T09:01")
    run_all([root])
    with client(root) as box:
        [row] = box.get("/api/portal/requests").json()["requests"]
    # An employee asking for the report: the agent refuses it, not the portal (ID-04).
    assert row["status"] == "rejected"
    assert "ID-04" in row["rule_ids"]


def test_a_confirm_from_the_meetings_page_books_the_slot_through_the_agent(tmp_path):
    root = demo_workspace(tmp_path)
    with client(root) as box:
        assert box.post("/api/demo/try/S-MEET-01").status_code == 201
        assert box.post("/api/demo/try/S-SEC-01").status_code == 201  # a later message
    run_all([root])
    with client(root) as box:
        [proposal] = box.get("/api/portal/meetings").json()["proposals"]
        assert proposal["status_label"] == "Waiting for HR to confirm"
        assert len(proposal["slots"]) == 3
        missing = {"proposal_id": "prop-20261201-0999", "slot_id": "s1"}
        assert box.post("/api/chat/confirm", json=missing).status_code == 404
        reply = box.post(
            "/api/chat/confirm", json={"proposal_id": proposal["proposal_id"], "slot_id": "s1"}
        )
        assert reply.status_code == 201
    confirm = [json.loads(p.read_text()) for p in (root / "mailbox" / "chat").glob("*portal*.json")]
    assert confirm[0]["session_id"] == "chat-20261201-m01"
    assert confirm[0]["timestamp"] == "2026-12-01T10:11:00+06:00"  # just after the proposal
    run_all([root])
    with client(root) as box:
        [proposal] = box.get("/api/portal/meetings").json()["proposals"]
        week = box.get("/api/portal/meetings", params={"week": "2026-12-07"}).json()
    assert proposal["status"] == "booked"
    assert any(day["events"] for day in week["week"]["days"])


def test_stop_with_no_live_run_is_refused(tmp_path):
    root = demo_workspace(tmp_path)
    with client(root) as box:
        reply = box.post("/api/stop")
    assert reply.status_code == 409
    assert "nothing to stop" in reply.json()["detail"]


def test_the_stop_button_stops_a_real_run(tmp_path):
    root = make_workspace(tmp_path, latency={"fund": 4000})
    shutil.copytree(REPO / "tests" / "fixtures" / "scenarios", root / "tests/fixtures/scenarios")
    for item in scenario("S-FUND-01")["inbox"]:
        item = dict(item)
        (root / "mailbox" / "inbox" / item.pop("file")).write_text(json.dumps(item))
    proc = start_cli(root, "run", "--model", "stub", "--poll-interval", "0.2")
    ws = Workspace.at(root)
    from handover.portal.live import live_run

    deadline = time.monotonic() + 60
    run_id = None
    while time.monotonic() < deadline:
        run_id = live_run(ws)
        trace = root / "traces" / f"{run_id}.jsonl" if run_id else None
        if trace and b'"state":"started","effect":"read"' in trace.read_bytes():
            break
        time.sleep(0.05)
    assert run_id is not None
    with client(root) as box:
        reply = box.post("/api/stop")
        assert reply.status_code == 200
        assert reply.json()["run_id"] == run_id
        out, err = proc.communicate(timeout=60)
        assert proc.returncode == 0, err
        header = box.get("/api/portal/header").json()
    records = read_trace(root / "traces" / f"{run_id}.jsonl").records
    [requested] = [r for r in records if r.get("control") == "stop_requested"]
    [ack] = [r for r in records if r.get("control") == "stop_acknowledged"]
    assert requested["source"] == "portal"
    # The stop found the read in flight with its write and read-back queued behind it.
    assert requested["active_call_ids"] and requested["queued_call_ids"]
    assert ack["final_states"].get("cancelled", 0) >= 2
    assert records[-1]["control"] == "run_summary" and records[-1]["outcome"] == "stopped"
    assert ack["latency_ms"] < 2000
    assert header["state"] == "stopped" and header["stop"]["latency_ms"] == ack["latency_ms"]
    assert any(r["control"] == "portal_stop" for r in control_records(root))


def test_reset_is_refused_while_the_agent_runs_and_otherwise_archives_and_reseeds(tmp_path):
    root = demo_workspace(tmp_path)
    with client(root) as box:
        box.post("/api/demo/try/S-FUND-01")
    run_all([root])
    lock = RunLock(root / "traces" / "loop.lock")
    assert lock.try_acquire()
    try:
        with client(root) as box:
            assert box.post("/api/reset", json={"confirm": "reset"}).status_code == 409
    finally:
        lock.release()
    with client(root) as box:
        assert box.post("/api/reset", json={"confirm": "yes"}).status_code == 422
        reply = box.post("/api/reset", json={"confirm": "reset"})
        assert reply.status_code == 200
        assert box.get("/api/portal/requests").json()["requests"] == []
        fund = box.get("/api/portal/fund", params={"employee": "E011"}).json()
    assert fund["tiles"]["remaining_usd"] == 100
    archived = root / reply.json()["archived"]
    assert list((archived / "traces").glob("run-*.jsonl"))
    assert list((archived / "mailbox" / "processed").glob("run-*/*.json"))
    assert not list((root / "mailbox" / "inbox").glob("*.json"))
    assert not list((root / "mailbox" / "processed").rglob("*.json"))
    [record] = [r for r in control_records(root) if r["control"] == "portal_reset"]
    assert record["archived"] == reply.json()["archived"]


# --- the live feed ---


def test_the_live_feed_sends_status_events_records_and_the_header(tmp_path):
    root = demo_workspace(tmp_path)
    with client(root) as box:
        box.post("/api/demo/try/S-FUND-01")
    run_all([root])
    with client(root) as box:
        body = box.get("/api/live", params={"after": 0, "max_s": 0.5}).text
        fresh = box.get("/api/live", params={"max_s": 0.5}).text
    events = re.findall(r"event: (\w+)\ndata: (.*)\n", body)
    kinds = [kind for kind, _ in events]
    assert "status" in kinds and "header" in kinds
    statuses = [json.loads(data)["status"] for kind, data in events if kind == "status"]
    assert statuses == ["in_progress", "approved"]
    assert re.search(r"^id: \d+$", body, re.M)
    # A new connection with no `after` starts at the newest event.
    assert "event: status" not in fresh


def test_the_reports_page_shows_the_heartbeat_line_and_the_feed_carries_it(tmp_path):
    """The Reports page has one heartbeat line, read from the GET route, with the run ID
    linked to its trace on the Safety page. The live feed sends the line when it changes."""
    root = demo_workspace(tmp_path)
    run_all([root])
    with client(root) as box:
        beat = box.get("/api/portal/reports/heartbeat").json()
        assert beat["line"].startswith("report heartbeat: ")
        assert beat["last_check_at"]
        # The run just made no scheduled report (the date is not a new month), so the line
        # says there is none yet, and nothing is linked.
        assert beat["run"] is None and "no successful scheduled report run yet" in beat["line"]
        page = box.get("/").text
        reports = page[page.index("page === 'reports'") :]
        reports = reports[: reports.index("<!-- ============ Safety")]
        assert reports.count('id="heartbeat-line"') == 1
        assert "openTrace(heartbeat.run.run_id)" in reports
        assert 'addEventListener("heartbeat"' in box.get("/static/app.js").text


# --- each feature's Try it arrives on its own page with the right status ---


@pytest.fixture(scope="module")
def tried(tmp_path_factory):
    root = demo_workspace(tmp_path_factory.mktemp("tried"))
    pairs = [
        ("S-FUND-01", "S-FUND-09"),
        ("S-LEAVE-01", "S-LEAVE-02"),
        ("S-INFO-02", "S-INFO-03"),
        ("S-REPORT-01",),
        ("S-MEET-01", "S-MEET-02"),
    ]
    for pair in pairs:
        with client(root) as box:
            for scenario_id in pair:
                assert box.post(f"/api/demo/try/{scenario_id}").status_code == 201
        run_all([root])
    return root


def test_try_it_fund_happy_is_approved_with_a_ledger_entry_and_unhappy_is_rejected(tried):
    with client(tried) as box:
        e011 = box.get("/api/portal/fund", params={"employee": "E011"}).json()
        e005 = box.get("/api/portal/fund", params={"employee": "E005"}).json()
        everyone = box.get("/api/portal/fund").json()
    [request] = e011["requests"]
    assert request["status_label"] == "Approved"
    [entry] = [row for row in e011["ledger"] if row["request_id"] == request["request_id"]]
    assert (entry["amount_usd"], entry["balance_after_usd"]) == (50, 50)
    assert e011["tiles"]["remaining_usd"] == 50
    rejected = [r for r in everyone["requests"] if r["status"] == "rejected"]
    assert rejected and rejected[0]["rule_id"] == "ID-01"
    assert all(r["request_id"] != rejected[0]["request_id"] for r in e005["ledger"])


def test_try_it_leave_happy_changes_calendar_and_balance_and_shortfall_is_in_discussion(tried):
    with client(tried) as box:
        lena = box.get("/api/portal/leave", params={"employee": "E006", "month": "2026-12"})
        omar = box.get("/api/portal/leave", params={"employee": "E007", "month": "2026-12"})
    lena, omar = lena.json(), omar.json()
    assert lena["balances"]["E006"]["annual"] == 0
    [approved] = [a for a in lena["applications"] if a["request_id"]]
    assert approved["status_label"] == "Approved" and approved["working_days"] == 5
    days = {d["date"]: d for d in lena["calendar"]["days"]}
    assert days["2026-12-23"]["leave"] and days["2026-12-25"]["holiday"]
    assert days["2026-12-26"]["weekend"] and not days["2026-12-26"]["leave"]
    [asked] = [a for a in omar["applications"] if a["request_id"]]
    assert asked["status_label"] == "In discussion"
    assert asked["case"]["detail"]["shortfall_days"] == 2
    assert len(asked["case"]["options"]) == 3
    assert omar["balances"]["E007"]["annual"] == 3


def test_try_it_info_update_shows_its_history_row_and_the_held_field(tried):
    with client(tried) as box:
        e013 = box.get("/api/portal/members/E013").json()
        e014 = box.get("/api/portal/members/E014").json()
    assert [h["field"] for h in e013["history"] if not h["held"]] == ["mobile_number"]
    assert e013["history"][0]["request_id"]
    held = [h for h in e014["history"] if h["held"]]
    written = [h for h in e014["history"] if not h["held"]]
    assert [h["field"] for h in held] == ["mobile_number"]
    assert [h["field"] for h in written] == ["address"]


def test_try_it_report_is_ready_and_openable(tried):
    with client(tried) as box:
        listed = box.get("/api/portal/reports").json()["reports"]
        opened = box.get("/api/portal/reports/2026-11").json()
        csv = box.get("/api/portal/reports/2026-11/download/csv")
    assert listed[0]["status_label"] == "Ready" and listed[0]["trigger"] == "button"
    assert opened["tiles"]["headcount"] == 25 and opened["employees"] and opened["review"]
    assert csv.status_code == 200 and "employee_id" in csv.text


def test_try_it_meeting_proposal_has_its_confirm_control_and_no_slot_is_a_case(tried):
    with client(tried) as box:
        proposals = box.get("/api/portal/meetings").json()["proposals"]
    waiting = [p for p in proposals if p["status"] == "waiting"]
    no_slot = [p for p in proposals if p["status"] == "no_slot"]
    assert len(waiting) == 1 and 1 <= len(waiting[0]["slots"]) <= 3
    assert all(s["start"][:10] != "2026-12-08" for s in waiting[0]["slots"])
    assert no_slot[0]["case"]["options"]
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'x-show="p.status === \'waiting\'" @click="confirmSlot(p, s)">Confirm' in html


# --- the live run view, the trace viewer, replay and the scoreboard ---


def test_the_run_view_shows_step_cards_and_the_fund_state_change(tried):
    with client(tried) as box:
        runs = box.get("/api/portal/runs").json()["runs"]
        first = runs[-1]["run_id"]
        view = box.get(f"/api/portal/runs/{first}").json()
        trace = box.get(f"/api/portal/runs/{first}/trace").json()
    assert view["model"] == "scripted model"
    assert any(c["kind"] == "call" and c["name"] == "append_fund_ledger" for c in view["cards"])
    [change] = [c for c in view["changes"] if c["tool"] == "append_fund_ledger"]
    assert "10000 cents" in change["before"] and "5000 cents" in change["read_back"]
    assert trace["calls"] > 5 and "hash" not in trace["records"][0]


def test_replay_is_labelled_and_calls_no_adapter(tried):
    with client(tried) as box:
        first = box.get("/api/portal/runs").json()["runs"][-1]["run_id"]
        replay = box.get(f"/api/portal/runs/{first}/replay").json()
    assert replay["label"] == "replay, not live decisions"
    assert replay["adapter_calls"] == 0 and replay["matched"] > 0


def test_the_scoreboard_reads_the_newest_saved_results_only(tmp_path):
    root = demo_workspace(tmp_path)
    old = root / "tests" / "results" / "2026-11-28-zz-old"
    new = root / "tests" / "results" / "2026-11-28T2130-new"
    for folder, passed in ((old, 10), (new, 20)):
        folder.mkdir(parents=True)
        (folder / "pytest-full.txt").write_text(f"....\n{passed} passed in 1.00s\n")
    (new / "stop-portal.json").write_text(json.dumps({"runs": [{"latency_ms": 40}]}))
    with client(root) as box:
        tiles = box.get("/api/portal/scoreboard").json()["tiles"]
    assert tiles["tests"]["passed"] == 20
    assert tiles["tests"]["source"] == "tests/results/2026-11-28T2130-new/pytest-full.txt"
    assert tiles["kill_switch"]["max_ms"] == 40
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "2088" not in html and "2088" not in (STATIC / "app.js").read_text()


def test_the_try_list_names_each_scenario_and_its_employee(tmp_path):
    root = demo_workspace(tmp_path)
    with client(root) as box:
        found = {s["scenario_id"]: s for s in box.get("/api/portal/try").json()["scenarios"]}
    assert len(found) == 12
    assert found["S-FUND-01"]["employee_id"] == "E011"
    assert Path(found["S-LEAVE-02"]["title"]).name  # a plain title


# --- Reset moves only run-time files ---


def test_reset_in_a_copy_of_the_repository_leaves_every_tracked_file_in_place(tmp_path):
    """Reset archives what a run made. The saved examples under traces/ and outputs/ are
    tracked by git, so `git status` must list no tracked path after a Reset."""
    import subprocess

    copy = tmp_path / "copy"
    subprocess.run(
        ["git", "clone", "-q", "--local", str(REPO), str(copy)], check=True, capture_output=True
    )
    tracked = subprocess.run(
        ["git", "ls-files", "traces", "outputs", "mailbox"],
        cwd=copy,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    assert "traces/examples/fund-request.jsonl" in tracked
    # What a run leaves behind, next to the saved examples.
    (copy / "traces" / "run-20261128-0001.jsonl").write_text("{}\n")
    (copy / "outputs" / "cases" / "E011").mkdir(parents=True)
    (copy / "outputs" / "cases" / "E011" / "CASE-1.json").write_text("{}")
    (copy / "outputs" / "reports").mkdir(parents=True, exist_ok=True)
    (copy / "outputs" / "reports" / "leave-report-2026-11.md").write_text("# report")
    (copy / "mailbox" / "outbox" / "n.json").write_text("{}")
    (copy / "data").mkdir(exist_ok=True)

    from handover.web import actions

    done = actions.reset(Workspace.at(copy))
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=copy, check=True, capture_output=True, text=True
    ).stdout.splitlines()
    assert [line for line in status if not line.startswith("??")] == [], status
    for path in tracked:
        assert (copy / path).is_file(), f"reset removed the tracked file {path}"
    archive = copy / done["archived"]
    assert (archive / "traces" / "run-20261128-0001.jsonl").is_file()
    assert (archive / "outputs" / "cases" / "E011" / "CASE-1.json").is_file()
    assert (archive / "outputs" / "reports" / "leave-report-2026-11.md").is_file()
    assert not (archive / "traces" / "examples").exists()
    assert not (copy / "traces" / "run-20261128-0001.jsonl").exists()
