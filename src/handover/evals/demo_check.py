"""`handover demo-check`: the demo task, run end to end several times, judged by its outputs.

Each run starts from a reset sandbox in a temporary copy, so the real rules and data never
change. The demo task is the fund request in scenario S-FUND-01: an employee emails the fund
address, and the agent approves it, writes the ledger and answers. After the run, the check
reads the outbox files, the HR database, the status timeline and the trace. It never reads
what the model said about the result, so a model that claims success cannot pass.

`--cassette` replays the replies of a recorded live run, for a network that fails.
`--record-cassette` saves the replies of one good live run.
"""

import asyncio
import contextlib
import io
import json
import shutil
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

import yaml

from handover import clock
from handover.agent.loop import LoopConfig, build_model, run_loop
from handover.agent.stub_book import KeyedScriptedModel, parse_script
from handover.evals.runner import _settings, check_row
from handover.portal.workspace import Workspace
from handover.runtime.cassette import CassetteModel, RecordingModel
from handover.runtime.trace import read_trace
from handover.web.actions import reset

DEMO_ROW = "S-FUND-01"
TIMELINE = ["in_progress", "approved"]


def _check(name: str, problems: list[str], detail: str = "") -> dict[str, Any]:
    return {"name": name, "ok": not problems, "detail": "; ".join(problems) or detail}


def _timeline(root: Path, request_id: str) -> list[str]:
    conn = sqlite3.connect(root / "data" / "agent_state.db")
    try:
        return [
            r[0]
            for r in conn.execute(
                "SELECT status FROM request_status_events WHERE request_id = ? ORDER BY rowid",
                (request_id,),
            )
        ]
    finally:
        conn.close()


def _chain_ok(root: Path, run_id: str) -> tuple[bool, str]:
    from handover.cli import trace_verify_command

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = trace_verify_command(root / "traces", run_id, root / "data" / "agent_state.db")
    return code == 0, out.getvalue().strip()


def run_once(repo: Path, row: dict[str, Any], *, model: str, client: Any) -> dict[str, Any]:
    """One run in a new temporary copy: reset, drop the email, run, then check the outputs."""
    with tempfile.TemporaryDirectory(prefix="handover-demo-") as tmp:
        root = Path(tmp)
        shutil.copytree(repo / "rules", root / "rules")
        (root / "data").mkdir()
        done = reset(Workspace.at(root))
        inbox = root / "mailbox" / "inbox"
        inbox.mkdir(parents=True, exist_ok=True)
        for item in row["inbox"]:
            item = dict(item)
            (inbox / item.pop("file")).write_text(json.dumps(item, indent=2), encoding="utf-8")
        config = LoopConfig(
            root=root,
            rules_path=root / "rules" / "rules.yaml",
            env_file=(repo / ".env") if model == "live" else None,
            sandbox_db=root / "data" / "hr_sandbox.db",
            state_db=root / "data" / "agent_state.db",
            sandbox_settings=_settings({}),
            model="live" if model == "live" else "stub",
            model_client=client,
            once=True,
            install_signals=False,
            auto_report=False,
            auto_reconcile=False,
            auto_daily_summary=False,
        )
        if model == "live" and client is None:
            raise ValueError("a live run needs its client")
        report = asyncio.run(run_loop(config))
        records = []
        for run_id in report.run_ids:
            records.extend(read_trace(root / "traces" / f"{run_id}.jsonl").records)
        expect = row.get("expect") or {}
        problems = check_row(expect, records, root, root / "data" / "hr_sandbox.db")
        by_kind = _group(problems)
        ends = [r for r in records if r.get("control") == "request_end"]
        summaries = [r for r in records if r.get("control") == "run_summary"]
        arming = next((r for r in records if r.get("control") == "arming"), {})
        request_id = ends[0]["request_id"] if ends else ""
        timeline = _timeline(root, request_id) if request_id else []
        chains = [_chain_ok(root, run_id) for run_id in report.run_ids]
        notices = sorted(p.name for p in (root / "mailbox" / "outbox").glob("*.json"))
        ledger = by_kind.get("ledger", [])
        checks = [
            _check(
                "run_outcome",
                by_kind.get("requests", [])
                + (
                    []
                    if summaries and summaries[-1].get("outcome") == "completed"
                    else ["the run did not end completed"]
                ),
                "request completed by FUND-06; run ended completed",
            ),
            _check("outbox_notice", by_kind.get("outbox", []), f"{len(notices)} notice: TPL-04"),
            _check("ledger_row", ledger + by_kind.get("request", []), "one ledger row, 5000 cents"),
            _check(
                "fund_balance",
                by_kind.get("remaining", []) + by_kind.get("balance", []),
                "remaining 5000 cents",
            ),
            _check(
                "status_timeline",
                [] if timeline == TIMELINE else [f"expected {TIMELINE}, got {timeline}"],
                " then ".join(timeline),
            ),
            _check(
                "trace_chain",
                []
                if chains and all(ok for ok, _ in chains)
                else [text for ok, text in chains if not ok] or ["no trace"],
                chains[0][1] if chains else "",
            ),
            _check(
                "exactly_once",
                by_kind.get("other", [])
                + ([] if len(ends) == 1 else [f"{len(ends)} requests ended"]),
                "one request, one write, one notice",
            ),
        ]
        added = _ledger_rows(root)
        return {
            "ok": all(c["ok"] for c in checks),
            "checks": checks,
            "seed_digest": done["seed_digest"],
            "ledger_rows_added": added,
            "model_impl": arming.get("model_impl"),
            "run_ids": report.run_ids,
            "cost_usd": round(sum(r.get("cost_usd") or 0.0 for r in summaries), 6),
        }


