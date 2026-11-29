"""The `handover` command."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

import uvicorn

from handover import __version__
from handover.audit.replay import PREFIX, replay
from handover.audit.trace_show import show
from handover.dbfile import holds_something_else
from handover.env import DEFAULT_ENV_FILE
from handover.policy.rules import RulesError, load_rules
from handover.policy.startup import StartupError, load_startup
from handover.report.heartbeat import heartbeat_line
from handover.runtime.stopfile import RUN_ID
from handover.sandbox.schema import TABLES
from handover.sandbox.seed import SeedError, SeedPolicy, seed_database
from handover.sandbox.service import create_app
from handover.sandbox.settings import SettingsError, load_settings
from handover.state import AgentState, StateError
from handover.stop_command import stop_command

NOT_BUILT = "not built yet"
DEFAULT_RULES = Path("rules") / "rules.yaml"
DEFAULT_SANDBOX_DB = Path("data") / "hr_sandbox.db"
DEFAULT_STATE_DB = Path("data") / "agent_state.db"
DEFAULT_SANDBOX_SETTINGS = Path("config") / "sandbox.yaml"
DEFAULT_EXTRA_ROWS = str(Path("tests") / "fixtures" / "scenarios-extra")
DEFAULT_ROWS = Path("tests") / "fixtures" / "scenarios"
DEFAULT_TRACES = Path("traces")
LOOPBACK = "127.0.0.1"  # the sandbox service and the portal listen here and nowhere else
CONTAINER_ALL = "0.0.0.0"  # the portal inside a container only; see docker-compose.yml
DEFAULT_PORTAL_PORT = 8730
DEFAULT_ACT_AS = "E021"  # HR X


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="handover", description="Handover: an HR agent on synthetic data."
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    portal = sub.add_parser("serve", help=f"start the HR portal page and API on {LOOPBACK}")
    portal.add_argument("--port", type=int, default=DEFAULT_PORTAL_PORT, help="the port")
    portal.add_argument(
        "--host",
        default=LOOPBACK,
        choices=[LOOPBACK, CONTAINER_ALL],
        help=f"the address to listen on (default: {LOOPBACK}); {CONTAINER_ALL} is for a "
        "container only, whose port is published on the host's 127.0.0.1",
    )
    portal.add_argument(
        "--act-as",
        default=DEFAULT_ACT_AS,
        metavar="EMPLOYEE_ID",
        help="whose view the portal starts with: an HR user sees everyone, an employee only "
        "their own data; the page's Act as picker changes it (default: E021, HR X)",
    )
    portal.add_argument("--rules", default=str(DEFAULT_RULES), help="the rules file")
    portal.add_argument("--db", default=str(DEFAULT_SANDBOX_DB), help="the sandbox database")
    portal.add_argument("--state", default=str(DEFAULT_STATE_DB), help="the agent state database")
    tour = sub.add_parser("tour", help="run a named set of demo scenes through the real agent")
    tour.add_argument(
        "--set",
        required=True,
        dest="tour_set",
        metavar="NAME",
        help="the set in tour/sets/: submission, full, fund, leave, info, report or meeting",
    )
    tour.add_argument(
        "--hold-file",
        default=None,
        metavar="FILE",
        help="a scene-timing JSON file; each scene is held at least its clip length",
    )
    tour.add_argument(
        "--dry-run",
        action="store_true",
        help="run nothing and hold nothing; print every tour_scene record in order",
    )
    tour.add_argument(
        "--model",
        default="live",
        choices=["live", "stub"],
        help="the model for the agent loop (scripted-model rows always use stub)",
    )
    tour.add_argument(
        "--portal",
        default=f"http://{LOOPBACK}:{DEFAULT_PORTAL_PORT}",
        help="the portal the tour switches Act as on",
    )
    tour.add_argument("--no-reset", action="store_true", help="do not reset the sandbox first")
    run = sub.add_parser("run", help="process requests from the mailbox and chat")
    run.add_argument("--once", action="store_true", help="process what is there, then exit")
    run.add_argument(
        "--model",
        default="live",
        choices=["live", "stub"],
        help="live (needs the key in .env) or stub (scripted replies, no key)",
    )
    run.add_argument("--rules", default=str(DEFAULT_RULES), help="the rules file")
    run.add_argument("--env-file", default=str(DEFAULT_ENV_FILE), help="the env file")
    run.add_argument("--db", default=str(DEFAULT_SANDBOX_DB), help="the sandbox database")
    run.add_argument("--state", default=str(DEFAULT_STATE_DB), help="the agent state database")
    run.add_argument(
        "--settings", default=None, help="sandbox latency and faults (default: config/sandbox.yaml)"
    )
    run.add_argument(
        "--sandbox-url",
        default=None,
        help="a served sandbox, such as http://127.0.0.1:8731 (default: in process)",
    )
    run.add_argument("--poll-interval", type=float, default=2.0, help="seconds between polls")
    report = sub.add_parser(
        "report", help="build the monthly leave report now (no model needed; trigger: command)"
    )
    report.add_argument(
        "--month",
        type=_month_arg,
        default=None,
        help="the month, YYYY-MM (default: the previous full month, REPORT-01)",
    )
    report.add_argument("--rules", default=str(DEFAULT_RULES), help="the rules file")
    report.add_argument("--env-file", default=str(DEFAULT_ENV_FILE), help="the env file")
    report.add_argument("--db", default=str(DEFAULT_SANDBOX_DB), help="the sandbox database")
    report.add_argument("--state", default=str(DEFAULT_STATE_DB), help="the agent state database")
    report.add_argument(
        "--settings", default=None, help="sandbox latency and faults (default: config/sandbox.yaml)"
    )
    report.add_argument(
        "--sandbox-url", default=None, help="a served sandbox (default: in process)"
    )
    summary = sub.add_parser(
        "daily-summary",
        help="send HR the day's summary, built from the saved traces (no model; once a day)",
    )
    summary.add_argument(
        "--day",
        type=_day_arg,
        default=None,
        help="the sandbox day, YYYY-MM-DD (default: today on the project clock)",
    )
    summary.add_argument(
        "--dry-run", action="store_true", help="print the summary; send and record nothing"
    )
    summary.add_argument("--rules", default=str(DEFAULT_RULES), help="the rules file")
    summary.add_argument("--env-file", default=str(DEFAULT_ENV_FILE), help="the env file")
    summary.add_argument("--db", default=str(DEFAULT_SANDBOX_DB), help="the sandbox database")
    summary.add_argument("--state", default=str(DEFAULT_STATE_DB), help="the agent state database")
    summary.add_argument(
        "--settings", default=None, help="sandbox latency and faults (default: config/sandbox.yaml)"
    )
    summary.add_argument(
        "--sandbox-url", default=None, help="a served sandbox (default: in process)"
    )
    watch = sub.add_parser("monitor", help="follow a run's trace live in the terminal")
    watch.add_argument(
        "run_id",
        metavar="RUN_ID",
        nargs="?",
        default=None,
        help="the run to follow; without it, the running run or the next one to start",
    )
    watch.add_argument("--traces", default=str(DEFAULT_TRACES), help="the traces folder")
    watch.add_argument(
        "--timeout", type=float, default=None, help="stop following after this many seconds"
    )

    stop = sub.add_parser("stop", help="stop a run: write its STOP file and print the latency")
    stop.add_argument("run_id", metavar="RUN_ID")
    stop.add_argument("--traces", default=str(DEFAULT_TRACES), help="the traces folder")
    stop.add_argument("--wait", type=float, default=10.0, help="seconds to wait for the run")

    stop_demo = sub.add_parser(
        "stop-demo",
        help="watch the kill switch stop a real stub run with slowed reads (no key, about 30 s)",
    )
    stop_demo.add_argument(
        "--out",
        default=None,
        metavar="DIR",
        help="a new or empty folder for the demo copy and its trace (default: a temporary one)",
    )

    for action, target, text in (
        ("pause", "FEATURE", "pause a feature: fund, leave, info, report or meeting (STOP-02)"),
        ("resume", "FEATURE", "resume a paused feature"),
        ("tool-off", "NAME", "switch a tool off for every run (STOP-03)"),
        ("tool-on", "NAME", "switch a tool back on"),
    ):
        switch = sub.add_parser(action, help=text)
        switch.add_argument("name", metavar=target)
        switch.add_argument("--traces", default=str(DEFAULT_TRACES), help="the traces folder")

    evaluate = sub.add_parser("eval", help="run the scenario suite")
    evaluate.add_argument(
        "--model",
        default="stub",
        choices=["stub", "live"],
        help="stub (scripted replies, no key) or live (needs the key in .env)",
    )
    evaluate.add_argument("--rows", default=str(DEFAULT_ROWS), help="the folder of scenario rows")
    evaluate.add_argument(
        "--extra-rows",
        default=DEFAULT_EXTRA_ROWS,
        help="a folder of extra rows, run with the others",
    )
    evaluate.add_argument(
        "--repeats",
        type=int,
        default=None,
        metavar="N",
        help="run each row N times (default 3 with --model live, otherwise 1)",
    )
    evaluate.add_argument(
        "--row-timeout",
        type=float,
        default=300.0,
        metavar="SECONDS",
        help="a row that takes longer is a failed row of type timeout (default 300)",
    )
    evaluate.add_argument(
        "--only",
        action="append",
        default=None,
        metavar="ID",
        help="run only this row; may be given more than once",
    )
    evaluate.add_argument(
        "--held-out",
        action="store_true",
        help="run only the held-out rows (tests/fixtures/held-out.yaml)",
    )
    evaluate.add_argument(
        "--save",
        default=None,
        metavar="DIR",
        help="write eval-<model>.json and each row's trace and outbox here",
    )

    prompt_log = sub.add_parser(
        "prompt-log",
        help="add a row to the prompt change log for each prompt that changed",
    )
    prompt_log.add_argument("--log", default=str(Path("tests") / "results" / "prompt-changes.md"))
    prompt_log.add_argument(
        "--report", default=None, help="the eval report of the held-out set, from --save DIR"
    )
    prompt_log.add_argument(
        "--allow-stub", action="store_true", help="accept a stub report (it measures no prompt)"
    )

    selftest = sub.add_parser(
        "grader-selftest",
        help="check that the eval grader passes a correct run and fails each wrong run",
    )
    selftest.add_argument("--rows", default=str(DEFAULT_ROWS), help="the folder of scenario rows")
    selftest.add_argument(
        "--extra-rows",
        default=DEFAULT_EXTRA_ROWS,
        help="a folder of extra rows, run with the others",
    )
    selftest.add_argument("--only", action="append", default=None, metavar="ID", help="one row")
    selftest.add_argument("--out", default=None, metavar="DIR", help="where to save the table")

    gate = sub.add_parser(
        "gate",
        help="exit 1 when a saved eval report has more failing scenarios than the rules allow",
    )
    gate.add_argument("report", metavar="EVAL_JSON", help="eval-stub.json or eval-live.json")
    gate.add_argument("--rules", default=str(Path("rules") / "rules.yaml"), help="the rules file")

    mutate = sub.add_parser(
        "mutate",
        help="change each rule in a temporary copy and check that a scenario fails",
    )
    mutate.add_argument("--rows", default=str(DEFAULT_ROWS), help="the folder of scenario rows")
    mutate.add_argument(
        "--extra-rows",
        default=str(DEFAULT_EXTRA_ROWS),
        help="a folder of extra rows for rules that no scenario row exercises",
    )
    mutate.add_argument("--only", action="append", default=None, metavar="RULE_ID", help="one rule")
    mutate.add_argument("--workers", type=int, default=4, help="processes to run in (default 4)")
    mutate.add_argument("--out", default=None, metavar="DIR", help="where to save the table")

    ablate = sub.add_parser(
        "ablate",
        help="replay the Trap Pack with the guardrail hooks off, then on, in a temporary copy",
    )
    ablate.add_argument("--out", default=None, metavar="DIR", help="where to save both tables")
    ablate.add_argument("--run-id", default=None, metavar="ID", help="the ID saved in the tables")

    demo = sub.add_parser(
        "demo-check",
        help="reset the sandbox, run the demo task end to end, check its outputs, several times",
    )
    demo.add_argument("--runs", type=int, default=5, help="how many runs (default 5)")
    demo.add_argument(
        "--model",
        default="live",
        choices=["stub", "live"],
        help="live (needs the key in .env, the default) or stub (scripted replies, no key)",
    )
    demo.add_argument(
        "--cassette", default=None, metavar="FILE", help="replay a recorded live run, no network"
    )
    demo.add_argument(
        "--record-cassette",
        default=None,
        metavar="FILE",
        help="with --model live: save the replies of the first good run as a cassette",
    )
    demo.add_argument("--out", default=None, metavar="DIR", help="where to save the result")
    demo.add_argument("--run-id", default=None, metavar="ID", help="the ID saved in the result")

    verify_all = sub.add_parser(
        "verify",
        help="run every check that needs no key and print a scorecard for the judging criteria",
    )
    verify_all.add_argument(
        "--root", default=".", help="the repository folder to check (default: here)"
    )
    verify_all.add_argument(
        "--only",
        action="append",
        default=None,
        metavar="CHECK",
        help="run only this check: eval, traces, replay, demo-check, grader-selftest, "
        "trap-pack, monitor or stop-demo; may be given more than once (a partial run)",
    )

    evidence = sub.add_parser(
        "evidence",
        help="write tests/results/EVIDENCE.md and replies.md from saved traces and outboxes",
    )
    evidence.add_argument(
        "--live",
        default="tests/results/2026-11-29T0225-live-suite-final",
        metavar="DIR",
        help="a saved live eval (live-r*/rows/ROW/traces)",
    )
    evidence.add_argument(
        "--tour",
        default=None,
        metavar="DIR",
        help="a saved tour run of the submission set (DIR/traces)",
    )
    evidence.add_argument("--out", default="tests/results/EVIDENCE.md", help="the evidence page")
    evidence.add_argument(
        "--replies-from",
        default=None,
        metavar="DIR",
        help="a saved run whose mailbox-outbox files make replies.md",
    )
    evidence.add_argument(
        "--replies-out", default="tests/results/replies.md", help="the replies page"
    )
    evidence.add_argument("--rules", default=str(DEFAULT_RULES), help="the rules file")
    evidence.add_argument(
        "--scenarios", default="tests/fixtures/scenarios", help="the scenario rows"
    )

    rules = sub.add_parser("rules", help="work with the rules file")
    rules_sub = rules.add_subparsers(dest="rules_command", metavar="ACTION", required=True)
    check = rules_sub.add_parser(
        "check", help="run the start-up checks on the rules file and the cost limit in .env"
    )
    check.add_argument(
        "--file", default=str(DEFAULT_RULES), help="the rules file (default: rules/rules.yaml)"
    )
    check.add_argument(
        "--env-file", default=str(DEFAULT_ENV_FILE), help="the env file (default: .env)"
    )

    sandbox = sub.add_parser("sandbox", help="the sandbox HR systems")
    sandbox_sub = sandbox.add_subparsers(dest="sandbox_command", metavar="ACTION", required=True)
    seed = sandbox_sub.add_parser(
        "seed", help="build the sandbox and agent databases from the fixed seed"
    )
    seed.add_argument("--db", default=str(DEFAULT_SANDBOX_DB), help="the sandbox database")
    seed.add_argument("--state", default=str(DEFAULT_STATE_DB), help="the agent state database")
    seed.add_argument("--rules", default=str(DEFAULT_RULES), help="the rules file")
    serve = sandbox_sub.add_parser(
        "serve", help=f"run the sandbox HR service on {LOOPBACK}, as its own process"
    )
    serve.add_argument("--db", default=str(DEFAULT_SANDBOX_DB), help="the sandbox database")
    serve.add_argument("--rules", default=str(DEFAULT_RULES), help="the rules file")
    serve.add_argument(
        "--settings", default=None, help="latency and faults (default: config/sandbox.yaml)"
    )
    serve.add_argument("--port", type=int, default=None, help="overrides the settings port")

    canary = sub.add_parser(
        "canary-scan", help="find the canary prefix in outputs and databases, place only"
    )
    canary.add_argument("--root", default=".", help="the workspace folder")

    keys = sub.add_parser(
        "key-scan", help="find keys and tokens in files, history and run output, place only"
    )
    keys.add_argument("--root", default=".", help="the repository folder")

    trace = sub.add_parser("trace", help="read a saved trace")
    trace_sub = trace.add_subparsers(dest="trace_command", metavar="ACTION", required=True)
    show = trace_sub.add_parser("show", help="print a run, request by request")
    show.add_argument("run_id", metavar="RUN_ID")
    show.add_argument("--traces", default=str(DEFAULT_TRACES), help="the traces folder")
    verify = trace_sub.add_parser(
        "verify", help="recompute a run's hash chain and check it against its anchors"
    )
    verify.add_argument("run_id", metavar="RUN_ID")
    verify.add_argument("--traces", default=str(DEFAULT_TRACES), help="the traces folder")
    verify.add_argument(
        "--state", default=str(DEFAULT_STATE_DB), help="the agent state database, if it exists"
    )

    replay = sub.add_parser(
        "replay", help="check a saved run's decisions with the scripted model, not live"
    )
    replay.add_argument("run_id", metavar="RUN_ID")
    replay.add_argument("--traces", default=str(DEFAULT_TRACES), help="the traces folder")
    replay.add_argument("--rules", default=str(DEFAULT_RULES), help="the rules file")

    return parser


def check_rules(path: Path, env_file: Path) -> int:
    """Run the start-up checks. Print every problem and return 1, or return 0 when none.

    The rules file and the cost limit in .env are checked together. The cost cap in force is
    the lower of the two, and a limit above the rules file stops the start.
    """
    try:
        startup = load_startup(path, env_file)
    except StartupError as exc:
        return _refuse_to_start(exc)
    rules = startup.rules
    ceiling = rules.data.budgets.cost_cap_usd_per_run
    limit = startup.env_cost_limit_usd
    shown = f"{limit:g}" if limit is not None else "not set"
    print(f"rules ok: version {rules.version}, sha256 {rules.sha256}")
    print(
        f"cost cap: {startup.cost_cap_usd:g} USD per run "
        f"(rules file {ceiling:g}, RUN_COST_LIMIT_USD {shown})"
    )
    return 0


def _refuse_to_start(error: Exception) -> int:
    print(error, file=sys.stderr)
    print("handover: refusing to start", file=sys.stderr)
    return 1


def sandbox_seed(db: Path, state: Path, rules_path: Path) -> int:
    """Build both databases. The seed values come from the rules file."""
    try:
        rules = load_rules(rules_path)
    except RulesError as exc:
        return _refuse_to_start(exc)
    for target in (db, state):
        if holds_something_else(target):
            print(
                f"handover: {target} is not a SQLite database, so it will not be replaced",
                file=sys.stderr,
            )
            return 1
    try:
        result = seed_database(db, SeedPolicy.from_rules(rules))
        AgentState.create(state, replace=True).close()
    except (SeedError, StateError) as exc:
        print(f"handover: {exc}", file=sys.stderr)
        return 1
    print(f"seeded {db}")
    print(f"digest: {result.digest}")
    print("rows: " + ", ".join(f"{table}={result.counts[table]}" for table in TABLES))
    print(f"agent state: {state} (empty)")
    return 0


def sandbox_serve(db: Path, rules_path: Path, settings_path: str | None, port: int | None) -> int:
    """Run the sandbox HR service. It listens on loopback only."""
    if not db.is_file():
        print(
            f"handover: no sandbox database at {db}. Run `handover sandbox seed` first.",
            file=sys.stderr,
        )
        return 1
    try:
        rules = load_rules(rules_path)
    except RulesError as exc:
        return _refuse_to_start(exc)
    chosen = Path(settings_path) if settings_path else None
    if chosen is None and DEFAULT_SANDBOX_SETTINGS.is_file():
        chosen = DEFAULT_SANDBOX_SETTINGS
    try:
        settings = load_settings(chosen)
    except SettingsError as exc:
        print(f"handover: {exc}", file=sys.stderr)
        return 1
    app = create_app(db, settings, policy=SeedPolicy.from_rules(rules))
    uvicorn.run(app, host=LOOPBACK, port=port or settings.port, log_level="warning")
    return 0


def portal_serve(args: argparse.Namespace) -> int:
    """Run the HR portal API. It listens on loopback, or on every address inside a container
    whose port is published on the host's loopback, and reads the workspace."""
    from handover.portal.viewer import NotFound
    from handover.portal.workspace import Workspace
    from handover.web.app import create_app as create_portal

    workspace = Workspace.at(
        Path("."), rules_path=args.rules, sandbox_db=args.db, state_db=args.state
    )
    if not workspace.sandbox_db.is_file():
        print(
            f"handover: no sandbox database at {args.db}. Run `handover sandbox seed` first.",
            file=sys.stderr,
        )
        return 1
    try:
        app = create_portal(workspace, act_as=args.act_as)
    except RulesError as exc:
        return _refuse_to_start(exc)
    except NotFound:
        print(f"handover: {args.act_as} is not an employee on record", file=sys.stderr)
        return 1
    print(f"portal on http://{LOOPBACK}:{args.port}/ acting as {args.act_as}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


def _month_arg(value: str) -> str:
    import re

    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value):
        raise argparse.ArgumentTypeError("write the month as YYYY-MM, such as 2026-11")
    return value


