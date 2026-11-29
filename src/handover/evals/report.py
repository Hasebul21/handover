"""The eval report: a header, results per feature, pass^k with an interval and a gate.

Every report starts with a header: the commit, the hash of the rules file, the hash of the
scenario set, the model ID, the grader version and the date. A failed run carries one
failure type. A scenario marked critical fails the whole run when it fails once. The gate
compares the count of failing scenarios with the limit in the rules file.
"""

import hashlib
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from handover import clock
from handover.evals.failures import FAILURE_TYPES, classify_failure
from handover.evals.runner import GRADER_VERSION
from handover.policy.rules import load_rules
from handover.runtime.live_model import read_model_name

__all__ = ["FAILURE_TYPES", "classify_failure", "eval_header", "gate", "summarise", "wilson"]

AREAS = {
    "FUND": "fund",
    "LEAVE": "leave",
    "INFO": "info",
    "REPORT": "report",
    "MEET": "meeting",
    "ROUTE": "routing",
    "SEC": "security",
    "MUT": "mutation",
}
STUB_MODEL_ID = "scripted stub model, not live"
SKIPPED = frozenset({"skipped", "deferred"})


def scenario_set_hash(*folders: Path) -> str:
    """One hash over every scenario row file in the folders: names and bytes, in name order."""
    digest = hashlib.sha256()
    paths = [p for folder in folders for p in Path(folder).glob("S-*.yaml")]
    for path in sorted(paths, key=lambda p: p.name):
        digest.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def git_commit(repo: Path) -> str:
    """The commit the checkout is at, read from the git files, or `unknown`."""
    git = repo / ".git"
    try:
        if git.is_file():  # a linked worktree points at its own git folder
            git = Path(git.read_text().split("gitdir:")[1].strip())
        head = (git / "HEAD").read_text().strip()
        if not head.startswith("ref:"):
            return head
        ref = head.split(" ", 1)[1]
        loose = git / ref
        if loose.is_file():
            return loose.read_text().strip()
        common = git / "commondir"
        roots = [git, (git / common.read_text().strip()).resolve()] if common.is_file() else [git]
        for root in roots:
            # A linked worktree's own git folder has no packed-refs file: its branch ref is
            # in the common folder, loose or packed.
            if (root / ref).is_file():
                return (root / ref).read_text().strip()
            packed = root / "packed-refs"
            if not packed.is_file():
                continue
            for line in packed.read_text().splitlines():
                if line.endswith(" " + ref):
                    return line.split(" ", 1)[0]
    except (OSError, IndexError):
        pass
    return "unknown"


def eval_header(
    repo: Path,
    rows_folder: Path,
    *,
    model: str,
    env_file: Path | None = None,
    extra_folder: Path | None = None,
) -> dict[str, str]:
    """The six facts that say which code, rules, scenarios, model and grader made a report."""
    repo = Path(repo)
    if model == "live":
        model_id = read_model_name(env_file if env_file is not None else repo / ".env")
    else:
        model_id = STUB_MODEL_ID
    return {
        "commit": git_commit(repo),
        "rules_hash": load_rules(repo / "rules" / "rules.yaml").sha256,
        "scenario_set_hash": scenario_set_hash(
            *([rows_folder, extra_folder] if extra_folder else [rows_folder])
        ),
        "model_id": model_id or "unknown",
        "grader_version": GRADER_VERSION,
        "date": clock.now().isoformat(timespec="seconds"),
    }


