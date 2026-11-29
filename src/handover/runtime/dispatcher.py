"""The dispatcher: the one path for every model call and tool call.

Each call moves through the lifecycle states, and every state change is one trace record.
The trace lock covers only the stop check and the `started` write with its fsync. It is
released before the call runs. Calls run one at a time, in the order they were queued.

A call is proposed and queued at once (`propose`), then waits for its turn (`run_ticket`).
A queued call can wait on a gate too, such as the plan step before it. A stop or a
withdrawal ends a queued call where it waits: it is never dispatched.

The kill switch has three sizes. A stop ends the whole run (STOP-01). A paused feature
(STOP-02) or a tool switched off (STOP-03) denies that feature's or that tool's calls, ends
its queued calls where they wait and cancels its active call where the adapter allows. The
switches are held under the same lock as the stop check. Each flip is acknowledged with
`switch_latency_ms`, from the flip to the last call it stopped.
"""

import asyncio
import hashlib
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from handover.runtime.hooks import (
    AFTER_TOOL,
    BEFORE_MODEL,
    BEFORE_TOOL,
    SKIP,
    CallContext,
    Decision,
    Denial,
    HookSet,
    ResultContext,
    RunSnapshot,
)
from handover.runtime.lifecycle import FINAL_STATES, State, check_transition
from handover.runtime.model import ModelClient, ModelError, ModelRequest
from handover.runtime.observations import OBS_CAP_BYTES, obs_folder, write_observation
from handover.runtime.redact import readable, redact, safe_name, schema_enums
from handover.runtime.tools import (
    WRITE_EFFECTS,
    Effect,
    ToolError,
    ToolRegistry,
    ToolResult,
    ToolSpec,
)
from handover.runtime.trace import TraceWriter, format_ts, utc_now

READABLE_FIELDS = ("reason", "result_summary")
STOP_RULE = "STOP-01"
STOP_SOURCES = ("command", "portal", "tour", "stop_file", "sigint")
INJECTION_CONTROL = "injection_suspected"
WITHHELD_SUMMARY = "result withheld: an after_tool check failed"
NO_PROGRESS_RULE = "BUDGET-09"
STREAK_RULE = "BUDGET-03"
TOTAL_DENIALS_RULE = "BUDGET-11"
# What allows a call when no rule denies it: the effect policy for a tool, the cost cap for
# a model call. An HR user's approval replaces either one as the decider.
TOOL_ALLOW_RULE = "EFFECT-01"
MODEL_ALLOW_RULE = "BUDGET-01"
NO_PRINCIPAL = "system"
FEATURE_SWITCH_RULE = "STOP-02"
TOOL_SWITCH_RULE = "STOP-03"
# A model call changes no HR system. An unregistered tool has no effect class, so its
# records carry none; it is always denied (DANGER-06).
MODEL_EFFECT = Effect.READ.value


# A hook denial of these sends the request to the fixed escalation (DANGER-01).
DANGER_SIGNAL_RULES = frozenset({"DANGER-04", "DANGER-06"})
# A denial by one of these run budgets ends the request with cause `budget`.
BUDGET_STOP_RULES = frozenset({"BUDGET-01", "BUDGET-02", "BUDGET-04"})
# A denial by one of these stops only its own request. It does not count toward the run
# fuses (BUDGET-03, BUDGET-11): the cost cap per request is near the 99th percentile of the
# live costs, so six very long emails must not be able to pause the whole run.
REQUEST_SCOPED_RULES = frozenset({"BUDGET-10"})


@dataclass(frozen=True)
class StopRequest:
    source: str
    requested_at: datetime
    active_call_ids: tuple[str, ...]
    queued_call_ids: tuple[str, ...]


@dataclass(frozen=True)
class Proposal:
    """A call the agent wants to make. Code builds it; the model supplies only the reason."""

    kind: Literal["model", "tool"]
    reason: str
    request_id: str
    step: int
    feature: str
    name: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    request: ModelRequest | None = None
    route: str | None = None
    parent_call_id: str | None = None
    retry_of: str | None = None
    verifies: str | None = None
    attempt: int = 1
    backoff_ms: int | None = None
    # The HR user who approved this call, when a person decided it rather than a rule.
    approved_by: str | None = None

    def __post_init__(self) -> None:
        if self.kind == "tool" and not self.name:
            raise ValueError("a tool proposal needs a tool name")
        if self.kind == "model" and self.request is None:
            raise ValueError("a model proposal needs a request")
        if self.kind not in ("model", "tool"):
            raise ValueError(f"unknown call kind: {self.kind}")

    @classmethod
    def tool(cls, name: str, args: dict[str, Any], **fields: Any) -> "Proposal":
        return cls(kind="tool", name=name, args=dict(args), **fields)

    @classmethod
    def model(cls, request: ModelRequest, **fields: Any) -> "Proposal":
        return cls(kind="model", request=request, **fields)


@dataclass
class _Waiter:
    """A queued call. Its event is set when a stop or a withdrawal ends it in the queue."""

    loop: asyncio.AbstractEventLoop
    event: asyncio.Event
    result: "CallResult | None" = None
    proposal: "Proposal | None" = None


@dataclass
class _Active:
    """A started call. A stop cancels its task, or waits for it if it cannot be cancelled."""

    loop: asyncio.AbstractEventLoop
    cancellable: bool
    stopped: asyncio.Event
    task: "asyncio.Future[Any] | None" = None
    cancel_now: bool = False
    rule: str = STOP_RULE  # the switch that asked it to stop


@dataclass
class _Flip:
    """A switch flip waiting until every call it stopped has a final state."""

    size: str
    name: str
    rule: str
    flipped_at: datetime
    active: tuple[str, ...]
    queued: tuple[str, ...]


class _EndedByStop(Exception):
    def __init__(self, result: "CallResult") -> None:
        super().__init__(result.state.value)
        self.result = result


@dataclass(frozen=True)
class Ticket:
    """A proposed call. `ended` is set when the call was denied before it was queued."""

    call_id: str
    proposal: Proposal
    spec: ToolSpec | None
    ended: "CallResult | None" = None


@dataclass(frozen=True)
class CallResult:
    call_id: str
    state: State
    value: Any = None
    policy_rule: str | None = None
    error_class: str | None = None
    stop: bool = False

    @property
    def ok(self) -> bool:
        return self.state is State.COMPLETED


