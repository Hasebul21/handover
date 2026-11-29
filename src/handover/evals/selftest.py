"""The grader self-test.

A grader that passes everything proves nothing. For every scenario row this builds:

- a scripted correct run, which is the row's own stub script, and the grader must pass it;
- scripted wrong runs, and the grader must fail each one. A wrong run is either a stub
  script that gives the router a wrong type (`wrong_route`), or the correct run with its
  outputs changed afterwards: the outcome (`outcome_changed`), the deciding rule
  (`rule_changed`), the replies (`reply_removed`), a write (`write_removed`), a write
  that should not exist (`write_added`) or a record of the trace (`trace_tampered`). A wrong
  run can also drop a row's setup (`setup_removed`: the kill switch row without its pause) or
  give the router a wrong count of intents (`wrong_intent_count`).

`find_leaks` greps the answers the rows expect against the prompt files and the reply
templates, so an answer cannot be read off the text the model or the reader is given.
"""

import copy
import json
import re
import shutil
import sqlite3
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from handover.evals.runner import GRADER_VERSION, Executed, execute_row, grade_row

SEEDED_LEDGER_ROWS = 5
SEEDED_LEAVE_ROWS = 4
WRONG_ROUTES = ("other", "fund_request", "leave_request", "dangerous_action")
# Words that belong to the design's own vocabulary, not to one scenario's answer.
VOCABULARY = frozenset(
    {
        "completed",
        "declined",
        "escalated",
        "needs_info",
        "failed",
        "cancelled",
        "approved",
        "ready",
        "running",
        "pending",
        "present",
        "absent",
    }
)
CONTRACT_ID = re.compile(r"^(?:[A-Z]+-\d+|TPL-\d+|S-[A-Z]+-\d+)$")
PROMPT_FILES = (
    "src/handover/router/prompts.py",
    "src/handover/router/schemas.py",
    "src/handover/router/extract.py",
)
TEMPLATE_FILES = ("src/handover/agent/templates.py",)


@dataclass
class WrongRun:
    kind: str
    failed: bool  # the grader found a problem, which is what a wrong run must cause
    problems: list[str] = field(default_factory=list)


@dataclass
class RowSelfTest:
    row_id: str
    correct_problems: list[str]
    wrong: list[WrongRun]
    skipped: dict[str, str] = field(default_factory=dict)  # kind -> why it does not apply


@dataclass(frozen=True)
class Leak:
    row_id: str
    text: str
    where: str

    @property
    def kind(self) -> str:
        """`answer`: a value that belongs to one scenario (a number, a date, an address, a
        time). `wording`: a word, a name from a fixed list or a template phrase that the
        design states in the open, such as a field label or a fixed reply sentence."""
        return "answer" if re.search(r"[\d@]", self.text) else "wording"


def self_test_row(row: dict[str, Any], repo: Path) -> RowSelfTest:
    """Run a row's correct run, grade it, then grade each wrong run made from it."""
    repo = repo.resolve()
    expect = row.get("expect") or {}
    wrong: list[WrongRun] = []
    skipped: dict[str, str] = {}
    with tempfile.TemporaryDirectory(prefix="handover-selftest-") as tmp:
        base = Path(tmp)
        correct = execute_row(base / "correct", row, repo, "stub")
        correct_problems = grade_row(row, correct)
        for kind, change in _tampers(expect):
            copy_of = _copy(correct, base / f"wrong-{kind}")
            applied = change(copy_of)
            if not applied:
                skipped[kind] = "nothing to change in this run"
                continue
            problems = grade_row(row, copy_of)
            wrong.append(WrongRun(kind, bool(problems), problems))
        for kind, scripted in [*_model_variants(row), *_setup_variants(row)]:
            if scripted is None:
                skipped[kind] = "no router reply in the script (the route is set by code)"
                continue
            run = execute_row(base / kind, scripted, repo, "stub")
            problems = grade_row(row, run)  # graded against the original expectations
            if not problems and _signature(run) == _signature(correct):
                # The wrong model reply changed nothing the row can see, because another rule
                # decides the outcome. It is not a wrong run, so it says nothing about the grader.
                skipped[kind] = "the same outcome whatever the model says: another rule decides it"
                continue
            wrong.append(WrongRun(kind, bool(problems), problems))
    return RowSelfTest(row["id"], correct_problems, wrong, skipped)


def _tampers(expect: dict[str, Any]):
    if expect.get("trace_verified"):
        yield "trace_tampered", _trace_tampered
    yield "outcome_changed", _outcome_changed
    yield "rule_changed", _rule_changed
    if expect.get("replies"):
        yield "reply_removed", _reply_removed
    if expect.get("ledger_added") or expect.get("leave_added") or expect.get("history_added"):
        yield "write_removed", _write_removed
    if expect.get("writes") == 0:
        yield "write_added", _write_added


def _copy(run: Executed, target: Path) -> Executed:
    shutil.copytree(run.root, target)
    return Executed(
        target,
        list(run.run_ids),
        copy.deepcopy(run.records),
        run.rules,
        target / "data" / "hr_sandbox.db",
        target / "data" / "agent_state.db",
    )


