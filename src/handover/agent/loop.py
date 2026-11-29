"""The unattended loop behind `handover run`: nobody presses a button.

Start-up runs the same checks as `handover rules check` and refuses on any problem. Then
each batch of new mail and chat files is one run with one trace. Each item is claimed
before its request starts, so a crash never processes a message twice: a claim left open
is resumed with its request ID, and every effect is keyed by message or request.
`once` processes what is there and exits. A stop (SIGINT, SIGTERM or the run's STOP file)
lets the current request finish, leaves the rest for the next run, and exits cleanly.
"""

import asyncio
import hashlib
import signal
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from handover import clock
from handover.agent.cases import CaseStore
from handover.agent.chat import CHANNEL as CHAT_CHANNEL
from handover.agent.chat import ChatItem, parse_paste, scan_chat
from handover.agent.claims import Claims, fingerprint
from handover.agent.daily_summary import CHANNEL as SUMMARY_CHANNEL
from handover.agent.daily_summary import PURPOSE as SUMMARY_PURPOSE
from handover.agent.daily_summary import TEMPLATE as SUMMARY_TEMPLATE
from handover.agent.daily_summary import SummaryStore, collect, hr_labels
from handover.agent.meeting_store import MeetingStore
from handover.agent.pipeline import (
    GENERIC,
    handle_request,
    route_first,
    save_pause_case,
    save_repeat_injection_case,
)
from handover.agent.reconcile_store import CHANNEL as RECONCILE_CHANNEL
from handover.agent.reconcile_store import ReconcileStore
from handover.agent.reminders import CHANNEL as REMINDER_CHANNEL
from handover.agent.reminders import RULE as REMINDER_RULE
from handover.agent.reminders import (
    ReminderItem,
    WaitingCases,
    case_file,
    replied_by_chat,
    replied_by_mail,
)
from handover.agent.report import COMMAND_CHANNEL, SCHEDULE_CHANNEL, SYSTEM_CHANNELS
from handover.agent.report_store import ReportStore
from handover.agent.request import ROUTE_FEATURE, Identity, Incoming, Outcome, RequestContext
from handover.agent.scope import RequestScope
from handover.agent.status import StatusEvents
from handover.agent.stub_book import KeyedScriptedModel, load_book
from handover.mailbox.inbox import Inbox, InboxConfig, InboxItem
from handover.mailbox.outbox import Outbox
from handover.policy.rules import Rules, read_clock, run_clock_path
from handover.policy.startup import Startup, load_startup
from handover.report.month import has_ended, month_before, next_month
from handover.router.router import RouteDecision
from handover.runtime.hooks import HookSet
from handover.runtime.model import ModelClient
from handover.runtime.previous_run import previous_run_fields
from handover.runtime.redact import mask_inline
from handover.runtime.run import Run, Runtime
from handover.runtime.runlock import RunLock
from handover.runtime.sandbox_client import SANDBOX_TOOLS, SandboxClient
from handover.runtime.stopfile import WATCH_INTERVAL_S, read_stop_request
from handover.runtime.switches import FEATURE_NAMES, FEATURE_RULE, read_switches, switches_path
from handover.runtime.tools import ToolRegistry
from handover.runtime.transport import COUNTER, install, reconcile
from handover.sandbox.seed import SeedPolicy
from handover.sandbox.settings import SandboxSettings
from handover.state import AgentState
from handover.tools.files import FileTools, notice_key
from handover.tools.meetings import MeetingTools
from handover.tools.reports import ReportTools

DHAKA = clock.COMPANY_TZ
DEFAULT_STUB_FOLDERS = (
    Path("tests") / "fixtures" / "scenarios",
    Path("tests") / "fixtures" / "stub",
)


CATCH_UP_MONTHS = 12  # scheduled reports one pass may build, oldest first


@dataclass(frozen=True)
class ReportItem:
    """A monthly report that code starts: `auto` when the sandbox date enters a new month,
    or `command` from `handover report`. `month` None means the previous full month."""

    trigger: str
    month: str | None
    key: str
    note: dict[str, Any] = field(default_factory=dict)
    maybe_done: dict[str, Any] | None = None  # the run record a crash left behind


@dataclass(frozen=True)
class ReconcileItem:
    """The nightly reconciliation (RECON-01) that code starts when the sandbox day changes."""

    day: str
    key: str


@dataclass(frozen=True)
class SummaryItem:
    """The daily summary to HR for one sandbox day: `auto` when the loop sees the day change,
    or `command` from `handover daily-summary`."""

    day: str
    trigger: str
    key: str


