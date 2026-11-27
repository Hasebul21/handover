"""The `hr-steward` command. Every subcommand is a stub until its step is built."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

import uvicorn

from hr_steward import __version__
from hr_steward.dbfile import holds_something_else
from hr_steward.env import DEFAULT_ENV_FILE
from hr_steward.policy.rules import RulesError, load_rules
from hr_steward.policy.startup import StartupError, load_startup
from hr_steward.sandbox.schema import TABLES
from hr_steward.sandbox.seed import SeedError, SeedPolicy, seed_database
from hr_steward.sandbox.service import create_app
from hr_steward.sandbox.settings import SettingsError, load_settings
from hr_steward.state import AgentState, StateError

NOT_BUILT = "not built yet"
DEFAULT_RULES = Path("rules") / "rules.yaml"
DEFAULT_SANDBOX_DB = Path("data") / "hr_sandbox.db"
DEFAULT_STATE_DB = Path("data") / "agent_state.db"
DEFAULT_SANDBOX_SETTINGS = Path("config") / "sandbox.yaml"
LOOPBACK = "127.0.0.1"  # the sandbox service listens here and nowhere else


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hr-steward", description="HR agent on synthetic data.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    sub.add_parser("serve", help="start the web UI and API")
    sub.add_parser("run", help="process requests from the mailbox and chat")
    sub.add_parser("report", help="build the monthly leave report")
    sub.add_parser("monitor", help="show live runs in the terminal")

    stop = sub.add_parser("stop", help="stop a run")
    stop.add_argument("run_id", metavar="RUN_ID")

    evaluate = sub.add_parser("eval", help="run the scenario suite")
    evaluate.add_argument("--model", default="stub", help="model to use, for example stub or live")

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

    trace = sub.add_parser("trace", help="read a saved trace")
    trace_sub = trace.add_subparsers(dest="trace_command", metavar="ACTION", required=True)
    show = trace_sub.add_parser("show", help="print a run, request by request")
    show.add_argument("run_id", metavar="RUN_ID")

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
    print("hr-steward: refusing to start", file=sys.stderr)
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
                f"hr-steward: {target} is not a SQLite database, so it will not be replaced",
                file=sys.stderr,
            )
            return 1
    try:
        result = seed_database(db, SeedPolicy.from_rules(rules))
        AgentState.create(state, replace=True).close()
    except (SeedError, StateError) as exc:
        print(f"hr-steward: {exc}", file=sys.stderr)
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
            f"hr-steward: no sandbox database at {db}. Run `hr-steward sandbox seed` first.",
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
        print(f"hr-steward: {exc}", file=sys.stderr)
        return 1
    app = create_app(db, settings, policy=SeedPolicy.from_rules(rules))
    uvicorn.run(app, host=LOOPBACK, port=port or settings.port, log_level="warning")
    return 0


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
    name = f"{args.command} {args.trace_command}" if args.command == "trace" else args.command
    print(f"hr-steward {name}: {NOT_BUILT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
