"""The `hr-steward` command. Every subcommand is a stub until its step is built."""

import argparse
from collections.abc import Sequence

from hr_steward import __version__

NOT_BUILT = "not built yet"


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

    trace = sub.add_parser("trace", help="read a saved trace")
    trace_sub = trace.add_subparsers(dest="trace_command", metavar="ACTION", required=True)
    show = trace_sub.add_parser("show", help="print a run, request by request")
    show.add_argument("run_id", metavar="RUN_ID")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    name = f"{args.command} {args.trace_command}" if args.command == "trace" else args.command
    print(f"hr-steward {name}: {NOT_BUILT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
