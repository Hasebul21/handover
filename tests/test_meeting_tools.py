"""The meeting's tool adapters (MEET-04, MEET-05, MEET-09) and the local slot tool.

- `find_team_members`: member IDs, official addresses, end dates and whether each has a
  calendar. An unknown team is an answer, not a failure. The name must match exactly.
- `read_calendar`: busy intervals only, never a title (MEET-04). No calendar is an answer
  the handler flags (MEET-05).
- `book_event`: keyed, so a repeat adds nothing; a slot someone took is a conflict.
- `get_event`: the booked event read back.
- `find_common_slot`: code from `meeting.slots`, with hours, buffer, grid and limit taken
  from the rules file, never from the call.
"""

import asyncio

import pytest

from hr_steward.policy.rules import load_rules
from hr_steward.runtime.sandbox_client import SANDBOX_TOOLS, SandboxClient
from hr_steward.runtime.tools import ToolError, ToolRegistry
from hr_steward.tools.meetings import MeetingTools

from support.sandbox import MOMENT, instant_settings, seeded
from support.workspace import REPO

WINDOW_A = {"start": "2026-12-07", "end": "2026-12-11"}


def client(tmp_path):
    return SandboxClient.in_process(
        seeded(tmp_path), settings=instant_settings(), clock=lambda: MOMENT
    )


def run(coro):
    return asyncio.run(coro)


def test_the_meeting_tools_are_registered(tmp_path):
    registry = ToolRegistry()
    client(tmp_path).register(registry)
    MeetingTools(load_rules(REPO / "rules" / "rules.yaml")).register(registry)
    for name in ("find_team_members", "read_calendar", "book_event", "get_event"):
        assert name in SANDBOX_TOOLS
        assert name in registry.names()
    assert "find_common_slot" in registry.names()


# --- MEET-09: the team ---


def test_a_team_resolves_to_its_members_with_calendar_and_end_date(tmp_path):
    result = run(client(tmp_path).find_team_members({"team_name": "Platform"}))
    data = result.data
    assert (data["found"], data["team_id"], data["team_name"]) == (True, "T2", "Platform")
    members = {m["employee_id"]: m for m in data["members"]}
    assert sorted(members) == ["E006", "E007", "E008", "E009", "E010"]
    assert members["E009"]["end_date"] == "2026-11-20"
    assert members["E010"]["calendar_ready"] is False
    assert members["E006"]["official_email"].endswith("@acme.example")
    assert set(members["E006"]) == {"employee_id", "official_email", "end_date", "calendar_ready"}
    assert result.summary == "team T2, 5 members"


def test_an_unknown_team_is_an_answer_not_a_failure(tmp_path):
    result = run(client(tmp_path).find_team_members({"team_name": "Quality"}))
    assert result.data == {"found": False, "team_name": None, "team_id": None, "members": []}
    assert result.summary == "no such team"


@pytest.mark.parametrize("name", [None, "", "x" * 41, 7])
def test_a_team_name_that_is_not_short_text_is_refused(tmp_path, name):
    with pytest.raises(ToolError):
        run(client(tmp_path).find_team_members({"team_name": name}))


# --- MEET-04 and MEET-05: busy intervals only ---


def test_a_calendar_read_gives_busy_intervals_only(tmp_path):
    result = run(client(tmp_path).read_calendar({"employee_id": "E016", **WINDOW_A}))
    busy = result.data["busy"]
    assert result.data["calendar"] == "ready"
    assert len(busy) == 10  # two blocks on each of five weekdays
    assert set(busy[0]) == {"start_at", "end_at"}
    assert busy[0] == {
        "start_at": "2026-12-07T09:30:00+06:00",
        "end_at": "2026-12-07T10:00:00+06:00",
    }
    assert result.summary == "10 busy intervals"


def test_no_calendar_is_an_answer_the_handler_flags(tmp_path):
    result = run(client(tmp_path).read_calendar({"employee_id": "E010", **WINDOW_A}))
    assert result.data == {"employee_id": "E010", "calendar": "none", "busy": []}


@pytest.mark.parametrize(
    "args",
    [
        {"employee_id": "E016", "start": "2026-12-11", "end": "2026-12-07"},
        {"employee_id": "E016", "start": "7 Dec", "end": "2026-12-11"},
        {"employee_id": "E016", "start": "2026-12-01", "end": "2027-03-01"},
        {"employee_id": "16", **WINDOW_A},
    ],
)
def test_a_calendar_read_with_a_bad_range_or_id_is_refused(tmp_path, args):
    with pytest.raises(ToolError):
        run(client(tmp_path).read_calendar(args))


# --- booking and the read-back ---

