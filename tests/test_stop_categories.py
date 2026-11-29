"""Stop categories: every request that does not complete ends with exactly one category.

The categories are a fixed list in the rules file. The category is written on the
`request_end` record by code, from the outcome, the cause and the rules named there, and
never by the model. A request that completes carries none.
"""

import re
from pathlib import Path

import pytest

from handover.evals.runner import load_rows, run_row
from handover.policy.rules import load_rules
from handover.policy.stop_categories import CATEGORY_NAMES, stop_category
from handover.runtime.recovery import recover_run
from handover.runtime.stub_model import ScriptedModel
from handover.runtime.tools import ToolRegistry
from handover.runtime.trace import TraceWriter, read_trace

from support.workspace import all_records, drop, make_workspace, run_cli

REPO = Path(__file__).resolve().parents[1]
RULES = load_rules(REPO / "rules" / "rules.yaml")
REQUIRED = (
    "rule_denied",
    "budget_exhausted",
    "needs_hr",
    "invalid_input",
    "kill_switch",
    "model_unavailable",
)


def test_the_rules_file_holds_the_fixed_list_of_stop_categories():
    listed = list(RULES.data.stop_categories.categories)
    assert set(REQUIRED) <= set(listed)
    assert len(listed) == len(set(listed))
    assert tuple(listed) == CATEGORY_NAMES


def test_every_category_has_a_plain_meaning():
    meanings = RULES.data.stop_categories.meaning
    assert set(meanings) == set(RULES.data.stop_categories.categories)
    assert all(len(text) > 20 for text in meanings.values())


@pytest.mark.parametrize(
    ("outcome", "cause", "rule_ids", "category"),
    [
        ("completed", None, ["FUND-06"], None),
        ("declined", None, ["FUND-02"], "rule_denied"),
        ("declined", None, ["ID-01", "ID-03"], "rule_denied"),
        ("declined", None, ["BUDGET-08"], "invalid_input"),
        ("declined", None, ["INFO-07"], "invalid_input"),
        ("needs_info", None, ["FUND-05"], "invalid_input"),
        ("escalated", None, ["LEAVE-03"], "needs_hr"),
        ("escalated", "paused", ["BUDGET-11"], "budget_exhausted"),
        ("failed", "budget", ["BUDGET-06"], "budget_exhausted"),
        ("failed", "queue_expired", ["BUDGET-13"], "budget_exhausted"),
        ("failed", "paused", ["BUDGET-11"], "budget_exhausted"),
        ("failed", "model_unavailable", [], "model_unavailable"),
        ("failed", "schema_invalid", [], "invalid_input"),
        ("failed", "unreadable", [], "invalid_input"),
        ("failed", "tool", ["ID-04"], "system_failure"),
        ("failed", "crash", [], "system_failure"),
        ("failed", "totals_unreconciled", ["REPORT-05"], "system_failure"),
        ("cancelled", "stop", ["STOP-01"], "kill_switch"),
        ("cancelled", "feature_paused", ["STOP-02"], "kill_switch"),
        ("cancelled", "switched_off", ["STOP-03"], "kill_switch"),
        ("cancelled", "queue_full", ["BUDGET-12"], "budget_exhausted"),
    ],
)
def test_the_category_follows_from_the_outcome_the_cause_and_the_rules(
    outcome, cause, rule_ids, category
):
    assert stop_category(outcome, cause, rule_ids) == category


def test_an_unknown_outcome_has_no_category_and_is_refused():
    with pytest.raises(ValueError):
        stop_category("exploded", None, [])


# --- the refused and recovered request_end records are written outside Run.end_request ---


def _start(runtime):
    return runtime.start_run(model=ScriptedModel([]), tools=ToolRegistry(), rules=RULES)


def test_a_request_refused_by_the_open_breaker_ends_with_budget_exhausted(runtime):
    run = _start(runtime)
    for n in range(3):
        rid = f"req-20261201-{n + 1:04d}"
        assert run.start_request(rid)
        run.end_request(rid, "failed", cause="schema_invalid")
    assert not run.start_request("req-20261201-0004")
    end = _ends(run.trace_path)[-1]
    assert end["request_id"] == "req-20261201-0004"
    assert end["cause"] == "budget"
    assert end["stop_category"] == "budget_exhausted"