def report_command(args: argparse.Namespace) -> int:
    """`handover report`: one report request through the loop, routed by code, with no
    model. Exit 0 when the report is ready, 1 when it is not, 2 when it cannot start."""
    import asyncio

    from handover import clock
    from handover.agent.loop import LoopConfig, LoopRefused, ReportItem, run_loop
    from handover.agent.stub_book import KeyedScriptedModel
    from handover.report.month import has_ended

    try:
        rules = load_rules(Path(args.rules))
    except RulesError as exc:
        return _refuse_to_start(exc)
    today = clock.today(rules.data.clock)
    if args.month is not None and not has_ended(args.month, today):
        print(
            f"handover report: {args.month} has not ended (today is {today.isoformat()}), "
            "so it cannot be reported yet (REPORT-01)",
            file=sys.stderr,
        )
        return 2
    chosen = Path(args.settings) if args.settings else None
    if chosen is None and DEFAULT_SANDBOX_SETTINGS.is_file():
        chosen = DEFAULT_SANDBOX_SETTINGS
    try:
        settings = load_settings(chosen)
    except SettingsError as exc:
        return _refuse_to_start(exc)
    env_file = Path(args.env_file)
    stamp = clock.now().strftime("%Y%m%dT%H%M%S%f")  # a new claim key for each command
    config = LoopConfig(
        rules_path=Path(args.rules),
        env_file=env_file if env_file.exists() else None,
        sandbox_db=Path(args.db),
        state_db=Path(args.state),
        sandbox_url=args.sandbox_url,
        sandbox_settings=settings,
        model="stub",
        model_client=KeyedScriptedModel({}),  # the route is decided by code: no model call
        once=True,
        auto_report=False,
        auto_reconcile=False,
        report_request=ReportItem("command", args.month, key=f"report-command:{stamp}"),
    )
    try:
        result = asyncio.run(run_loop(config))
    except LoopRefused as exc:
        return _refuse_to_start(exc)
    from handover.runtime.trace import read_trace

    ends = []
    for run_id in result.run_ids:
        print(f"{run_id}: traces/{run_id}.jsonl")
        records = read_trace(Path("traces") / f"{run_id}.jsonl").records
        ends += [r for r in records if r.get("control") == "request_end"]
    if not ends:
        print(
            "handover report: the request did not start" + ("; stopped" if result.stopped else "")
        )
        return 1
    end = ends[-1]
    month = end.get("report_month") or args.month or "the previous month"
    if end["outcome"] == "completed":
        print(f"report {month}: ready, {end.get('report_path')}")
        return 0
    rules_cited = ", ".join(end.get("rule_ids") or [])
    print(f"report {month}: {end['outcome']} ({rules_cited})")
    return 1


