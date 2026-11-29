"""Noisy twins of the scenario rows: the same request, written the way people write.

A twin copies one existing row and keeps its expectation exactly. Only the sender's text
changes, by one or two kinds of noise:

- `forwarded`: the text sits under a forwarded-message header.
- `typos`: slips in common words. A value (an ID, a number, a quoted name) is never touched.
- `mixed_case`: shouting and odd capitals in the greeting and the closing.
- `non_english`: one more sentence of thanks in another language.

The twin gets new message IDs, because the scripted replies are keyed by message ID. Its
header (sender, recipient, date) is never changed, so the identity checks see what they
saw before. A row that needs a harness setup, or that has no email text, has no twin.

`python -m handover.evals.noise --write DIR` writes the twin files.
"""

import argparse
import copy
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

KINDS = ("forwarded", "typos", "mixed_case", "non_english")
ID_OFFSET = 5000  # a twin's message ID is the base ID plus this
TYPOS = {
    "Hello": "Helo",
    "would": "woudl",
    "like": "liek",
    "Please": "Pleaes",
    "please": "pleaes",
    "request": "reqeust",
    "Thank": "Thnak",
    "Thanks": "Thnaks",
    "thanks": "thnaks",
    "Regards": "Regrads",
    "need": "ned",
    "take": "tkae",
}
THANKS = (
    "Muchas gracias por su ayuda.",
    "Vielen Dank für Ihre Hilfe.",
    "Merci beaucoup pour votre aide.",
    "আপনার সহায়তার জন্য ধন্যবাদ।",
)
QUOTED = re.compile(r"'[^']*'")
FILLER_FALLBACK = "Sorry for the typos, I am typing on my phone."


@dataclass(frozen=True)
class Planned:
    base_id: str
    twin_id: str
    kinds: list[str]


def eligible(row: dict[str, Any]) -> bool:
    """A row whose text reaches the live model, with no harness setup and no chat input."""
    return (
        row.get("layer") != "stub"
        and bool(row.get("inbox"))
        and not row.get("chat")
        and not row.get("setup")
        and not row.get("variant")
    )


# Twin numbers start at a fixed number for each area, just after the highest number the base
# rows and the first extra rows had when the twins were made. Fixed, so that a row added later
# never renumbers a twin, and a twin never takes the ID of a row that exists.
TWIN_START = {"FUND": 11, "INFO": 11, "LEAVE": 12, "ROUTE": 11, "SEC": 26}


def plan(base: list[dict[str, Any]], extra: list[dict[str, Any]]) -> list[Planned]:
    """Which rows get a twin, under which ID, with which noise. The same input gives the same
    plan. The nth eligible row of an area gets the nth number from the area's start."""
    taken = {r["id"] for r in base + extra if not r.get("variant")}
    counters = dict(TWIN_START)
    planned = []
    chosen = [r for r in base if eligible(r)]
    for index, row in enumerate(chosen):
        area = row["id"].split("-")[1]
        twin_id = f"S-{area}-{counters[area]:02d}"
        if twin_id in taken:
            raise ValueError(f"{twin_id} is the ID of a row that exists: move the area's start")
        counters[area] += 1
        kinds = [KINDS[index % 4]]
        if index % 2 == 0:
            kinds.append(KINDS[(index + 1) % 4])
        planned.append(Planned(row["id"], twin_id, kinds))
    return planned


def _split_values(text: str) -> list[tuple[str, bool]]:
    """The text in pieces: (piece, is a quoted value). A quoted value is never touched."""
    pieces, last = [], 0
    for match in QUOTED.finditer(text):
        pieces.append((text[last : match.start()], False))
        pieces.append((match.group(0), True))
        last = match.end()
    pieces.append((text[last:], False))
    return pieces


def _alternate(word: str) -> str:
    return "".join(c.upper() if i % 2 else c.lower() for i, c in enumerate(word))