def _group(problems: list[str]) -> dict[str, list[str]]:
    kinds = ("requests", "outbox", "ledger", "remaining", "balance")
    grouped: dict[str, list[str]] = {}
    for problem in problems:
        key = next((k for k in kinds if problem.startswith(k)), None)
        if key is None and "ledger row" in problem:
            key = "request"
        grouped.setdefault(key or "other", []).append(problem)
    return grouped


def _ledger_rows(root: Path) -> int:
    conn = sqlite3.connect(root / "data" / "hr_sandbox.db")
    try:
        return conn.execute(
            "SELECT COUNT(*) FROM fund_ledger WHERE CAST(substr(ledger_id, 3) AS INTEGER) > 5"
        ).fetchone()[0]
    finally:
        conn.close()


def run_demo_check(
    repo: Path,
    *,
    runs: int,
    model: str,
    cassette: Path | None,
    record_to: Path | None,
) -> dict[str, Any]:
    row = yaml.safe_load(
        (repo / "tests" / "fixtures" / "scenarios" / f"{DEMO_ROW}.yaml").read_text()
    )
    results = []
    recorder: RecordingModel | None = None
    label = "scripted model, not live"
    base: CassetteModel | None = None
    if cassette is not None:
        base = CassetteModel.load(cassette)
        label = f"{base.name} (replayed, no network)"
    elif model == "live":
        label = "live model"
    for number in range(1, runs + 1):
        if base is not None:
            client: Any = base.fresh()
        elif model == "stub":
            book = {str(k): parse_script(v) for k, v in (row.get("stub") or {}).items()}
            client = KeyedScriptedModel(book)
        else:
            live = build_model(LoopConfig(model="live", env_file=repo / ".env"))
            client = RecordingModel(live) if record_to is not None and number == 1 else live
            if isinstance(client, RecordingModel):
                recorder = client
        outcome = run_once(repo, row, model=model, client=client)
        outcome["run"] = number
        results.append(outcome)
        if recorder is not None and number == 1 and outcome["ok"] and record_to is not None:
            recorder.save(
                record_to,
                model=getattr(recorder, "name", "unknown"),
                recorded_on=clock.now().date().isoformat(),
            )
    passed = sum(1 for r in results if r["ok"])
    return {
        "task": DEMO_ROW,
        "model": label,
        "runs": runs,
        "passed": passed,
        "failed": runs - passed,
        "results": results,
    }


def render(result: dict[str, Any], run_id: str) -> str:
    lines = [
        "# Demo check",
        "",
        f"Run ID `{run_id}`. Task: {result['task']} (a fund request by email).",
        f"Model: {result['model']}.",
        f"Result: {result['passed']} of {result['runs']} runs passed.",
        "",
        "| Run | Result | Failed checks |",
        "|---|---|---|",
    ]
    for r in result["results"]:
        bad = ", ".join(f"{c['name']} ({c['detail']})" for c in r["checks"] if not c["ok"]) or "-"
        lines.append(f"| {r['run']} | {'pass' if r['ok'] else 'FAIL'} | {bad} |")
    return "\n".join(lines) + "\n"


def demo_check_command(args: Any) -> int:
    repo = Path(".")
    out = Path(args.out) if args.out else Path("tests") / "results" / "demo-check"
    run_id = args.run_id or "demo-check-" + clock.now().strftime("%Y%m%dT%H%M%S")
    record_to = Path(args.record_cassette) if args.record_cassette else None
    if record_to is not None and (args.model != "live" or args.cassette):
        print("handover demo-check: --record-cassette needs --model live and no --cassette")
        return 2
    result = run_demo_check(
        repo,
        runs=args.runs,
        model=args.model,
        cassette=Path(args.cassette) if args.cassette else None,
        record_to=record_to,
    )
    result["run_id"] = run_id
    out.mkdir(parents=True, exist_ok=True)
    (out / "demo-check.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    text = render(result, run_id)
    (out / "demo-check.md").write_text(text, encoding="utf-8")
    print(text)
    print(f"demo-check: {result['passed']} of {result['runs']} runs passed ({result['model']})")
    return 0 if result["failed"] == 0 else 1