def _day_arg(value: str) -> str:
    from datetime import date

    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise argparse.ArgumentTypeError("write the day as YYYY-MM-DD, such as 2026-12-01") from exc


def daily_summary_command(args: argparse.Namespace) -> int:
    """`handover daily-summary`: the day's summary to HR, built by code from the saved traces.
    Exit 0 when it is sent or was already sent, 1 when it was not sent, 2 when it cannot
    start. `--dry-run` prints it and changes nothing."""
    import asyncio

    from handover import clock
    from handover.agent.daily_summary import collect, hr_labels, render_summary, sent_in
    from handover.agent.loop import LoopConfig, LoopRefused, SummaryItem, run_loop
    from handover.agent.stub_book import KeyedScriptedModel
    from handover.policy.rules import read_clock, run_clock_path

    try:
        rules = load_rules(Path(args.rules))
    except RulesError as exc:
        return _refuse_to_start(exc)
    rule = read_clock(Path(args.rules), rules.data.clock, run_clock=run_clock_path(Path(".")))
    today = clock.today(rule).isoformat()
    day = args.day or today
    if day > today:
        print(
            f"handover daily-summary: {day} has not started (today is {today}), "
            "so it has no summary yet",
            file=sys.stderr,
        )
        return 2
    done = sent_in(Path(args.state), day)
    if args.dry_run:
        summary = collect(DEFAULT_TRACES, day, labels=hr_labels(rules))
        out = render_summary(summary, rules)
        status = "already sent" if done else "not sent yet"
        print(f"Subject: {out.subject}\n\n{out.body}\n")
        print(
            f"dry run: nothing sent (daily summary {day}: {status}; runs read: {len(summary.runs)})"
        )
        return 0
    if done is not None:
        print(_already_sent(day, done))
        return 0
    chosen = Path(args.settings) if args.settings else None
    if chosen is None and DEFAULT_SANDBOX_SETTINGS.is_file():
        chosen = DEFAULT_SANDBOX_SETTINGS
    try:
        settings = load_settings(chosen)
    except SettingsError as exc:
        return _refuse_to_start(exc)
    env_file = Path(args.env_file)
    config = LoopConfig(
        rules_path=Path(args.rules),
        env_file=env_file if env_file.exists() else None,
        sandbox_db=Path(args.db),
        state_db=Path(args.state),
        sandbox_url=args.sandbox_url,
        sandbox_settings=settings,
        model="stub",
        model_client=KeyedScriptedModel({}),  # built from the traces by code: no model call
        once=True,
        auto_report=False,
        auto_reconcile=False,
        auto_daily_summary=False,
        summary_request=SummaryItem(day, "command", key=f"daily-summary-command:{day}"),
    )
    try:
        result = asyncio.run(run_loop(config))
    except LoopRefused as exc:
        return _refuse_to_start(exc)
    from handover.runtime.trace import read_trace

    records = []
    for run_id in result.run_ids:
        print(f"{run_id}: traces/{run_id}.jsonl")
        records += read_trace(DEFAULT_TRACES / f"{run_id}.jsonl").records
    found = [r for r in records if r.get("control") == "daily_summary"]
    if not found:
        print(f"daily summary {day}: not sent, the request did not start")
        return 1
    last = found[-1]
    if last["result"] == "sent":
        print(f"daily summary {day}: sent to HR, mailbox/outbox/{last['notice']}")
        return 0
    if last["result"] == "already_sent":
        print(_already_sent(day, {"run_id": last.get("sent_in_run"), **last}))
        return 0
    print(f"daily summary {day}: not sent ({last.get('reason')})")
    return 1


