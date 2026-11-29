"""The README and the rubric lead a judge to `handover verify`, THREATS.md and ARCHITECTURE.md.

A judge has about 15 minutes. The two pages must be one link away from the top of the
README, `handover verify` must come right after the first working run in the quick start,
and each rubric criterion must point at its line of the scorecard and at the saved result
that line names.
"""

import re

from handover.evals import verify as v

from support.workspace import REPO

README = (REPO / "README.md").read_text(encoding="utf-8")
RUBRIC = (REPO / "RUBRIC.md").read_text(encoding="utf-8")
TOP_LINES = 12


def steps() -> list[str]:
    start = README.index("## Quick start for a judge")
    end = README.index("\n## ", start + 1)
    parts = re.split(r"^(?=\d+\. )", README[start:end], flags=re.M)
    return [p for p in parts if re.match(r"\d+\. ", p)]


def test_the_readme_links_the_threat_model_and_the_architecture_near_the_top():
    top = "\n".join(README.splitlines()[:TOP_LINES])
    assert "](THREATS.md)" in top
    assert "](ARCHITECTURE.md)" in top


def test_the_readme_top_has_the_workflow_status_badge():
    top = "\n".join(README.splitlines()[:5])
    assert "actions/workflows/test.yml/badge.svg" in top


def test_verify_is_the_step_right_after_the_first_working_run_in_the_quick_start():
    numbered = steps()
    first_run = next(i for i, s in enumerate(numbered) if "handover run --once --model stub" in s)
    assert "uv run handover verify" in numbered[first_run + 1]


def test_the_quick_start_numbers_run_one_to_n_with_no_gap():
    numbers = [int(re.match(r"(\d+)\.", s).group(1)) for s in steps()]
    assert numbers == list(range(1, len(numbers) + 1))


def test_the_readme_gives_the_measured_time_of_verify_and_it_is_under_five_minutes():
    step = next(s for s in steps() if "uv run handover verify" in s)
    took = re.search(r"took (.+?) seconds", step)
    assert took, "the verify step says how long it took, in seconds"
    seconds = [int(n) for n in re.findall(r"\d+", took.group(1))]
    assert seconds and max(seconds) < 300


def test_the_workflow_runs_the_three_commands_in_order():
    text = (REPO / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
    commands = re.findall(r"^\s+run: (.+)$", text, re.M)
    assert commands[-3:] == ["uv run pytest", "uv run ruff check .", "uv run handover verify"]


def test_each_scorecard_criterion_row_in_the_rubric_points_at_its_scorecard_line():
    for criterion in v.CRITERIA:
        row = next(ln for ln in RUBRIC.splitlines() if ln.startswith(f"| {criterion.name} |"))
        assert "uv run handover verify" in row, criterion.name
        assert f"`{criterion.name}` line" in row, criterion.name
        assert criterion.saved in row, f"{criterion.name} does not name {criterion.saved}"


def test_the_rubric_says_how_to_run_the_scorecard_once():
    assert RUBRIC.count("uv run handover verify") >= len(v.CRITERIA)
    assert "scorecard" in RUBRIC.lower()