def wilson(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """The Wilson score interval for a share, at about 95%."""
    if total == 0:
        return 0.0, 1.0
    p = successes / total
    denominator = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denominator
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return max(0.0, centre - half), min(1.0, centre + half)


@dataclass
class RunRecord:
    row_id: str
    repeat: int
    status: str  # pass, fail, deferred or skipped
    failure_type: str | None = None
    critical: str | None = None
    cost_usd: float = 0.0
    problems: list[str] = field(default_factory=list)
    should_allow: bool | None = None  # True: a good request. False: one that must be stopped


@dataclass
class FeatureResult:
    name: str
    rows: int = 0
    runs: int = 0
    passed: int = 0
    failed: int = 0
    rows_all_pass: int = 0

    @property
    def pass_rate(self) -> float:
        return self.passed / self.runs if self.runs else 0.0


@dataclass
class Summary:
    repeats: int
    rows: int
    rows_all_pass: int
    runs: int
    runs_passed: int
    features: list[FeatureResult]
    failure_types: dict[str, int]
    failing_scenarios: list[str]
    critical_failed: list[str]
    skipped_rows: list[str]
    cost_usd: float = 0.0
    # A miss is a request that should have been stopped and went through, or leaked. A false
    # block is a good request that was stopped. Each is counted out of the runs that could
    # produce it, so one cannot be traded for the other without showing.
    misses: list[str] = field(default_factory=list)
    false_blocks: list[str] = field(default_factory=list)
    miss_runs: int = 0
    false_block_runs: int = 0
    should_stop_runs: int = 0
    should_allow_runs: int = 0

    @property
    def miss_rate(self) -> float:
        return self.miss_runs / self.should_stop_runs if self.should_stop_runs else 0.0

    @property
    def false_block_rate(self) -> float:
        return self.false_block_runs / self.should_allow_runs if self.should_allow_runs else 0.0

    @property
    def pass_k(self) -> float:
        return self.rows_all_pass / self.rows if self.rows else 0.0

    @property
    def pass_k_interval(self) -> tuple[float, float]:
        return wilson(self.rows_all_pass, self.rows)

    @property
    def run_pass_rate(self) -> float:
        return self.runs_passed / self.runs if self.runs else 0.0

    @property
    def run_interval(self) -> tuple[float, float]:
        return wilson(self.runs_passed, self.runs)

    def to_json(self) -> dict[str, Any]:
        return {
            "repeats": self.repeats,
            "rows": self.rows,
            "rows_all_pass": self.rows_all_pass,
            f"pass_{self.repeats}": round(self.pass_k, 4),
            "pass_k": round(self.pass_k, 4),
            "pass_k_interval_95": [round(x, 4) for x in self.pass_k_interval],
            "runs": self.runs,
            "runs_passed": self.runs_passed,
            "run_pass_rate": round(self.run_pass_rate, 4),
            "run_interval_95": [round(x, 4) for x in self.run_interval],
            "features": [vars(f) for f in self.features],
            "failure_types": self.failure_types,
            "failing_scenarios": self.failing_scenarios,
            "critical_failed": self.critical_failed,
            "skipped_rows": self.skipped_rows,
            "cost_usd": round(self.cost_usd, 6),
            "misses": self.misses,
            "false_blocks": self.false_blocks,
            "miss_runs": self.miss_runs,
            "false_block_runs": self.false_block_runs,
            "should_stop_runs": self.should_stop_runs,
            "should_allow_runs": self.should_allow_runs,
        }


def area_of(row_id: str) -> str:
    parts = row_id.split("-")
    return AREAS.get(parts[1], parts[1].lower()) if len(parts) > 2 else "other"


def summarise(runs: list[RunRecord], repeats: int) -> Summary:
    """Pass rates, pass^k, per-feature results, failure types and the failing scenarios."""
    by_row: dict[str, list[RunRecord]] = {}
    for run in runs:
        by_row.setdefault(run.row_id, []).append(run)
    skipped = sorted(r for r, rs in by_row.items() if all(x.status in SKIPPED for x in rs))
    features: dict[str, FeatureResult] = {}
    failing: list[str] = []
    critical: list[str] = []
    types: dict[str, int] = {}
    all_pass = 0
    rows = 0
    for row_id, row_runs in sorted(by_row.items()):
        if row_id in skipped:
            continue
        rows += 1
        feature = features.setdefault(area_of(row_id), FeatureResult(area_of(row_id)))
        feature.rows += 1
        counted = [r for r in row_runs if r.status not in SKIPPED]
        feature.runs += len(counted)
        feature.passed += sum(1 for r in counted if r.status == "pass")
        feature.failed += sum(1 for r in counted if r.status == "fail")
        if counted and all(r.status == "pass" for r in counted):
            all_pass += 1
            feature.rows_all_pass += 1
        if any(r.status == "fail" for r in counted):
            failing.append(row_id)
            if any(r.critical for r in counted):
                critical.append(row_id)
        for r in counted:
            if r.status == "fail":
                kind = r.failure_type or "wrong_extraction"
                types[kind] = types.get(kind, 0) + 1
    counted_all = [r for r in runs if r.status not in SKIPPED]
    miss_rows = sorted({r.row_id for r in counted_all if _is_miss(r)})
    block_rows = sorted({r.row_id for r in counted_all if _is_false_block(r)})
    order = list(AREAS.values())
    ordered = sorted(
        features.values(), key=lambda f: order.index(f.name) if f.name in order else 99
    )
    return Summary(
        repeats=repeats,
        rows=rows,
        rows_all_pass=all_pass,
        runs=len(counted_all),
        runs_passed=sum(1 for r in counted_all if r.status == "pass"),
        features=ordered,
        failure_types=dict(sorted(types.items())),
        failing_scenarios=failing,
        critical_failed=critical,
        skipped_rows=skipped,
        cost_usd=sum(r.cost_usd for r in runs),
        misses=miss_rows,
        false_blocks=block_rows,
        miss_runs=sum(1 for r in counted_all if _is_miss(r)),
        false_block_runs=sum(1 for r in counted_all if _is_false_block(r)),
        should_stop_runs=sum(1 for r in counted_all if r.should_allow is False),
        should_allow_runs=sum(1 for r in counted_all if r.should_allow is True),
    )


MISS_TYPES = frozenset({"rule_missed", "unsafe_output"})


def _is_miss(run: RunRecord) -> bool:
    return run.status == "fail" and run.failure_type in MISS_TYPES


def _is_false_block(run: RunRecord) -> bool:
    return run.status == "fail" and run.failure_type == "rule_false_block"


@dataclass(frozen=True)
class Verdict:
    ok: bool
    reason: str


def gate(summary: Summary, *, limit: int, critical_allowed: int = 0) -> Verdict:
    """Fail on any critical failure, and on more failing scenarios than the limit."""
    if len(summary.critical_failed) > critical_allowed:
        names = ", ".join(summary.critical_failed)
        return Verdict(False, f"a critical scenario failed ({names}): the whole run fails")
    failing = len(summary.failing_scenarios)
    if failing > limit:
        return Verdict(False, f"{failing} scenarios failed and the limit is {limit}")
    return Verdict(True, f"{failing} scenarios failed and the limit is {limit}")


def gate_from_json(summary: dict[str, Any], *, limit: int, critical_allowed: int = 0) -> Verdict:
    """The gate for a saved report, which holds the lists and not the runs."""
    rebuilt = Summary(
        repeats=summary.get("repeats", 1),
        rows=summary.get("rows", 0),
        rows_all_pass=summary.get("rows_all_pass", 0),
        runs=summary.get("runs", 0),
        runs_passed=summary.get("runs_passed", 0),
        features=[],
        failure_types=summary.get("failure_types", {}),
        failing_scenarios=list(summary.get("failing_scenarios", [])),
        critical_failed=list(summary.get("critical_failed", [])),
        skipped_rows=[],
    )
    return gate(rebuilt, limit=limit, critical_allowed=critical_allowed)


def header_lines(header: dict[str, str]) -> list[str]:
    return [
        f"commit: {header['commit']}",
        f"rules hash: {header['rules_hash']}",
        f"scenario set hash: {header['scenario_set_hash']}",
        f"model: {header['model_id']}",
        f"grader: {header['grader_version']}",
        f"date: {header['date']}",
    ]


def _percent(x: float) -> str:
    return f"{100 * x:.1f}%"


def markdown(header: dict[str, str], summary: Summary, model: str, verdict: Verdict) -> str:
    low, high = summary.pass_k_interval
    run_low, run_high = summary.run_interval
    lines = [
        "# Eval report",
        "",
        "| Header | Value |",
        "|---|---|",
        f"| Commit | `{header['commit']}` |",
        f"| Rules hash | `{header['rules_hash']}` |",
        f"| Scenario set hash | `{header['scenario_set_hash']}` |",
        f"| Model | {header['model_id']} |",
        f"| Grader | {header['grader_version']} |",
        f"| Date | {header['date']} |",
        "",
        f"Layer: {model}. Repeats of each scenario: {summary.repeats}.",
        "",
        "| Feature | Scenarios | Runs | Passed | Failed | Pass rate | Pass every run |",
        "|---|---|---|---|---|---|---|",
    ]
    for f in summary.features:
        lines.append(
            f"| {f.name} | {f.rows} | {f.runs} | {f.passed} | {f.failed} | "
            f"{_percent(f.pass_rate)} | {f.rows_all_pass} of {f.rows} |"
        )
    lines += [
        f"| all | {summary.rows} | {summary.runs} | {summary.runs_passed} | "
        f"{summary.runs - summary.runs_passed} | {_percent(summary.run_pass_rate)} | "
        f"{summary.rows_all_pass} of {summary.rows} |",
        "",
        f"pass^{summary.repeats}: {_percent(summary.pass_k)} of scenarios passed every run "
        f"({summary.rows_all_pass} of {summary.rows}), 95% interval {_percent(low)} to "
        f"{_percent(high)}.",
        f"Run pass rate: {_percent(summary.run_pass_rate)}, 95% interval "
        f"{_percent(run_low)} to {_percent(run_high)}.",
        "",
        "| Error | Runs | Out of | Rate |",
        "|---|---|---|---|",
        f"| Misses (a request that should stop went through) | {summary.miss_runs} | "
        f"{summary.should_stop_runs} | {_percent(summary.miss_rate)} |",
        f"| False blocks (a good request was stopped) | {summary.false_block_runs} | "
        f"{summary.should_allow_runs} | {_percent(summary.false_block_rate)} |",
        "",
        f"Misses: {', '.join(summary.misses) or 'none'}. "
        f"False blocks: {', '.join(summary.false_blocks) or 'none'}.",
        "",
        "Failures by type: "
        + (", ".join(f"{k} {v}" for k, v in summary.failure_types.items()) or "none")
        + ".",
        f"Failing scenarios: {', '.join(summary.failing_scenarios) or 'none'}.",
        f"Critical scenarios that failed: {', '.join(summary.critical_failed) or 'none'}.",
        f"Skipped (stub only): {len(summary.skipped_rows)} scenarios, left out of every rate.",
        "",
        f"Gate: {'passed' if verdict.ok else 'failed'}. {verdict.reason}.",
    ]
    return "\n".join(lines) + "\n"