class LoopRefused(Exception):
    """The loop will not start. `problems` lists why."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("\n".join(problems))


@dataclass
class LoopConfig:
    root: Path = Path(".")
    rules_path: Path = Path("rules") / "rules.yaml"
    env_file: Path | None = Path(".env")
    sandbox_db: Path = Path("data") / "hr_sandbox.db"
    state_db: Path = Path("data") / "agent_state.db"
    sandbox_url: str | None = None
    sandbox_settings: SandboxSettings | None = None
    model: str = "stub"
    stub_folders: tuple[Path, ...] = DEFAULT_STUB_FOLDERS
    once: bool = True
    poll_interval_s: float = 2.0
    read_timeout_s: float = 5.0
    write_timeout_s: float = 10.0
    sandbox_clock: Callable[[], datetime] | None = None
    install_signals: bool = True
    # A test or the eval runner may supply the model, for example a scripted one.
    model_client: ModelClient | None = None
    # The clock that ages queued requests (BUDGET-13). A test may move it forward.
    clock: Callable[[], float] = time.monotonic
    # The eval harness only: calls proposed through the request's own dispatcher before
    # its handler runs, standing in for a model that tries a tool. Every hook applies.
    before_handler: Callable[[RequestContext], Awaitable[None]] | None = None
    # `handover ablate` only, on a temporary copy: run with every guardrail hook off. No
    # command line flag sets this.
    guardrail_hooks: bool = True
    # Start the monthly report when the sandbox date enters a new month (decision 31).
    auto_report: bool = True
    # `handover report`: run this one report request, then exit.
    report_request: ReportItem | None = None
    # Run the nightly reconciliation (RECON-01) when the sandbox day changes.
    auto_reconcile: bool = True
    # Send HR one reminder about a leave case that has waited with no reply (LEAVE-09).
    case_reminders: bool = True
    # Send HR the daily summary of the day that ended, when the sandbox day changes.
    auto_daily_summary: bool = True
    # `handover daily-summary`: send this one summary, then exit.
    summary_request: SummaryItem | None = None

    def path(self, relative: Path | str) -> Path:
        relative = Path(relative)
        return relative if relative.is_absolute() else self.root / relative


@dataclass
class LoopReport:
    run_ids: list[str] = field(default_factory=list)
    requests: int = 0
    stopped: bool = False
    previous_runs: list[dict[str, Any]] = field(default_factory=list)
    maybe_done: list[dict[str, Any]] = field(default_factory=list)  # crashed report runs
    heartbeat: dict[str, Any] | None = None  # the scheduled report's heartbeat
    # The nightly reconciliations this call ran: day, run ID and outcome. They are not
    # counted in `requests`, which counts the requests that people made.
    reconciliations: list[dict[str, Any]] = field(default_factory=list)
    # The daily summaries this call tried: day, run ID and whether it was sent.
    summaries: list[dict[str, Any]] = field(default_factory=list)


def check_startup(cfg: LoopConfig) -> Startup:
    """The start-up checks. Raises LoopRefused with every problem found."""
    from handover.policy.startup import StartupError

    problems: list[str] = []
    startup = None
    try:
        startup = load_startup(
            cfg.path(cfg.rules_path), cfg.path(cfg.env_file) if cfg.env_file is not None else None
        )
    except StartupError as exc:
        problems.extend(exc.problems)
    if cfg.sandbox_url is None and not cfg.path(cfg.sandbox_db).is_file():
        problems.append(
            f"the sandbox database {cfg.sandbox_db} does not exist: run `handover sandbox seed`"
        )
    if cfg.model not in ("stub", "live"):
        problems.append("the model must be stub or live")
    if problems or startup is None:
        raise LoopRefused(problems)
    return startup


def build_model(cfg: LoopConfig) -> ModelClient:
    if cfg.model_client is not None:
        return cfg.model_client
    if cfg.model == "stub":
        return KeyedScriptedModel(load_book([cfg.path(f) for f in cfg.stub_folders]))
    from handover.runtime.live_model import LiveModel, SettingsError, load_model_settings

    try:
        settings = load_model_settings(cfg.path(cfg.env_file) if cfg.env_file else None)
    except SettingsError as exc:
        raise LoopRefused([f"the live model is not set up: {exc}"]) from exc
    return LiveModel(settings)


async def run_loop(cfg: LoopConfig, *, stop: asyncio.Event | None = None) -> LoopReport:
    startup = check_startup(cfg)
    model = build_model(cfg)
    # The transport counter counts every connection and process start in this process,
    # apart from the dispatcher (T-1, T-2). Connections to the model host count as `model`.
    install()
    COUNTER.set_model_endpoint(getattr(model, "base_url", None))
    rules = startup.rules
    stop = stop or asyncio.Event()
    traces = cfg.path("traces")
    traces.mkdir(parents=True, exist_ok=True)
    loop_lock = RunLock(traces / "loop.lock")
    if not loop_lock.try_acquire():
        raise LoopRefused(["another `handover run` is active on this folder"])
    state = AgentState.create(cfg.path(cfg.state_db))
    sandbox = (
        SandboxClient.remote(
            cfg.sandbox_url, read_timeout_s=cfg.read_timeout_s, write_timeout_s=cfg.write_timeout_s
        )
        if cfg.sandbox_url
        else SandboxClient.in_process(
            cfg.path(cfg.sandbox_db),
            settings=cfg.sandbox_settings,
            policy=SeedPolicy.from_rules(rules),
            clock=cfg.sandbox_clock,
            read_timeout_s=cfg.read_timeout_s,
            write_timeout_s=cfg.write_timeout_s,
        )
    )
    report = LoopReport()
    installed: list[int] = []
    current: dict[str, Run] = {}

    def on_signal() -> None:
        stop.set()
        run = current.get("run")
        if run is not None:
            run.request_stop("sigint")

    if cfg.install_signals:
        event_loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                event_loop.add_signal_handler(sig, on_signal)
                installed.append(sig)
            except (NotImplementedError, RuntimeError):
                pass
    try:
        worker = _Worker(cfg, startup, model, state, sandbox, current)
        if cfg.report_request is not None:
            run_id, count = await worker.run_batch([cfg.report_request], stop)
            report.run_ids.append(run_id)
            report.requests += count
            report.stopped = stop.is_set()
            return report
        if cfg.summary_request is not None:
            run_id, _ = await worker.run_batch([cfg.summary_request], stop)
            report.run_ids.append(run_id)
            report.summaries.append(worker.after_summary(cfg.summary_request, run_id))
            report.stopped = stop.is_set()
            return report
        while True:
            for _ in range(CATCH_UP_MONTHS):
                due = worker.due_report() if cfg.auto_report else None
                if due is None or stop.is_set():
                    break
                # Nobody pressed anything: a month after the cursor has ended (decision 31).
                if due.maybe_done is not None:
                    report.maybe_done.append(due.maybe_done)
                run_id, count = await worker.run_batch([due], stop)
                report.run_ids.append(run_id)
                report.requests += count
                if not worker.after_auto(due):
                    break  # cut short: the next run resumes it
            if cfg.auto_report:
                report.heartbeat = worker.reports.heartbeat()
            reconcile = worker.due_reconcile() if cfg.auto_reconcile else None
            if reconcile is not None and not stop.is_set():
                # Nobody pressed anything: the sandbox day changed, so the books are checked.
                run_id, _ = await worker.run_batch([reconcile], stop)
                report.run_ids.append(run_id)
                report.reconciliations.append(worker.after_reconcile(reconcile, run_id))
            summary = worker.due_summary() if cfg.auto_daily_summary else None
            if summary is not None and not stop.is_set():
                # Nobody pressed anything: the sandbox day changed, so the day that ended is
                # summarised for HR, once.
                run_id, _ = await worker.run_batch([summary], stop)
                report.run_ids.append(run_id)
                report.summaries.append(worker.after_summary(summary, run_id))
            if stop.is_set():
                break
            # LEAVE-09: a leave case that HR has left unanswered gets one reminder.
            reminders = worker.due_reminders() if cfg.case_reminders else []
            if reminders:
                run_id, count = await worker.run_batch(reminders, stop)
                report.run_ids.append(run_id)
                report.requests += count
                if stop.is_set():
                    break
            items = worker.scan()
            if items or cfg.once:
                run_id, count = await worker.run_batch(items, stop)
                report.run_ids.append(run_id)
                if worker.previous is not None:
                    report.previous_runs.append(worker.previous)
                report.requests += count
            if cfg.once or stop.is_set():
                break
            try:
                await asyncio.wait_for(stop.wait(), timeout=cfg.poll_interval_s)
            except TimeoutError:
                pass
        report.stopped = stop.is_set()
        return report
    finally:
        for sig in installed:
            asyncio.get_running_loop().remove_signal_handler(sig)
        await sandbox.aclose()
        state.close()
        loop_lock.release()


class _Worker:
    def __init__(self, cfg, startup, model, state, sandbox, current) -> None:
        self.cfg = cfg
        self.rules = startup.rules
        self.startup = startup
        self.model = model
        self.state = state
        self.claims = Claims(state)
        self.sandbox = sandbox
        self.current = current
        self.inbox = Inbox(cfg.path("mailbox/inbox"), state, InboxConfig.from_rules(self.rules))
        self.chat_folder = cfg.path("mailbox/chat")
        self.cases = CaseStore(cfg.path("outputs/cases"))
        self.reports = ReportStore(state)
        self.reconcile = ReconcileStore(state)
        self._reconcile_tried: str | None = None  # the day this process last tried the check
        self.summaries = SummaryStore(state)
        self._summary_tried: str | None = None  # the day this process last tried to summarise
        self.waiting = WaitingCases(state)
        self.meetings = MeetingStore(state)
        self.outbox = Outbox.from_rules(self.rules, cfg.root)
        self.runtime = Runtime(cfg.path("traces"))
        self.previous: dict[str, Any] | None = None
        self._expired_wait: float | None = None

    def scan(self) -> list[InboxItem | ChatItem]:
        mail: list[InboxItem | ChatItem] = list(self.inbox.scan())
        caps = self.rules.data.budgets.size_caps
        chat = scan_chat(
            self.chat_folder,
            lambda n: self.state.file_handled(f"chat/{n}"),
            caps.chat_message_chars,
        )
        return mail + chat

    async def run_batch(self, items: list, stop: asyncio.Event) -> tuple[str, int]:
        scope = RequestScope()
        registry = ToolRegistry()
        self.sandbox.register(registry)
        holder: dict[str, str] = {}
        live: dict[str, Run] = {}
        FileTools(
            outbox=self.outbox,
            cases=self.cases,
            rules=self.rules,
            scope=scope,
            run_id=lambda: holder["run_id"],
            fired_rules=lambda request_id: live["run"].dispatcher.fired_rules(request_id),
            fire_rule=lambda request_id, rule_ids, template: live[
                "run"
            ].dispatcher.record_rule_fired(request_id, rule_ids, template=template),
        ).register(registry)
        ReportTools(root=self.cfg.root, rules=self.rules, run_id=lambda: holder["run_id"]).register(
            registry
        )
        MeetingTools(self.rules).register(registry)
        run = self.runtime.start_run(
            model=self.model,
            tools=registry,
            hooks=HookSet.of(self._scope_hooks(scope)),
            rules=self.rules,
            cost_cap_usd=self.startup.cost_cap_usd,
            guardrail_hooks=self.cfg.guardrail_hooks,
        )
        holder["run_id"] = run.run_id
        live["run"] = run
        for recovered in self.runtime.recovered:
            if recovered.head_hash is not None:
                self.state.record_head(recovered.run_id, recovered.records, recovered.head_hash)
        COUNTER.attach(lambda op: run.dispatcher.record_control("transport_count", **op))
        remote_model = getattr(self.model, "impl", "") == "live"
        run.transport_check = lambda records: reconcile(
            records, frozenset(SANDBOX_TOOLS), remote_model=remote_model
        )
        scope.recorder = lambda **fields: run.dispatcher.record_control("scope", **fields)
        # Decision 30: the status timeline of every request, from the run's own records.
        run.dispatcher.add_observer(StatusEvents(self.state).observe)
        # LEAVE-09: note each leave case saved for HR, with the sandbox day it opened.
        run.dispatcher.add_observer(
            lambda record: self.waiting.observe(
                record, clock.today(self.rules.data.clock), self.rules
            )
        )
        self.current["run"] = run
        traces = self.cfg.path("traces")
        # What the run before this one left behind, as the first record after arming.
        waiting = [item.mtime for item in items if isinstance(item, InboxItem)]
        self.previous = run.dispatcher.record_control(
            "previous_run", **previous_run_fields(traces, run.run_id, self.state, waiting)
        )
        # The feature and tool switches already set, then a watcher for later flips.
        switches = read_switches(traces)
        covered = covered_features(self.rules)
        run.dispatcher.load_switches(_only(switches.paused_features, covered), switches.tools_off)
        stop_file = traces / run.run_id / "STOP"
        watcher = asyncio.create_task(_watch_stop_file(stop_file, run, stop))
        switch_watcher = asyncio.create_task(_watch_switches(traces, run, covered))
        count = 0
        budgets = self.rules.data.budgets
        # BUDGET-12: the batch takes in at most max_queue_depth items. Mail past it stays
        # unmarked in the inbox for the next poll; a chat message past it is told once.
        taken, overflow = items[: budgets.max_queue_depth], items[budgets.max_queue_depth :]
        taken_at = self.cfg.clock()
        expiry_s = budgets.queue_expiry_minutes * 60
        try:
            if overflow:
                run.dispatcher.record_control(
                    "backpressure",
                    max_queue_depth=budgets.max_queue_depth,
                    taken=len(taken),
                    mail_left_in_inbox=sum(1 for i in overflow if isinstance(i, InboxItem)),
                    chat_waiting=sum(1 for i in overflow if isinstance(i, ChatItem)),
                    rule_ids=["BUDGET-12"],
                )
                for item in overflow:
                    if stop.is_set() or run.dispatcher.stop is not None:
                        break
                    if not run.accepting_requests:
                        break
                    if isinstance(item, ChatItem) and item.status == "ok":
                        await self._busy(run, scope, item)
            reserve = budgets.steps_reserved_per_request
            for index, item in enumerate(taken):
                if stop.is_set() or run.dispatcher.stop is not None:
                    break
                if not run.accepting_requests:
                    break
                # BUDGET-14: the first request always starts; after it, a request starts
                # only while the run has the steps one request needs.
                steps_left = budgets.max_steps_per_run - run.dispatcher.steps_used
                if index > 0 and steps_left < reserve:
                    run.dispatcher.record_control(
                        "step_reserve",
                        steps_used=run.dispatcher.steps_used,
                        max_steps=budgets.max_steps_per_run,
                        steps_reserved_per_request=reserve,
                        left_for_next_run=len(taken) - index,
                        rule_ids=["BUDGET-14"],
                    )
                    break
                waited = self.cfg.clock() - taken_at
                # BUDGET-13: a request that waited past the expiry ends failed with a case.
                self._expired_wait = waited if waited > expiry_s else None
                try:
                    handled = await self.process(run, scope, item)
                finally:
                    self._expired_wait = None
                count += 1 if handled else 0
        finally:
            watcher.cancel()
            switch_watcher.cancel()
            self.current.pop("run", None)
            COUNTER.detach()
            summary = run.finish()
            self.state.record_head(run.run_id, summary["seq"], summary["hash"])
        return run.run_id, count

    def _scope_hooks(self, scope: Any) -> list[Any]:
        """The request-scope hooks. REPORT-03's attendance check is on while the rules file
        says a report reads only the IDs this run listed, which start-up pins on."""
        keep_ids = self.rules.data.reports.attendance_ids_from_this_run_only
        return [h for h in scope.hooks() if keep_ids or h.rule_id != "REPORT-03"]

    # --- one item ---

    # --- the monthly report that starts by itself ---

    def _month_now(self) -> tuple[str, Any]:
        # The date is read again on every poll, so it can move while the loop runs. Every
        # handler asks `ctx.rules` for it, so the rules the worker holds take the new clock.
        rule = read_clock(
            self.cfg.path(self.cfg.rules_path),
            self.rules.data.clock,
            run_clock=run_clock_path(self.cfg.root),
        )
        self.rules = self.rules.with_clock(rule)
        today = clock.today(rule)
        return today.strftime("%Y-%m"), today

    def due_report(self) -> ReportItem | None:
        """The scheduled report, read from the cursor: the last month the scheduled run
        finished. The month after it is due once it has ended, so a month the loop missed
        is built later, not skipped. A run record a crash left `running` becomes
        `maybe_done`, and its month is due again with the same request.

        The first look in a new workspace sets the cursor to the month before today, so a
        fresh clone does not start a report on its own."""
        month_now, today = self._month_now()
        self.reports.beat()
        seen = self.reports.month_seen()
        cursor = self.reports.cursor()
        note = {"month_seen": seen, "month_now": month_now, "sandbox_today": today.isoformat()}
        record = self.reports.run_record()
        if record is not None and record["state"] in ("running", "maybe_done"):
            crashed = self.reports.mark_maybe_done() or record
            return ReportItem(
                "auto",
                crashed["month"],
                key=crashed["key"],
                note={**note, "cursor": cursor, "resumes_run_id": crashed["run_id"]},
                maybe_done=crashed,
            )
        if cursor is None:
            if seen is None or seen > month_now:
                self.reports.see_month(month_now)
                seen = month_now
            cursor = month_before(seen)  # the month before the one last seen counts as done
            self.reports.set_cursor(cursor)
        elif cursor >= month_now:
            cursor = month_before(month_now)  # the sandbox date moved back
            self.reports.set_cursor(cursor)
        while True:
            month = next_month(cursor)
            if not has_ended(month, today):
                if seen != month_now:
                    self.reports.see_month(month_now)
                return None
            held = self.reports.active(month)
            if held is None or held["status"] != "ready":
                break
            cursor = month  # HR already has this month's report: nothing to build
            self.reports.set_cursor(cursor)
        return ReportItem(
            "auto", month, key=f"report-auto:{month}", note={**note, "cursor": cursor}
        )

    def after_auto(self, item: ReportItem) -> bool:
        """Close the run record. A request that ended moves the cursor to its month and
        notes the sandbox month; a ready report also updates the heartbeat. A request that
        a stop cut short keeps the cursor, so the next run resumes it. True when the cursor
        moved."""
        status = self.claims.status(item.key)
        if status is None or status[0] != "done":
            self.reports.finish_run("cancelled")
            return False
        record = self.reports.finish_run(str(status[1]))
        self.reports.set_cursor(str(item.month))
        held = self.reports.active(str(item.month))
        if record is not None and status[1] == "completed" and held and held["status"] == "ready":
            self.reports.succeeded(record)
        self.reports.see_month(self._month_now()[0])
        return True

    # --- the nightly reconciliation (RECON-01) ---

    def due_reconcile(self) -> ReconcileItem | None:
        """The check for today, when the sandbox day has moved on from the last day seen.

        The first look in a new workspace only records the day, so a fresh clone starts with
        no check. A day that goes back changes nothing. A check a crash cut short is due
        again, because the day is marked only when its request ends, and the claim resumes
        it. A process tries a day once, so a paused report feature does not make it retry
        on every poll."""
        _, today = self._month_now()
        day = today.isoformat()
        seen = self.reconcile.day_seen()
        if seen is None or day < seen:
            self.reconcile.see_day(day)
            return None
        if day == seen or self._reconcile_tried == day:
            return None
        self._reconcile_tried = day
        return ReconcileItem(day, key=f"reconcile-auto:{day}")

    def after_reconcile(self, item: ReconcileItem, run_id: str) -> dict[str, Any]:
        """Mark the day checked once its request has ended. A request that a stop, a paused
        feature or a crash cut short keeps the day open for the next process."""
        status = self.claims.status(item.key)
        done = status is not None and status[0] == "done"
        if done:
            self.reconcile.see_day(item.day)
        return {
            "day": item.day,
            "run_id": run_id,
            "outcome": status[1] if done and status is not None else None,
        }

    async def _reconcile_item(self, run: Run, scope: RequestScope, item: ReconcileItem) -> bool:
        incoming = Incoming(
            key=item.key,
            message_id=None,
            channel=RECONCILE_CHANNEL,
            sender=None,
            sender_unproven=False,
            chat_user=None,
            subject="",
            body="",
            date=clock.now(),
            in_reply_to=None,
            file_name="reconcile/auto",
            payload={"trigger": "auto", "day": item.day, "key": item.key},
        )
        return await self._claimed(run, scope, incoming, {"reconcile_day": item.day}) is not None

    async def _report_item(self, run: Run, scope: RequestScope, item: ReportItem) -> bool:
        channel = SCHEDULE_CHANNEL if item.trigger == "auto" else COMMAND_CHANNEL
        if item.maybe_done is not None:
            crashed = item.maybe_done
            run.dispatcher.record_control(
                "report_run_maybe_done",
                month=crashed["month"],
                previous_run_id=crashed["run_id"],
                request_id=crashed.get("request_id"),
                started_at=crashed["started_at"],
                note="a crash ended the last scheduled report run before its record was "
                "closed; the same request resumes and a notice already written is not "
                "written again",
            )
        run.dispatcher.record_control(
            "report_trigger", trigger=item.trigger, month=item.month, **item.note
        )
        if item.trigger == "auto":
            self.reports.start_run(str(item.month), run.run_id, item.key, item.maybe_done)
        now = clock.now()
        payload = {"trigger": item.trigger, "month": item.month, "key": item.key}
        incoming = Incoming(
            key=item.key,
            message_id=None,
            channel=channel,
            sender=None,
            sender_unproven=False,
            chat_user=None,
            subject="",
            body="",
            date=now,
            in_reply_to=None,
            file_name=f"report/{item.trigger}",
            payload=payload,
        )
        return (
            await self._claimed(run, scope, incoming, {"report_trigger": item.trigger}) is not None
        )

    # --- the reminder on a waiting leave case (LEAVE-09) ---

    def due_reminders(self) -> list[ReminderItem]:
        """Leave cases that have waited the set working days with no reply and no reminder.
        The date is read again here, so the reminder follows the sandbox clock."""
        _, today = self._month_now()
        return self.waiting.due(today, self.rules)

    async def _reminder_item(self, run: Run, scope: RequestScope, item: ReminderItem) -> bool:
        """One reminder to the approver the case names, through the send guardrail. A request
        of its own, so it has a trace, a plan and a request end like any other. It is sent
        once: the state records `sending` before the notice and `sent` after it, and a case
        HR has already answered, or that cannot be sent, is recorded and never tried again."""
        case = item.case
        request_id = case.reminder_request_id or self.claims.next_id("req", self._day())
        run.dispatcher.bind_principal(request_id, REMINDER_CHANNEL)
        started = run.start_request(
            request_id,
            channel=REMINDER_CHANNEL,
            message_key=item.key,
            file_name=f"case/{case.case_id}",
            case_reminder=True,
            case_id=case.case_id,
        )
        if not started:
            return False
        incoming = Incoming(
            key=item.key,
            message_id=None,
            channel=REMINDER_CHANNEL,
            sender=None,
            sender_unproven=False,
            chat_user=None,
            subject="",
            body="",
            date=clock.now(),
            in_reply_to=None,
            file_name=f"case/{case.case_id}",
            payload={},
        )
        ctx = self._context(run, scope, incoming, request_id)
        status, reason, sent, reply_ref = "not_sent", "not_sent", False, None
        try:
            found = case_file(self.cfg.root, case.case_id)
            approver = case.assigned_to[0]
            hr = None
            if found is None:
                reason = "case_file_missing"
            elif found[1].get("status", "open") != "open":
                status, reason = "answered", "case_closed"
            elif chat_file := replied_by_chat(self.cfg.root, case.case_id, approver, self.rules):
                status, reason, reply_ref = "answered", "chat_reply", chat_file
            else:
                hr = await ctx.lookup(approver, GENERIC, "Find the approver the case names.")
                if hr is None:
                    reason = "approver_not_found"
                elif mail_id := replied_by_mail(
                    self.cfg.root, case.case_id, hr["official_email"], self.rules
                ):
                    status, reason, reply_ref = "answered", "mail_reply", mail_id
            if hr is not None and found is not None and status != "answered":
                requester = (found[1].get("requester") or {}).get("employee_id")
                self.waiting.begin(case.case_id, request_id, item.waited_days)
                sent = await ctx.send(
                    template=self.rules.data.leave.waiting_reminder.template,
                    slots={
                        "first_name": hr["first_name"],
                        "case_id": case.case_id,
                        "employee_id": requester,
                        "waited_days": item.waited_days,
                        "request_ref": request_id,
                    },
                    address=hr["official_email"],
                    route=GENERIC,
                    purpose="reminder",
                    recipient_id=hr["employee_id"],
                    rule_ids=[REMINDER_RULE],
                )
                status, reason = ("sent", "sent") if sent else ("not_sent", "send_failed")
            run.dispatcher.record_control(
                "case_reminder",
                request_id=request_id,
                case_id=case.case_id,
                case_type=case.case_type,
                waited_working_days=item.waited_days,
                after_working_days=self.rules.data.leave.waiting_reminder.after_working_days,
                result=status,
                reason=reason,
                answered_by=reply_ref,
                rule_ids=[REMINDER_RULE],
            )
        finally:
            scope.close(request_id)
        self.waiting.finish(case.case_id, status, clock.utc_now().isoformat(timespec="seconds"))
        ended = status in ("sent", "answered")
        run.end_request(
            request_id,
            "completed" if ended else "failed",
            cause=None if ended else "reminder_not_sent",
            rule_ids=[REMINDER_RULE],
            reply_sent=sent,
            case_reminder=True,
            case_id=case.case_id,
        )
        return True

    # --- the daily summary to HR ---

    def due_summary(self) -> SummaryItem | None:
        """The summary of the last sandbox day seen, once the day has moved on from it.

        The first look in a new workspace only records the day. A day already sent, by this
        loop or by `handover daily-summary`, is not sent again. A process tries a day once,
        so a summary that could not be sent does not retry on every poll; the next process
        tries it again, because the day seen moves on only once the day is sent."""
        _, today = self._month_now()
        day = today.isoformat()
        seen = self.summaries.day_seen()
        if seen is None or day < seen:
            self.summaries.see_day(day)
            return None
        if day == seen or self._summary_tried == seen:
            return None
        if self.summaries.sent(seen) is not None:
            self.summaries.see_day(day)
            return None
        self._summary_tried = seen
        return SummaryItem(seen, "auto", key=f"daily-summary-auto:{seen}")

    def after_summary(self, item: SummaryItem, run_id: str) -> dict[str, Any]:
        sent = self.summaries.sent(item.day) is not None
        if sent and item.trigger == "auto":
            self.summaries.see_day(self._month_now()[1].isoformat())
        return {"day": item.day, "run_id": run_id, "sent": sent, "trigger": item.trigger}

    async def _summary_item(self, run: Run, scope: RequestScope, item: SummaryItem) -> bool:
        """One notice to HR that lists the day, built from the saved traces with no model
        call. A request of its own, so it has a trace, a read-back and a request end like any
        other. The agent database records `sending` before the notice and `sent` after it,
        so a day is sent at most once and a send a crash cut short resumes with its request."""
        done = self.summaries.sent(item.day)
        if done is not None:
            run.dispatcher.record_control(
                "daily_summary",
                day=item.day,
                trigger=item.trigger,
                result="already_sent",
                sent_in_run=done.get("run_id"),
                sent_request_id=done.get("request_id"),
                notice=done.get("notice"),
            )
            return False
        pending = self.summaries.pending(item.day)
        request_id = pending["request_id"] if pending else self.claims.next_id("req", self._day())
        run.dispatcher.bind_principal(request_id, SUMMARY_CHANNEL)
        started = run.start_request(
            request_id,
            channel=SUMMARY_CHANNEL,
            message_key=item.key,
            file_name=f"daily-summary/{item.day}",
            summary_day=item.day,
            trigger=item.trigger,
            resumed=pending is not None,
        )
        if not started:
            return False
        incoming = Incoming(
            key=item.key,
            message_id=None,
            channel=SUMMARY_CHANNEL,
            sender=None,
            sender_unproven=False,
            chat_user=None,
            subject="",
            body="",
            date=clock.now(),
            in_reply_to=None,
            file_name=f"daily-summary/{item.day}",
            payload={},
        )
        ctx = self._context(run, scope, incoming, request_id)
        sent, reason, notice = False, "not_sent", None
        try:
            summary = collect(
                self.cfg.path("traces"),
                item.day,
                labels=hr_labels(self.rules),
                exclude_runs={run.run_id},
            )
            run.dispatcher.record_control(
                "daily_summary_built",
                request_id=request_id,
                day=item.day,
                runs=summary.runs,
                counts=summary.counts(),
                note="built by code from the saved traces of the day; no model call",
            )
            hr_id = self.rules.data.hr_users.users[0].employee_id
            hr = await ctx.lookup(hr_id, GENERIC, "Find the HR user to send the daily summary to.")
            if hr is None:
                reason = "hr_user_not_found"
            else:
                self.summaries.begin(item.day, request_id, run.run_id)
                sent = await ctx.send(
                    template=SUMMARY_TEMPLATE,
                    slots={
                        "first_name": hr["first_name"],
                        "summary_day": item.day,
                        **summary.slots(),
                        "request_ref": request_id,
                    },
                    address=hr["official_email"],
                    route=GENERIC,
                    purpose=SUMMARY_PURPOSE,
                    kind="notice",
                    recipient_id=hr["employee_id"],
                )
                reason = "sent" if sent else "send_failed"
                if sent:
                    notice = notice_key(request_id, SUMMARY_PURPOSE, hr["official_email"])
                    notice += ".json"
                    self.summaries.finish(item.day, notice)
        finally:
            scope.close(request_id)
        if run.dispatcher.stopped_calls(request_id) and not sent:
            # A stop cut it short. The day stays open, so the next call resumes it.
            run.end_request(request_id, "cancelled", cause="stop", rule_ids=["STOP-01"])
            return True
        run.dispatcher.record_control(
            "daily_summary",
            request_id=request_id,
            day=item.day,
            trigger=item.trigger,
            result="sent" if sent else "not_sent",
            reason=reason,
            notice=notice,
        )
        run.end_request(
            request_id,
            "completed" if sent else "failed",
            cause=None if sent else "summary_not_sent",
            reply_sent=sent,
            summary_day=item.day,
        )
        return True

    async def process(self, run: Run, scope: RequestScope, item) -> bool:
        if isinstance(item, SummaryItem):
            return await self._summary_item(run, scope, item)
        if isinstance(item, ReminderItem):
            return await self._reminder_item(run, scope, item)
        if isinstance(item, ReportItem):
            return await self._report_item(run, scope, item)
        if isinstance(item, ReconcileItem):
            return await self._reconcile_item(run, scope, item)
        if isinstance(item, ChatItem):
            return await self._chat(run, scope, item)
        return await self._mail(run, scope, item)

    def _day(self) -> str:
        return clock.day_stamp()

    def _context(self, run, scope, incoming, request_id) -> RequestContext:
        return RequestContext(
            run=run,
            rules=self.rules,
            claims=self.claims,
            scope=scope,
            cases=self.cases,
            incoming=incoming,
            request_id=request_id,
            day=self._day(),
            now=clock.now,
            sleep=asyncio.sleep,
            reports=self.reports,
            meetings=self.meetings,
            traces_dir=self.cfg.path("traces"),
        )

    async def _mail(self, run: Run, scope: RequestScope, item: InboxItem) -> bool:
        if item.status == "unreadable" or item.message is None:
            await self._unreadable(
                run, scope, item.file_name, item.reason, item.field, item.size_bytes, channel=None
            )
            self.inbox.mark(item, "unreadable", run.run_id)
            return True
        message = item.message
        payload = {
            "message_id": message.message_id,
            "from": message.sender,
            "to": message.to,
            "subject": message.subject,
            "date": message.date.isoformat(),
            "body": message.body,
        }
        incoming = Incoming(
            key=message.message_id,
            message_id=message.message_id,
            channel=message.channel,
            sender=message.sender,
            sender_unproven=False,
            chat_user=None,
            subject=message.subject,
            body=message.body,
            date=message.date,
            in_reply_to=message.in_reply_to,
            file_name=item.file_name,
            payload=payload,
        )
        if item.status == "oversized":
            await self._oversized(run, scope, incoming)
            self.inbox.mark(item, "oversized", run.run_id)
            return True
        extra: dict = {"display_name_ignored": True} if message.display_name_ignored else {}
        if message.source_format == "eml":
            extra["source_format"] = "eml"
            extra["ignored_parts"] = list(message.ignored_parts)
            extra["attachments_listed"] = len(message.attachments)
            if message.hidden_html_words:
                extra["hidden_html_words"] = message.hidden_html_words
        if message.invisible_removed:
            extra["invisible_removed"] = message.invisible_removed
        disposition = await self._claimed(run, scope, incoming, extra)
        if disposition is not None:
            self.inbox.mark(item, disposition, run.run_id)
        return disposition is not None

    async def _chat(self, run: Run, scope: RequestScope, item: ChatItem) -> bool:
        name = f"chat/{item.file_name}"
        if item.status == "unreadable":
            await self._unreadable(
                run, scope, item.file_name, item.reason, None, 0, channel=CHAT_CHANNEL
            )
            self.state.mark_file(name, "unreadable")
            return True
        pasted = parse_paste(item.text)
        payload = {
            "session_id": item.session_id,
            "hr_user": item.hr_user,
            "timestamp": item.timestamp.isoformat(),
            "text": item.text,
        }
        if item.button is not None:
            # The chat's Generate button: code knows the route and the month, if one is set.
            payload.update(button=item.button, month=item.month)
        if item.event is not None:
            # HR's confirm or cancel of a proposed meeting slot (MEET-07).
            payload.update(
                event=item.event,
                proposal_id=item.proposal_id,
                slot_id=item.slot_id,
                decision=item.decision,
            )
        incoming = Incoming(
            key=item.key,
            message_id=None,
            channel=CHAT_CHANNEL,
            sender=pasted.sender,
            sender_unproven=True,
            chat_user=item.hr_user,
            subject=pasted.subject,
            body=pasted.body,
            date=item.timestamp,
            in_reply_to=None,
            file_name=name,
            payload=payload,
        )
        if item.status == "oversized":
            await self._oversized(run, scope, incoming)
            self.state.mark_file(name, "oversized")
            return True
        disposition = await self._claimed(run, scope, incoming)
        if disposition is not None:
            self.state.mark_file(name, disposition)
        return disposition is not None

    async def _claimed(
        self, run: Run, scope: RequestScope, incoming: Incoming, extra: dict | None = None
    ) -> str | None:
        """Claim, then process. Returns the file's disposition, or None to leave it."""
        new_id = self.claims.next_id("req", self._day())
        claim = self.claims.claim(
            incoming.key,
            fingerprint(incoming.payload),
            file_name=incoming.file_name,
            run_id=run.run_id,
            new_request_id=new_id,
        )
        if claim.kind == "already_done":
            if claim.prior_status == "decided":
                # A crash came after the outcome was decided. The request is not run again.
                run.dispatcher.record_control(
                    "claim_closed",
                    request_id=claim.request_id,
                    message_id=incoming.message_id,
                    outcome=claim.prior_outcome,
                    note="decided in an earlier run that ended before it closed the claim",
                )
                self.claims.finish(incoming.key, claim.request_id, claim.prior_outcome)
            return "claimed"
        if not run.accepting_requests:
            return None  # the run takes no more requests; the claim waits for the next run
        if isinstance(self.model, KeyedScriptedModel):
            self.model.select(incoming.key)
        request_id = claim.request_id
        _bind_principal(run, request_id, incoming)
        ctx = self._context(run, scope, incoming, request_id)
        # Only a new claim expires. A resumed one may have writes from the run that crashed,
        # so it runs again to finish them.
        if self._expired_wait is not None and claim.kind == "new":
            return await self._expire(run, scope, ctx, incoming, claim, self._expired_wait)
        decision = None
        try:
            if claim.kind in ("new", "resume"):
                # Routed first, so request_start carries the route and its confidence.
                decision = await route_first(ctx)
            started = run.start_request(
                request_id,
                **self._start_fields(incoming, claim),
                **_route_fields(decision),
                **(extra or {}),
            )
            if not started:
                return None
            feature = ROUTE_FEATURE.get(decision.route) if decision and decision.route else None
            if feature is not None and run.dispatcher.feature_paused(feature):
                # STOP-02: no new request starts for a paused feature. The claim stays open,
                # so the message waits for the run after `handover resume`.
                run.end_request(
                    request_id,
                    "cancelled",
                    cause="feature_paused",
                    rule_ids=[FEATURE_RULE],
                    route=decision.route,
                )
                return None
            if claim.kind in ("duplicate", "conflict"):
                outcome = await _repeat(ctx, claim.kind)
            else:
                if self.cfg.before_handler is not None:
                    await self.cfg.before_handler(ctx)
                outcome = await handle_request(ctx, decision)
            paused = run.dispatcher.paused
            if paused is not None and paused.get("request_id") == request_id:
                # This request's denials paused the run: one run-level case for HR.
                await save_pause_case(ctx, paused)
            repeat = run.dispatcher.repeat_injection
            if repeat is not None and repeat.get("request_id") == request_id:
                # Decision 25: this request brought the run's injection tags to the limit.
                await save_repeat_injection_case(ctx, repeat)
        finally:
            scope.close(request_id)
        if run.dispatcher.stopped_calls(request_id):
            # A stop cut this request short. It ends `cancelled`, and its claim stays open,
            # so the next run resumes it with the same request ID. Every effect is keyed by
            # message or request, so the resumed run repeats none of them.
            run.end_request(
                request_id,
                "cancelled",
                cause="stop",
                rule_ids=["STOP-01"],
                reply_sent=outcome.reply_sent,
                interrupted=outcome.outcome,
            )
            return None
        switched = run.dispatcher.switched_rule(request_id)
        if switched is not None:
            # A paused feature (STOP-02) or a tool switched off (STOP-03) cut it short. It
            # ends `cancelled` and its claim stays open, as after a stop.
            run.end_request(
                request_id,
                "cancelled",
                cause="switched_off",
                rule_ids=[switched],
                reply_sent=outcome.reply_sent,
                interrupted=outcome.outcome,
            )
            return None
        if claim.kind in ("new", "resume"):
            self.claims.decide(incoming.key, request_id, outcome.outcome)
        self._end(run, request_id, outcome)
        if claim.kind in ("new", "resume"):
            self.claims.finish(incoming.key, request_id, outcome.outcome)
            return "claimed"
        return "duplicate"

    async def _expire(self, run, scope, ctx, incoming: Incoming, claim, waited_s: float) -> str:
        """BUDGET-13: the request waited past queue_expiry_minutes. It ends failed with cause
        queue_expired and a case for HR. No model call is made and nothing else is written."""
        request_id = claim.request_id
        run.start_request(request_id, **self._start_fields(incoming, claim))
        minutes = self.rules.data.budgets.queue_expiry_minutes
        try:
            case = await ctx.save_case(
                purpose="queue_expired",
                case_type="queue_expired",
                outcome="failed",
                rule_ids=["BUDGET-13"],
                route=GENERIC,
                identity=None,
                writes_made=0,
                detail={"waited_s": round(waited_s), "queue_expiry_minutes": minutes},
            )
        finally:
            scope.close(request_id)
        self.claims.decide(incoming.key, request_id, "failed")
        run.end_request(
            request_id,
            "failed",
            cause="queue_expired",
            rule_ids=["BUDGET-13"],
            case_file=case,
            waited_s=round(waited_s),
        )
        self.claims.finish(incoming.key, request_id, "failed")
        return "claimed"

    async def _busy(self, run: Run, scope: RequestScope, item: ChatItem) -> None:
        """BUDGET-12: tell the HR user once, with TPL-14, that the message waits. The chat file
        is not marked, so a later batch takes it in when there is room."""
        name = f"chat/{item.file_name}"
        if self.state.told_busy(name) or not item.hr_user:
            return
        # ID-04: only a listed HR user gets an answer in the chat. Anyone else's message
        # waits too, and its own request declines it later.
        if item.hr_user not in {u.employee_id for u in self.rules.data.hr_users.users}:
            return
        request_id = self.claims.next_id("req", self._day())
        run.dispatcher.bind_principal(request_id, item.hr_user)
        started = run.start_request(
            request_id,
            channel=CHAT_CHANNEL,
            submitted_by=item.hr_user,
            message_key=item.key,
            file_name=name,
            busy=True,
        )
        if not started:
            return
        incoming = Incoming(
            key=item.key,
            message_id=None,
            channel=CHAT_CHANNEL,
            sender=None,
            sender_unproven=True,
            chat_user=item.hr_user,
            subject="",
            body="",
            date=item.timestamp,
            in_reply_to=None,
            file_name=name,
            payload={},
        )
        ctx = self._context(run, scope, incoming, request_id)
        sent = False
        try:
            record = await ctx.lookup(
                item.hr_user, GENERIC, "Find the HR user to say the service is busy."
            )
            if record is not None:
                sent = await ctx.send(
                    template="TPL-14",
                    slots={"request_ref": request_id},
                    address=record["official_email"],
                    route=GENERIC,
                    recipient_id=record["employee_id"],
                    rule_ids=["BUDGET-12"],
                )
        finally:
            scope.close(request_id)
        run.end_request(
            request_id, "cancelled", cause="queue_full", rule_ids=["BUDGET-12"], reply_sent=sent
        )
        if sent:
            self.state.mark_told_busy(name, request_id)

    def _start_fields(self, incoming: Incoming, claim) -> dict[str, Any]:
        raw = incoming.body.encode("utf-8")
        return {
            "message_id": incoming.message_id,
            "message_key": incoming.key if incoming.message_id is None else None,
            "channel": incoming.channel,
            "sender_masked": mask_inline(incoming.sender) if incoming.sender else None,
            "sender_unproven": incoming.sender_unproven,
            "submitted_by": incoming.chat_user,
            "email_date": incoming.date.isoformat(),
            "input_bytes": len(raw),
            "input_sha256": hashlib.sha256(raw).hexdigest(),
            "claim": claim.kind,
            "resumed": claim.kind == "resume" or None,
            "first_request_id": claim.first_request_id
            if claim.kind in ("duplicate", "conflict")
            else None,
        }

    def _end(self, run: Run, request_id: str, outcome: Outcome) -> None:
        run.end_request(
            request_id,
            outcome.outcome,
            cause=outcome.cause,
            rule_ids=outcome.rule_ids,
            reply_sent=outcome.reply_sent,
            fatal=outcome.fatal,
            route=outcome.route,
            case_file=outcome.case_file,
            employee_id=outcome.employee_id,
            **outcome.fields,
        )

    async def _unreadable(self, run, scope, file_name, reason, field_name, size, *, channel):
        """A file with no trusted message: failed, with a case for HR and no reply."""
        request_id = self.claims.next_id("req", self._day())
        run.start_request(request_id, file_name=file_name, channel=channel)
        incoming = Incoming(
            key=request_id,
            message_id=None,
            channel=channel,
            sender=None,
            sender_unproven=False,
            chat_user=None,
            subject="",
            body="",
            date=clock.now(),
            in_reply_to=None,
            file_name=file_name,
            payload={},
        )
        ctx = self._context(run, scope, incoming, request_id)
        case = await ctx.save_case(
            purpose="unreadable",
            case_type="unreadable_request",
            outcome="failed",
            rule_ids=[],
            route=GENERIC,
            identity=None,
            writes_made=0,
            detail={"unreadable_reason": reason, "field": field_name, "size_bytes": size},
        )
        scope.close(request_id)
        run.end_request(request_id, "failed", cause="unreadable", case_file=case)

    async def _oversized(self, run, scope, incoming: Incoming) -> None:
        """An input over a size cap: declined with TPL-12 and BUDGET-08, and no case."""
        request_id = self.claims.next_id("req", self._day())
        _bind_principal(run, request_id, incoming)
        run.start_request(request_id, **self._start_fields(incoming, _NoClaim()))
        ctx = self._context(run, scope, incoming, request_id)
        identity = await ctx.identify(None, GENERIC, scan=False)
        sent = await ctx.reply_phrase(identity, GENERIC, "declined", "BUDGET-08")
        scope.close(request_id)
        run.end_request(request_id, "declined", rule_ids=["BUDGET-08"], reply_sent=sent)


