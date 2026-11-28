"""Hackathon hygiene: the rubric file, the README sections on what is stubbed and what the
limits are, and the note on why the design is one agent. Each is checked as a reader would
use it: the sections exist, they answer their questions, and every link in the rubric
points at a file that exists."""

import re

from support.workspace import REPO

CRITERIA = [
    "Autonomy",
    "Usefulness",
    "Reliability",
    "Engineering",
    "Demo",
]
SAFETY = ["guardrails", "live monitoring", "kill switch", "audit trail"]


def section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, f"no section '## {heading}'"
    return match.group(1)


def test_the_rubric_lists_each_published_criterion_with_its_weight_and_a_score():
    text = (REPO / "RUBRIC.md").read_text(encoding="utf-8")
    weights = {"Autonomy": 30, "Usefulness": 25, "Reliability": 20, "Engineering": 15, "Demo": 10}
    for name, weight in weights.items():
        row = next(line for line in text.splitlines() if line.startswith(f"| {name} |"))
        assert f"{weight}%" in row, name
        assert re.search(r"\d of 5", row), f"{name} has no score on the 5-point scale"
    assert sum(weights.values()) == 100
    for control in SAFETY:
        assert any(line.startswith(f"| Safety: {control} |") for line in text.splitlines()), control


def test_each_criterion_names_where_the_product_shows_it():
    text = (REPO / "RUBRIC.md").read_text(encoding="utf-8")
    for name in CRITERIA:
        row = next(line for line in text.splitlines() if line.startswith(f"| {name} |"))
        cells = [c.strip() for c in row.strip("|").split("|")]
        assert len(cells) == 6 and all(cells), name
        assert len(cells[3]) > 40, f"{name}: the 'where shown' cell is too thin"


def test_every_link_in_the_rubric_points_at_a_file_that_exists():
    text = (REPO / "RUBRIC.md").read_text(encoding="utf-8")
    links = re.findall(r"\]\(([^)#]+)\)", text)
    assert links
    missing = [link for link in links if not (REPO / link).exists()]
    assert not missing, missing


def test_the_rubric_score_arithmetic_is_the_stated_weighted_average():
    text = (REPO / "RUBRIC.md").read_text(encoding="utf-8")
    scores = {}
    for name, weight in {
        "Autonomy": 30,
        "Usefulness": 25,
        "Reliability": 20,
        "Engineering": 15,
        "Demo": 10,
    }.items():
        row = next(line for line in text.splitlines() if line.startswith(f"| {name} |"))
        scores[name] = (int(re.search(r"(\d) of 5", row).group(1)), weight)
    total = sum(s * w for s, w in scores.values()) / 5
    assert f"{total:.0f}%" in text


def test_the_readme_says_what_is_stubbed():
    text = (REPO / "README.md").read_text(encoding="utf-8")
    body = section(text, "What is stubbed")
    for part in ("HR system", "mail", "model", "sender", "latency"):
        assert part.lower() in body.lower(), part
    assert "real" in body.lower()


def test_the_readme_known_limits_say_who_it_is_for_what_was_built_and_what_breaks_first():
    text = (REPO / "README.md").read_text(encoding="utf-8")
    body = section(text, "Known limits")
    for label in ("Who it is for", "What was built", "What breaks first"):
        assert f"**{label}:**" in body, label
    breaks = body[body.index("**What breaks first:**") :]
    assert len(re.findall(r"^\d\. ", breaks, re.M)) >= 3
    # Each limit points at where it shows.
    assert breaks.count("`") >= 6


def test_the_readme_has_a_short_note_on_why_one_agent():
    text = (REPO / "README.md").read_text(encoding="utf-8")
    body = section(text, "Why one agent")
    assert len(body.split()) <= 220
    assert "router" in body.lower() and "agents" in body.lower()
    for reason in ("trace", "kill switch", "permission"):
        assert reason in body.lower(), reason
