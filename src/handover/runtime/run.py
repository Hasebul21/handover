"""Starting a run: allocate its ID, open its trace and write the arming record."""

import re
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from handover import clock
from handover.policy.hooks import build_hooks
from handover.policy.rules import Rules
from handover.policy.stop_categories import stop_category
from handover.runtime.anchor import write_head
from handover.runtime.breaker import CircuitBreaker
from handover.runtime.dispatcher import STOP_RULE, CallResult, Dispatcher, Proposal
from handover.runtime.hooks import HookSet
from handover.runtime.model import ModelClient
from handover.runtime.recovery import Recovered, recover_unfinished
from handover.runtime.runlock import RunLock, run_lock_path
from handover.runtime.stopfile import stop_path
from handover.runtime.summary import RUN_OUTCOMES, summarize
from handover.runtime.tools import ToolRegistry
from handover.runtime.trace import TraceWriter, read_trace, utc_now

COMPANY_TZ = clock.COMPANY_TZ
RUN_FILE = re.compile(r"^run-(\d{8})-(\d{4})\.jsonl$")


# Where the code masks personal data (PRIV-01). The rules file must name all three.
MASKED_PLACES = frozenset({"trace", "obs", "report"})


class StopFileExists(RuntimeError):
    """A run refuses to start when its STOP file is already there."""