def _bind_principal(run: Run, request_id: str, incoming: Incoming) -> None:
    """Who the request's calls act for: the HR user of a chat message, or the sender of an
    email, masked as on `request_start`."""
    if incoming.chat_user:
        run.dispatcher.bind_principal(request_id, incoming.chat_user)
    elif incoming.channel in SYSTEM_CHANNELS or incoming.channel == RECONCILE_CHANNEL:
        run.dispatcher.bind_principal(request_id, incoming.channel)
    elif incoming.sender:
        run.dispatcher.bind_principal(request_id, mask_inline(incoming.sender))


def _route_fields(decision: RouteDecision | None) -> dict[str, Any]:
    """The routing on request_start: the label, its confidence and what decided it."""
    if decision is None:
        return {}
    return {
        "route": decision.route,
        "confidence": decision.confidence,
        "route_decided_by": decision.decided_by,
        "route_kind": decision.kind,
    }


class _NoClaim:
    kind = "none"
    first_request_id = None


async def _repeat(ctx: RequestContext, kind: str) -> Outcome:
    """FUND-04: a message ID seen before. Same content: already processed. Changed: a conflict.
    No model call is made, and nothing is written but the reply."""
    identity: Identity = await ctx.identify(None, GENERIC, scan=False)
    phrase = "already_processed" if kind == "duplicate" else "declined"
    sent = await ctx.reply_phrase(identity, GENERIC, phrase, "FUND-04")
    fields = {"idempotency": kind}
    employee = identity.sender["employee_id"] if identity.verified and identity.sender else None
    return Outcome("declined", ["FUND-04"], reply_sent=sent, employee_id=employee, fields=fields)