def test_a_request_closed_by_crash_recovery_ends_with_a_category(tmp_path):
    path = tmp_path / "run-20261201-0001.jsonl"
    writer = TraceWriter.create(path, "run-20261201-0001")
    writer.append(
        {"type": "control", "control": "request_start", "request_id": "req-20261201-0001"}
    )
    writer.close()
    assert recover_run(path, "run-20261201-0001") is not None
    end = _ends(path)[0]
    assert end["cause"] == "crash"
    assert end["stop_category"] in CATEGORY_NAMES


def test_a_completed_request_carries_no_category(runtime):
    run = _start(runtime)
    assert run.start_request("req-20261201-0001")
    run.end_request("req-20261201-0001", "completed", rule_ids=["FUND-06"])
    assert "stop_category" not in _ends(run.trace_path)[-1]


# --- every scenario row on the stub: one category on every stopped request ---


@pytest.fixture(scope="module")
def stub_runs(tmp_path_factory):
    """Every runnable row, run once on the stub model, each in its own folder."""
    runs = {}
    base = tmp_path_factory.mktemp("stop-categories")
    for row in load_rows(REPO / "tests" / "fixtures" / "scenarios"):
        if row.get("deferred"):
            continue
        root = base / row["id"]
        root.mkdir()
        result = run_row(row, REPO, workspace=root)
        runs[row["id"]] = (result, root)
    return runs


def _ends(path: Path) -> list[dict]:
    return [r for r in read_trace(path).records if r.get("control") == "request_end"]


def _all_ends(root: Path) -> list[dict]:
    ends = []
    for trace in sorted((root / "traces").glob("run-*.jsonl")):
        ends += _ends(trace)
    return ends


def test_every_stopped_request_in_every_row_ends_with_exactly_one_category(stub_runs):
    seen_outcomes = set()
    seen_categories = set()
    for row_id, (_, root) in stub_runs.items():
        for end in _all_ends(root):
            seen_outcomes.add(end["outcome"])
            if end["outcome"] == "completed":
                assert "stop_category" not in end, f"{row_id}: completed with a category"
                continue
            category = end.get("stop_category")
            assert isinstance(category, str), f"{row_id} {end['request_id']}: no category"
            assert category in CATEGORY_NAMES, f"{row_id}: {category} is not on the list"
            seen_categories.add(category)
    # The rows reach every outcome a stub run can end in, and these categories. A kill switch
    # needs a person at the command line, so the test after this one runs a real pause.
    assert {"completed", "declined", "escalated", "needs_info", "failed"} <= seen_outcomes
    assert {"rule_denied", "needs_hr", "invalid_input"} <= seen_categories


def test_a_paused_feature_ends_its_request_with_the_kill_switch_category(tmp_path):
    row = next(
        r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios") if r["id"] == "S-FUND-01"
    )
    ws = make_workspace(tmp_path, stub=row["stub"])
    for item in row["inbox"]:
        drop(ws, item)
    paused = run_cli(ws, "pause", "fund")
    assert paused.returncode == 0, paused.stdout + paused.stderr
    ran = run_cli(ws, "run", "--once", "--model", "stub")
    assert ran.returncode == 0, ran.stdout + ran.stderr
    ends = [r for r in all_records(ws) if r.get("control") == "request_end"]
    assert [e["outcome"] for e in ends] == ["cancelled"]
    assert ends[0]["cause"] == "feature_paused"
    assert ends[0]["stop_category"] == "kill_switch"


def test_the_category_matches_the_pure_function_on_every_request_end(stub_runs):
    for row_id, (_, root) in stub_runs.items():
        for end in _all_ends(root):
            expected = stop_category(end["outcome"], end.get("cause"), end.get("rule_ids") or [])
            assert end.get("stop_category") == expected, f"{row_id} {end['request_id']}"


def test_no_trace_record_holds_two_categories(stub_runs):
    pattern = re.compile(r'"stop_category"')
    for row_id, (_, root) in stub_runs.items():
        for trace in (root / "traces").glob("run-*.jsonl"):
            for line in trace.read_text(encoding="utf-8").splitlines():
                assert len(pattern.findall(line)) <= 1, f"{row_id}: {line[:80]}"