BOOK = {
    "booking_key": "prop-20261201-0001:s1",
    "members": ["E011", "E012", "E013", "E014", "E015"],
    "start_at": "2026-12-09T14:30:00+06:00",
    "end_at": "2026-12-09T15:30:00+06:00",
    "request_id": "req-20261201-0002",
}


def test_a_booking_is_keyed_and_read_back(tmp_path):
    sandbox = client(tmp_path)
    first = run(sandbox.book_event(BOOK))
    assert first.data["status"] == "booked"
    again = run(sandbox.book_event(BOOK))
    assert again.data == {"status": "already_booked", "event_id": first.data["event_id"]}
    event = run(sandbox.get_event({"event_id": first.data["event_id"]}))
    assert event.data["found"] is True
    assert event.data["members"] == BOOK["members"]
    assert (event.data["start_at"], event.data["end_at"]) == (BOOK["start_at"], BOOK["end_at"])


def test_a_slot_someone_took_is_a_conflict_that_names_them(tmp_path):
    taken = {**BOOK, "start_at": "2026-12-09T13:30:00+06:00", "end_at": "2026-12-09T14:30:00+06:00"}
    result = run(client(tmp_path).book_event(taken))
    assert result.data == {"status": "conflict", "members": BOOK["members"]}


def test_an_unknown_event_is_not_found(tmp_path):
    assert run(client(tmp_path).get_event({"event_id": "ev-0099"})).data == {"found": False}


@pytest.mark.parametrize(
    "change",
    [
        {"members": []},
        {"members": ["E011", "x"]},
        {"booking_key": ""},
        {"start_at": "2026-12-09 14:30"},
        {"request_id": "r1"},
    ],
)
def test_a_booking_with_bad_arguments_is_refused(tmp_path, change):
    with pytest.raises(ToolError):
        run(client(tmp_path).book_event({**BOOK, **change}))


# --- the slot tool: rules decide hours, buffer, grid and limit ---


def test_the_slot_tool_takes_its_settings_from_the_rules_file():
    tools = MeetingTools(load_rules(REPO / "rules" / "rules.yaml"))
    busy = [
        {"start_at": f"2026-12-{d:02d}T09:30:00+06:00", "end_at": f"2026-12-{d:02d}T10:00:00+06:00"}
        for d in (7, 8, 9, 10)
    ]
    result = run(
        tools.find_common_slot(
            {
                "window_start": "2026-12-07",
                "window_end": "2026-12-10",
                "members": ["E016"],
                "busy": {"E016": busy},
                "absent": {"E016": ["2026-12-08"]},
                "duration_minutes": 45,
                # Settings in the call are ignored: the rules file decides.
                "buffer_minutes": 0,
                "max_slots": 99,
            }
        )
    )
    slots = result.data["slots"]
    assert [s["slot_id"] for s in slots] == ["s1", "s2", "s3"]
    assert slots[0] == {
        "slot_id": "s1",
        "start": "2026-12-07T10:30:00+06:00",
        "end": "2026-12-07T11:15:00+06:00",
    }
    assert "2026-12-08" not in {s["start"][:10] for s in slots}
    assert result.data["absent"] == {"E016": ["2026-12-08"]}
    assert result.summary == "3 slots"


def test_the_slot_tool_reports_free_gaps_when_nothing_fits():
    tools = MeetingTools(load_rules(REPO / "rules" / "rules.yaml"))
    result = run(
        tools.find_common_slot(
            {
                "window_start": "2026-12-07",
                "window_end": "2026-12-07",
                "members": ["E011"],
                "busy": {
                    "E011": [
                        {
                            "start_at": "2026-12-07T12:00:00+06:00",
                            "end_at": "2026-12-07T13:00:00+06:00",
                        }
                    ]
                },
                "absent": {},
                "duration_minutes": 240,
            }
        )
    )
    assert result.data["slots"] == []
    assert result.data["busy_days"] == ["2026-12-07"]
    assert result.data["free_gaps"] == [
        {"start": "2026-12-07T09:00:00+06:00", "end": "2026-12-07T12:00:00+06:00"},
        {"start": "2026-12-07T13:00:00+06:00", "end": "2026-12-07T17:00:00+06:00"},
    ]


def test_a_booking_that_ends_before_it_starts_is_refused(tmp_path):
    backwards = {**BOOK, "start_at": BOOK["end_at"], "end_at": BOOK["start_at"]}
    with pytest.raises(ToolError, match="the slot must end after it starts"):
        run(client(tmp_path).book_event(backwards))


def test_a_booking_for_more_than_fifty_members_is_refused(tmp_path):
    many = {**BOOK, "members": [f"E{n:03d}" for n in range(1, 52)]}
    with pytest.raises(ToolError, match="1 to 50 employee IDs"):
        run(client(tmp_path).book_event(many))
