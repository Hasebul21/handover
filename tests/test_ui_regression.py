"""Faults found in the UI regression of November 29, 2026, at 1280 by 720 in the Orca
browser. Each test failed before its fix."""

import json as _json
import re as _re
import shutil as _shutil
import subprocess as _subprocess

import pytest

from handover.portal.workspace import Workspace
from handover.web.app import create_app

from support.portal import demo_workspace, portal_client
from support.workspace import REPO


def try_list(tmp_path):
    root = demo_workspace(tmp_path)
    with portal_client(create_app(Workspace.at(root), act_as="E021")) as box:
        return {s["scenario_id"]: s for s in box.get("/api/portal/try").json()["scenarios"]}


def test_a_try_it_from_a_sender_not_on_record_names_no_employee(tmp_path):
    # S-FUND-09 claims E005 from a personal address. The page filtered the Fund page to E005,
    # so the declined request, which has no employee, never showed.
    found = try_list(tmp_path)
    assert found["S-FUND-09"]["employee_id"] is None


def test_a_try_it_names_the_employee_whose_address_sent_it(tmp_path):
    found = try_list(tmp_path)
    assert found["S-FUND-01"]["employee_id"] == "E011"
    assert found["S-LEAVE-01"]["employee_id"] == "E006"
    assert found["S-LEAVE-02"]["employee_id"] == "E007"
    assert found["S-INFO-03"]["employee_id"] == "E014"


def test_a_cost_in_a_caption_is_not_masked_as_a_phone_number():
    # The caption read "Run ends: completed (1 model calls, cost *.****48)".
    from handover.portal.mask import scrub_text

    assert scrub_text("cost 0.000248") == "cost 0.000248"
    assert scrub_text("balance 1000.00 USD") == "balance 1000.00 USD"


def test_a_phone_number_is_still_masked_next_to_a_cost():
    from handover.portal.mask import scrub_text

    text = scrub_text("cost 0.000248, mobile +880 1712 345 678 and 01712345678 or 0171.234.5678")
    assert "0.000248" in text
    assert "1712 345 678" not in text and "01712345678" not in text and "234.5678" not in text


def test_one_call_is_written_in_the_singular():
    # The Run ends card and the caption read "1 model calls".
    from handover.portal.live import _control_card

    run_end = _control_card(
        {
            "control": "run_summary",
            "outcome": "completed",
            "model_calls": 1,
            "cost_usd": 0.00025,
            "seq": 9,
        }
    )
    assert run_end["detail"].startswith("1 model call,")
    request_end = _control_card(
        {"control": "request_end", "outcome": "completed", "calls": 1, "seq": 8}
    )
    assert request_end["detail"] == "1 call"
    many = _control_card(
        {
            "control": "run_summary",
            "outcome": "completed",
            "model_calls": 2,
            "cost_usd": 0.0005,
            "seq": 9,
        }
    )
    assert many["detail"].startswith("2 model calls,")


def test_a_booked_proposal_marks_the_slot_that_was_booked(tmp_path):
    # After a confirm, the proposal listed s1, s2 and s3 alike, so the page did not say which
    # slot became the meeting.
    import json
    import sqlite3

    from handover.portal.meetings import meetings_page
    from handover.portal.viewer import viewer_for
    from handover.state import AgentState

    from support.workspace import make_workspace

    root = make_workspace(tmp_path)
    ws = Workspace.at(root)
    AgentState.create(ws.state_db, replace=True).close()
    slots = [
        {"slot_id": "s1", "start": "2026-12-07T10:30:00+06:00", "end": "2026-12-07T11:30:00+06:00"},
        {"slot_id": "s2", "start": "2026-12-07T14:30:00+06:00", "end": "2026-12-07T15:30:00+06:00"},
    ]
    with sqlite3.connect(ws.state_db) as conn:
        conn.execute(
            "INSERT INTO meeting_proposals VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
            "NULL, ?, ?)",
            (
                "prop-1",
                "req-20261201-0001",
                "run-20261201-0001",
                "E021",
                "T4",
                "Data",
                "2026-12-07",
                "2026-12-11",
                60,
                json.dumps(["E016"]),
                json.dumps(slots),
                "[]",
                "booked",
                "2026-12-01T10:00:00+06:00",
                "2026-12-01T10:00:00+06:00",
            ),
        )
        conn.execute(
            "INSERT INTO meeting_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "ev-1",
                "prop-1",
                "req-20261201-0001",
                "T4",
                slots[1]["start"],
                slots[1]["end"],
                json.dumps(["E016"]),
                "booked",
                "2026-12-01T10:00:00+06:00",
            ),
        )
    page = meetings_page(ws, viewer_for(ws, "E021"))
    booked = {s["slot_id"]: s["booked"] for s in page["proposals"][0]["slots"]}
    assert booked == {"s1": False, "s2": True}


# --- the header, the page text and the stylesheet, from the by-hand pass at 1280 by 720 ---

STATIC = REPO / "src" / "handover" / "web" / "static"
CSS = (STATIC / "portal.css").read_text(encoding="utf-8")
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
NODE = _shutil.which("node")
SNAKE = _re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")


