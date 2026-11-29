"""The rule mutation test.

For each rule ID, find the setting the rules file ties to it (`rule_index`), make a mutant,
write the mutant to a temporary copy and run the scenario rows on the scripted stub model
against that copy. The shipped rules file is never opened for writing.

- A rule is **killed** when at least one row fails under a mutant of it.
- A mutant that every row passes is a **survivor**: the rule can be removed and nothing
  notices.
- The start-up check refuses most mutated files, because the rules file is pinned to the
  design. A refused mutant could never run, so no row could fail. To test the rule and not the
  check, the mutant is then applied to the rules after start-up has read the shipped copy, and
  the rows run against that. The result says that start-up refused the file (`refused`).

Mutants: a switch is inverted, a number is zeroed or made unbounded, a list is emptied, a
word is replaced by another allowed word, and a table is mutated one setting at a time.
"""

import copy
import dataclasses
import signal
import tempfile
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from handover.evals.runner import run_row
from handover.policy.rules import RulesError, load_rules

UNBOUNDED = 10**9
ROW_SECONDS = 90  # a row that runs longer than this under a mutant counts as failed
MAX_PER_RULE = 6  # a table gives one mutant per setting, up to this many
# A word setting is replaced by another word the rules file accepts for it.
ALTERNATIVES = {
    "needs_info": "declined",
    "declined": "escalated",
    "escalated": "declined",
    "completed": "declined",
    "allowlist": "open",
    "deny": "allow",
    "allow": "deny",
    "fixed": "system",
    "email_date": "today",
    "mail_header": "from_line",
    "calendar_year": "rolling_year",
    "code_wins": "stated_wins",
    "working_days_by_code": "stated_by_sender",
    "remaining_at_least_request": "always",
    "agent": "always_escalate",
    "previous_full_month": "current_month",
    "chat": "email",
    "inbox": "chat",
}


@dataclass(frozen=True)
class Mutant:
    rule_id: str
    operator: str  # inverted, zeroed, unbounded, emptied or replaced
    path: str  # dotted path of the setting in the rules file
    before: Any
    after: Any


@dataclass
class MutantResult:
    rule_id: str
    operator: str
    status: str  # killed or survived
    failing_rows: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    path: str = ""
    rows_run: int = 0
    refused: bool = False  # start-up refused the mutated file, so it was applied after start-up
    setting_read: bool | None = None  # does any row make code read this setting


@dataclass
class RuleResult:
    rule_id: str
    mutants: list[MutantResult]

    @property
    def status(self) -> str:
        return "killed" if any(m.status == "killed" for m in self.mutants) else "survived"

    @property
    def unread(self) -> bool:
        """No mutant of the rule changes a setting that code reads."""
        return all(m.setting_read is False for m in self.mutants)

    @property
    def only_by_force(self) -> bool:
        """Start-up refused every mutant of the rule: the file cannot disable it."""
        return all(m.refused for m in self.mutants)


