import pytest

from hr_steward.runtime.lifecycle import (
    FINAL_STATES,
    LifecycleError,
    State,
    can_move,
    check_transition,
)

S = State

ALLOWED_MOVES = [
    (None, S.PROPOSED),
    (S.PROPOSED, S.DENIED),
    (S.PROPOSED, S.ALLOWED),
    (S.ALLOWED, S.DENIED),
    (S.ALLOWED, S.QUEUED),
    (S.QUEUED, S.CANCELLED),
    (S.QUEUED, S.DENIED),
    (S.QUEUED, S.STARTED),
    (S.STARTED, S.COMPLETED),
    (S.STARTED, S.FAILED),
    (S.STARTED, S.CANCEL_REQUESTED),
    (S.CANCEL_REQUESTED, S.CANCELLED),
    (S.CANCEL_REQUESTED, S.COMPLETED),
    (S.CANCEL_REQUESTED, S.UNKNOWN),
]

FORBIDDEN_MOVES = [
    (None, S.ALLOWED),
    (None, S.UNKNOWN),
    (S.PROPOSED, S.STARTED),
    (S.ALLOWED, S.STARTED),
    (S.QUEUED, S.COMPLETED),
    (S.STARTED, S.CANCELLED),
    (S.STARTED, S.DENIED),
    (S.DENIED, S.ALLOWED),
    (S.COMPLETED, S.UNKNOWN),
    (S.CANCELLED, S.STARTED),
]


@pytest.mark.parametrize(("current", "new"), ALLOWED_MOVES)
def test_moves_in_the_safety_graph_are_allowed(current, new):
    assert can_move(current, new)
    check_transition("c-0001", current, new)


@pytest.mark.parametrize(("current", "new"), FORBIDDEN_MOVES)
def test_moves_outside_the_graph_raise(current, new):
    assert not can_move(current, new)
    with pytest.raises(LifecycleError):
        check_transition("c-0001", current, new)


@pytest.mark.parametrize("current", [S.PROPOSED, S.ALLOWED, S.QUEUED, S.STARTED])
def test_any_open_state_can_end_unknown(current):
    assert can_move(current, S.UNKNOWN)


def test_final_states_are_the_five_from_safety():
    assert {s.value for s in FINAL_STATES} == {
        "denied",
        "cancelled",
        "completed",
        "failed",
        "unknown",
    }