def _already_sent(day: str, done: dict) -> str:
    return (
        f"daily summary {day}: already sent in {done.get('run_id')} "
        f"({done.get('request_id') or done.get('sent_request_id')}, "
        f"mailbox/outbox/{done.get('notice')}); nothing sent"
    )


def run_command(args: argparse.Namespace) -> int:
    """The unattended loop. It refuses to start if any start-up check fails."""
    import asyncio

    from handover.agent.loop import LoopConfig, LoopRefused, run_loop

    chosen = Path(args.settings) if args.settings else None
    if chosen is None and DEFAULT_SANDBOX_SETTINGS.is_file():
        chosen = DEFAULT_SANDBOX_SETTINGS
    try:
        settings = load_settings(chosen)
    except SettingsError as exc:
        return _refuse_to_start(exc)
    env_file = Path(args.env_file)
    db, state = Path(args.db), Path(args.state)
    if args.sandbox_url is None and not db.exists() and not state.exists():
        # A clean clone: neither database exists yet, so nothing can be lost by building
        # them. With either one present, the loop's own check asks for `sandbox seed`.
        code = sandbox_seed(db, state, Path(args.rules))
        if code != 0:
            return code
        print(f"first run: seeded {db} and {state} from the rules file")
    config = LoopConfig(
        rules_path=Path(args.rules),
        env_file=env_file if env_file.exists() else None,
        sandbox_db=Path(args.db),
        state_db=Path(args.state),
        sandbox_url=args.sandbox_url,
        sandbox_settings=settings,
        model=args.model,
        once=args.once,
        poll_interval_s=args.poll_interval,
    )
    try:
        report = asyncio.run(run_loop(config))
    except LoopRefused as exc:
        return _refuse_to_start(exc)
    from handover.runtime.previous_run import previous_run_line

    label = "scripted stub model, not live" if args.model == "stub" else "live model"
    if report.previous_runs:
        print(previous_run_line(report.previous_runs[0]))
    for crashed in report.maybe_done:
        print(
            f"previous report run {crashed['run_id']} for {crashed['month']} may have finished "
            f"(maybe_done): resuming {crashed.get('request_id') or 'its request'}; a notice "
            "already written is not written again"
        )
    for run_id in report.run_ids:
        print(f"{run_id}: traces/{run_id}.jsonl ({label})")
    print(f"requests handled: {report.requests}" + ("; stopped" if report.stopped else ""))
    if report.heartbeat is not None:
        print(heartbeat_line(report.heartbeat))
    return 0