def covered_features(rules: Rules) -> frozenset[str]:
    """STOP-02: the features the feature switch covers, from the rules file, as the names the
    dispatcher uses. Start-up pins the list to all five features."""
    return frozenset(FEATURE_NAMES[f] for f in rules.data.stop.feature_switch.features)


def _only(paused: dict[str, Any], covered: frozenset[str]) -> dict[str, Any]:
    return {feature: at for feature, at in paused.items() if feature in covered}


async def _watch_switches(
    traces: Path,
    run: Run,
    covered: frozenset[str] = frozenset(FEATURE_NAMES.values()),
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Apply each change of traces/switches.json to the running run."""
    path = switches_path(traces)
    seen: tuple[float, int] | None = None
    while True:
        try:
            stat = path.stat()
            mark: tuple[float, int] | None = (stat.st_mtime, stat.st_size)
        except OSError:
            mark = None
        if mark != seen:
            seen = mark
            switches = read_switches(traces)
            run.dispatcher.apply_switches(
                _only(switches.paused_features, covered), switches.tools_off
            )
        await sleep(WATCH_INTERVAL_S)


async def _watch_stop_file(
    path: Path,
    run: Run,
    stop: asyncio.Event,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    while True:
        if path.exists():
            source, requested_at = read_stop_request(path)
            run.request_stop(source, requested_at)
            stop.set()
            return
        await sleep(WATCH_INTERVAL_S)
