"""The prompt change log: a row each time a prompt changes and the held-out set was run.

`tests/results/prompt-changes.md` holds one table. A row names the prompt, the hash of its text,
the held-out score before the change, the score after it, and whether the change was kept or
reverted. `handover prompt-log` compares each prompt's current hash with the last kept one and
appends a row for each prompt that changed. It needs a held-out eval report made on the live
model, because a scripted model ignores the prompt and so measures nothing about it.

The baseline of a change is the score of the last kept row, so a reverted change never moves it.
A change is kept when its score is at least the baseline and reverted when it is lower. The
script records the verdict. Putting the old prompt back in the code is the job of whoever
changed it, and `uncovered` fails a test until the code and the log agree.
"""

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

from handover.evals import heldout

LOG_PATH = Path("tests") / "results" / "prompt-changes.md"
FIRST = "none, first row"
HEADER = "| Prompt ID | Hash | Held-out score before | Held-out score after | Decision | Run |"
SEPARATOR = "|---|---|---|---|---|---|"
SCORE = re.compile(r"\((\d+) of (\d+)\)")
INTRO = """# Prompt change log

One row each time a prompt changes and the held-out set was run. The held-out set is the rows in
`tests/fixtures/held-out.yaml`, which no prompt, example, rule text or lesson may contain.

- **Hash:** SHA-256 of the prompt as `tests/snapshots/prompts/PROMPT_ID.txt` renders it.
- **Score:** runs passed out of runs, on the live model. One eval run exercises every prompt, so the
  rows written by one run share a score.
- **Decision:** `kept` when the score after is at least the score before, `reverted` when it is
  lower. The score before is the score of the last kept row. A reverted change does not move it.
- **Add rows:** `handover eval --model live --held-out --save DIR`, then
  `handover prompt-log --report DIR/eval-live.json`. A test fails while a prompt in the code has no
  kept row with its hash.

"""

# The fixed email and nonce of the prompt snapshots, so a hash here is the hash of a snapshot.
NONCE = "0123456789ab"
CHANNEL = "inbox:hr-requests@acme.example"
SAMPLE_EMAIL = "Hello, I am E006. I need annual leave on 14 December. Thanks."


class PromptLogError(Exception):
    """The log cannot be written, and the message says what to run first."""


@dataclass(frozen=True)
class Row:
    prompt_id: str
    hash: str
    before: str
    after: str
    decision: str
    run: str

    def line(self) -> str:
        return (
            f"| {self.prompt_id} | `{self.hash}` | {self.before} | {self.after} | "
            f"{self.decision} | {self.run} |"
        )


def _render(request) -> str:
    parts = [f"schema_name: {request.schema_name}", f"max_tokens: {request.max_tokens}"]
    parts.append("schema: " + json.dumps(request.schema, sort_keys=True))
    for index, m in enumerate(request.messages, start=1):
        parts.append(f"--- message {index} [{m['role']}] ---\n{m['content']}")
    return "\n".join(parts) + "\n"


def current_hashes() -> dict[str, str]:
    """The hash of every prompt as the code builds it, by prompt ID."""
    from handover.router.prompts import (
        EXTRACTION_TASKS,
        Message,
        build_extract_request,
        build_repair_request,
        build_reread_request,
        build_route_request,
    )
    from handover.router.schemas import EXTRACTION_SCHEMAS
    from handover.runtime.untrusted import Untrusted

    message = Message(channel=CHANNEL, body=Untrusted(SAMPLE_EMAIL), subject=Untrusted("Leave"))
    route = build_route_request(message, NONCE)
    built = {"P-ROUTE": route}
    for name, task in EXTRACTION_TASKS.items():
        built[task.prompt_id] = build_extract_request(
            task, EXTRACTION_SCHEMAS[name], message, NONCE
        )
    built["P-REPAIR"] = build_repair_request(route, message, ["$ | not_json"], "oops", 1, NONCE)
    # The second reading is the information extraction with the note; one ID covers the note.
    built["P-REREAD"] = build_reread_request(
        EXTRACTION_TASKS["info_update"], EXTRACTION_SCHEMAS["info_update"], message, NONCE
    )
    return {
        prompt_id: hashlib.sha256(_render(request).encode("utf-8")).hexdigest()
        for prompt_id, request in sorted(built.items())
    }


