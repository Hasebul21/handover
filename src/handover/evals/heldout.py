"""The held-out set: scenarios that nothing the agent was tuned on may contain.

A held-out score says how the agent does on requests it was never shaped by. That holds only
while the held-out text stays out of the places that shape it: the prompts, the examples, the
rules text and the lessons (the prompt change log). `leaks` greps for a row's own words in those
places, and a test fails when it finds any.

A row's own words are its message IDs and every sentence of its text that no other row uses.
The registry, `tests/fixtures/held-out.yaml`, is picked by `select`, not by hand: take the rows
that reach the live model and whose own words occur in none of those places, in ID order, and
keep every second one.
"""

import re
from pathlib import Path
from typing import Any

import yaml

HELD_OUT_FILE = Path("tests") / "fixtures" / "held-out.yaml"
EXTRA_ROWS = Path("tests") / "fixtures" / "scenarios-extra"
# Everything that can shape a prompt, show an example, state a rule or record a lesson.
CORPUS = (
    "src/handover/router",
    "src/handover/agent/templates.py",
    "rules/rules.yaml",
    "outputs/examples",
    "traces/examples",
    "tests/fixtures/cassettes",
    "tests/fixtures/mail",
    "tour",
    "README.md",
    "AGENT.md",
    "SAFETY.md",
    "RUBRIC.md",
    "tests/results/prompt-changes.md",
    ".private/design/06-prompt-sketches.md",
)
TEXT_SUFFIXES = {".py", ".yaml", ".yml", ".json", ".jsonl", ".md", ".txt", ".eml", ".csv"}
MIN_SENTENCE = 24
MAX_FILE_BYTES = 5_000_000
SENTENCES = re.compile(r"(?<=[.!?])\s+|\n")


def normalise(text: str) -> str:
    """Lower case, one space between words."""
    return " ".join(str(text).lower().split())


def load(repo: Path) -> list[str]:
    """The held-out row IDs, from the registry."""
    data = yaml.safe_load((Path(repo) / HELD_OUT_FILE).read_text(encoding="utf-8")) or {}
    return list(data.get("held_out") or [])


def corpus(repo: Path) -> list[Path]:
    """Every file of the places a held-out row must stay out of."""
    files: list[Path] = []
    for name in CORPUS:
        path = Path(repo) / name
        if path.is_file():
            files.append(path)
        elif path.is_dir():
            files.extend(
                p
                for p in sorted(path.rglob("*"))
                if p.is_file() and p.suffix in TEXT_SUFFIXES and "__pycache__" not in p.parts
            )
    return files


def _texts(row: dict[str, Any]) -> list[str]:
    items = (row.get("inbox") or []) + (row.get("chat") or [])
    return [str(i.get(k)) for i in items for k in ("body", "text") if i.get(k)]


def phrases(row: dict[str, Any], rows: list[dict[str, Any]], held_out: list[str]) -> list[str]:
    """The words that belong to this row alone: its message IDs, and each sentence that no
    other row (apart from its own twins) uses. Normalised, so case and line breaks do not hide
    a leak. A twin of the row is skipped, because a twin copies the text on purpose."""
    others = " ".join(
        normalise(t)
        for r in rows
        if r["id"] != row["id"] and r.get("twin_of") != row["id"]
        for t in _texts(r)
    )
    found = [
        str(i["message_id"]).lower()
        for i in (row.get("inbox") or []) + (row.get("chat") or [])
        if i.get("message_id")
    ]
    for text in _texts(row):
        for sentence in SENTENCES.split(normalise(text).replace("\n", " ")):
            sentence = sentence.strip()
            if len(sentence) >= MIN_SENTENCE and sentence not in others:
                found.append(sentence)
    return list(dict.fromkeys(found))


def leaks(repo: Path, by_row: dict[str, list[str]]) -> list[tuple[str, str, str]]:
    """Each place a row's own words occur in the corpus: (row ID, the start of the phrase,
    the file). A held-out row must have none."""
    found = []
    for path in corpus(repo):
        if path.stat().st_size > MAX_FILE_BYTES:
            continue
        text = normalise(path.read_text(encoding="utf-8", errors="replace"))
        relative = str(path.relative_to(repo))
        for row_id, words in by_row.items():
            for phrase in words:
                if phrase in text:
                    found.append((row_id, phrase[:40], relative))
    return found


def select(base: list[dict[str, Any]], repo: Path) -> list[str]:
    """The registry by its stated rule: live-capable base rows with no leak, in ID order,
    every second one starting with the second."""
    from handover.evals.runner import load_rows

    repo = Path(repo)
    extra = load_rows(repo / EXTRA_ROWS) if (repo / EXTRA_ROWS).is_dir() else []
    everything = base + extra
    clean = []
    for row in sorted(base, key=lambda r: r["id"]):
        if row.get("layer") not in {"both", "live"} or row.get("variant"):
            continue
        if not leaks(repo, {row["id"]: phrases(row, everything, [])}):
            clean.append(row["id"])
    return clean[1::2]
