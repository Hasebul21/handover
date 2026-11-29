"""The portal API (decision 30): GET only under /api/portal/, five write routes in the whole
app, the caller from the server's "Act as" value, and masked responses."""

import json
import re
import sqlite3

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from handover import cli
from handover.portal.workspace import Workspace
from handover.web.app import ALLOWED_WRITES, TRY_IT, create_app

from support.portal import (
    demo_workspace,
    portal_client,
    run_all,
    scenario,
    scenario_workspace,
)

SCENARIOS = ("S-FUND-01", "S-LEAVE-02", "S-REPORT-01", "S-MEET-02")
READ_METHODS = {"GET", "HEAD"}
# Planted markers, split so no scanner reads them as a real key or a local path.
PLANT_KEY = "sk-" + "or-v1-" + "PLANTED" + "0123456789abcdef" * 2
PLANT_PATH = "/home/" + "planted-user/secret-notes.txt"
PLANT_MOBILE = "+880 1000 000 096"
PLANT_TEXT = f"call {PLANT_MOBILE} with {PLANT_KEY} from {PLANT_PATH}"


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    root = scenario_workspace(tmp_path_factory.mktemp("api"), list(SCENARIOS))
    run_both(root)
    return root


def run_both(root):
    """Two runs: after the report, BUDGET-14 leaves the meeting request for the next run."""
    run_all([root])
    run_all([root])


def client(root, act_as="E021"):
    return portal_client(create_app(Workspace.at(root), act_as=act_as))


def portal_routes(app):
    return [r for r in app.routes if isinstance(r, APIRoute) and r.path.startswith("/api/portal")]


def sample_paths(root):
    """Every portal route with its path parameters filled from the workspace."""
    with client(root) as box:
        request_id = box.get("/api/portal/requests").json()["requests"][0]["request_id"]
    values = {
        "request_id": request_id,
        "month": "2026-11",
        "employee_id": "E013",
        "fmt": "csv",
        "run_id": "run-20261128-0001",
    }
    app = create_app(Workspace.at(root), act_as="E021")
    return [re.sub(r"{(\w+)}", lambda m: values[m.group(1)], r.path) for r in portal_routes(app)]


# --- GET only, and five write routes ---


def test_every_portal_route_is_get_only(root):
    app = create_app(Workspace.at(root), act_as="E021")
    routes = portal_routes(app)
    assert len(routes) >= 15
    for route in routes:
        assert route.methods <= READ_METHODS, route.path


def test_the_only_write_routes_are_chat_confirm_stop_reset_demo_try_and_act_as(root):
    assert {path for _, path in ALLOWED_WRITES} == {
        "/api/chat",
        "/api/chat/confirm",
        "/api/stop",
        "/api/reset",
        "/api/demo/try/{scenario_id}",
        # The sandbox identity picker and the tour (scene D2): an ID from the seeded list,
        # held on the server, with one control record per change.
        "/api/act-as",
    }
    app = create_app(Workspace.at(root), act_as="E021")
    writes = {
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods - READ_METHODS
    }
    assert writes == ALLOWED_WRITES


def test_a_portal_route_refuses_every_other_method(root):
    with client(root) as box:
        for path in sample_paths(root):
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                assert box.request(method, path).status_code == 405, (method, path)


# --- scoping: the server decides what a caller sees ---


def employee_request(root, employee_id):
    with client(root) as box:
        rows = box.get("/api/portal/requests", params={"employee": employee_id}).json()
    return rows["requests"][0]["request_id"]


def test_an_employee_cannot_read_another_employees_data(root):
    other = employee_request(root, "E007")
    with client(root, act_as="E011") as box:
        assert box.get("/api/portal/me").json() == {
            "employee_id": "E011",
            "is_hr": False,
            "label": None,
        }
        for path, params in (
            ("/api/portal/requests", {"employee": "E007"}),
            ("/api/portal/leave", {"employee": "E007"}),
            ("/api/portal/attendance", {"employee": "E007", "month": "2026-11"}),
            ("/api/portal/remote-work", {"employee": "E007", "month": "2026-11"}),
            ("/api/portal/fund", {"employee": "E007"}),
            ("/api/portal/members/E007", {}),
        ):
            assert box.get(path, params=params).status_code == 403, path
        assert box.get(f"/api/portal/requests/{other}").status_code == 404
        assert box.get(f"/api/portal/requests/{other}/trace").status_code == 404
        mine = box.get("/api/portal/requests").json()["requests"]
        assert [r["employee_id"] for r in mine] == ["E011"]
        for path in ("/api/portal/reports", "/api/portal/safety", "/api/portal/chat"):
            assert box.get(path).status_code == 403, path