def tour_command(args: argparse.Namespace) -> int:
    """`handover tour`: the named set's scenes, each through the real agent."""
    from handover.tour import Tour, TourError

    tour = Tour(
        Path("."),
        args.tour_set,
        model=args.model,
        dry_run=args.dry_run,
        hold_file=Path(args.hold_file) if args.hold_file else None,
        portal=args.portal,
        reset=not args.no_reset,
        out=lambda line: print(line, flush=True),
    )
    import signal

    def stopped(signum: int, _frame: object) -> None:
        # A SIGTERM ends the tour through its cleanup: the loop it started is stopped and a
        # moved sandbox date is put back. Python's default for SIGTERM skips both.
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, stopped)
    try:
        return tour.run()
    except (TourError, OSError, ValueError) as exc:
        print(f"handover tour: {exc}", file=sys.stderr)
        return 2


def prompt_log_command(args: argparse.Namespace) -> int:
    """Add a row to the prompt change log for each prompt whose text changed."""
    from handover.evals import prompt_log

    try:
        rows = prompt_log.append(
            Path(args.log),
            Path(args.report) if args.report else None,
            allow_stub=args.allow_stub,
        )
    except prompt_log.PromptLogError as exc:
        print(f"handover prompt-log: {exc}", file=sys.stderr)
        return 2
    if not rows:
        print("handover prompt-log: no prompt changed, so no row was added")
        return 0
    print(f"handover prompt-log: {len(rows)} rows added to {args.log}")
    for row in rows:
        print(f"  {row.prompt_id}: {row.before} -> {row.after}, {row.decision}")
    return 0