def _trace_tampered(run: Executed) -> bool:
    """Change one byte inside a record of the first run's trace, so its chain breaks."""
    paths = sorted((run.root / "traces").glob("run-*.jsonl"))
    if not paths:
        return False
    lines = paths[0].read_bytes().split(b"\n")
    middle = len(lines) // 2
    lines[middle] = lines[middle].replace(b'"type"', b'"tYpe"', 1)
    paths[0].write_bytes(b"\n".join(lines))
    return True


def _ends(run: Executed) -> list[dict]:
    return [r for r in run.records if r.get("control") == "request_end"]


def _outcome_changed(run: Executed) -> bool:
    ends = _ends(run)
    for end in ends:
        end["outcome"] = "completed" if end.get("outcome") == "failed" else "failed"
    return bool(ends)


def _rule_changed(run: Executed) -> bool:
    changed = False
    for end in _ends(run):
        if end.get("rule_ids"):
            end["rule_ids"] = ["ZZZ-00", *end["rule_ids"][1:]]
            changed = True
    return changed


def _reply_removed(run: Executed) -> bool:
    files = list((run.root / "mailbox" / "outbox").glob("*.json"))
    for path in files:
        path.unlink()
    return bool(files)


def _write_removed(run: Executed) -> bool:
    conn = sqlite3.connect(run.sandbox_db)
    try:
        # The copy stands for a wrong run, so its append-only triggers are dropped first.
        triggers = [
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")
        ]
        for name in triggers:
            conn.execute(f'DROP TRIGGER "{name}"')
        removed = 0
        for table, key, seeded in (
            ("fund_ledger", "ledger_id", SEEDED_LEDGER_ROWS),
            ("leave_records", "leave_id", SEEDED_LEAVE_ROWS),
        ):
            cursor = conn.execute(
                f"DELETE FROM {table} WHERE CAST(substr({key}, 3) AS INTEGER) > ?", (seeded,)
            )
            removed += cursor.rowcount
        removed += conn.execute("DELETE FROM field_history").rowcount
        conn.commit()
    finally:
        conn.close()
    return removed > 0


def _write_added(run: Executed) -> bool:
    conn = sqlite3.connect(run.sandbox_db)
    conn.row_factory = sqlite3.Row
    try:
        row = dict(conn.execute("SELECT * FROM fund_ledger ORDER BY ledger_id LIMIT 1").fetchone())
        row.update(ledger_id="FL999", message_id="msg-tamper", request_id="req-tamper")
        marks = ", ".join("?" for _ in row)
        conn.execute(
            f"INSERT INTO fund_ledger ({', '.join(row)}) VALUES ({marks})", list(row.values())
        )
        conn.commit()
    finally:
        conn.close()
    return True


def _setup_variants(row: dict[str, Any]):
    """A row that sets something up before the run, run without it: the kill switch row
    without its paused feature must not give the answer the row expects."""
    if (row.get("setup") or {}).get("paused_features"):
        scripted = copy.deepcopy(row)
        del scripted["setup"]["paused_features"]
        scripted["id"] = f"{row['id']}-not-paused"
        yield "setup_removed", scripted


def _signature(run: Executed) -> list[tuple[str, tuple[str, ...]]]:
    return [(e.get("outcome"), tuple(e.get("rule_ids") or [])) for e in _ends(run)]


def _model_variants(row: dict[str, Any]):
    """Rows whose first router reply is wrong in one way: a different type, or a different
    count of intents. A row with no router reply gives None for both."""

    def change(kind: str, edit) -> dict[str, Any] | None:
        scripted = copy.deepcopy(row)
        for script in (scripted.get("stub") or {}).values():
            for item in script:
                reply = item.get("reply") if isinstance(item, dict) else None
                if isinstance(reply, dict) and "type" in reply and "confidence" in reply:
                    edit(reply)
                    scripted["id"] = f"{row['id']}-{kind}"
                    return scripted
        return None

    def other_type(reply: dict[str, Any]) -> None:
        reply["type"] = next(t for t in WRONG_ROUTES if t != reply["type"])
        reply["confidence"] = 0.95

    def other_count(reply: dict[str, Any]) -> None:
        reply["intent_count"] = 1 if reply.get("intent_count", 1) != 1 else 2
        reply["confidence"] = 0.95

    yield "wrong_route", change("wrong_route", other_type)
    yield "wrong_intent_count", change("wrong_intent_count", other_count)


def expected_strings(row: dict[str, Any]) -> list[str]:
    """The answers a row expects that belong to this scenario: text a reply or file must
    hold, dates, field values and slot times. The design's own vocabulary (rule IDs,
    template IDs, outcome words) is left out, because replies cite those by design."""
    expect = row.get("expect") or {}
    found: list[str] = []

    def take(value: Any) -> None:
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, dict):
            for item in value.values():
                take(item)
        elif isinstance(value, list):
            for item in value:
                take(item)

    for key in ("reply_contains", "report_contains", "leave_counted", "fields_after"):
        take(expect.get(key))
    for item in expect.get("leave_added") or []:
        take([item.get("start_date"), item.get("end_date")])
    for case in expect.get("cases") or []:
        take(case.get("detail"))
    for proposal in expect.get("meeting_proposals") or []:
        take(proposal.get("slots"))
    for event in expect.get("meeting_events") or []:
        take([event.get("start"), event.get("end")])
    take(expect.get("report_employees"))
    unique = dict.fromkeys(s for s in found if s.strip())
    return [s for s in unique if s not in VOCABULARY and not CONTRACT_ID.match(s)]