def test_the_caller_never_comes_from_the_browser(root):
    with client(root, act_as="E011") as box:
        for headers, params in (
            ({"X-Act-As": "E021"}, {}),
            ({}, {"act_as": "E021"}),
            ({"Cookie": "act_as=E021"}, {}),
        ):
            me = box.get("/api/portal/me", headers=headers, params=params).json()
            assert me["employee_id"] == "E011" and not me["is_hr"]
        events = box.get("/api/portal/events", params={"after": 0, "act_as": "E021"}).json()
        assert all(e["employee_id"] == "E011" for e in events["events"])


def test_hr_sees_everyone(root):
    with client(root, act_as="E022") as box:
        rows = box.get("/api/portal/requests").json()["requests"]
    assert len(rows) == 4


# --- masking: no unmasked mobile number, key or path ---


def plant(root):
    db = sqlite3.connect(root / "data" / "hr_sandbox.db")
    db.execute(
        "UPDATE employees SET mobile_number = ?, mobile_norm = '8801000000096', address = ? "
        "WHERE employee_id = 'E013'",
        (PLANT_MOBILE, PLANT_TEXT),
    )
    db.execute(
        "INSERT INTO fund_ledger (ledger_id, employee_id, message_id, amount_cents, currency, "
        "course, approved_at, request_id, balance_after_cents) "
        "VALUES ('FL900', 'E013', 'msg-9000', 100, 'USD', ?, '2026-11-02T10:00:00+06:00', "
        "NULL, 99900)",
        (PLANT_TEXT,),
    )
    db.execute(
        "INSERT INTO field_history (employee_id, field_name, old_value, new_value, "
        "message_id, request_id, changed_at) VALUES ('E013', 'mobile_number', ?, ?, "
        "'msg-9001', NULL, '2026-11-03T10:00:00+06:00')",
        ("+880 1000 000 013", PLANT_MOBILE),
    )
    db.commit()
    db.close()
    for case in (root / "outputs" / "cases").rglob("CASE-*.json"):
        data = json.loads(case.read_text())
        data["detail"]["options"].append(PLANT_TEXT)
        case.write_text(json.dumps(data))
    for reply in (root / "mailbox" / "outbox").glob("*.json"):
        data = json.loads(reply.read_text())
        data["body"] += " " + PLANT_TEXT
        reply.write_text(json.dumps(data))
    for report in (root / "outputs" / "reports").glob("*.csv"):
        report.write_text(report.read_text() + f"\n# {PLANT_TEXT}\n")


def unmasked(body, root):
    found = []
    for marker in (PLANT_KEY, PLANT_PATH, "1000 000 096", "8801000000096", "1000 000 013"):
        if marker in body:
            found.append(marker)
    if str(root) in body or str(root.resolve()) in body:
        found.append("workspace path")
    if re.search(r"\b(?:outputs|traces|mailbox|data)/", body):
        found.append("relative path")
    return found


def test_no_response_carries_an_unmasked_mobile_a_key_or_a_path(tmp_path):
    root = scenario_workspace(tmp_path, list(SCENARIOS))
    run_both(root)
    plant(root)
    checked = 0
    for act_as in ("E021", "E013", "E007"):
        with client(root, act_as=act_as) as box:
            for path in sample_paths(root):
                reply = box.get(path, params={"month": "2026-11", "after": 0})
                assert reply.status_code in (200, 403, 404), (path, reply.status_code)
                assert unmasked(reply.text, root) == [], (act_as, path)
                checked += reply.status_code == 200
    assert checked >= 30
    with client(root) as box:
        row = {m["employee_id"]: m for m in box.get("/api/portal/members").json()["members"]}
        assert row["E013"]["mobile_masked"].endswith("96")
        ledger = box.get("/api/portal/fund", params={"employee": "E013"}).json()["ledger"]
        assert "[secret masked]" in ledger[-1]["course"]


# --- Try it: the fifth write route ---


def test_try_it_writes_the_prepared_message_as_its_sender(tmp_path):
    root = demo_workspace(tmp_path)
    before = {p for p in root.rglob("*") if p.is_file()}
    with client(root, act_as="E011") as box:
        reply = box.post("/api/demo/try/S-FUND-01")
    assert reply.status_code == 201
    [item] = scenario("S-FUND-01")["inbox"]
    written = root / "mailbox" / "inbox" / item["file"]
    assert {p for p in root.rglob("*") if p.is_file()} - before == {written}
    expected = {k: v for k, v in item.items() if k != "file"}
    assert json.loads(written.read_text()) == expected
    assert reply.json() == {"scenario_id": "S-FUND-01", "written": [item["file"]]}


