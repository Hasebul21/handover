"""Small builders for inline eval rows, so a test reads like a scenario."""

import json
from pathlib import Path

from hr_steward.runtime.trace import read_trace

REPO = Path(__file__).resolve().parents[2]
MAIL = {
    "E001": "marcus.ellery@acme.example",
    "E005": "jonas.quillan@acme.example",
    "E011": "daniel.ashby@acme.example",
    "E013": "samir.lockett@acme.example",
    "E014": "ingrid.calloway@acme.example",
}
NO_NULLS = {"employee_id_claimed": None, "amount": None, "currency": None, "course_name": None}
COURSE = "Practical Data Modelling"


def mail(n: int, sender: str, body: str, to: str = "skill-funds@acme.example") -> dict:
    return {
        "file": f"20261201T0400{n % 60:02d}Z-{n}.json",
        "message_id": f"msg-{n}",
        "from": sender,
        "to": to,
        "subject": "Skill fund request",
        "date": "2026-12-01T10:05:00+06:00",
        "in_reply_to": None,
        "body": body,
        "attachments": [],
    }


def fund_reply(eid, amount, currency="USD", course=COURSE, **nulls) -> dict:
    return {
        "reply": {
            "employee_id_claimed": eid,
            "amount": amount,
            "currency": currency,
            "course_name": course,
            "injection_suspected": False,
            "null_reasons": {**NO_NULLS, **nulls},
        }
    }


def fund_body(eid: str, amount: str, extra: str = "") -> str:
    return (
        f"Hello, I am {eid}. I would like to use the skill fund for the course "
        f"'{COURSE}'. The fee is {amount}.{(' ' + extra) if extra else ''} Thank you."
    )


def row(row_id: str, inbox: list, stub: dict, expect: dict, setup: dict | None = None) -> dict:
    return {
        "id": row_id,
        "layer": "stub",
        "inbox": inbox,
        "stub": stub,
        "expect": expect,
        "setup": setup or {},
    }


def kept(base: Path, row_id: str):
    """The kept trace records, outbox notices and case files of a row run with `keep`."""
    folder = base / row_id
    records = []
    for path in sorted((folder / "traces").glob("run-*.jsonl")):
        records.extend(read_trace(path).records)
    notices = [
        json.loads(p.read_text()) for p in sorted((folder / "mailbox-outbox").glob("*.json"))
    ]
    cases = [json.loads(p.read_text()) for p in sorted((folder / "outputs-cases").rglob("*.json"))]
    case_paths = sorted(
        p.relative_to(folder / "outputs-cases").as_posix()
        for p in (folder / "outputs-cases").rglob("*.json")
    )
    return records, notices, cases, case_paths