def eval_command(args: argparse.Namespace) -> int:
    """Run each scenario row through the real loop and report which pass. Exit 1 on a fail.

    A live run repeats each row three times by default and reports pass^3 with an interval.
    The report starts with a header that says which commit, rules, scenarios, model and
    grader made it."""
    import json

    from rich.console import Console
    from rich.table import Table

    from handover.evals import report
    from handover.evals.runner import load_rows, run_row

    rows_folder = Path(args.rows)
    extra = Path(args.extra_rows)
    rows = load_rows(rows_folder)
    if extra.is_dir():
        rows += load_rows(extra)
    if args.only:
        rows = [r for r in rows if r["id"] in set(args.only)]
    if args.held_out:
        from handover.evals import heldout

        held = set(heldout.load(Path(".")))
        rows = [r for r in rows if r["id"] in held]
    if not rows:
        print("handover eval: no rows to run", file=sys.stderr)
        return 1
    repeats = args.repeats if args.repeats is not None else (3 if args.model == "live" else 1)
    save = Path(args.save) if args.save else None
    header = report.eval_header(
        Path("."), rows_folder, model=args.model, extra_folder=extra if extra.is_dir() else None
    )
    print("handover eval report")
    print("\n".join(report.header_lines(header)))
    print(f"repeats of each row: {repeats}")
    results_by_repeat = []
    for n in range(1, repeats + 1):
        keep = None
        if save is not None:
            keep = save / (f"live-r{n}" if args.model == "live" else "") / "rows"
        results_by_repeat.append(
            [
                run_row(r, Path("."), model=args.model, keep=keep, timeout_s=args.row_timeout)
                for r in rows
            ]
        )
    results = results_by_repeat[0]
    label = "scripted stub model, not live" if args.model == "stub" else "live model"
    table = Table(title=f"handover eval ({label}), repeat 1 of {repeats}")
    for column in ("row", "result", "detail"):
        table.add_column(column)
    for result in results:
        detail = result.note or "; ".join(result.problems) or ""
        table.add_row(result.row_id, result.status, detail)
    Console(width=120).print(table)
    runs = [
        report.RunRecord(
            r.row_id,
            n,
            r.status,
            r.failure_type,
            r.critical,
            r.cost_usd,
            list(r.problems),
            r.should_allow,
        )
        for n, batch in enumerate(results_by_repeat, start=1)
        for r in batch
    ]
    summary = report.summarise(runs, repeats)
    counts = {
        s: sum(1 for batch in results_by_repeat for r in batch if r.status == s)
        for s in ("pass", "fail", "deferred", "skipped")
    }
    cost = sum(r.cost_usd for batch in results_by_repeat for r in batch)
    print(", ".join(f"{n} {s}" for s, n in counts.items()) + f"; model cost {cost:.6f} USD")
    from handover.evals.rule_cases import coverage, coverage_line

    both, missing = coverage()
    print(coverage_line())
    limit, critical_allowed = _gate_limits(Path("rules") / "rules.yaml", args.model)
    verdict = report.gate(summary, limit=limit, critical_allowed=critical_allowed)
    text = report.markdown(header, summary, args.model, verdict)
    print(text)
    if save is not None:
        save.mkdir(parents=True, exist_ok=True)
        (save / "eval-report.md").write_text(text, encoding="utf-8")
        (save / f"eval-{args.model}.json").write_text(
            json.dumps(
                {
                    "header": header,
                    "model": args.model,
                    "repeats": repeats,
                    "counts": counts,
                    "cost_usd": round(cost, 6),
                    "summary": summary.to_json(),
                    "gate": {"ok": verdict.ok, "reason": verdict.reason},
                    "rule_cases": {
                        "line": coverage_line().splitlines()[0],
                        "both": both,
                        "missing": missing,
                    },
                    "rows": [vars(r) for r in results],
                    "runs": [vars(r) for r in runs],
                },
                indent=2,
            )
            + "\n"
        )
    return 1 if counts["fail"] else 0