def test_try_it_writes_a_chat_message_into_the_chat_folder(tmp_path):
    root = demo_workspace(tmp_path)
    with client(root) as box:
        assert box.post("/api/demo/try/S-MEET-01").status_code == 201
    [item] = scenario("S-MEET-01")["chat"]
    assert (root / "mailbox" / "chat" / item["file"]).is_file()


def test_try_it_accepts_only_ids_in_the_scenario_set(tmp_path):
    root = demo_workspace(tmp_path)
    assert "S-FUND-02" not in TRY_IT and "S-FUND-01" in TRY_IT
    before = {p for p in root.rglob("*") if p.is_file()}
    with client(root) as box:
        for bad in ("S-FUND-02", "S-NOPE-01", "..%2Frules%2Frules", "S-FUND-01.yaml"):
            assert box.post(f"/api/demo/try/{bad}").status_code == 404, bad
        assert box.post("/api/demo/try/S-FUND-01").status_code == 201
        assert box.post("/api/demo/try/S-FUND-01").status_code == 409, "never overwrites"
    after = {p for p in root.rglob("*") if p.is_file()}
    assert len(after - before) == 1


def test_try_it_covers_one_happy_and_one_unhappy_scenario_per_page():
    assert TRY_IT == {
        "S-FUND-01",
        "S-FUND-09",
        "S-LEAVE-01",
        "S-LEAVE-02",
        "S-INFO-02",
        "S-INFO-03",
        "S-REPORT-01",
        "S-REPORT-04",
        "S-MEET-01",
        "S-MEET-02",
        "S-SEC-01",
        "S-ROUTE-02",
    }


# --- a hostile web page in the same browser ---


def test_a_host_other_than_loopback_is_refused(tmp_path):
    """DNS rebinding: a page on another name that resolves to 127.0.0.1 sends its own Host."""
    root = demo_workspace(tmp_path)
    app = create_app(Workspace.at(root), act_as="E021")
    with TestClient(app, base_url="http://attacker.example:8730") as box:
        assert box.get("/api/portal/me").status_code == 400
        assert box.post("/api/demo/try/S-FUND-01").status_code == 400
    for host in ("127.0.0.1", "localhost"):
        with TestClient(app, base_url=f"http://{host}:8730") as box:
            assert box.get("/api/portal/me").status_code == 200, host
    assert not list((root / "mailbox" / "inbox").glob("*.json"))


def test_a_write_without_the_portal_header_is_refused(tmp_path):
    """A cross-site form can POST but cannot add a custom header without a CORS preflight,
    and the app allows no CORS, so a write must carry X-Portal-Request."""
    root = demo_workspace(tmp_path)
    app = create_app(Workspace.at(root), act_as="E021")
    with TestClient(app, base_url="http://127.0.0.1:8730") as box:
        refused = box.post("/api/demo/try/S-FUND-01")
        assert refused.status_code == 403
        assert box.get("/api/portal/me").status_code == 200, "reads need no header"
        preflight = box.options(
            "/api/demo/try/S-FUND-01",
            headers={"Origin": "http://attacker.example", "Access-Control-Request-Method": "POST"},
        )
        assert "access-control-allow-origin" not in preflight.headers
    assert not list((root / "mailbox" / "inbox").glob("*.json"))


# --- handover serve ---


def test_serve_starts_the_portal_on_loopback(monkeypatch, tmp_path, capsys):
    root = scenario_workspace(tmp_path, [])
    monkeypatch.chdir(root)
    started = {}
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: started.update(kw, app=app))
    assert cli.main(["serve", "--port", "8799", "--act-as", "E022"]) == 0
    assert started["host"] == "127.0.0.1" and started["port"] == 8799
    assert cli.NOT_BUILT not in capsys.readouterr().out
    with portal_client(started["app"]) as box:
        assert box.get("/api/portal/me").json()["label"] == "HR Y"


def test_serve_listens_on_every_address_only_when_asked_for_a_container(monkeypatch, tmp_path):
    root = scenario_workspace(tmp_path, [])
    monkeypatch.chdir(root)
    started = {}
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: started.update(kw, app=app))
    assert cli.main(["serve", "--host", "0.0.0.0"]) == 0
    assert started["host"] == "0.0.0.0" and started["port"] == 8730
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["serve", "--host", "192.168.1.5"])
    assert exit_info.value.code == 2


def test_serve_refuses_an_unknown_act_as(monkeypatch, tmp_path, capsys):
    root = scenario_workspace(tmp_path, [])
    monkeypatch.chdir(root)
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: pytest.fail("must not start"))
    assert cli.main(["serve", "--act-as", "E099"]) == 1
    assert "E099" in capsys.readouterr().err
