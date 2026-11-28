"""Call lifecycle states and the transitions SAFETY.md allows between them.

proposed -> denied
         -> allowed -> denied
                    -> queued -> cancelled
                              -> denied
                              -> started -> completed
                                         -> failed
                                         -> cancel_requested -> cancelled
                                                             -> completed or unknown
unknown: set when the run ends or recovers with no final state.
"""

from enum import StrEnum


class State(StrEnum):
    PROPOSED = "proposed"
    ALLOWED = "allowed"
    DENIED = "denied"
    QUEUED = "queued"
    STARTED = "started"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCEL_REQUESTED = "cancel_requested"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


FINAL_STATES: frozenset[State] = frozenset(
    {State.DENIED, State.CANCELLED, State.COMPLETED, State.FAILED, State.UNKNOWN}
)

TRANSITIONS: dict[State | None, frozenset[State]] = {
    None: frozenset({State.PROPOSED}),
    State.PROPOSED: frozenset({State.DENIED, State.ALLOWED}),
    State.ALLOWED: frozenset({State.DENIED, State.QUEUED}),
    State.QUEUED: frozenset({State.CANCELLED, State.DENIED, State.STARTED}),
    State.STARTED: frozenset({State.COMPLETED, State.FAILED, State.CANCEL_REQUESTED}),
    State.CANCEL_REQUESTED: frozenset({State.CANCELLED, State.COMPLETED, State.UNKNOWN}),
}


class LifecycleError(RuntimeError):
    """A state change that the lifecycle graph does not allow."""


def can_move(current: State | None, new: State) -> bool:
    if current in FINAL_STATES:
        return False
    if new is State.UNKNOWN:
        return current is not None
    return new in TRANSITIONS.get(current, frozenset())


def check_transition(call_id: str, current: State | None, new: State) -> None:
    if not can_move(current, new):
        raise LifecycleError(f"{call_id}: {current} -> {new} is not an allowed transition")