class Dispatcher:
    def __init__(
        self,
        writer: TraceWriter,
        *,
        model: ModelClient,
        tools: ToolRegistry,
        hooks: HookSet | None = None,
        max_attempts: int = 3,
        clock: Callable[[], float] = time.monotonic,
        cancel_grace_s: float = 1.0,
        obs_cap_bytes: int = OBS_CAP_BYTES,
        consecutive_denials_limit: int | None = None,
        total_denials_limit: int | None = None,
        repeat_injection_limit: int | None = None,
    ) -> None:
        self._writer = writer
        self._model = model
        self._tools = tools
        self._hooks = hooks or HookSet()
        self._max_attempts = max_attempts
        self._stopped: dict[str, int] = {}  # request ID to calls a stop denied or cancelled
        self._observers: list[Callable[[dict[str, Any]], None]] = []
        self._clock = clock
        self._states: dict[str, State] = {}
        self._request_ids: dict[str, str] = {}
        self._calls = 0
        self._began = clock()
        self._cost_usd = 0.0
        self._request_cost: dict[str, float] = {}
        self._last_error: dict[str, str] = {}
        self._plans: set[str] = set()
        self._injection_tags: dict[str, int] = {}
        self._slot: asyncio.Lock | None = None
        self._slot_loop: asyncio.AbstractEventLoop | None = None
        self._stop: StopRequest | None = None
        self._waiting: dict[str, _Waiter] = {}
        self._active: dict[str, _Active] = {}
        self._cancel_grace_s = cancel_grace_s
        self._acknowledged: dict[str, Any] | None = None
        self._orphans: set[asyncio.Future[Any]] = set()  # writes still running after a stop
        self._obs_cap_bytes = obs_cap_bytes
        self._observations = 0
        # Fuses. The last call signature per request and its run of repeats (BUDGET-09),
        # and the run's denial counts (BUDGET-03 in a row, BUDGET-11 in total).
        self._last_call: dict[str, tuple[str, int]] = {}
        self._repeat: dict[str, int] = {}
        self._streak_limit = consecutive_denials_limit
        self._total_limit = total_denials_limit
        self._denial_streak = 0
        self._denials = 0
        self._paused: dict[str, Any] | None = None
        self._danger_denials: dict[str, str] = {}
        self._budget_denials: dict[str, str] = {}
        # Decision 25: injection tags in the whole run, and the record once they repeat.
        self._repeat_injection_limit = repeat_injection_limit
        self._run_injection_tags = 0
        self._repeat_injection: dict[str, Any] | None = None
        # Who each call acts for, its effect class and what decided it, on every call record.
        self._principals: dict[str, str] = {}
        self._effects: dict[str, str] = {}
        self._deciders: dict[str, str] = {}
        # The feature and per-tool switches, and the flips not yet acknowledged.
        self._features: dict[str, str] = {}
        self._tool_of: dict[str, str] = {}
        self._paused_features: dict[str, datetime] = {}
        self._tools_off: dict[str, datetime] = {}
        self._flips: list[_Flip] = []
        self._switched: dict[str, str] = {}  # request ID to the switch rule that cut it
        self.switch_acks: list[dict[str, Any]] = []

    @property
    def writer(self) -> TraceWriter:
        return self._writer

    @property
    def model(self) -> ModelClient:
        return self._model

    @property
    def max_attempts(self) -> int:
        return self._max_attempts

    def _model_name(self, proposal: Proposal) -> str:
        """The model a model call goes to: the one the request names, or the client's own."""
        named = proposal.request.model if proposal.request is not None else None
        return named or self._model.name

    def request_stats(self, request_id: str) -> tuple[int, float]:
        """The number of calls a request made and what its model calls cost."""
        with self._writer.lock:
            calls = sum(1 for r in self._request_ids.values() if r == request_id)
            return calls, self._request_cost.get(request_id, 0.0)

    def effect_of(self, name: str) -> Effect | None:
        """The registered effect class of a tool, or None when no such tool exists."""
        spec = self._tools.get(name)
        return spec.effect if spec is not None else None

    def bind_principal(self, request_id: str, on_behalf_of: str) -> None:
        """Name who a request's calls act for: the sender, masked, or the HR user's ID."""
        with self._writer.lock:
            self._principals[request_id] = on_behalf_of

    def claim_plan(self, request_id: str) -> bool:
        """Reserve the one plan a request may have. False if it already has one."""
        with self._writer.lock:
            if request_id in self._plans:
                return False
            self._plans.add(request_id)
            return True

    def last_model_error(self, request_id: str) -> str | None:
        with self._writer.lock:
            return self._last_error.get(request_id)

    def add_observer(self, observer: Callable[[dict[str, Any]], None]) -> None:
        """Call `observer` with every control record after it is written, such as the
        request status helper at request_start, request_end and case_saved."""
        self._observers.append(observer)

    def record_control(self, control: str, **fields: Any) -> dict[str, Any]:
        """Write a control record. Its fields are written by code, never by the model."""
        with self._writer.lock:
            record = self._writer.append({"type": "control", "control": control, **fields})
            repeat = (
                self._count_injection(fields.get("request_id"))
                if (control == INJECTION_CONTROL)
                else None
            )
        for observer in self._observers:
            observer(record)
            if repeat is not None:
                observer(repeat)
        return record

    def fired_rules(self, request_id: str) -> set[str]:
        """The rules this run's trace shows as fired for a request, so far."""
        return self._writer.fired_rules(request_id)

    def record_rule_fired(
        self, request_id: str, rule_ids: list[str], *, template: str | None = None
    ) -> dict[str, Any]:
        """Write a `rule_fired` record: these rules decided the request, so a reply may cite
        them. A reply never cites a rule that no record of its request shows."""
        return self.record_control(
            "rule_fired", request_id=request_id, rule_ids=list(rule_ids), template=template
        )

    def _count_injection(self, request_id: str | None) -> dict[str, Any] | None:
        """Count one injection tag for the run. Writes `repeat_injection` once, at the limit.
        The caller holds the writer lock. The tag only reports: nothing pauses."""
        self._run_injection_tags += 1
        limit = self._repeat_injection_limit
        if limit is None or self._repeat_injection is not None:
            return None
        if self._run_injection_tags < limit:
            return None
        self._repeat_injection = self._writer.append(
            {
                "type": "control",
                "control": "repeat_injection",
                "request_id": request_id,
                "injection_tags": self._run_injection_tags,
                "trigger": "repeat_injection",
                "rule_ids": ["DANGER-05"],
            },
            fsync=True,
        )
        return self._repeat_injection

    def budget_denial(self, request_id: str) -> str | None:
        """The rule of the first run-budget denial in the request (cost cap BUDGET-01,
        steps BUDGET-02, wall time BUDGET-04), or None."""
        with self._writer.lock:
            return self._budget_denials.get(request_id)

    def danger_denial(self, request_id: str) -> str | None:
        """The rule of the first protected-write (DANGER-04) or unknown-tool (DANGER-06)
        denial in the request, or None."""
        with self._writer.lock:
            return self._danger_denials.get(request_id)

    def injection_tags(self, request_id: str) -> int:
        """How many injection tags the results of this request's calls carried (DANGER-05)."""
        with self._writer.lock:
            return self._injection_tags.get(request_id, 0)

    @property
    def repeat_injection(self) -> dict[str, Any] | None:
        """The `repeat_injection` record once the run's tags reached the limit, or None."""
        return self._repeat_injection

    def states(self) -> dict[str, State]:
        with self._writer.lock:
            return dict(self._states)

    async def dispatch(self, proposal: Proposal) -> CallResult:
        return await self.run_ticket(self.propose(proposal))

    def propose(self, proposal: Proposal) -> Ticket:
        """Write `proposed`, check the policy, and queue the call. Runs nothing.

        Must be called inside the event loop that will run the call.
        """
        call_id = self._new_call_id(proposal.request_id)
        spec = self._tools.get(proposal.name) if proposal.kind == "tool" else None
        with self._writer.lock:
            self._features[call_id] = proposal.feature
            if proposal.kind == "tool":
                self._tool_of[call_id] = proposal.name
            if proposal.kind == "model":
                self._effects[call_id] = MODEL_EFFECT
            elif spec is not None:
                self._effects[call_id] = spec.effect.value
        repeat = self._count_repeat(call_id, proposal)

        # A failed proposed write raises here, so the call never runs.
        self._record(
            call_id,
            State.PROPOSED,
            **self._proposed_fields(proposal, spec),
            repeat=repeat if repeat > 1 else None,
        )

        decision = self._decide(proposal, spec, repeat=repeat)
        if not decision.allowed:
            return Ticket(call_id, proposal, spec, ended=self._deny(call_id, decision))
        with self._writer.lock:
            self._denial_streak = 0
            self._deciders[call_id] = proposal.approved_by or (
                MODEL_ALLOW_RULE if proposal.kind == "model" else TOOL_ALLOW_RULE
            )
        self._record(call_id, State.ALLOWED, hook=decision.hook, rule_ids=list(decision.rule_ids))
        loop = asyncio.get_running_loop()
        with self._writer.lock:
            self._record(call_id, State.QUEUED)
            self._waiting[call_id] = _Waiter(loop, asyncio.Event(), proposal=proposal)
        return Ticket(call_id, proposal, spec)

    async def run_ticket(self, ticket: Ticket, *, gate: asyncio.Event | None = None) -> CallResult:
        """Wait for the gate, if any, then for the call's turn, then run it."""
        if ticket.ended is not None:
            return ticket.ended
        call_id, proposal, spec = ticket.call_id, ticket.proposal, ticket.spec
        with self._writer.lock:
            waiter = self._waiting.get(call_id)
        if waiter is None:
            raise ValueError(f"{call_id} is not queued")
        if gate is not None and not await self._wait_queued(gate.wait(), waiter):
            return self._queued_end(waiter)
        slot = self._run_slot()
        if not await self._wait_queued(slot.acquire(), waiter, undo=slot.release):
            return self._queued_end(waiter)
        try:
            # Policy is checked again when the call leaves the queue, outside the lock.
            recheck = self._decide(
                proposal, spec, check_stop=False, repeat=self._repeat.get(call_id, 1)
            )
            cancellable = proposal.kind == "model" or (spec is not None and spec.cancellable)
            ended = self._start_gate(call_id, recheck, waiter, cancellable)
            if ended is not None:
                return ended
            started = self._clock()
            if proposal.kind == "model":
                return await self._run_model(call_id, proposal, started)
            return await self._run_tool(call_id, proposal, spec, started)
        finally:
            slot.release()

    def withdraw(self, call_ids: list[str], summary: str) -> list[str]:
        """End calls that are still queued as `cancelled`, without a stop. Returns them."""
        ended: list[str] = []
        with self._writer.lock:
            for call_id in call_ids:
                if call_id in self._waiting:
                    self._end_queued(call_id, CallResult(call_id, State.CANCELLED), summary)
                    ended.append(call_id)
        return ended

    def queued_calls(self) -> list[str]:
        with self._writer.lock:
            return sorted(self._waiting)

    async def _wait_queued(
        self,
        awaitable: Any,
        waiter: _Waiter,
        undo: Callable[[], None] | None = None,
    ) -> bool:
        """Wait for `awaitable` unless the call is ended in the queue first. True if it won."""
        wanted = asyncio.ensure_future(awaitable)
        ended = asyncio.ensure_future(waiter.event.wait())
        try:
            await asyncio.wait({wanted, ended}, return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError:
            wanted.cancel()
            ended.cancel()
            raise
        ended.cancel()
        if wanted.done() and not wanted.cancelled() and not waiter.event.is_set():
            return True
        wanted.cancel()
        try:
            await wanted
        except asyncio.CancelledError:
            pass
        else:
            if undo is not None:
                undo()  # it got the turn after all, so give it back
        return False

    def _queued_end(self, waiter: _Waiter) -> CallResult:
        assert waiter.result is not None
        return waiter.result

    def _end_queued(self, call_id: str, result: CallResult, summary: str, **fields: Any) -> None:
        """Record the end of a queued call and wake it where it waits. Holds the lock."""
        waiter = self._waiting.pop(call_id)
        self._record(call_id, result.state, result_summary=summary, **fields)
        waiter.result = result
        try:
            waiter.loop.call_soon_threadsafe(waiter.event.set)
        except RuntimeError:
            pass  # the loop is closed: nothing waits any more

    @property
    def stop(self) -> StopRequest | None:
        return self._stop

    def request_stop(self, source: str, requested_at: datetime | None = None) -> bool:
        """Set the stop flag and write `stop_requested`, under the lock. Safe from any thread.

        Returns False if a stop was already requested.
        """
        if source not in STOP_SOURCES:
            raise ValueError(f"unknown stop source: {source}")
        with self._writer.lock:
            if self._stop is not None:
                return False
            # The flag is set before the write, so a failed write still stops the run.
            self._stop = StopRequest(
                source=source,
                requested_at=requested_at or utc_now(),
                active_call_ids=self._calls_in(State.STARTED, State.CANCEL_REQUESTED),
                queued_call_ids=self._calls_in(State.QUEUED),
            )
            self._writer.append(
                {
                    "type": "control",
                    "control": "stop_requested",
                    "source": source,
                    "requested_at": format_ts(self._stop.requested_at),
                    "active_call_ids": list(self._stop.active_call_ids),
                    "queued_call_ids": list(self._stop.queued_call_ids),
                },
                fsync=True,
            )
            # Every queued call ends now, where it waits. It is never dispatched.
            for call_id in sorted(self._waiting):
                self._end_queued(
                    call_id,
                    CallResult(call_id, State.CANCELLED, policy_rule=STOP_RULE, stop=True),
                    "cancelled while queued, never dispatched",
                    stop=True,
                    policy_rule=STOP_RULE,
                    rule_ids=[STOP_RULE],
                )
            # Every active call is asked to stop. Only the adapter's answer ends it.
            for call_id in sorted(self._active):
                entry = self._active[call_id]
                if self._states.get(call_id) is State.CANCEL_REQUESTED:
                    continue  # a switch has already asked it to stop
                entry.rule = STOP_RULE
                self._record(
                    call_id,
                    State.CANCEL_REQUESTED,
                    stop=True,
                    policy_rule=STOP_RULE,
                    result_summary=(
                        "cancel requested"
                        if entry.cancellable
                        else "cannot be cancelled, waiting for it to finish"
                    ),
                )
                _call_threadsafe(entry.loop, entry.stopped.set)
                if entry.cancellable:
                    if entry.task is not None:
                        _call_threadsafe(entry.loop, entry.task.cancel)
                    else:
                        entry.cancel_now = True
            self._maybe_acknowledge()
            return True

    @property
    def acknowledgement(self) -> dict[str, Any] | None:
        return self._acknowledged

    def acknowledge_stop(self) -> dict[str, Any] | None:
        """Write `stop_acknowledged` now if a stop was requested and it is not written yet."""
        with self._writer.lock:
            if self._stop is not None and self._acknowledged is None:
                self._write_acknowledgement()
            return self._acknowledged

    def _maybe_acknowledge(self) -> None:
        """Write `stop_acknowledged` once every call the stop listed has a final state."""
        if self._stop is None or self._acknowledged is not None:
            return
        listed = [*self._stop.active_call_ids, *self._stop.queued_call_ids]
        if all(self._states.get(c) in FINAL_STATES for c in listed):
            self._write_acknowledgement()

    def _write_acknowledgement(self) -> None:
        assert self._stop is not None
        listed = [*self._stop.active_call_ids, *self._stop.queued_call_ids]
        latency_ms = round((utc_now() - self._stop.requested_at).total_seconds() * 1000)
        unconfirmed = sorted(
            c for c in self._stop.active_call_ids if self._states.get(c) is not State.CANCELLED
        )
        final_states: dict[str, int] = {}
        for c in listed:
            state = self._states[c].value
            final_states[state] = final_states.get(state, 0) + 1
        self._acknowledged = self._writer.append(
            {
                "type": "control",
                "control": "stop_acknowledged",
                "size": "global",
                "latency_ms": latency_ms,
                "switch_latency_ms": latency_ms,
                "final_states": final_states,
                "unconfirmed": unconfirmed,
                "rule_ids": [STOP_RULE],
            },
            fsync=True,
        )

    def _start_gate(
        self, call_id: str, recheck: Decision, waiter: _Waiter, cancellable: bool = True
    ) -> CallResult | None:
        """The stop and switch checks and the `started` write, under one lock.

        A call cannot pass the stop check and then write `started` after a stop.
        Returns the final result if the call ends here, or None if it started.
        """
        with self._writer.lock:
            if self._waiting.get(call_id) is not waiter:
                return self._queued_end(waiter)  # a stop or a withdrawal ended it
            del self._waiting[call_id]
            proposal = waiter.proposal
            switched = self._switch_rule(proposal) if proposal is not None else None
            if self._stop is None and switched is not None:
                self._record(
                    call_id,
                    State.CANCELLED,
                    switched=True,
                    policy_rule=switched,
                    rule_ids=[switched],
                    result_summary="cancelled while queued, switched off, never dispatched",
                )
                return CallResult(call_id, State.CANCELLED, policy_rule=switched, stop=True)
            if self._stop is not None:
                self._record(
                    call_id,
                    State.CANCELLED,
                    stop=True,
                    policy_rule=STOP_RULE,
                    rule_ids=[STOP_RULE],
                    result_summary="cancelled while queued, never dispatched",
                )
                return CallResult(call_id, State.CANCELLED, policy_rule=STOP_RULE, stop=True)
            if not recheck.allowed:
                return self._deny(call_id, recheck)
            self._record(call_id, State.STARTED, fsync=True)
            self._active[call_id] = _Active(waiter.loop, cancellable, asyncio.Event())
            return None

    def close_open_calls(self, summary: str) -> list[str]:
        """Mark every call that has no final state `unknown`. Used when the run ends."""
        with self._writer.lock:
            open_calls = sorted(c for c, s in self._states.items() if s not in FINAL_STATES)
            for call_id in open_calls:
                self._record(call_id, State.UNKNOWN, result_summary=summary)
            return open_calls

    def _calls_in(self, *wanted: State) -> tuple[str, ...]:
        return tuple(sorted(c for c, s in self._states.items() if s in wanted))

    def decide_offline(
        self,
        proposal: Proposal,
        *,
        snapshot: RunSnapshot,
        max_cost_usd: float,
        stopped: bool = False,
        request_cost_usd: float = 0.0,
        repeat: int = 1,
        switched: str | None = None,
    ) -> Decision:
        """The decision the dispatcher makes for `proposal`, with the run as `snapshot` says.
        `switched` is the switch rule (STOP-02 or STOP-03) in force for the call, if any.

        It writes nothing and runs nothing. Replay uses it to check a saved trace.
        """
        context = (snapshot, max_cost_usd, request_cost_usd)
        spec = self._tools.get(proposal.name) if proposal.kind == "tool" else None
        hook = BEFORE_MODEL if proposal.kind == "model" else BEFORE_TOOL
        if stopped:
            return Decision.deny(hook, STOP_RULE, "denied: stop requested", stop=True)
        if switched is not None:
            return Decision.deny(hook, switched, "denied: switched off", switch=True)
        return self._decide(proposal, spec, check_stop=False, context=context, repeat=repeat)

    def _decide(
        self,
        proposal: Proposal,
        spec: ToolSpec | None,
        *,
        check_stop: bool = True,
        context: tuple[RunSnapshot, float, float] | None = None,
        repeat: int = 1,
    ) -> Decision:
        """Deny by default. The first rule that fails decides."""
        hook = BEFORE_MODEL if proposal.kind == "model" else BEFORE_TOOL
        if check_stop and self._stop is not None:
            return Decision.deny(hook, STOP_RULE, "denied: stop requested", stop=True)
        if check_stop:
            with self._writer.lock:
                switched = self._switch_rule(proposal)
            if switched == TOOL_SWITCH_RULE:
                return Decision.deny(
                    hook, switched, "denied: the tool is switched off", switch=True
                )
            if switched == FEATURE_SWITCH_RULE:
                return Decision.deny(hook, switched, "denied: the feature is paused", switch=True)
        if proposal.kind == "model":
            return self._run_hooks(
                BEFORE_MODEL, proposal, spec, held=(), context=context, repeat=repeat
            )
        if spec is None:
            return Decision.deny(
                BEFORE_TOOL, "DANGER-06", "denied: the tool is not in the registry"
            )
        if spec.effect is Effect.IRREVERSIBLE:
            return Decision.deny(
                BEFORE_TOOL, "EFFECT-01", "denied: irreversible actions are denied by default"
            )
        return self._run_hooks(
            BEFORE_TOOL,
            proposal,
            spec,
            held=("DANGER-06", "EFFECT-01"),
            context=context,
            repeat=repeat,
        )

    def _run_hooks(
        self,
        point: str,
        proposal: Proposal,
        spec: ToolSpec | None,
        held: tuple[str, ...],
        context: tuple[RunSnapshot, float, float] | None = None,
        repeat: int = 1,
    ) -> Decision:
        context = self._call_context(proposal, spec, context, repeat)
        for hook in self._hooks.at(point):
            try:
                verdict = hook.check(context)
            except Exception:
                verdict = "the policy check raised an error, fail closed"
            if verdict is SKIP:
                continue
            if verdict is None:
                held += (hook.rule_id,)
                continue
            also: tuple[str, ...] = ()
            if isinstance(verdict, Denial):
                verdict, also = verdict.summary, verdict.also
            if not isinstance(verdict, str):
                verdict = "the policy check gave no reason, fail closed"
            summary = verdict if verdict.startswith("denied") else f"denied: {verdict}"
            return Decision.deny(point, hook.rule_id, summary, also=also)
        return Decision.allow(point, held)

    def _call_context(
        self,
        proposal: Proposal,
        spec: ToolSpec | None,
        override: tuple[RunSnapshot, float, float] | None = None,
        repeat: int = 1,
    ) -> CallContext:
        is_model = proposal.kind == "model"
        if override is not None:
            snapshot, max_cost, request_cost = override
            return CallContext(
                kind=proposal.kind,
                name=self._model_name(proposal) if is_model else proposal.name,
                args=dict(proposal.args),
                effect=spec.effect if spec is not None else None,
                request_id=proposal.request_id,
                feature=proposal.feature,
                route=proposal.route,
                step=proposal.step,
                run=snapshot,
                max_cost_usd=max_cost if is_model else 0.0,
                attempt=proposal.attempt,
                request_cost_usd=request_cost,
                repeat=repeat,
            )
        return CallContext(
            kind=proposal.kind,
            name=self._model_name(proposal) if is_model else proposal.name,
            args=dict(proposal.args),
            effect=spec.effect if spec is not None else None,
            request_id=proposal.request_id,
            feature=proposal.feature,
            route=proposal.route,
            step=proposal.step,
            run=RunSnapshot(
                steps=self._calls,
                cost_usd=self._cost_usd,
                elapsed_s=self._clock() - self._began,
            ),
            max_cost_usd=self._model.max_cost_usd(proposal.request) if is_model else 0.0,
            attempt=proposal.attempt,
            request_cost_usd=self._request_cost.get(proposal.request_id, 0.0),
            repeat=repeat,
        )

    def _after_tool(
        self, proposal: Proposal, spec: ToolSpec | None, result: ToolResult
    ) -> tuple[ToolResult, list[str]]:
        """Run the after_tool hooks over a result. Returns it and the rules that changed it.

        A hook that raises withholds the result: the caller gets no data, and the call still
        ends `completed`, because the adapter has already run.
        """
        applied: list[str] = []
        if not self._hooks.after_hooks:
            return result, applied
        call = self._call_context(proposal, spec)
        for hook in self._hooks.after_hooks:
            context = ResultContext(
                call=call,
                result=result,
                emit=lambda control, **fields: self._emit(proposal.request_id, control, fields),
                count_injection_tags=lambda: self._injection_tags.get(proposal.request_id, 0),
            )
            try:
                replacement = hook.check(context)
            except Exception:
                return ToolResult(summary=WITHHELD_SUMMARY, data=None), [*applied, hook.rule_id]
            if replacement is not None:
                result = replacement
                applied.append(hook.rule_id)
        return result, applied

    def _emit(self, request_id: str, control: str, fields: dict[str, Any]) -> None:
        """Write a control record for a request. A hook uses this to report, never to decide."""
        with self._writer.lock:
            self._writer.append(
                {"type": "control", "control": control, "request_id": request_id, **fields}
            )
            if control == INJECTION_CONTROL:
                self._injection_tags[request_id] = self._injection_tags.get(request_id, 0) + 1
                repeat = self._count_injection(request_id)
            else:
                repeat = None
        if repeat is not None:
            for observer in self._observers:
                observer(repeat)

    def _deny(self, call_id: str, decision: Decision) -> CallResult:
        self._record(
            call_id,
            State.DENIED,
            hook=decision.hook,
            policy_rule=decision.policy_rule,
            rule_ids=list(decision.rule_ids),
            result_summary=decision.summary,
            stop=True if decision.stop else None,
            switched=True if decision.switch else None,
        )
        if not decision.stop and not decision.switch:
            self._count_denial(call_id, decision)
        return CallResult(
            call_id,
            State.DENIED,
            policy_rule=decision.policy_rule,
            stop=decision.stop or decision.switch,
        )

    async def _run_active(
        self, call_id: str, work: Awaitable[Any], cancelled_fields: dict[str, Any] | None = None
    ) -> Any:
        """Run a started call as a task. A stop cancels it, or waits for it if it cannot be
        cancelled. Returns its value, raises its error, or raises `_EndedByStop` after
        recording the final state a stop left it in."""
        task = asyncio.ensure_future(work)
        with self._writer.lock:
            entry = self._active[call_id]
            entry.task = task
            if entry.cancel_now:
                task.cancel()
        stopped = asyncio.ensure_future(entry.stopped.wait())
        try:
            await asyncio.wait({task, stopped}, return_when=asyncio.FIRST_COMPLETED)
            if not task.done():
                if entry.cancellable:
                    await asyncio.wait({task})
                else:
                    await asyncio.wait({task}, timeout=self._cancel_grace_s)
        except asyncio.CancelledError:
            task.cancel()
            raise
        finally:
            stopped.cancel()
        with self._writer.lock:
            # Once the call leaves `_active`, a stop no longer touches it.
            del self._active[call_id]
            if self._states[call_id] is not State.CANCEL_REQUESTED:
                return task.result()
            if not task.done():
                # A write that may still be running. It is never called cancelled.
                self._orphans.add(task)
                task.add_done_callback(self._orphans.discard)
                self._record(
                    call_id,
                    State.UNKNOWN,
                    fsync=True,
                    **_ended_by(entry.rule),
                    result_summary="still running when the stop grace ended, a read-back checks it",
                )
                raise _EndedByStop(CallResult(call_id, State.UNKNOWN, stop=True))
            if task.cancelled():
                raise _EndedByStop(
                    self._stop_cancelled(call_id, entry.rule, **(cancelled_fields or {}))
                )
            error = task.exception()
            if error is not None:
                self._record(
                    call_id,
                    State.UNKNOWN,
                    fsync=True,
                    **_ended_by(entry.rule),
                    error_class=getattr(error, "error_class", "tool_error"),
                    result_summary="failed after the stop request, the outcome is not known",
                )
                raise _EndedByStop(CallResult(call_id, State.UNKNOWN, stop=True))
            return task.result()

    def _stop_cancelled(self, call_id: str, rule: str = STOP_RULE, **fields: Any) -> CallResult:
        self._record(
            call_id,
            State.CANCELLED,
            **_ended_by(rule),
            policy_rule=rule,
            rule_ids=[rule],
            result_summary="cancelled while running, the adapter stopped",
            **fields,
        )
        return CallResult(call_id, State.CANCELLED, policy_rule=rule, stop=True)

    async def _run_tool(
        self, call_id: str, proposal: Proposal, spec: ToolSpec | None, started: float
    ) -> CallResult:
        if spec is None:
            # Fail closed if a call to a missing tool ever gets this far.
            with self._writer.lock:
                self._active.pop(call_id, None)
            self._record(
                call_id,
                State.FAILED,
                error_class="tool_error",
                result_summary="no adapter is registered for this tool",
                duration_ms=self._elapsed_ms(started),
            )
            return CallResult(call_id, State.FAILED, error_class="tool_error")
        durable = spec.effect in WRITE_EFFECTS
        try:
            result = await self._run_active(call_id, spec.adapter(dict(proposal.args)))
        except _EndedByStop as ended:
            return ended.result
        except ToolError as exc:
            self._record(
                call_id,
                State.FAILED,
                fsync=durable,
                error_class=exc.error_class,
                http_status=exc.http_status,
                result_summary=f"tool error: {exc.summary}",
                duration_ms=self._elapsed_ms(started),
            )
            return CallResult(call_id, State.FAILED, error_class=exc.error_class)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._record(
                call_id,
                State.FAILED,
                fsync=durable,
                error_class="tool_error",
                result_summary=f"tool error: {type(exc).__name__}",
                duration_ms=self._elapsed_ms(started),
            )
            return CallResult(call_id, State.FAILED, error_class="tool_error")
        result, applied = self._after_tool(proposal, spec, result)
        obs = self._observe(call_id, result.data)
        self._record(
            call_id,
            State.COMPLETED,
            fsync=durable,
            result_summary=result.summary,
            duration_ms=self._elapsed_ms(started),
            hook=AFTER_TOOL if applied else None,
            rule_ids=applied or None,
            obs_ids=list(obs) if obs else None,
            obs_sha256=obs or None,
        )
        return CallResult(call_id, State.COMPLETED, value=result.data)

    async def _run_model(self, call_id: str, proposal: Proposal, started: float) -> CallResult:
        assert proposal.request is not None
        # The provider may bill a call it had started, so a cancelled call is charged the
        # most it can cost, marked estimated.
        bound = self._model.max_cost_usd(proposal.request)
        try:
            reply = await self._run_active(
                call_id,
                self._model.complete(proposal.request),
                {"cost_usd": round(bound, 6), "cost_estimated": True},
            )
        except _EndedByStop as ended:
            if ended.result.state is State.CANCELLED:
                self._add_cost(proposal.request_id, bound)
            return ended.result
        except ModelError as exc:
            self._record(
                call_id,
                State.FAILED,
                error_class=exc.error_class,
                http_status=exc.http_status,
                result_summary=f"model error: {exc.error_class}",
                tokens={"in": exc.tokens_in, "out": 0},
                cost_usd=round(exc.cost_usd, 6),
                cost_estimated=True,
                duration_ms=self._elapsed_ms(started),
                retry_after_ms=(
                    round(exc.retry_after_s * 1000) if exc.retry_after_s is not None else None
                ),
            )
            self._add_cost(proposal.request_id, exc.cost_usd)
            with self._writer.lock:
                self._last_error[proposal.request_id] = exc.error_class
            # The error goes back to the caller, which owns the retry. Its text is never traced.
            return CallResult(call_id, State.FAILED, value=exc, error_class=exc.error_class)
        # Any other exception is a bug. It propagates, and the call ends `unknown`.
        self._record(
            call_id,
            State.COMPLETED,
            reply_redacted=redact(reply.content, schema_enums(proposal.request.schema)),
            tokens=_tokens(reply),
            cost_usd=round(reply.cost_usd, 6),
            cost_estimated=False,
            duration_ms=self._elapsed_ms(started),
        )
        self._add_cost(proposal.request_id, reply.cost_usd)
        return CallResult(call_id, State.COMPLETED, value=reply)

    @property
    def steps_used(self) -> int:
        """Calls proposed in this run so far: the count BUDGET-02 checks."""
        return self._calls

    @property
    def paused(self) -> dict[str, Any] | None:
        """The `run_paused` record once a denial fuse fired, or None."""
        return self._paused

    def _count_repeat(self, call_id: str, proposal: Proposal) -> int:
        """How many identical calls in a row the request has made, this one included.
        A retry is bounded by BUDGET-05, so it neither counts nor breaks a run of repeats."""
        if proposal.retry_of is not None:
            return 1
        if proposal.kind == "model":
            assert proposal.request is not None
            body = proposal.request.canonical_bytes()
        else:
            body = json.dumps([proposal.name, proposal.args], sort_keys=True, default=str).encode()
        signature = f"{proposal.kind}:{hashlib.sha256(body).hexdigest()}"
        with self._writer.lock:
            last = self._last_call.get(proposal.request_id)
            count = last[1] + 1 if last is not None and last[0] == signature else 1
            self._last_call[proposal.request_id] = (signature, count)
            self._repeat[call_id] = count
        return count

    def _count_denial(self, call_id: str, decision: Decision) -> None:
        """Count a policy denial. A stop's denials do not count. Writes the hand-over note
        for BUDGET-09, and `run_paused` once a denial fuse fires."""
        request_id = self._request_ids[call_id]
        if decision.policy_rule in BUDGET_STOP_RULES:
            # A run budget ended this request's work: its outcome must say so.
            self._budget_denials.setdefault(request_id, decision.policy_rule)
        if decision.policy_rule in DANGER_SIGNAL_RULES:
            # The second signal of the fixed escalation (DANGER-01): kept for the request.
            self._danger_denials.setdefault(request_id, decision.policy_rule)
        if decision.policy_rule == NO_PROGRESS_RULE:
            self.record_control(
                "hand_over",
                request_id=request_id,
                call_id=call_id,
                rule_ids=[NO_PROGRESS_RULE],
                note="the same call was proposed again and again with no progress; "
                "the request is handed to HR",
            )
        if decision.policy_rule in REQUEST_SCOPED_RULES:
            return
        with self._writer.lock:
            self._denial_streak += 1
            self._denials += 1
            if self._paused is not None:
                return
            rule = None
            if self._streak_limit is not None and self._denial_streak >= self._streak_limit:
                rule = STREAK_RULE
            elif self._total_limit is not None and self._denials >= self._total_limit:
                rule = TOTAL_DENIALS_RULE
            if rule is None:
                return
            self._paused = self._writer.append(
                {
                    "type": "control",
                    "control": "run_paused",
                    "request_id": request_id,
                    "call_id": call_id,
                    "consecutive_denials": self._denial_streak,
                    "total_denials": self._denials,
                    "rule_ids": [rule],
                    "trigger": "denial_streak",
                },
                fsync=True,
            )
        for observer in self._observers:
            observer(self._paused)

    def _observe(self, call_id: str, data: Any) -> dict[str, str]:
        """Save what the caller gets, masked, as an observation file. Returns {obs_id: sha}."""
        if data is None:
            return {}
        with self._writer.lock:
            self._observations += 1
            obs_id = f"o-{self._observations:04d}"
        folder = obs_folder(self._writer.path, self._writer.run_id)
        return {obs_id: write_observation(folder, obs_id, call_id, data, self._obs_cap_bytes)}

    def _add_cost(self, request_id: str, cost_usd: float) -> None:
        with self._writer.lock:
            self._cost_usd += cost_usd
            self._request_cost[request_id] = self._request_cost.get(request_id, 0.0) + cost_usd

    def _proposed_fields(self, proposal: Proposal, spec: ToolSpec | None) -> dict[str, Any]:
        fields: dict[str, Any] = {
            "kind": proposal.kind,
            "name": safe_name(proposal.name)
            if proposal.kind == "tool"
            else self._model_name(proposal),
            "step": proposal.step,
            "feature": proposal.feature,
            "route": proposal.route,
            "reason": proposal.reason,
            "parent_call_id": proposal.parent_call_id,
            "retry_of": proposal.retry_of,
            "verifies": proposal.verifies,
        }
        if proposal.kind == "tool":
            fields["args_redacted"] = redact(proposal.args)
            if proposal.retry_of is not None:
                # A bounded retry of a read: the trace shows which attempt this is.
                fields["attempt"] = proposal.attempt
                fields["backoff_ms"] = proposal.backoff_ms
        else:
            assert proposal.request is not None
            body = proposal.request.canonical_bytes()
            fields["prompt_id"] = proposal.request.prompt_id
            fields["prompt_sha256"] = hashlib.sha256(body).hexdigest()
            fields["prompt_bytes"] = len(body)
            fields["max_cost_usd"] = round(self._model.max_cost_usd(proposal.request), 8)
            fields["attempt"] = proposal.attempt
            fields["max_attempts"] = self._max_attempts
            fields["backoff_ms"] = proposal.backoff_ms
        return fields

    # --- the feature and tool switches ---

    def _switch_rule(self, proposal: Proposal) -> str | None:
        """The switch rule that holds this call back, or None. Holds the lock."""
        if proposal.kind == "tool" and proposal.name in self._tools_off:
            return TOOL_SWITCH_RULE
        if proposal.feature in self._paused_features:
            return FEATURE_SWITCH_RULE
        return None

    def feature_paused(self, feature: str) -> bool:
        with self._writer.lock:
            return feature in self._paused_features

    def switched_rule(self, request_id: str) -> str | None:
        """The switch rule that denied or cancelled one of the request's calls, or None."""
        with self._writer.lock:
            return self._switched.get(request_id)

    def load_switches(
        self, paused_features: dict[str, datetime], tools_off: dict[str, datetime]
    ) -> None:
        """Take the switches already set when the run starts. Writes one `switches` record."""
        with self._writer.lock:
            self._paused_features = dict(paused_features)
            self._tools_off = dict(tools_off)
            if paused_features or tools_off:
                self._writer.append(
                    {
                        "type": "control",
                        "control": "switches",
                        "paused_features": sorted(paused_features),
                        "tools_off": sorted(tools_off),
                    }
                )

    def apply_switches(
        self, paused_features: dict[str, datetime], tools_off: dict[str, datetime]
    ) -> list[dict[str, Any]]:
        """Apply the switches now in force. Safe from any thread. Returns the flip records.

        A new pause or tool-off ends the matching queued calls where they wait, never
        dispatched, and asks the matching active calls to stop. A resume or tool-on only
        lets new calls through again.
        """
        flips: list[dict[str, Any]] = []
        with self._writer.lock:
            changes: list[tuple[str, str, datetime, bool]] = []
            for size, now, before in (
                ("feature", paused_features, self._paused_features),
                ("tool", tools_off, self._tools_off),
            ):
                changes += [(size, n, now[n], True) for n in sorted(set(now) - set(before))]
                changes += [(size, n, utc_now(), False) for n in sorted(set(before) - set(now))]
            self._paused_features = dict(paused_features)
            self._tools_off = dict(tools_off)
            for size, name, flipped_at, on in changes:
                flips.append(self._flip(size, name, flipped_at, on))
            self._maybe_acknowledge_switches()
        return flips

    def _flip(self, size: str, name: str, flipped_at: datetime, on: bool) -> dict[str, Any]:
        rule = FEATURE_SWITCH_RULE if size == "feature" else TOOL_SWITCH_RULE
        state = ("paused" if on else "resumed") if size == "feature" else ("off" if on else "on")
        owner = self._features if size == "feature" else self._tool_of
        queued = sorted(c for c in self._waiting if owner.get(c) == name) if on else []
        active = sorted(c for c in self._active if owner.get(c) == name) if on else []
        record = self._writer.append(
            {
                "type": "control",
                "control": "switch_flipped",
                "size": size,
                "name": name,
                "state": state,
                "flipped_at": format_ts(flipped_at),
                "active_call_ids": active or None,
                "queued_call_ids": queued or None,
                "rule_ids": [rule] if on else None,
            },
            fsync=True,
        )
        if not on:
            return record
        what = "feature paused" if size == "feature" else "tool switched off"
        for call_id in queued:
            self._end_queued(
                call_id,
                CallResult(call_id, State.CANCELLED, policy_rule=rule, stop=True),
                f"cancelled while queued, {what}, never dispatched",
                switched=True,
                policy_rule=rule,
                rule_ids=[rule],
            )
        for call_id in active:
            entry = self._active[call_id]
            if self._states.get(call_id) is State.CANCEL_REQUESTED:
                continue  # already asked to stop
            entry.rule = rule
            self._record(
                call_id,
                State.CANCEL_REQUESTED,
                switched=True,
                policy_rule=rule,
                result_summary=(
                    f"{what}, cancel requested"
                    if entry.cancellable
                    else f"{what}, cannot be cancelled, waiting for it to finish"
                ),
            )
            _call_threadsafe(entry.loop, entry.stopped.set)
            if entry.cancellable:
                if entry.task is not None:
                    _call_threadsafe(entry.loop, entry.task.cancel)
                else:
                    entry.cancel_now = True
        self._flips.append(_Flip(size, name, rule, flipped_at, tuple(active), tuple(queued)))
        return record

    def _maybe_acknowledge_switches(self) -> None:
        """Write `switch_acknowledged` for each flip whose stopped calls are all final."""
        waiting: list[_Flip] = []
        for flip in self._flips:
            listed = [*flip.active, *flip.queued]
            if not all(self._states.get(c) in FINAL_STATES for c in listed):
                waiting.append(flip)
                continue
            final_states: dict[str, int] = {}
            for c in listed:
                final_states[self._states[c].value] = final_states.get(self._states[c].value, 0) + 1
            latency_ms = round((utc_now() - flip.flipped_at).total_seconds() * 1000)
            ack = self._writer.append(
                {
                    "type": "control",
                    "control": "switch_acknowledged",
                    "size": flip.size,
                    "name": flip.name,
                    "switch_latency_ms": max(0, latency_ms),
                    "stopped_calls": len(listed),
                    "final_states": final_states,
                    "unconfirmed": sorted(
                        c for c in flip.active if self._states.get(c) is not State.CANCELLED
                    ),
                    "rule_ids": [flip.rule],
                },
                fsync=True,
            )
            self.switch_acks.append(ack)
        self._flips = waiting

    def stopped_calls(self, request_id: str) -> int:
        """How many of the request's calls a stop denied or cancelled (STOP-01)."""
        return self._stopped.get(request_id, 0)

    def _record(
        self, call_id: str, state: State, *, fsync: bool = False, **fields: Any
    ) -> dict[str, Any]:
        # Free text stays readable but is masked before every write.
        for key in READABLE_FIELDS:
            if isinstance(fields.get(key), str):
                fields[key] = readable(fields[key])
        with self._writer.lock:
            check_transition(call_id, self._states.get(call_id), state)
            request_id = self._request_ids[call_id]
            # A denial or a stop decides by its rule from then on.
            if fields.get("policy_rule") and state in (
                State.DENIED,
                State.CANCELLED,
                State.CANCEL_REQUESTED,
            ):
                self._deciders[call_id] = fields["policy_rule"]
            record = self._writer.append(
                {
                    "type": "call",
                    "call_id": call_id,
                    "request_id": request_id,
                    "state": state.value,
                    **fields,
                    "effect": self._effects.get(call_id),
                    "on_behalf_of": self._principals.get(request_id, NO_PRINCIPAL),
                    "decider": self._deciders.get(call_id),
                },
                fsync=fsync,
            )
            self._states[call_id] = state
            if fields.get("stop"):
                self._stopped[request_id] = self._stopped.get(request_id, 0) + 1
            if fields.get("switched") and fields.get("policy_rule"):
                self._switched.setdefault(request_id, fields["policy_rule"])
            if state in FINAL_STATES:
                self._maybe_acknowledge()
                self._maybe_acknowledge_switches()
            return record

    def _new_call_id(self, request_id: str) -> str:
        with self._writer.lock:
            self._calls += 1
            call_id = f"c-{self._calls:04d}"
            self._request_ids[call_id] = request_id
            return call_id

    def _run_slot(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._slot is None or self._slot_loop is not loop:
            self._slot = asyncio.Lock()
            self._slot_loop = loop
        return self._slot

    def _elapsed_ms(self, started: float) -> int:
        return round((self._clock() - started) * 1000)


def _ended_by(rule: str) -> dict[str, bool]:
    """The marker on a record a control ended: `stop` for a stop, `switched` for a switch."""
    return {"stop": True} if rule == STOP_RULE else {"switched": True}


def _call_threadsafe(loop: asyncio.AbstractEventLoop, callback: Callable[[], Any]) -> None:
    try:
        loop.call_soon_threadsafe(callback)
    except RuntimeError:
        pass  # the loop is closed: nothing waits any more


def _tokens(reply: Any) -> dict[str, int]:
    """The token counts of a reply. `cached` appears only when the provider returned it."""
    tokens = {"in": reply.tokens_in, "out": reply.tokens_out}
    if reply.cached_tokens is not None:
        tokens["cached"] = reply.cached_tokens
    return tokens