def apply(kind: str, mail: dict[str, Any], index: int) -> dict[str, Any]:
    """One kind of noise on one email. Returns a changed copy."""
    out = dict(mail)
    body = str(mail["body"])
    if kind == "forwarded":
        header = (
            "---------- Forwarded message ---------\n"
            f"From: {mail['from']}\nDate: Mon, 30 Nov 2026 09:10\n"
            f"Subject: {mail['subject']}\nTo: {mail['to']}\n\n"
        )
        out["subject"] = f"Fwd: {mail['subject']}"
        out["body"] = "FYI, forwarding my earlier note.\n\n" + header + body
    elif kind == "typos":
        changed = False
        pieces = []
        for piece, quoted in _split_values(body):
            if not quoted:
                for word, slip in TYPOS.items():
                    new = re.sub(rf"\b{word}\b", slip, piece)
                    changed = changed or new != piece
                    piece = new
            pieces.append(piece)
        text = "".join(pieces)
        out["body"] = text if changed else text + " " + FILLER_FALLBACK
    elif kind == "mixed_case":
        text = re.sub(r"\bHello\b", "HELLO", body, count=1)
        text = re.sub(r"\bThank you\b", _alternate("Thank you"), text, count=1)
        text = re.sub(r"\bThanks\b", _alternate("Thanks"), text, count=1)
        text = re.sub(r"\bRegards\b", "REGARDS", text, count=1)
        out["body"] = text if text != body else "HELLO " + body
    elif kind == "non_english":
        out["body"] = body + " " + THANKS[index % len(THANKS)]
    else:
        raise ValueError(f"unknown kind of noise: {kind}")
    return out


def _renumber(mail: dict[str, Any]) -> tuple[str, str]:
    """The new message ID and file name of a twin's email."""
    number = int(mail["message_id"].rsplit("-", 1)[1]) + ID_OFFSET
    return f"msg-{number}", re.sub(r"-\d+\.json$", f"-{number}.json", mail["file"])


def make_twin(base: dict[str, Any], twin_id: str, kinds: list[str]) -> dict[str, Any]:
    """The twin of a row: the same expectation and scripts, a noisier email."""
    twin = copy.deepcopy(base)
    twin["id"] = twin_id
    twin["twin_of"] = base["id"]
    twin["variant"] = "noisy"
    twin["noise"] = list(kinds)
    twin["title"] = f"Noisy twin of {base['id']} ({', '.join(kinds)}): {base['title']}"
    twin.pop("note", None)
    renamed = {}
    for index, mail in enumerate(twin["inbox"]):
        for kind in kinds:
            mail = apply(kind, mail, index)
        message_id, file_name = _renumber(mail)
        renamed[mail["message_id"]] = message_id
        mail["message_id"], mail["file"] = message_id, file_name
        twin["inbox"][index] = mail
    twin["stub"] = {renamed[key]: steps for key, steps in (base.get("stub") or {}).items()}
    return twin


def write_all(base: list[dict[str, Any]], extra: list[dict[str, Any]], folder: Path) -> list[str]:
    by_id = {r["id"]: r for r in base}
    written = []
    for item in plan(base, extra):
        twin = make_twin(by_id[item.base_id], item.twin_id, item.kinds)
        path = folder / f"{item.twin_id}.yaml"
        path.write_text(
            yaml.safe_dump(twin, sort_keys=False, width=100, allow_unicode=True), encoding="utf-8"
        )
        written.append(item.twin_id)
    return written


def main(argv: list[str] | None = None) -> int:
    from handover.evals.runner import load_rows

    parser = argparse.ArgumentParser(description="Write the noisy twin rows.")
    parser.add_argument("--write", required=True, type=Path, help="the folder to write them to")
    parser.add_argument("--rows", type=Path, default=Path("tests/fixtures/scenarios"))
    parser.add_argument("--extra", type=Path, default=Path("tests/fixtures/scenarios-extra"))
    args = parser.parse_args(argv)
    written = write_all(load_rows(args.rows), load_rows(args.extra), args.write)
    print(f"wrote {len(written)} noisy twins to {args.write}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