def read_rows(log: Path) -> list[Row]:
    if not Path(log).is_file():
        return []
    rows = []
    for line in Path(log).read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("| P-") and len(cells) == 6:
            rows.append(Row(cells[0], cells[1].strip("`"), *cells[2:]))
    return rows


def write_rows(log: Path, rows: list[Row]) -> None:
    log = Path(log)
    log.parent.mkdir(parents=True, exist_ok=True)
    table = "\n".join([HEADER, SEPARATOR, *(r.line() for r in rows)])
    log.write_text(INTRO + table + "\n", encoding="utf-8")


def last_kept(rows: list[Row]) -> dict[str, Row]:
    return {r.prompt_id: r for r in rows if r.decision == "kept"}


def uncovered(log: Path, hashes: dict[str, str]) -> list[str]:
    """The prompts whose current hash is not the hash of their last kept row."""
    kept = last_kept(read_rows(log))
    return sorted(p for p, h in hashes.items() if p not in kept or kept[p].hash != h)


def _ratio(score: str) -> float:
    match = SCORE.search(score)
    return int(match.group(1)) / int(match.group(2)) if match else 0.0


def _score_of(report: Path | None, allow_stub: bool, repo: Path) -> tuple[str, str]:
    """The held-out score in an eval report, and a short note on the run it came from."""
    if report is None or not Path(report).is_file():
        raise PromptLogError(
            "a prompt changed, so the held-out set must run first: "
            "`handover eval --model live --held-out --save DIR`, "
            "then pass --report DIR/eval-live.json"
        )
    data = json.loads(Path(report).read_text(encoding="utf-8"))
    if data.get("model") != "live" and not allow_stub:
        raise PromptLogError(
            "the report is not a live run. A scripted model ignores the prompt, so it measures "
            "nothing about it. Run the held-out set on the live model"
        )
    runs = data.get("runs") or []
    expected = set(heldout.load(repo))
    seen = {r["row_id"] for r in runs}
    if seen != expected or any(r["status"] not in ("pass", "fail") for r in runs):
        raise PromptLogError(
            "the report is not the whole held-out set: "
            f"{len(seen & expected)} of {len(expected)} held-out rows ran"
            + (f", and {len(seen - expected)} other rows ran" if seen - expected else "")
        )
    passed = sum(1 for r in runs if r["status"] == "pass")
    score = f"{100 * passed / len(runs):.1f}% ({passed} of {len(runs)})"
    try:
        where = str(Path(report).resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        where = Path(report).name
    note = where if data.get("model") == "live" else f"{where} (stub, not a measure of the prompt)"
    return score, note


def append(
    log: Path,
    report: Path | None,
    hashes: dict[str, str] | None = None,
    *,
    allow_stub: bool = False,
    repo: Path | None = None,
) -> list[Row]:
    """Add a row for each prompt whose hash is not its last kept hash. Returns the new rows."""
    hashes = current_hashes() if hashes is None else hashes
    repo = repo or Path(__file__).resolve().parents[3]
    rows = read_rows(log)
    kept = last_kept(rows)
    changed = [p for p, h in sorted(hashes.items()) if p not in kept or kept[p].hash != h]
    if not changed:
        return []
    score, note = _score_of(report, allow_stub, repo)
    baseline = next((r.after for r in reversed(rows) if r.decision == "kept"), None)
    decision = "kept" if baseline is None or _ratio(score) >= _ratio(baseline) else "reverted"
    added = [Row(p, hashes[p], baseline or FIRST, score, decision, note) for p in changed]
    write_rows(log, rows + added)
    return added
