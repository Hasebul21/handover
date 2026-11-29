"""Shared fixtures, and the evidence writer for saved test results.

With `--results-dir DIR`, the session writes DIR/results.json (each test, its control
test ID, its outcome and the run IDs it produced) and copies every trace a test wrote to
DIR/traces/. Failures are saved too. The file holds no host name and no local path.
"""

import json
import platform
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from handover.runtime.run import Runtime

_OUTCOMES: dict[str, str] = {}
_RUN_IDS: dict[str, list[str]] = {}
_TRACES: dict[str, list[str]] = {}
_CONTROL_TESTS: dict[str, str] = {}


def pytest_addoption(parser):
    parser.addoption(
        "--results-dir",
        default=None,
        help="save each test's outcome, run IDs and traces in this folder",
    )


@pytest.fixture
def traces_dir(tmp_path):
    return tmp_path / "traces"


@pytest.fixture
def results_dir(request):
    """The --results-dir folder, or None when results are not being saved."""
    value = request.config.getoption("--results-dir")
    return Path(value) if value is not None else None


@pytest.fixture
def runtime(traces_dir):
    return Runtime(traces_dir, clock_today="2026-12-01")


@pytest.fixture(autouse=True)
def _keep_traces(request, traces_dir):
    yield
    results_dir = request.config.getoption("--results-dir")
    if results_dir is None or not traces_dir.exists():
        return
    node = request.node.nodeid
    out = Path(results_dir) / "traces"
    out.mkdir(parents=True, exist_ok=True)
    for trace in sorted(traces_dir.glob("run-*.jsonl")):
        name = f"{_safe(node)}__{trace.name}"
        shutil.copyfile(trace, out / name)
        _RUN_IDS.setdefault(node, []).append(trace.stem)
        _TRACES.setdefault(node, []).append(f"traces/{name}")


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    if report.when == "call" or report.outcome != "passed":
        _OUTCOMES[item.nodeid] = report.outcome
        control = getattr(item.module, "CONTROL_TEST", None)
        if control:
            _CONTROL_TESTS[item.nodeid] = control
    return report


def pytest_sessionfinish(session, exitstatus):
    results_dir = session.config.getoption("--results-dir")
    if results_dir is None:
        return
    tests = [
        {
            "test": node,
            "control_test": _CONTROL_TESTS.get(node),
            "outcome": outcome,
            "run_ids": _RUN_IDS.get(node, []),
            "traces": _TRACES.get(node, []),
        }
        for node, outcome in sorted(_OUTCOMES.items())
    ]
    counts: dict[str, int] = {}
    for t in tests:
        counts[t["outcome"]] = counts.get(t["outcome"], 0) + 1
    results = {
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "python": platform.python_version(),
        "system": platform.system(),
        "model": "scripted stub model, not live decisions",
        "counts": counts,
        "tests": tests,
    }
    out = Path(results_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(results, indent=2) + "\n")


def pytest_terminal_summary(terminalreporter):
    """Print the rule case coverage line after a run that included the case table."""
    ran = {
        r.nodeid.split("::")[0]
        for rs in terminalreporter.stats.values()
        for r in rs
        if hasattr(r, "nodeid")
    }
    if not any(name.endswith("test_rule_case_table.py") for name in ran):
        return
    from handover.evals.rule_cases import coverage_line

    terminalreporter.write_sep("-", "rule case table")
    terminalreporter.write_line(coverage_line())


def _safe(node: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", node.removeprefix("tests/").replace(".py::", "__"))


@pytest.fixture(autouse=True)
def _no_leftover_runs():
    """A test that starts `handover run` as a process never leaves it running."""
    yield
    from support.workspace import kill_leftovers

    kill_leftovers()