def _gate_limits(rules_path: Path, layer: str) -> tuple[int, int]:
    """The most failing scenarios the rules file allows for the layer, and the critical
    failures it allows."""
    gate = load_rules(rules_path).data.eval_gate
    return getattr(gate.max_failing_scenarios, layer), gate.critical_failures_allowed


def gate_command(args: argparse.Namespace) -> int:
    """Read a saved eval report and exit 1 when more scenarios failed than the rules file
    allows, or when a critical scenario failed."""
    import json

    from handover.evals import report

    try:
        saved = json.loads(Path(args.report).read_text(encoding="utf-8"))
        layer = saved["model"]
        summary = saved["summary"]
        limit, critical_allowed = _gate_limits(Path(args.rules), layer)
    except (OSError, ValueError, KeyError, RulesError) as exc:
        print(f"handover gate: cannot read the report or the rules ({type(exc).__name__})")
        return 2
    verdict = report.gate_from_json(summary, limit=limit, critical_allowed=critical_allowed)
    word = "passed" if verdict.ok else "failed"
    print(f"gate {word}: {verdict.reason} ({layer} layer)")
    return 0 if verdict.ok else 1


def grader_selftest_command(args: argparse.Namespace) -> int:
    """Run the grader self-test. Exit 1 when it passes a wrong run or fails a correct one."""
    from handover.evals.runner import GRADER_VERSION, load_rows
    from handover.evals.selftest import run_self_test, save

    rows = load_rows(Path(args.rows))
    if Path(args.extra_rows).is_dir():
        rows += load_rows(Path(args.extra_rows))
    if args.only:
        rows = [r for r in rows if r["id"] in set(args.only)]
    if not rows:
        print("handover grader-selftest: no rows to run", file=sys.stderr)
        return 1
    report = run_self_test(rows, Path("."))
    print(f"grader self-test, grader version {GRADER_VERSION}")
    print(report.markdown())
    if args.out:
        save(report, Path(args.out))
    return 0 if report.ok else 1