@dataclass
class Summary:
    rules: list[RuleResult]

    def _ids(self, status: str) -> list[str]:
        return [r.rule_id for r in self.rules if r.status == status]

    @property
    def killed(self) -> list[str]:
        return self._ids("killed")

    @property
    def survivors(self) -> list[str]:
        return self._ids("survived")

    @property
    def unread_survivors(self) -> list[str]:
        """Survivors whose settings no code reads: the value is pinned by the schema and the
        rule is decided in code, so no change to the setting can change a result."""
        return [r.rule_id for r in self.rules if r.status == "survived" and r.unread]

    @property
    def read_survivors(self) -> list[str]:
        """Survivors whose settings code reads, so a row could catch a change and none does."""
        return [r.rule_id for r in self.rules if r.status == "survived" and not r.unread]

    @property
    def refused(self) -> list[str]:
        """Rules whose every mutated file start-up refuses."""
        return [r.rule_id for r in self.rules if r.only_by_force]

    def line(self) -> str:
        return f"rules killed by a scenario: {len(self.killed)} of {len(self.rules)}"

    def markdown(self, documented: dict[str, str] | None = None) -> str:
        documented = documented or {}
        lines = [
            "# Rule mutation test",
            "",
            self.line(),
            "",
            f"survivors: {', '.join(self.survivors) or 'none'}",
            "survivors whose setting no code reads: "
            f"{len(self.unread_survivors)} ({', '.join(self.unread_survivors) or 'none'})",
            "survivors whose setting code reads: "
            f"{len(self.read_survivors)} ({', '.join(self.read_survivors) or 'none'})",
            f"survivors with a documented reason: {', '.join(sorted(documented)) or 'none'}",
            f"start-up refuses every mutated file of {len(self.refused)} rules; "
            "those were applied after start-up",
            "",
            "| Rule | Result | Mutants | First failing row | Read by code |",
            "|---|---|---|---|---|",
        ]
        for rule in self.rules:
            parts = [
                f"`{m.path}` {m.operator}: {m.status}"
                + (" (start-up refused)" if m.refused else "")
                for m in rule.mutants
            ]
            first = next((m.failing_rows[0] for m in rule.mutants if m.failing_rows), "-")
            read = "no" if rule.unread else "yes"
            lines.append(
                f"| {rule.rule_id} | {rule.status} | {'; '.join(parts)} | {first} | {read} |"
            )
        return "\n".join(lines) + "\n"

    def to_json(self, documented: dict[str, str] | None = None) -> dict[str, Any]:
        return {
            "line": self.line(),
            "killed": self.killed,
            "survivors": self.survivors,
            "unread_survivors": self.unread_survivors,
            "read_survivors": self.read_survivors,
            "documented_survivors": documented or {},
            "refused": self.refused,
            "rules": [
                {
                    "rule_id": r.rule_id,
                    "status": r.status,
                    "mutants": [
                        {
                            "path": m.path,
                            "operator": m.operator,
                            "status": m.status,
                            "refused_by_startup": m.refused,
                            "setting_read": m.setting_read,
                            "failing_rows": m.failing_rows,
                            "rows_run": m.rows_run,
                            "problems": m.problems,
                        }
                        for m in r.mutants
                    ],
                }
                for r in self.rules
            ],
        }


DOCUMENTED = Path("tests") / "fixtures" / "mutation" / "documented-survivors.yaml"


def documented_survivors(repo: Path) -> dict[str, str]:
    """The survivors that a person has explained: rule ID to the reason no case can catch it."""
    path = repo / DOCUMENTED
    if not path.is_file():
        return {}
    return dict(yaml.safe_load(path.read_text(encoding="utf-8")) or {})


def _lookup(data: dict[str, Any], path: str) -> Any:
    node: Any = data
    for part in path.split("."):
        node = node[part]
    return node


def _set(data: dict[str, Any], path: str, value: Any) -> None:
    *parents, last = path.split(".")
    node: Any = data
    for part in parents:
        node = node[part]
    node[last] = value


def _scalar_or_list(rule_id: str, path: str, value: Any) -> list[Mutant]:
    if isinstance(value, bool):
        return [Mutant(rule_id, "inverted", path, value, not value)]
    if isinstance(value, int | float):
        found = []
        if value != 0:
            found.append(Mutant(rule_id, "zeroed", path, value, type(value)(0)))
        found.append(Mutant(rule_id, "unbounded", path, value, type(value)(UNBOUNDED)))
        return [m for m in found if m.after != m.before]
    if isinstance(value, list):
        return [Mutant(rule_id, "emptied", path, value, [])] if value else []
    if isinstance(value, str):
        return [Mutant(rule_id, "replaced", path, value, ALTERNATIVES.get(value, "mutated"))]
    return []