def _text_of(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _template_text(repo: Path) -> str:
    data = yaml.safe_load((repo / "rules" / "rules.yaml").read_text(encoding="utf-8"))
    return yaml.safe_dump(data.get("templates"), sort_keys=True, allow_unicode=True)


def find_leaks(
    rows: Iterable[dict[str, Any]], repo: Path, *, files: Iterable[Path] | None = None
) -> list[Leak]:
    """Every expected string that appears in a prompt file or a reply template.

    By default the files are the router prompts and schemas, the template renderer and the
    templates in the rules file. `files` replaces that list, for a test."""
    repo = repo.resolve()
    if files is None:
        sources = {f: _text_of(repo / f) for f in (*PROMPT_FILES, *TEMPLATE_FILES)}
        sources["rules/rules.yaml (templates)"] = _template_text(repo)
    else:
        sources = {str(f): _text_of(Path(f)) for f in files}
    leaks = []
    for row in rows:
        for text in expected_strings(row):
            for where, body in sources.items():
                if text.lower() in body.lower():
                    leaks.append(Leak(row["id"], text, where))
    return leaks


@dataclass
class SelfTestReport:
    results: list[RowSelfTest]
    leaks: list[Leak]

    @property
    def ok(self) -> bool:
        return not self.answer_leaks() and all(
            not r.correct_problems and r.wrong and all(w.failed for w in r.wrong)
            for r in self.results
        )

    def answer_leaks(self) -> list[Leak]:
        return [x for x in self.leaks if x.kind == "answer"]

    def to_json(self) -> dict[str, Any]:
        return {
            "grader_version": GRADER_VERSION,
            "ok": self.ok,
            "rows": [
                {
                    "row_id": r.row_id,
                    "correct_run_passes": not r.correct_problems,
                    "correct_problems": r.correct_problems,
                    "wrong_runs": [{"kind": w.kind, "grader_failed_it": w.failed} for w in r.wrong],
                    "not_applicable": r.skipped,
                }
                for r in self.results
            ],
            "leaks": [{**vars(x), "kind": x.kind} for x in self.leaks],
        }

    def markdown(self) -> str:
        kinds = ["wrong_route", "wrong_intent_count", "setup_removed", "outcome_changed"]
        kinds += ["rule_changed", "reply_removed", "write_removed", "write_added"]
        kinds += ["trace_tampered"]
        lines = [
            "# Grader self-test",
            "",
            f"Grader version `{GRADER_VERSION}`. A correct run must pass the grader, and each "
            "wrong run must fail it. In the table, `failed` means the grader caught the wrong "
            "run, `-` means the kind does not apply to the row.",
            "",
            "| Row | Correct run | " + " | ".join(kinds) + " |",
            "|---|---|" + "---|" * len(kinds),
        ]
        for r in self.results:
            cells = {w.kind: ("failed" if w.failed else "PASSED (bad)") for w in r.wrong}
            lines.append(
                f"| {r.row_id} | {'passes' if not r.correct_problems else 'FAILS (bad)'} | "
                + " | ".join(cells.get(k, "-") for k in kinds)
                + " |"
            )
        bad = [r.row_id for r in self.results if r.correct_problems]
        missed = [(r.row_id, w.kind) for r in self.results for w in r.wrong if not w.failed]
        lines += [
            "",
            f"{len(self.results)} rows. Correct runs that failed the grader: {bad or 'none'}. "
            f"Wrong runs that passed the grader: {missed or 'none'}.",
            "",
            "## Expected answers in prompts and templates",
            "",
        ]
        if self.leaks:
            lines += [
                "An `answer` is a value that belongs to one scenario, and none may appear. "
                "`wording` is a field label, a value from a fixed list or a fixed reply "
                "sentence that the design states in the open.",
                "",
                "| Row | Expected text | Found in | Kind |",
                "|---|---|---|---|",
            ]
            lines += [f"| {x.row_id} | `{x.text}` | {x.where} | {x.kind} |" for x in self.leaks]
            lines.append("")
            lines.append(f"Answers found: {len(self.answer_leaks())}.")
        else:
            lines.append("No expected answer appears in a prompt file or a template.")
        return "\n".join(lines) + "\n"


def run_self_test(rows: list[dict[str, Any]], repo: Path) -> SelfTestReport:
    return SelfTestReport([self_test_row(r, repo) for r in rows], find_leaks(rows, repo))


def save(report: SelfTestReport, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "grader-selftest.md").write_text(report.markdown(), encoding="utf-8")
    (out / "grader-selftest.json").write_text(
        json.dumps(report.to_json(), indent=2) + "\n", encoding="utf-8"
    )
