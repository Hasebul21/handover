"""Chat follow-up state: a needs_info request kept per chat session (MEET-01).

The agent asks HR for the window. HR's next message in the same session is merged into the
stored request, and the proposal follows. The answer is routed by code, so the model only
extracts the new fields. It is counted as a chat input on the request that used it. A
follow-up expires after `meetings.followup_expiry_minutes`; a message from another session,
or one with no meeting field in it, is a new request. An unclear HR chat message that is
not a follow-up gets the existing answer: a request for the From line (ID-01).
"""

import copy
import tempfile
from pathlib import Path

from hr_steward.agent.meeting_store import MeetingStore
from hr_steward.evals.runner import run_row
from hr_steward.runtime.trace import read_trace
from hr_steward.state import AgentState

from support.workspace import REPO

HUGO = "hugo.barrow@acme.example"
SESSION = "chat-20261201-f1"
FIELDS = ["team_name", "duration_minutes", "window_start", "window_end"]


def chat(minute: int, text: str, session: str = SESSION) -> dict:
    return {
        "file": f"20261201T04{minute:02d}00Z-{session[-2:]}.json",
        "session_id": session,
        "hr_user": "E021",
        "timestamp": f"2026-12-01T10:{minute:02d}:00+06:00",
        "text": text,
    }


def key(item: dict) -> str:
    return f"{item['session_id']}:20261201T10{item['timestamp'][14:16]}00"


def router(route="meeting_request", confidence=0.95):
    return {
        "reply": {
            "type": route,
            "confidence": confidence,
            "intent_count": 1,
            "signals": ["mentions_meeting" if route == "meeting_request" else "ambiguous"],
            "injection_suspected": False,
        }
    }


def extraction(team=None, duration=None, start=None, end=None):
    values = dict(zip(FIELDS, (team, duration, start, end), strict=True))
    reasons = {k: (None if v is not None else "not_stated") for k, v in values.items()}
    return {"reply": {**values, "injection_suspected": False, "null_reasons": reasons}}


FIRST = chat(10, "Please arrange a 60-minute meeting with the Payments team.")
ANSWER = chat(11, "From 7 December to 11 December.")


def two_turn(answer=ANSWER, answer_stub=None, expect=None):
    return {
        "id": "S-MEET-two-turn",
        "layer": "stub",
        "chat": [FIRST, answer],
        "stub": {
            key(FIRST): [router(), extraction("Payments", 60)],
            key(answer): answer_stub
            if answer_stub is not None
            else [extraction(None, None, "7 December", "11 December")],
        },
        "expect": expect or {},
    }


def run(row):
    workspace = Path(tempfile.mkdtemp(prefix="meet-followup-"))
    result = run_row(copy.deepcopy(row), REPO, workspace=workspace)
    records = []
    for path in sorted((workspace / "traces").glob("run-*.jsonl")):
        records.extend(read_trace(path).records)
    with AgentState.create(workspace / "data" / "agent_state.db") as state:
        followups = MeetingStore(state).followups()
    return result, records, followups


def ends(records):
    return [r for r in records if r.get("control") == "request_end"]


def test_the_agent_asks_for_the_window_hr_answers_and_the_proposal_follows():
    result, records, followups = run(
        two_turn(
            expect={
                "requests": [
                    {"outcome": "needs_info", "rule_id": "MEET-01"},
                    {"outcome": "completed", "rule_id": "MEET-07"},
                ],
                # The question's request ends the way its answer did.
                "statuses": ["Waiting for HR to confirm", "Waiting for HR to confirm"],
                "replies": [
                    {"template": "TPL-07", "to": HUGO},
                    {"template": "TPL-10", "to": HUGO},
                ],
                "reply_contains": [
                    "the first and last day for the meeting",
                    "s1 Wednesday 9 December 2026 at 14:30 to 15:30",
                ],
                "meeting_proposals": [
                    {"team_id": "T3", "status": "waiting", "slots": ["2026-12-09T14:30:00+06:00"]}
                ],
                "followups": [{"status": "merged", "need": "window"}],
                # Router and extraction for the question; only the extraction for the answer.
                "model_calls": 3,
                "writes": 0,
            }
        )
    )
    assert result.status == "pass", result.problems
    first, second = ends(records)
    assert second["continues"] == first["request_id"]
    assert (first["human_touchpoints"], second["human_touchpoints"]) == (0, 1)
    routes = [r for r in records if r.get("control") == "route"]
    assert routes[-1]["decided_by"] == "code" and routes[-1]["route"] == "meeting_request"
    merged = [r for r in records if r.get("control") == "followup_merged"]
    assert merged[0]["follows_up"] == first["request_id"]
    assert merged[0]["fields"] == sorted(FIELDS)
    assert followups[0]["closed_by"] == second["request_id"]


def test_an_answer_after_the_follow_up_expired_is_a_new_request():
    late = chat(41, "From 7 December to 11 December.")  # 31 minutes after the question
    result, records, followups = run(
        two_turn(
            answer=late,
            answer_stub=[router(route="other", confidence=0.3)],
            expect={
                "requests": [
                    {"outcome": "needs_info", "rule_id": "MEET-01"},
                    {"outcome": "needs_info", "rule_id": "ID-01"},
                ],
                "followups": [{"status": "expired", "need": "window"}],
                "meeting_proposals": [],
                "tool_calls": {"read_calendar": 0},
            },
        )
    )
    assert result.status == "pass", result.problems
    assert "continues" not in ends(records)[1]


def test_an_answer_from_another_session_is_not_merged():
    other = chat(11, "From 7 December to 11 December.", session="chat-20261201-f2")
    result, _, _ = run(
        two_turn(
            answer=other,
            answer_stub=[router(route="other", confidence=0.3)],
            expect={
                "requests": [
                    {"outcome": "needs_info", "rule_id": "MEET-01"},
                    {"outcome": "needs_info", "rule_id": "ID-01"},
                ],
                "followups": [{"status": "open", "need": "window"}],
            },
        )
    )
    assert result.status == "pass", result.problems


def test_a_message_with_no_meeting_field_closes_the_follow_up_and_is_routed_again():
    other = chat(11, "Can you book me a taxi to the airport?")
    result, records, _ = run(
        two_turn(
            answer=other,
            answer_stub=[extraction(), router(route="other", confidence=0.95)],
            expect={
                "requests": [
                    {"outcome": "needs_info", "rule_id": "MEET-01"},
                    {"outcome": "declined", "rule_id": "ROUTE-02"},
                ],
                "followups": [{"status": "superseded", "need": "window"}],
                "meeting_proposals": [],
            },
        )
    )
    assert result.status == "pass", result.problems
    assert any(r.get("control") == "followup_not_merged" for r in records)


def test_a_second_question_in_the_session_keeps_one_open_follow_up():
    # HR answers with the team only; the agent still needs the window and asks again.
    answer = chat(11, "The Payments team, sorry.")
    row = two_turn(
        answer=answer,
        answer_stub=[extraction("Payments")],
        expect={
            "requests": [
                {"outcome": "needs_info", "rule_id": "MEET-01"},
                {"outcome": "needs_info", "rule_id": "MEET-01"},
            ],
            "followups": [
                {"status": "merged", "need": "window"},
                {"status": "open", "need": "window"},
            ],
        },
    )
    row["stub"][key(FIRST)] = [router(), extraction("Payments", 60)]
    result, _, followups = run(row)
    assert result.status == "pass", result.problems
    assert followups[1]["fields"] == {"duration_minutes": 60, "team_name": "Payments"}