def mutants_for(rule_id: str, data: dict[str, Any]) -> list[Mutant]:
    """The mutants of one rule: the setting that `rule_index` names, changed in each way."""
    path = data["rule_index"][rule_id]
    value = _lookup(data, path)
    if not isinstance(value, dict):
        return _scalar_or_list(rule_id, path, value)
    found: list[Mutant] = []
    for key, inner in value.items():
        found += _scalar_or_list(rule_id, f"{path}.{key}", inner)
    if found:
        return found[:MAX_PER_RULE]
    return [Mutant(rule_id, "emptied", path, value, {})] if value else []


def write_mutant(mutant: Mutant, data: dict[str, Any], folder: Path) -> Path:
    """Write the rules file with the mutant applied to `folder/rules.yaml`."""
    changed = copy.deepcopy(data)
    _set(changed, mutant.path, copy.deepcopy(mutant.after))
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "rules.yaml"
    target.write_text(
        yaml.safe_dump(changed, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    return target


def _walk(node: Any, part: str) -> Any:
    return node[part] if isinstance(node, dict) else getattr(node, part)


def _force(rules: Any, mutant: Mutant) -> None:
    """Apply a mutant to rules that start-up has already accepted. The models are frozen, so
    the field is set below the freeze."""
    *parents, last = mutant.path.split(".")
    for target in (rules.data, rules.raw):
        node = target
        for part in parents:
            node = _walk(node, part)
        if isinstance(node, dict):
            node[last] = copy.deepcopy(mutant.after)
        else:
            object.__setattr__(node, last, copy.deepcopy(mutant.after))


@contextmanager
def _forced(mutant: Mutant):
    """For the length of the block, the loop's start-up returns rules with the mutant applied."""
    from handover.agent import loop

    original = loop.load_startup

    def mutated(*args: Any, **kwargs: Any):
        startup = original(*args, **kwargs)
        _force(startup.rules, mutant)
        if mutant.path == "budgets.cost_cap_usd_per_run":
            # Start-up has already worked out the cap in force from the file's cap.
            startup = dataclasses.replace(startup, cost_cap_usd=mutant.after)
        return startup

    loop.load_startup = mutated
    try:
        yield
    finally:
        loop.load_startup = original


@contextmanager
def _time_limit(seconds: int):
    def stop(signum: int, frame: Any) -> None:
        raise TimeoutError

    previous = signal.signal(signal.SIGALRM, stop)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def setting_key(path: str) -> tuple[str, str]:
    """The model class and field that hold the setting at a dotted path in the rules file."""
    from pydantic import BaseModel

    from handover.policy.schema import RulesDocument

    model: Any = RulesDocument
    key = ("RulesDocument", path.split(".")[0])
    for part in path.split("."):
        fields = getattr(model, "model_fields", None)
        if not fields or part not in fields:
            break
        key = (model.__name__, part)
        model = fields[part].annotation
        if not (isinstance(model, type) and issubclass(model, BaseModel)):
            break
    return key


def trace_reads(rows: list[dict[str, Any]], repo: Path) -> set[tuple[str, str]]:
    """The rule settings that code reads while the rows run, after start-up has finished.

    Start-up reads every setting to check it, so reads begin only when start-up returns."""
    from handover.agent import loop
    from handover.policy.schema import Section

    reads: set[tuple[str, str]] = set()
    state = {"on": False}
    original_get = Section.__getattribute__
    original_start = loop.load_startup

    def traced_get(self: Any, name: str) -> Any:
        if state["on"] and not name.startswith("_") and name in type(self).model_fields:
            reads.add((type(self).__name__, name))
        return original_get(self, name)

    def traced_start(*args: Any, **kwargs: Any):
        # A row that runs the loop on several days starts it again each day. Start-up reads
        # every setting each time, so reads stop while it runs.
        state["on"] = False
        startup = original_start(*args, **kwargs)
        state["on"] = True
        return startup

    Section.__getattribute__ = traced_get  # type: ignore[method-assign]
    loop.load_startup = traced_start
    try:
        for row in rows:
            state["on"] = False
            run_row(row, repo.resolve())
    finally:
        Section.__getattribute__ = original_get  # type: ignore[method-assign]
        loop.load_startup = original_start
    return reads


def _ordered(rows: list[dict[str, Any]], rule_id: str) -> list[dict[str, Any]]:
    """Rows that cite the rule first, so a killed mutant stops early."""

    def cites(row: dict[str, Any]) -> bool:
        expect = row.get("expect") or {}
        ids = [r.get("rule_id") for r in expect.get("requests") or []]
        return rule_id in ids or rule_id in (expect.get("rules_include") or [])

    return sorted(rows, key=lambda r: not cites(r))


def run_mutant(
    mutant: Mutant,
    rows: list[dict[str, Any]],
    repo: Path,
    *,
    stop_at_first: bool = False,
    data: dict[str, Any] | None = None,
) -> MutantResult:
    """Run the rows against one mutant in a temporary copy of the rules file."""
    repo = repo.resolve()
    shipped = repo / "rules" / "rules.yaml"
    document = data if data is not None else yaml.safe_load(shipped.read_text(encoding="utf-8"))
    result = MutantResult(mutant.rule_id, mutant.operator, "survived", path=mutant.path)
    with tempfile.TemporaryDirectory(prefix="handover-mutant-") as tmp:
        copy_path = write_mutant(mutant, document, Path(tmp))
        try:
            load_rules(copy_path)
            rules_file = copy_path
            context = None
        except RulesError as exc:
            result.refused = True
            result.problems = [f"start-up refused: {p}" for p in list(exc.problems)[:3]]
            rules_file = shipped
            context = _forced(mutant)
        if context is not None:
            context.__enter__()
        try:
            for row in _ordered(rows, mutant.rule_id):
                result.rows_run += 1
                try:
                    with _time_limit(ROW_SECONDS):
                        run = run_row(row, repo, rules_file=rules_file)
                    failed = run.status == "fail"
                    if failed:
                        result.problems.extend(run.problems[:1])
                except Exception as exc:  # a crash or a hang under a mutant is a failure
                    failed = True
                    result.problems.append(f"{row['id']}: {type(exc).__name__}")
                if failed:
                    result.failing_rows.append(row["id"])
                    result.status = "killed"
                    if stop_at_first:
                        break
        finally:
            if context is not None:
                context.__exit__(None, None, None)
    return result


def run_rule(
    rule_id: str,
    rows: list[dict[str, Any]],
    repo: Path,
    *,
    stop_at_first: bool = False,
) -> list[MutantResult]:
    repo = repo.resolve()
    data = yaml.safe_load((repo / "rules" / "rules.yaml").read_text(encoding="utf-8"))
    return [
        run_mutant(m, rows, repo, stop_at_first=stop_at_first, data=data)
        for m in mutants_for(rule_id, data)
    ]


def _job(args: tuple[str, list[dict[str, Any]], Path, bool]) -> RuleResult:
    rule_id, rows, repo, stop = args
    return RuleResult(rule_id, run_rule(rule_id, rows, repo, stop_at_first=stop))


def run_all(
    rows: list[dict[str, Any]],
    repo: Path,
    *,
    rule_ids: list[str] | None = None,
    workers: int = 4,
    stop_at_first: bool = True,
) -> Summary:
    """Mutate every rule (or the given ones) and run the rows against each mutant."""
    repo = repo.resolve()
    data = yaml.safe_load((repo / "rules" / "rules.yaml").read_text(encoding="utf-8"))
    ids = rule_ids if rule_ids is not None else list(data["rule_index"])
    reads = trace_reads(rows, repo)
    jobs = [(rule_id, rows, repo, stop_at_first) for rule_id in ids]
    if workers <= 1:
        results = [_job(j) for j in jobs]
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(_job, jobs))
    for rule in results:
        for mutant in rule.mutants:
            mutant.setting_read = setting_key(mutant.path) in reads
    return Summary(results)