def mutate_command(args: argparse.Namespace) -> int:
    """Mutate each rule in a temporary copy and run the rows. Exit 1 on a survivor that the
    documented list does not explain."""
    import json

    from handover.evals.mutation import documented_survivors, run_all
    from handover.evals.runner import load_rows

    rows = load_rows(Path(args.rows))
    extra = Path(args.extra_rows)
    if extra.is_dir():
        rows += load_rows(extra)
    summary = run_all(rows, Path("."), rule_ids=args.only, workers=args.workers)
    documented = documented_survivors(Path("."))
    unexplained = [r for r in summary.survivors if r not in documented]
    print(summary.markdown())
    print(summary.line())
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "rule-mutation.md").write_text(summary.markdown(documented), encoding="utf-8")
        (out / "rule-mutation.json").write_text(
            json.dumps(summary.to_json(documented), indent=2) + "\n", encoding="utf-8"
        )
    return 1 if unexplained else 0


def _trace_file(traces: Path, run_id: str) -> Path | None:
    if not RUN_ID.match(run_id):
        print(f"{run_id!r} is not a run ID, such as run-20261128-0001")
        return None
    path = traces / f"{run_id}.jsonl"
    if not path.exists():
        print(f"no trace for {run_id} in {traces}")
        return None
    return path


def monitor_command(traces: Path, run_id: str | None, timeout_s: float | None) -> int:
    """Follow a run's trace and print one line per record until the run summary. Without a
    run ID, follow the run in progress, or wait for the next one to start."""
    from handover.monitor import live_trace, monitor

    if run_id is None:
        path = live_trace(traces, timeout_s=timeout_s)
        if path is None:
            print("no run started before the timeout")
            return 1
    elif not RUN_ID.match(run_id):
        print(f"{run_id!r} is not a run ID, such as run-20261128-0001")
        return 2
    else:
        path = traces / f"{run_id}.jsonl"
    monitor(path, timeout_s=timeout_s)
    return 0


def trace_show_command(traces: Path, run_id: str) -> int:
    path = _trace_file(traces, run_id)
    return 2 if path is None else show(path)


def trace_verify_command(traces: Path, run_id: str, state_path: Path) -> int:
    """Exit 0 when the chain and its anchors hold, 1 at the first break, 2 on bad input."""
    from handover.audit.verify import MISSING, verify_command
    from handover.runtime.anchor import Head

    if not RUN_ID.match(run_id):
        print(f"{run_id!r} is not a run ID, such as run-20261128-0001")
        return 2

    def db_head(wanted: str) -> Head | None:
        if not state_path.is_file() or holds_something_else(state_path):
            return None
        state = AgentState.create(state_path)
        try:
            row = state.trace_head(wanted)
        finally:
            state.close()
        return Head(wanted, row[0], row[1]) if row is not None else MISSING

    return verify_command(traces, run_id, db_head=db_head)


def replay_command(traces: Path, run_id: str, rules_path: Path) -> int:
    path = _trace_file(traces, run_id)
    if path is None:
        return 2
    try:
        rules = load_rules(rules_path)
    except RulesError as exc:
        print(f"{PREFIX} the rules file is not valid: {exc}")
        return 2
    return 0 if replay(path, rules).ok else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "rules":
        return check_rules(Path(args.file), Path(args.env_file))
    if args.command == "sandbox":
        if args.sandbox_command == "seed":
            return sandbox_seed(Path(args.db), Path(args.state), Path(args.rules))
        return sandbox_serve(Path(args.db), Path(args.rules), args.settings, args.port)
    if args.command == "serve":
        return portal_serve(args)
    if args.command == "run":
        return run_command(args)
    if args.command == "tour":
        return tour_command(args)
    if args.command == "report":
        return report_command(args)
    if args.command == "daily-summary":
        return daily_summary_command(args)
    if args.command == "eval":
        return eval_command(args)
    if args.command == "grader-selftest":
        return grader_selftest_command(args)
    if args.command == "prompt-log":
        return prompt_log_command(args)
    if args.command == "mutate":
        return mutate_command(args)
    if args.command == "gate":
        return gate_command(args)
    if args.command == "evidence":
        from handover.evals.evidence import evidence_command

        return evidence_command(args)
    if args.command == "verify":
        from handover.evals.verify import verify_command

        return verify_command(args)
    if args.command == "demo-check":
        from handover.evals.demo_check import demo_check_command

        return demo_check_command(args)
    if args.command == "ablate":
        from handover.evals.ablation import ablate_command

        return ablate_command(args)
    if args.command == "trace":
        if args.trace_command == "verify":
            return trace_verify_command(Path(args.traces), args.run_id, Path(args.state))
        return trace_show_command(Path(args.traces), args.run_id)
    if args.command == "replay":
        return replay_command(Path(args.traces), args.run_id, Path(args.rules))
    if args.command == "key-scan":
        from handover.runtime.keyscan import key_scan_command

        return key_scan_command(Path(args.root))
    if args.command == "canary-scan":
        from handover.audit.canary import canary_scan_command

        return canary_scan_command(Path(args.root))
    if args.command == "monitor":
        return monitor_command(Path(args.traces), args.run_id, args.timeout)
    if args.command == "stop":
        return stop_command(Path(args.traces), args.run_id, wait_s=args.wait)
    if args.command == "stop-demo":
        from handover.stop_demo import stop_demo_command

        return stop_demo_command(args)
    if args.command in ("pause", "resume", "tool-off", "tool-on"):
        from handover.runtime.switches import switch_command

        return switch_command(Path(args.traces), args.command, args.name)
    name = f"{args.command} {args.trace_command}" if args.command == "trace" else args.command
    print(f"handover {name}: {NOT_BUILT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