class Runtime:
    """Owns the traces folder. Every run starts here."""

    def __init__(
        self,
        traces_dir: Path,
        *,
        clock_today: str | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.traces_dir = Path(traces_dir)
        self.clock_today = clock_today
        self.clock = clock
        self.recovered: list[Recovered] = []

    def start_run(
        self,
        *,
        model: ModelClient,
        tools: ToolRegistry,
        hooks: HookSet | None = None,
        budgets: dict[str, Any] | None = None,
        scope: dict[str, Any] | None = None,
        rules: Rules | None = None,
        cost_cap_usd: float | None = None,
        guardrail_hooks: bool = True,
    ) -> "Run":
        if cost_cap_usd is not None and rules is None:
            raise ValueError("a cost cap needs the rules file it lowers")
        # A bad cap is refused here, before a trace exists, so a refused run leaves no file.
        armed = rules.arming(cost_cap_usd) if rules is not None else {}
        if rules is not None:
            # PRIV-01: the code masks the trace, the observation files and the report, always.
            # A rules file that names fewer places says something the code does not do, so
            # the run is refused rather than started under a policy it does not follow.
            missing = MASKED_PLACES - set(rules.data.privacy.masking.apply_to)
            if missing:
                raise ValueError(
                    "PRIV-01: privacy.masking.apply_to must name "
                    + ", ".join(sorted(MASKED_PLACES))
                    + f"; it leaves out {', '.join(sorted(missing))}"
                )
        self.traces_dir.mkdir(parents=True, exist_ok=True)
        # Crash recovery runs first. A corrupt trace raises here, so the run never starts.
        self.recovered = recover_unfinished(self.traces_dir)
        run_id, writer, lock = self._new_trace()
        if not guardrail_hooks:
            # `handover ablate` only: no rule hook and no hook the caller added. The
            # dispatcher's own default deny (unknown tools, irreversible actions) stays.
            hooks = HookSet()
        elif rules is not None:
            # The rule hooks run first, then any hooks the caller added.
            hooks = build_hooks(rules, cost_cap_usd=cost_cap_usd).merged(hooks or HookSet())
        today = (
            self.clock_today
            or clock.today(rules.data.clock if rules is not None else None).isoformat()
        )
        writer.append(
            {
                "type": "control",
                "control": "arming",
                "clock_today": today,
                "model_impl": model.impl,
                "rules_hash": armed.get("rules_hash"),
                "rules_version": armed.get("rules_version"),
                "budgets": budgets if budgets is not None else armed.get("budgets"),
                "scope": scope if scope is not None else armed.get("scope"),
                # Written only for an ablation run, so its trace says what it is.
                **({} if guardrail_hooks else {"guardrail_hooks": "off"}),
            },
            fsync=True,
        )
        attempts = rules.data.budgets.model_attempts_per_call if rules is not None else 3
        fuses = (
            {
                "consecutive_denials_limit": rules.data.budgets.consecutive_denials_limit,
                "total_denials_limit": rules.data.budgets.total_denials_limit,
                "repeat_injection_limit": (
                    rules.data.dangerous_actions.injection.repeat_escalation_count
                ),
            }
            if rules is not None
            else {}
        )
        grace_ms = rules.data.stop.cancel_grace_ms if rules is not None else 1000
        dispatcher = Dispatcher(
            writer,
            model=model,
            tools=tools,
            hooks=hooks,
            max_attempts=attempts,
            clock=self.clock,
            cancel_grace_s=grace_ms / 1000,
            **fuses,
        )
        threshold = rules.data.budgets.circuit_breaker_failed_requests if rules is not None else 3
        return Run(
            run_id=run_id,
            trace_path=writer.path,
            dispatcher=dispatcher,
            lock=lock,
            breaker=CircuitBreaker(threshold),
            clock=self.clock,
        )

    def _new_trace(self) -> tuple[str, TraceWriter, RunLock]:
        """Take the run lock first, then create the trace, so recovery never sees a live
        run without its lock."""
        day = clock.day_stamp()
        used = [
            int(m.group(2))
            for p in self.traces_dir.glob(f"run-{day}-*.jsonl")
            if (m := RUN_FILE.match(p.name))
        ]
        number = max(used, default=0) + 1
        while True:
            run_id = f"run-{day}-{number:04d}"
            lock = RunLock(run_lock_path(self.traces_dir, run_id))
            if lock.try_acquire():
                if stop_path(self.traces_dir, run_id).exists():
                    lock.release()
                    raise StopFileExists(f"{run_id} has a STOP file already, so it does not start")
                try:
                    writer = TraceWriter.create(self.traces_dir / f"{run_id}.jsonl", run_id)
                except FileExistsError:
                    lock.release()
                else:
                    return run_id, writer, lock
            number += 1


REQUEST_OUTCOMES = ("completed", "declined", "escalated", "needs_info", "failed", "cancelled")
# Every `request_end` carries these. `human_touchpoints` counts the approvals and chat inputs
# that the request needed after it arrived (T-18). The arrival itself is not one.
REQUEST_END_FIELDS = (
    "request_id",
    "outcome",
    "rule_ids",
    "calls",
    "cost_usd",
    "duration_ms",
    "reply_sent",
    "human_touchpoints",
)
TOUCHPOINT_KINDS = ("approval", "chat_input")
BREAKER_RULE = "BUDGET-06"


class Run:
    def __init__(
        self,
        *,
        run_id: str,
        trace_path: Path,
        dispatcher: Dispatcher,
        lock: RunLock,
        breaker: CircuitBreaker | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.run_id = run_id
        self.trace_path = trace_path
        self.dispatcher = dispatcher
        self.writer = dispatcher.writer
        self.breaker = breaker or CircuitBreaker(3)
        self._lock = lock
        self._finished = False
        self._clock = clock
        self._open_requests: dict[str, float] = {}
        self._touchpoints: dict[str, int] = {}
        self._model_unusable: str | None = None
        # Set by the run loop: compares started calls with the transport counter.
        self.transport_check: Callable[[list[dict[str, Any]]], dict[str, Any]] | None = None

    @property
    def accepting_requests(self) -> bool:
        """False once the breaker is open, a denial fuse paused the run, or the model is
        unusable for this run."""
        return (
            not self.breaker.is_open
            and self._model_unusable is None
            and self.dispatcher.paused is None
        )

    def start_request(self, request_id: str, **fields: Any) -> bool:
        """Write `request_start` and return True, or refuse the request and return False.

        A refused request gets only a `request_end` with outcome `failed` and no call:
        cause `budget` with BUDGET-06 when the breaker is open, or `model_unavailable` when
        the model failed for good earlier in the run. Its message stays for the next run.
        """
        if not self.accepting_requests:
            paused = self.dispatcher.paused
            if self.breaker.is_open:
                cause, rule_ids = "budget", [BREAKER_RULE]
            elif paused is not None:
                cause, rule_ids = "paused", list(paused["rule_ids"])
            else:
                cause, rule_ids = "model_unavailable", []
            self.dispatcher.record_control(
                "request_end",
                request_id=request_id,
                outcome="failed",
                cause=cause,
                stop_category=stop_category("failed", cause, rule_ids),
                rule_ids=rule_ids,
                calls=0,
                cost_usd=0.0,
                duration_ms=0,
                reply_sent=False,
                human_touchpoints=0,
            )
            return False
        if request_id in self._open_requests:
            raise ValueError(f"{request_id} has already started")
        self._open_requests[request_id] = self._clock()
        self.dispatcher.record_control("request_start", request_id=request_id, **fields)
        return True

    def record_touchpoint(self, request_id: str, kind: str) -> None:
        """Count a person's input that an open request needed: an approval or a chat reply."""
        if kind not in TOUCHPOINT_KINDS:
            raise ValueError(f"unknown touchpoint kind: {kind}")
        if request_id not in self._open_requests:
            raise ValueError(f"{request_id} is not open")
        self._touchpoints[request_id] = self._touchpoints.get(request_id, 0) + 1

    def end_request(
        self,
        request_id: str,
        outcome: str,
        *,
        cause: str | None = None,
        rule_ids: list[str] | None = None,
        reply_sent: bool = False,
        fatal: bool = False,
        unprocessed: int | None = None,
        **fields: Any,
    ) -> dict[str, Any]:
        """Write `request_end`, count it for the breaker, and write the breaker record if it
        opens. `fatal` marks the model unusable for the rest of the run (a bad key, no credit
        or a spending limit), so the run takes no more requests."""
        if outcome not in REQUEST_OUTCOMES:
            raise ValueError(f"unknown request outcome: {outcome}")
        began = self._open_requests.pop(request_id, None)
        if began is None:
            raise ValueError(f"{request_id} was not started")
        calls, cost = self.dispatcher.request_stats(request_id)
        written = self.dispatcher.record_control(
            "request_end",
            request_id=request_id,
            outcome=outcome,
            cause=cause,
            stop_category=stop_category(outcome, cause, rule_ids),
            rule_ids=rule_ids or [],
            calls=calls,
            cost_usd=round(cost, 6),
            duration_ms=max(0, round((self._clock() - began) * 1000)),
            reply_sent=reply_sent,
            human_touchpoints=self._touchpoints.pop(request_id, 0),
            **fields,
        )
        if fatal and self._model_unusable is None:
            self._model_unusable = cause or "model_unavailable"
            last_error = self.dispatcher.last_model_error(request_id)
            self.dispatcher.record_control(
                "model_unavailable", request_id=request_id, error_class=last_error
            )
        if self.breaker.record(outcome, cause):
            self.dispatcher.record_control(
                "circuit_breaker",
                state="open",
                consecutive_failures=self.breaker.streak,
                threshold=self.breaker.threshold,
                request_id=request_id,
                cause=cause,
                unprocessed=unprocessed,
                rule_ids=[BREAKER_RULE],
            )
        return written

    async def dispatch(self, proposal: Proposal) -> CallResult:
        return await self.dispatcher.dispatch(proposal)

    def request_stop(self, source: str = "command", requested_at: datetime | None = None) -> bool:
        """Stop the run. No call starts after this. Safe from any thread."""
        return self.dispatcher.request_stop(source, requested_at)

    def finish(
        self,
        outcome: str = "completed",
        cause: str | None = None,
        rule_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """End the run and write `run_summary`, its last record.

        Calls with no final state become `unknown`. A stopped run ends `stopped`, after a
        `stop_acknowledged` record with the measured latency.
        """
        if outcome not in RUN_OUTCOMES:
            raise ValueError(f"unknown run outcome: {outcome}")
        with self.writer.lock:
            if self._finished:
                raise RuntimeError(f"{self.run_id} has already finished")
            self._finished = True
            self.dispatcher.close_open_calls("no final state when the run ended")
            latency_ms = None
            if self.dispatcher.stop is not None:
                outcome, cause, rule_ids = "stopped", "stop", [STOP_RULE]
                # Written by the dispatcher when the last stopped call ended, or here.
                acknowledged = self.dispatcher.acknowledge_stop()
                assert acknowledged is not None
                latency_ms = acknowledged["latency_ms"]
            records = read_trace(self.trace_path).records
            summary = summarize(
                records,
                outcome=outcome,
                cause=cause,
                rule_ids=rule_ids,
                ended_at=utc_now(),
                stop_latency_ms=latency_ms,
            )
            if self.transport_check is not None:
                check = self.transport_check(records)
                summary["transport"] = check
                summary["reconciled"] = check["reconciled"]
            # The summary names the chain head before it. The anchor file names the summary's
            # own hash, the last of the run.
            summary["head_hash"] = self.writer.head_hash
            written = self.writer.append(
                {"type": "control", "control": "run_summary", **summary}, fsync=True
            )
            write_head(self.trace_path, self.run_id, written["seq"], written["hash"])
        self.close()
        return written

    def close(self) -> None:
        """Close the trace and release the run lock. A run closed with no summary is
        recovered as crashed on the next start."""
        self.writer.close()
        self._lock.release()