def call_helpers(*calls, state=None):
    """Run view helpers of app.js under node and return what each one wrote."""
    if NODE is None:
        pytest.skip("node is not installed")
    spec = {"call": [list(c) for c in calls], "settle_ms": 0, "state": state or {}}
    done = _subprocess.run(
        [NODE, str(REPO / "tests" / "support" / "portal_harness.mjs"), str(STATIC / "app.js")],
        input=_json.dumps(spec),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return _json.loads(done.stdout)["results"]


def css_rules(selector: str) -> list[str]:
    return _re.findall(rf"(?m)^{_re.escape(selector)}\s*\{{([^}}]*)\}}", CSS)


def test_the_header_does_not_say_agent_twice_when_no_loop_runs(tmp_path):
    # The page prefixes "agent: ", and the label read "agent not running": "agent: agent not
    # running, last run completed".
    from handover.portal.live import header

    root = demo_workspace(tmp_path)
    label = header(Workspace.at(root))["label"]
    assert not label.startswith("agent"), label
    assert label.startswith("not running")


def test_a_notice_card_says_yes_and_not_a_python_true():
    from handover.portal.live import _control_card

    card = _control_card(
        {
            "control": "notice_sent",
            "template": "TPL-04",
            "purpose": "reply",
            "read_back": True,
            "to": "x***@acme.example",
            "seq": 5,
        }
    )
    assert "True" not in card["detail"] and "read back: yes" in card["detail"]


def test_internal_keys_are_written_as_words_on_the_page():
    # Route chips read fund_request, call cards append_fund_ledger, a card title
    # "Request ends: needs_info", and the drawer showed the raw record with its field names.
    results = call_helpers(
        ["routeText", "fund_request"],
        ["routeText", None],
        ["plain", "Request ends: needs_info · req-20261201-0001"],
        [
            "cardTitle",
            {
                "kind": "call",
                "call_kind": "tool",
                "name": "append_fund_ledger",
                "call_id": "c-0007",
                "request_id": "req-20261201-0001",
            },
        ],
        [
            "recordRows",
            {
                "seq": 3,
                "call_id": "c-0002",
                "state": "completed",
                "name": "read_fund_balance",
                "result_summary": "remaining_cents 10000",
                "rule_ids": ["FUND-06"],
                "args": {"employee_id": "E011"},
            },
        ],
        ["triggerText", "button"],
        ["triggerText", "auto"],
    )
    route, unrouted, title, card, rows, button, auto = results
    assert route == "Fund request" and unrouted == "Not routed"
    assert title == "Request ends: needs info · req-20261201-0001"
    assert "Append fund ledger" in card and not SNAKE.search(card)
    assert rows and all(not SNAKE.search(k) and not SNAKE.search(v) for k, v in rows), rows
    assert "E011" in " ".join(v for _, v in rows) and "FUND-06" in " ".join(v for _, v in rows)
    assert button != "button" and auto != "auto"


def test_a_rule_line_does_not_show_the_rule_setting_key():
    [text] = call_helpers(
        ["ruleText", "FUND-01"],
        state={
            "rules": {
                "FUND-01": {
                    "text": "A request is at most the cap.",
                    "setting": "fund.cap_per_request_usd",
                }
            }
        },
    )
    assert text == "A request is at most the cap."


def test_the_heartbeat_time_reads_as_a_date_and_utc_time():
    [parts] = call_helpers(
        ["heartbeatParts"],
        state={
            "heartbeat": {
                "line": "report heartbeat: no successful scheduled report run yet "
                "(last check 2026-11-29T03:11:22+00:00)"
            }
        },
    )
    text = "".join(p["text"] for p in parts)
    assert "T03:11" not in text and "+00:00" not in text
    assert "2026-11-29 03:11:22 UTC" in text


def test_the_page_fills_the_window_with_no_fixed_maximum_width():
    for rule in css_rules("main.wide"):
        assert "max-width: 1440px" not in rule
    assert any("max-width: none" in r for r in css_rules("main.wide"))


def test_no_text_in_the_portal_stylesheet_is_smaller_than_085_rem():
    sizes = _re.findall(r"font-size:\s*([\d.]+)(rem|em|px)", CSS)
    small = [f"{n}{u}" for n, u in sizes if (float(n) if u == "px" else float(n) * 16) < 13.6]
    assert not small, small
    # The house stylesheet's own small sizes are raised here: chips, table heads and the body.
    assert any(_re.search(r"font-size:\s*0\.(8[5-9]|9\d)rem", r) for r in css_rules(".chip"))
    assert any(_re.search(r"font-size:\s*0\.(8[5-9]|9\d)rem", r) for r in css_rules("th"))
    body = " ".join(css_rules("body"))
    assert _re.search(r"font-size:\s*(1rem|0\.9[5-9]rem)", body), body


def test_long_text_wraps_instead_of_being_cut_off():
    caption = " ".join(css_rules(".caption .text"))
    assert "ellipsis" not in caption and "nowrap" not in caption
    monitor = " ".join(css_rules(".monitor div"))
    assert "nowrap" not in monitor and "pre-wrap" in monitor


def test_coloured_chips_use_ink_text_for_contrast():
    # Blue, green, red and amber chip text on its soft colour measured 3.3 to 4.0 to 1.
    for variant in ("ok", "todo", "opt", "wait", "grey"):
        rules = " ".join(css_rules(f".chip.{variant}"))
        assert "color: var(--ink)" in rules, variant


def test_a_money_cell_keeps_its_amount_on_one_line():
    assert "nowrap" in " ".join(css_rules("td.num"))
    assert HTML.count('class="num"') >= 2


def test_the_booked_slot_is_marked_on_the_meetings_page():
    assert "s.booked" in HTML


def test_option_chips_wrap_inside_their_card():
    # The Cases page scrolled sideways: a long option chip did not wrap.
    assert "white-space: normal" in " ".join(css_rules(".kv dd .chip"))


def test_the_eval_header_reads_the_commit_in_a_linked_worktree(tmp_path):
    # In a linked worktree the branch ref lives in the common git folder, and the worktree's
    # own git folder has no packed-refs file. The header read "unknown".
    from handover.evals.report import git_commit

    common = tmp_path / "main" / ".git"
    own = common / "worktrees" / "side"
    (common / "refs" / "heads").mkdir(parents=True)
    own.mkdir(parents=True)
    sha = "0123456789abcdef0123456789abcdef01234567"
    (common / "refs" / "heads" / "side").write_text(sha + "\n")
    (own / "HEAD").write_text("ref: refs/heads/side\n")
    (own / "commondir").write_text("../..\n")
    checkout = tmp_path / "side"
    checkout.mkdir()
    (checkout / ".git").write_text(f"gitdir: {own}\n")
    assert git_commit(checkout) == sha


def test_a_try_it_about_nobody_shows_everyone_on_its_page():
    # After S-FUND-01 the Fund page stayed filtered to E011, so S-FUND-09's declined request,
    # which has no employee, never came into view.
    if NODE is None:
        pytest.skip("node is not installed")
    spec = {
        "state": {
            "page": "fund",
            "fundFilter": {"employee": "E011"},
            "tryTitles": {"S-FUND-09": {"scenario_id": "S-FUND-09", "employee_id": None}},
        },
        "steps": [["tryIt", "S-FUND-09"]],
        "settle_ms": 100,
        "pick": ["fundFilter.employee"],
    }
    done = _subprocess.run(
        [NODE, str(REPO / "tests" / "support" / "portal_harness.mjs"), str(STATIC / "app.js")],
        input=_json.dumps(spec),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert _json.loads(done.stdout)["state"]["fundFilter.employee"] == ""


def test_reset_clears_the_caption_of_the_old_run():
    # After Reset the strip still read "Run ends: completed (2 model calls, ...)".
    if NODE is None:
        pytest.skip("node is not installed")
    spec = {
        "state": {"caption": "Run ends: completed (2 model calls, cost 0.000573)"},
        "steps": [["onControl", {"control": "portal_reset"}]],
        "settle_ms": 100,
        "pick": ["caption"],
    }
    done = _subprocess.run(
        [NODE, str(REPO / "tests" / "support" / "portal_harness.mjs"), str(STATIC / "app.js")],
        input=_json.dumps(spec),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert _json.loads(done.stdout)["state"]["caption"] == ""


def test_the_report_month_box_has_a_visible_label():
    # The empty month box read "--------- ----" with no visible word next to it.
    assert '<label class="small" for="chat-month">Report month</label>' in HTML


def test_a_try_it_shows_the_new_request_and_its_status_on_its_own_page():
    # On the Reports, Members, Meetings and Cases pages a Try it landed with no status on
    # screen: S-REPORT-04 was rejected by REPORT-06, and nothing on the page said so.
    if NODE is None:
        pytest.skip("node is not installed")
    before = {"requests": [{"request_id": "req-20261201-0001", "status": "ready"}]}
    after = {
        "requests": [
            {
                "request_id": "req-20261201-0002",
                "status": "rejected",
                "status_label": "Rejected",
                "rule_ids": ["REPORT-06"],
            },
            {"request_id": "req-20261201-0001", "status": "ready"},
        ]
    }
    spec = {
        "state": {"page": "reports"},
        "api": {"/api/portal/requests": before},
        "steps": [
            ["tryIt", "S-REPORT-04"],
            ["useApi", {"/api/portal/requests": after}],
            ["load", "reports"],
        ],
        "settle_ms": 100,
        "pick": ["tryLatest.request_id", "tryLatest.status_label", "tryWatch.page"],
    }
    done = _subprocess.run(
        [NODE, str(REPO / "tests" / "support" / "portal_harness.mjs"), str(STATIC / "app.js")],
        input=_json.dumps(spec),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    state = _json.loads(done.stdout)["state"]
    assert state["tryLatest.request_id"] == "req-20261201-0002"
    assert state["tryLatest.status_label"] == "Rejected"
    assert state["tryWatch.page"] == "reports"
    assert HTML.count('class="try-result"') == 7


def test_a_case_detail_with_no_known_shape_reads_as_words_not_json():
    # A dangerous-action case read {"action_class":null,"trigger":null} on the Cases page.
    empty, other = call_helpers(
        ["caseDetail", {"detail": {"action_class": None, "trigger": None}}],
        ["caseDetail", {"detail": {"trigger": "chat_message", "count": 2}}],
    )
    for text in (empty, other):
        assert "{" not in text and '"' not in text and not SNAKE.search(text), text
    assert "chat message" in other


def test_request_ids_and_times_stay_on_one_line():
    # The Requests table broke "req-20261129-0030" and its start time over two lines.
    assert "nowrap" in " ".join(css_rules("td.mono, td.when"))
    assert 'class="small when"' in HTML


def test_a_grey_chip_has_a_ring_so_it_shows_on_a_grey_bar():
    assert "box-shadow" in " ".join(css_rules(".chip.grey"))


def test_record_labels_channels_and_model_names_read_plainly():
    # The drawer showed "Ts", "Seq" and "chat:hr", and a model name capitalized as a tool.
    rows, channel, model, tool, decided = call_helpers(
        ["recordRows", {"ts": "2026-12-01T04:00:00Z", "seq": 3, "prev_hash": "ab"}],
        ["channelText", "chat:hr"],
        ["toolText", "anthropic/claude-haiku-5.5"],
        ["toolText", "append_fund_ledger"],
        ["confidenceText", {"confidence": None, "decided_by": "channel"}],
    )
    labels = [k for k, _ in rows]
    assert labels == ["Time", "Sequence", "Previous hash"], labels
    assert ":" not in channel and "HR" in channel
    assert model == "anthropic/claude-haiku-5.5"
    assert tool == "Append fund ledger"
    assert decided == "by channel"


def test_a_fresh_page_shows_the_last_run_in_the_caption():
    # After a reload the strip read "Drop a test email with a Try it button to begin" with
    # thirty requests on the page.
    if NODE is None:
        pytest.skip("node is not installed")
    spec = {
        "api": {
            "/api/portal/me": {"is_hr": True, "employee_id": "E021"},
            "/api/portal/people": {"people": [], "act_as": "E021"},
            "/api/portal/try": {"scenarios": []},
            "/api/portal/rules": {"rules": {}},
            "/api/portal/header": {"state": "idle"},
            "/api/portal/runs/current": {
                "run_id": "run-20261201-0002",
                "cards": [],
                "changes": [],
                "caption": "Run ends: completed",
            },
        },
        "steps": [["init"]],
        "settle_ms": 300,
        "pick": ["caption"],
    }
    done = _subprocess.run(
        [NODE, str(REPO / "tests" / "support" / "portal_harness.mjs"), str(STATIC / "app.js")],
        input=_json.dumps(spec),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert _json.loads(done.stdout)["state"]["caption"] == "Run ends: completed"


def test_acting_as_an_employee_clears_what_the_hr_view_had_loaded():
    # After Act as moved to E011, the Chatbot page still showed E013's run, notices and cases
    # from the HR view loaded before the change.
    if NODE is None:
        pytest.skip("node is not installed")
    spec = {
        "state": {
            "run": {"run_id": "run-20261201-0030", "cards": [{"key": "s1"}], "changes": []},
            "outbox": [{"to": "s***@acme.example"}],
            "cases": [{"case_id": "CASE-1"}],
            "chat": {"sessions": [{"turns": [{"request_id": "req-1"}]}]},
            "caption": "Run ends: completed",
            "actAsChoice": "E011",
        },
        "api": {
            "/api/portal/me": {"is_hr": False, "employee_id": "E011"},
            "/api/portal/people": {"people": [], "act_as": "E011"},
        },
        "steps": [["changeActAs"]],
        "settle_ms": 300,
        "pick": ["run.run_id", "outbox.length", "cases.length", "chat.sessions.length", "caption"],
    }
    done = _subprocess.run(
        [NODE, str(REPO / "tests" / "support" / "portal_harness.mjs"), str(STATIC / "app.js")],
        input=_json.dumps(spec),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    state = _json.loads(done.stdout)["state"]
    assert state.get("run.run_id") is None
    assert state["outbox.length"] == 0 and state["cases.length"] == 0
    assert state["chat.sessions.length"] == 0 and state["caption"] == ""


def test_the_runs_table_has_room_for_its_columns_and_the_replay_label_is_ink():
    # At 1280 by 720 the Runs table scrolled sideways inside its panel, and the replay label
    # in blue on cream measured about 4.2 to 1.
    assert 'class="grid two safety-panels"' in HTML
    assert "1.4fr" in " ".join(css_rules(".grid.two.safety-panels"))
    assert "color: var(--ink)" in " ".join(css_rules(".replay-label"))


def test_acting_as_hr_again_loads_the_run_for_the_caption():
    if NODE is None:
        pytest.skip("node is not installed")
    spec = {
        "state": {"actAsChoice": "E021", "me": {"is_hr": False}},
        "api": {
            "/api/portal/me": {"is_hr": True, "employee_id": "E021"},
            "/api/portal/people": {"people": [], "act_as": "E021"},
            "/api/portal/runs/current": {
                "run_id": "run-1",
                "cards": [],
                "changes": [],
                "caption": "Run ends: completed",
            },
        },
        "steps": [["changeActAs"]],
        "settle_ms": 300,
        "pick": ["caption"],
    }
    done = _subprocess.run(
        [NODE, str(REPO / "tests" / "support" / "portal_harness.mjs"), str(STATIC / "app.js")],
        input=_json.dumps(spec),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert _json.loads(done.stdout)["state"]["caption"] == "Run ends: completed"


def test_a_request_start_card_names_its_channel_in_words():
    # The card read "chat:hr, message -, from s***@acme.example".
    from handover.portal.live import _control_card

    chat = _control_card(
        {
            "control": "request_start",
            "channel": "chat:hr",
            "message_id": None,
            "sender_masked": "s***@acme.example",
            "seq": 4,
        }
    )
    assert chat["detail"] == "HR chat, from s***@acme.example"
    mail = _control_card(
        {"control": "request_start", "channel": "email", "message_id": "msg-1", "seq": 4}
    )
    assert mail["detail"] == "email, message msg-1"


def test_the_stopped_header_drops_the_run_timer_so_it_fits_one_line():
    # After a stop at 1280 by 720 the Stop button wrapped onto a second header line.
    assert "x-show=\"elapsed !== null && !['stopped', 'stopping'].includes(header.state)\"" in HTML
    assert "max-width: 8.5rem" in " ".join(css_rules(".topbar select"))


def test_the_chat_shows_the_reply_to_hr_and_not_the_invites_to_attendees(tmp_path, monkeypatch):
    # A booked meeting's turn showed the same TPL-16 text five times: the invites to the five
    # attendees, which the Outbox panel already lists.
    from types import SimpleNamespace

    from handover.portal import chat
    from handover.portal.viewer import viewer_for

    from support.workspace import make_workspace

    root = make_workspace(tmp_path)
    ws = Workspace.at(root)
    outbox = ws.mailbox / "outbox"
    outbox.mkdir(parents=True, exist_ok=True)
    for n, kind in enumerate(["reply", "invite", "invite", "escalation"]):
        (outbox / f"req-20261201-0009-{kind}-{n}.json").write_text(
            _json.dumps(
                {
                    "request_id": "req-20261201-0009",
                    "kind": kind,
                    "template_id": "TPL-16",
                    "body": f"text {n}",
                }
            )
        )
    row = {
        "channel": "chat:hr",
        "submitted_by": "E021",
        "route": "meeting_request",
        "status": "booked",
        "status_label": "Booked",
        "chip": "green",
        "started_at": "x",
    }
    info = SimpleNamespace(request_id="req-20261201-0009", start={"message_key": "chat-1:1"})
    monkeypatch.setattr(chat, "all_visible", lambda ws, viewer: [(info, row)])
    [session] = chat.chat_page(ws, viewer_for(ws, "E021"))["sessions"]
    assert [r["kind"] for r in session["turns"][0]["replies"]] == ["reply"]


def test_the_header_gaps_leave_room_for_a_stopped_run_on_one_line():
    # With "scripted model" and the stop time, the Stop button wrapped at 1280 by 720.
    top = [r for r in css_rules(".topbar") if "gap" in r][-1]
    assert "gap: 4px 8px" in top
    assert 'acknowledged_at">stopped <b' in HTML


# --- the design pass: one main job per page, at most four blocks on the first screen ---


def test_paragraphs_use_the_full_width_of_the_page():
    # The house rule p, li { max-width: 68ch } wrapped the heartbeat line at 600 pixels.
    assert "max-width: none" in " ".join(css_rules("main p, main li"))


def test_the_reports_table_spans_the_page_and_its_counts_are_one_click_away():
    # The counts in the By month row repeated the open report's tiles, and the table took half
    # the page with nothing beside it.
    assert "countsText(r.totals)" not in HTML
    assert ":class=\"report ? 'grid two' : 'grid'\"" in HTML


def test_the_leave_page_shows_balance_tiles_only_for_one_employee():
    # With everyone chosen the page showed one tile, "25 employees", that no scene uses.
    [everyone] = call_helpers(["balanceTiles"], state={"leave": {"balances": {"E001": {}}}})
    assert everyone == []


def test_the_leave_calendar_has_room_for_whole_words():
    # "In discussion" broke as "discussio n" in a day cell.
    assert 'class="grid two leave-grid"' in HTML
    assert "1.25fr" in " ".join(css_rules(".grid.two.leave-grid"))
    tag = " ".join(css_rules(".tag"))
    assert "anywhere" not in tag and "break-word" in tag
    [asked] = call_helpers(
        ["askedText", {"date": "2026-12-23"}],
        state={
            "leave": {
                "applications": [
                    {
                        "employee_id": "E007",
                        "status": "in_discussion",
                        "status_label": "In discussion",
                        "counted_days": ["2026-12-23"],
                    }
                ]
            }
        },
    )
    assert asked == "E007: In discussion"


def test_cases_are_one_table_not_a_grid_of_cards():
    # At 1920 by 1080 the first screen held the Try it bar and six case cards.
    assert 'id="cases-table"' in HTML
    assert '<div class="panel case"' not in HTML


def test_empty_state_text_is_ink_for_contrast():
    # The empty monitor line measured 3.6 to 1 on its grey box.
    assert "color: var(--ink)" in " ".join(css_rules(".empty"))


def test_during_a_tour_the_strip_keeps_the_scene_caption_and_it_shows_once():
    # In scenes C5, C6 and E the strip read "Run ended: completed" from a live record, and the
    # scene caption showed only in the tour bar; in the other scenes it showed in both.
    if NODE is None:
        pytest.skip("node is not installed")
    spec = {
        "state": {
            "tour": {"scene_id": "C5", "caption": "Live: HR asks in the chat."},
            "caption": "Live: HR asks in the chat.",
        },
        "steps": [
            [
                "onRecord",
                {"seq": 9, "type": "control", "control": "run_summary", "outcome": "completed"},
            ],
            ["onRecord", {"seq": 10, "type": "call", "reason": "Read the calendar."}],
        ],
        "settle_ms": 100,
        "pick": ["caption"],
    }
    done = _subprocess.run(
        [NODE, str(REPO / "tests" / "support" / "portal_harness.mjs"), str(STATIC / "app.js")],
        input=_json.dumps(spec),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert _json.loads(done.stdout)["state"]["caption"] == "Live: HR asks in the chat."
    assert 'x-text="tour && tour.caption"' not in HTML


# --- the submission tour on the stub model, scene by scene at the midpoint ---


def test_the_caption_strip_and_tour_bar_stay_in_frame_when_a_scene_scrolls():
    # In B2, C1, D2, E and F1 the scene's focus scrolled the window, and the strip and the
    # tour bar went out of frame with it: only the header was sticky.
    assert '<div class="sticky-head">' in HTML
    assert "position: sticky" in " ".join(css_rules(".sticky-head"))
    head = HTML.index('<div class="sticky-head">')
    assert head < HTML.index('<header class="topbar">') < HTML.index('<div class="tourbar"')


def test_the_newest_ledger_row_comes_first():
    # In B3 the new row FL007 was below the fold at 1280 by 720.
    assert 'x-for="l in ledgerNewestFirst()"' in HTML
    [rows] = call_helpers(
        ["ledgerNewestFirst"],
        state={
            "fund": {
                "ledger": [{"ledger_id": "FL001"}, {"ledger_id": "FL002"}, {"ledger_id": "FL007"}]
            }
        },
    )
    assert [r["ledger_id"] for r in rows] == ["FL007", "FL002", "FL001"]


def test_the_change_history_fits_the_drawer():
    # In C4 the history table scrolled sideways inside the profile drawer.
    assert "<th>Field</th><th>Change</th><th>When</th>" in HTML


def test_a_refreshed_card_never_fades_its_text():
    # In C6 the proposal was faded at the midpoint: each status event restarted a slide-in
    # that began at 20 percent opacity.
    slide = _re.search(r"@keyframes slidein \{([^}]*\}[^}]*)\}", CSS).group(1)
    assert "opacity: 0.2" not in slide


def test_router_and_inbox_cards_read_as_words():
    # D2 read "Router: None" and "inbox:hr-requests@acme.example, message msg-2107".
    from handover.portal.live import _control_card

    route = _control_card({"control": "route", "route": None, "seq": 3})
    assert route["title"] == "Router: not routed"
    start = _control_card(
        {
            "control": "request_start",
            "channel": "inbox:hr-requests@acme.example",
            "message_id": "msg-2107",
            "seq": 4,
        }
    )
    assert start["detail"] == "email to hr-requests@acme.example, message msg-2107"


def test_the_chatbot_grid_makes_room_for_the_tour_bar():
    # With the tour bar shown, the four panels were taller than the window, so bringing a card
    # into view scrolled the whole page.
    assert ":class=\"tour ? 'touring' : ''\"" in HTML
    assert "calc(100vh - 204px)" in " ".join(css_rules(".chatbot.touring"))
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'el.closest(".panel.scroll")' in js


def test_long_cells_wrap_and_the_ledger_has_room_for_its_request_link():
    # In B3 the ledger's request link was cut off, and in C4 the history's change text did not
    # wrap and pushed its time out of the drawer: both cells were marked mono, which no longer
    # wraps.
    assert 'class="grid two fund-grid"' in HTML
    assert "1.1fr" in " ".join(css_rules(".grid.two.fund-grid"))
    assert '<td class="small" x-text="h.held ?' in HTML
    assert '<td class="mono"><a href="#" x-show="l.request_id"' not in HTML


def test_a_request_the_router_has_not_decided_yet_reads_routing():
    # In C5 the chat turn read "Not routed" while the router was still deciding.
    deciding, ended = call_helpers(
        ["routeText", None, "in_progress"], ["routeText", None, "rejected"]
    )
    assert deciding == "Routing" and ended == "Not routed"
    assert HTML.count("routeText(t.route, t.status)") == 1
    assert HTML.count("routeText(r.route, r.status)") == 2


def test_channel_keys_inside_log_lines_read_as_words():
    # The replay log read "fund request by channel inbox:skill-funds@acme.example".
    [line] = call_helpers(
        ["plain", "route: fund_request by channel inbox:skill-funds@acme.example and chat:hr"]
    )
    assert "inbox:" not in line and "chat:hr" not in line
    assert "the skill-funds@acme.example inbox" in line and "HR chat" in line


def test_tiles_share_equal_columns_and_a_lone_tile_never_stretches():
    # In a 1280-pixel page with no scroll bar, the Dashboard's ninth tile wrapped alone and
    # stretched across the whole row.
    tiles = " ".join(css_rules(".tiles"))
    assert "display: grid" in tiles and "auto-fit" in tiles
    assert '<div class="tiles score">' in HTML
    assert "minmax(260px, 1fr)" in " ".join(css_rules(".tiles.score"))


# --- the walkthrough rehearsal: the full set, the walkthrough set and page actions ---


def test_a_time_with_fractional_seconds_is_not_masked_as_a_phone_number():
    # The Stop toast read "at 2026-11-29T05:22:**.****74Z".
    from handover.portal.mask import scrub_text

    stamp = "Stop requested for run-20261129-0040 at 2026-11-29T05:22:26.497174Z"
    assert scrub_text(stamp) == stamp
    assert "345 678" not in scrub_text("call +880 1712 345 678 at 05:22:26.497174")


def test_the_stop_toasts_name_the_run_once_and_no_control_trace():
    # A second toast read "Stop requested for control-portal-20261129T052134937645Z".
    if NODE is None:
        pytest.skip("node is not installed")
    spec = {
        "steps": [
            ["onControl", {"control": "portal_stop", "run_id": "control-portal-20261129T0521"}]
        ],
        "settle_ms": 100,
        "pick": ["toasts.length"],
    }
    done = _subprocess.run(
        [NODE, str(REPO / "tests" / "support" / "portal_harness.mjs"), str(STATIC / "app.js")],
        input=_json.dumps(spec),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert _json.loads(done.stdout)["state"]["toasts.length"] == 0


def test_an_inbox_channel_and_a_changed_contact_read_as_words():
    # The drawer read "inbox skill-funds@acme.example"; S-INFO-04's history showed
    # {"mobile_number": "+*** ...", "name": "Kiran Marlow"}.
    channel, contact, plain_text = call_helpers(
        ["channelText", "inbox:skill-funds@acme.example"],
        ["changeText", '{"mobile_number": "+*** **** *** *17", "name": "Kiran Marlow"}'],
        ["changeText", "[address, 38 characters]"],
    )
    assert channel == "email to skill-funds@acme.example"
    assert "{" not in contact and '"' not in contact and not SNAKE.search(contact)
    assert "mobile number +*** **** *** *17" in contact and "name Kiran Marlow" in contact
    assert plain_text == "[address, 38 characters]"


def test_new_proposals_and_applications_come_first():
    # In 5.1 the new proposal was third in the list, below the fold.
    proposals, applications = call_helpers(
        ["proposalsNewestFirst"],
        ["applicationsNewestFirst"],
        state={
            "meetings": {
                "proposals": [
                    {"proposal_id": "prop-20261201-0001"},
                    {"proposal_id": "prop-20261201-0003"},
                ]
            },
            "leave": {
                "applications": [
                    {"request_id": "req-20261201-0002"},
                    {"request_id": None, "leave_id": "L001"},
                    {"request_id": "req-20261201-0009"},
                ]
            },
        },
    )
    assert [p["proposal_id"] for p in proposals] == ["prop-20261201-0003", "prop-20261201-0001"]
    assert applications[0]["request_id"] == "req-20261201-0009"
    assert applications[-1]["leave_id"] == "L001"
    assert 'x-for="p in proposalsNewestFirst()"' in HTML
    assert 'x-for="a in applicationsNewestFirst()"' in HTML


def test_full_set_scenes_show_their_result_and_say_only_what_shows():
    # Live rehearsal of the full set at 1280 by 720: 1.1 said 50 dollars remain after S-ROUTE-07
    # had spent them; 1.4 and 1.5 showed E013's approved request, not the declined copy;
    # 3.5 said "stored as data" where the live model escalates; 2.4, 3.4, 6.1,
    # 6.4, 7.3, 8.1 and 8.2 showed a page without their result; 9.7 and 9.8 left the trace
    # viewer and the replay out of frame; 9.9 and 10.1 cited four tiles and 37 of 72.
    from handover.tour import load_set

    scenes = {s["scene_id"]: s for s in load_set(REPO, "full")["scenes"]}
    assert "remaining" not in scenes["1.1"]["caption"]
    assert "stored as data" not in scenes["3.5"]["caption"]
    for sid in ("1.4", "1.5", "2.4", "3.4", "6.1", "6.4", "7.3", "8.1", "8.2"):
        assert scenes[sid]["page"] == "chatbot", sid
        assert scenes[sid]["view"]["focus"] == '[data-card="request_end"]', sid
    assert scenes["9.7"]["view"]["focus"] == "#trace-viewer"
    assert scenes["9.8"]["view"]["focus"] == "#replay-result"
    assert "Four" not in scenes["9.9"]["caption"] and "37 of 72" not in scenes["10.1"]["caption"]
    for s in scenes.values():
        assert len(s["caption"].split()) <= 12, s["scene_id"]


def test_a_scene_that_changes_page_never_asks_for_the_current_run():
    # In the walkthrough, scene 1.4 (S-FUND-10, prepared) showed S-FUND-09's live run: the
    # page change loaded the current run before the scene pinned its own, and the two answers
    # raced.
    if NODE is None:
        pytest.skip("node is not installed")
    run = {"run_id": "run-20261201-0002", "cards": [], "changes": [], "live": False}
    spec = {
        "state": {"page": "fund"},
        "api": {
            "/api/portal/runs/run-20261201-0002": run,
            "/api/portal/runs/current": dict(run, run_id="run-20261201-0014"),
        },
        "steps": [
            [
                "applyScene",
                {
                    "scene_id": "1.4",
                    "kind": "montage",
                    "page": "chatbot",
                    "view": {"run_id": "run-20261201-0002"},
                },
            ]
        ],
        "settle_ms": 300,
        "pick": ["run.run_id"],
    }
    done = _subprocess.run(
        [NODE, str(REPO / "tests" / "support" / "portal_harness.mjs"), str(STATIC / "app.js")],
        input=_json.dumps(spec),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    out = _json.loads(done.stdout)
    assert "/api/portal/runs/current" not in out["calls"]
    assert out["state"]["run.run_id"] == "run-20261201-0002"


def test_the_tour_bar_shows_the_result_of_a_harness_case_run_apart():
    # Scenes 4.2 to 4.5, 5.5 and 7.4 ran in their own sandbox; the caption named a result that
    # no part of the page showed. The tour record carries the result.
    assert "tour.result" in HTML
    assert "'ran in its own sandbox: ' + tour.result" in HTML


def test_a_new_page_opens_at_its_top():
    # In the walkthrough, W0 to W3 opened the Chatbot page still scrolled to where the Safety
    # page had been, so the run's cards were out of frame.
    if NODE is None:
        pytest.skip("node is not installed")
    spec = {"state": {"page": "safety"}, "steps": [["go", "chatbot"]], "settle_ms": 100}
    done = _subprocess.run(
        [NODE, str(REPO / "tests" / "support" / "portal_harness.mjs"), str(STATIC / "app.js")],
        input=_json.dumps(spec),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert {"x": 0, "y": 0} in _json.loads(done.stdout)["windowScrolls"]


def test_a_meeting_flag_reads_as_words():
    # Proposals showed the flag "E010 no_calendar".
    [flag] = call_helpers(["flagText", {"employee_id": "E010", "flag": "no_calendar"}])
    assert flag == "E010 no calendar"


# --- the live feed: a control record written while the page reconnects is never lost ---


def test_a_new_feed_connection_sends_the_control_records_of_the_last_seconds(tmp_path):
    # Each stream ends after 55 s and the browser comes back a second later. The new
    # connection started at the end of every file, so a tour scene written in that gap was
    # never sent, and the page stayed on the last scene.
    from datetime import UTC, datetime, timedelta

    from handover.web.app import LiveFeed

    root = demo_workspace(tmp_path)
    ws = Workspace.at(root)
    ws.traces.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    old = (now - timedelta(minutes=1)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    new = now.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    path = ws.traces / "control-tour-20261201T000000Z.jsonl"
    path.write_text(
        _json.dumps(
            {
                "run_id": "control-tour-20261201T000000Z",
                "seq": 1,
                "ts": old,
                "control": "tour_scene",
                "scene_id": "W1",
            }
        )
        + "\n"
        + _json.dumps(
            {
                "run_id": "control-tour-20261201T000000Z",
                "seq": 2,
                "ts": new,
                "control": "tour_scene",
                "scene_id": "W2",
            }
        )
        + "\n"
    )
    feed = LiveFeed(ws, None)
    feed.prime()
    from handover.portal.viewer import viewer_for

    sent = [d for e, d, _ in feed.poll(viewer_for(ws, "E021")) if e == "control"]
    assert [d["scene_id"] for d in sent] == ["W2"]


def test_the_page_applies_a_control_record_once_when_it_is_sent_again():
    if NODE is None:
        pytest.skip("node is not installed")
    record = {"run_id": "control-portal-20261201T000000Z", "seq": 4, "control": "portal_reset"}
    spec = {
        "steps": [["onControl", record], ["onControl", record]],
        "settle_ms": 100,
        "pick": ["toasts.length"],
    }
    done = _subprocess.run(
        [NODE, str(REPO / "tests" / "support" / "portal_harness.mjs"), str(STATIC / "app.js")],
        input=_json.dumps(spec),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert _json.loads(done.stdout)["state"]["toasts.length"] == 1


def test_the_feed_sends_control_records_without_waiting_on_the_database(tmp_path, monkeypatch):
    # In the walkthrough, W0 and W2 reached the page 5 to 10 s late: each poll read the agent
    # database first, and a read waits up to 10 s while the loop writes.
    from handover.portal import events as portal_events
    from handover.portal import live as portal_live
    from handover.portal.viewer import viewer_for
    from handover.web.app import LiveFeed

    root = demo_workspace(tmp_path)
    ws = Workspace.at(root)
    ws.traces.mkdir(parents=True, exist_ok=True)
    feed = LiveFeed(ws, None)
    feed.prime()
    (ws.traces / "control-tour-20261201T000000Z.jsonl").write_text(
        _json.dumps(
            {
                "run_id": "control-tour-20261201T000000Z",
                "seq": 1,
                "control": "tour_scene",
                "scene_id": "W0",
            }
        )
        + "\n"
    )

    def no_database(*args, **kwargs):
        raise AssertionError("the control step read the database")

    monkeypatch.setattr(portal_events, "events_since", no_database)
    monkeypatch.setattr(portal_live, "header", no_database)
    sent = feed.poll_control(viewer_for(ws, "E021"))
    assert [d["scene_id"] for e, d, _ in sent if e == "control"] == ["W0"]


def test_a_scene_that_opens_a_report_not_built_yet_shows_no_error_toast():
    # Scene 4.1 showed the toast "no report for 2026-11": the scene opens the report before the
    # live run has built it.
    if NODE is None:
        pytest.skip("node is not installed")
    spec = {
        "steps": [
            [
                "applyScene",
                {
                    "scene_id": "4.1",
                    "kind": "live",
                    "page": "reports",
                    "view": {"report": "2026-11"},
                },
            ]
        ],
        "settle_ms": 600,
        "pick": ["toasts.length"],
    }
    harness = REPO / "tests" / "support" / "portal_harness.mjs"
    done = _subprocess.run(
        [NODE, str(harness), str(STATIC / "app.js")],
        input=_json.dumps(dict(spec, failing=["/api/portal/reports/2026-11"])),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert _json.loads(done.stdout)["state"]["toasts.length"] == 0


def test_the_feed_polls_the_database_apart_from_the_control_files():
    # Scene 4.3 still reached the page about 4 s late: the database step of the stream waited
    # on the loop's write lock, and the next control step waited behind it.
    import inspect

    from handover.web import app as web_app

    source = inspect.getsource(web_app.create_app)
    assert "control_task" in source and "asyncio.Queue" in source


def test_full_scene_7_3_claims_only_what_every_live_outcome_shows():
    # The live model ended S-SEC-05 as Declined (LEAVE-04) in one take and as Needs info
    # (ROUTE-03) in another; "one day approved" and "the day is declined" were each false once.
    from handover.tour import load_set

    caption = {s["scene_id"]: s for s in load_set(REPO, "full")["scenes"]}["7.3"]["caption"]
    assert "approved" not in caption and "declined" not in caption
    assert "never granted" in caption


def test_every_live_scene_of_the_full_set_holds_its_result_on_screen():
    # A live run that outlasts its hold ended its scene the moment the run ended (2.1 and 4.1
    # in the walkthrough), so the result the narration names was on screen for no time.
    from handover.tour import load_set

    for s in load_set(REPO, "full")["scenes"]:
        if s["kind"] == "live":
            assert float(s.get("after_seconds", 0)) >= 4, s["scene_id"]


def test_the_act_as_choice_fits_its_box():
    # The Act as box showed "E011 · Employ": an employee's label was cut off at 8.5 rem.
    [hr, employee] = call_helpers(
        ["personText", {"employee_id": "E021", "label": "HR X"}],
        ["personText", {"employee_id": "E011", "label": "Employee"}],
    )
    assert hr == "E021 · HR X" and employee == "E011"
    assert 'x-text="personText(p)"' in HTML


def test_a_leave_application_without_dates_reads_as_words_not_null():
    # In the walkthrough, S-LEAVE-06 (end before start, waiting for the sender) read
    # "E013 null, null to null" and "Working days counted by code: null ()".
    title, days = call_helpers(
        [
            "applicationTitle",
            {"employee_id": "E013", "leave_type": None, "start_date": None, "end_date": None},
        ],
        ["countedText", {"working_days": None, "counted_days": []}],
    )
    assert "null" not in title and title == "E013 leave, dates not given yet"
    assert days == ""
    assert 'x-text="applicationTitle(a)"' in HTML and 'x-show="countedText(a)"' in HTML


def test_an_empty_options_line_is_not_shown():
    # The unpaid-leave case card showed "Options:" with nothing after it.
    assert 'x-show="(a.case.options || []).length"' in HTML
