"""Message claims: new, resume, duplicate, conflict and already_done, by ID and content."""

import pytest

from hr_steward.agent.claims import Claims, fingerprint
from hr_steward.state import AgentState

PAYLOAD = {"message_id": "msg-1007", "from": "a@acme.example", "body": "USD 100 for a course"}


@pytest.fixture
def claims(tmp_path):
    state = AgentState.create(tmp_path / "state.db")
    yield Claims(state)
    state.close()


def claim(claims, payload=PAYLOAD, file_name="a.json", request_id="req-20261201-0001"):
    return claims.claim(
        payload["message_id"],
        fingerprint(payload),
        file_name=file_name,
        run_id="run-20261201-0001",
        new_request_id=request_id,
    )


def test_the_fingerprint_ignores_key_order_and_sees_any_change():
    same = dict(reversed(list(PAYLOAD.items())))
    assert fingerprint(same) == fingerprint(PAYLOAD)
    assert fingerprint({**PAYLOAD, "body": "USD 900 for a course"}) != fingerprint(PAYLOAD)


def test_a_first_claim_is_new_and_holds_its_request_id(claims):
    first = claim(claims)
    assert first.kind == "new" and first.request_id == "req-20261201-0001"
    assert claims.status("msg-1007") == ("in_progress", None)


def test_an_open_claim_of_the_same_file_resumes_with_the_same_request_id(claims):
    claim(claims)
    again = claim(claims, request_id="req-20261201-0009")
    assert again.kind == "resume" and again.request_id == "req-20261201-0001"


def test_a_finished_claim_of_the_same_file_is_already_done(claims):
    claim(claims)
    claims.finish("msg-1007", "req-20261201-0001", "completed")
    again = claim(claims, request_id="req-20261201-0009")
    assert again.kind == "already_done" and again.prior_outcome == "completed"


def test_another_copy_with_the_same_content_is_a_duplicate(claims):
    claim(claims)
    claims.finish("msg-1007", "req-20261201-0001", "completed")
    copy = claim(claims, file_name="b.json", request_id="req-20261201-0002")
    assert copy.kind == "duplicate"
    assert copy.request_id == "req-20261201-0002"
    assert copy.first_request_id == "req-20261201-0001"


def test_the_same_message_id_with_changed_content_is_a_conflict(claims):
    claim(claims)
    claims.finish("msg-1007", "req-20261201-0001", "completed")
    changed = {**PAYLOAD, "body": "USD 900 for a course"}
    other = claim(claims, changed, file_name="b.json", request_id="req-20261201-0002")
    assert other.kind == "conflict"
    # Even the same file name with new content is a conflict, never a resume.
    assert claim(claims, changed, request_id="req-20261201-0003").kind == "conflict"


def test_finishing_a_duplicate_request_never_closes_the_first_claim(claims):
    claim(claims)
    claims.finish("msg-1007", "req-20261201-0002", "declined")
    assert claims.status("msg-1007") == ("in_progress", None)


def test_ids_count_up_per_day_and_never_repeat(claims):
    assert claims.next_id("req", "20261201") == "req-20261201-0001"
    assert claims.next_id("req", "20261201") == "req-20261201-0002"
    assert claims.next_id("req", "20261202") == "req-20261202-0001"
    assert claims.next_id("CASE", "20261201") == "CASE-20261201-0001"


def test_a_request_reuses_its_case_id_for_the_same_purpose(claims):
    first = claims.case_id_for("req-20261201-0001", "tool_failure", "20261201")
    again = claims.case_id_for("req-20261201-0001", "tool_failure", "20261201")
    other = claims.case_id_for("req-20261201-0001", "escalation", "20261201")
    assert first == again != other


def test_a_decided_claim_is_closed_on_a_restart_and_never_resumed(claims):
    claim(claims)
    claims.decide("msg-1007", "req-20261201-0001", "completed")
    again = claim(claims, request_id="req-20261201-0009")
    assert again.kind == "already_done" and again.prior_status == "decided"
    assert again.prior_outcome == "completed"
    claims.finish("msg-1007", "req-20261201-0001", "completed")
    assert claim(claims, request_id="req-20261201-0010").prior_status == "done"
