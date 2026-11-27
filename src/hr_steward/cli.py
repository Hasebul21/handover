"""The `hr-steward` command. Every subcommand is a stub until its step is built."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from hr_steward import __version__
from hr_steward.policy.rules import RulesError, load_rules

NOT_BUILT = "not built yet"
DEFAULT_RULES = Path("rules") / "rules.yaml"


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
    check = rules_sub.add_parser("check", help="run the start-up checks on the rules file")
    check.add_argument(
        "--file", default=str(DEFAULT_RULES), help="the rules file (default: rules/rules.yaml)"
    )

    trace = sub.add_parser("trace", help="read a saved trace")
    trace_sub = trace.add_subparsers(dest="trace_command", metavar="ACTION", required=True)
    show = trace_sub.add_parser("show", help="print a run, request by request")
    show.add_argument("run_id", metavar="RUN_ID")

    return parser


def check_rules(path: Path) -> int:
    """Run the start-up checks. Print every problem and return 1, or return 0 when none."""
    try:
        rules = load_rules(path)
    except RulesError as exc:
        print(exc, file=sys.stderr)
        print("hr-steward: refusing to start", file=sys.stderr)
        return 1
    print(f"rules ok: version {rules.version}, sha256 {rules.sha256}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "rules":
        return check_rules(Path(args.file))
    name = f"{args.command} {args.trace_command}" if args.command == "trace" else args.command
    print(f"hr-steward {name}: {NOT_BUILT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
