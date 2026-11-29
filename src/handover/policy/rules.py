"""Load and validate rules/rules.yaml. The agent refuses to start on any problem.

The checks run in order and every problem is collected before the loader refuses, so one
edit-and-retry fixes them all:

1. Read: the file exists, is not empty, is plain YAML, and has no duplicate key.
2. Schema: every section and field has the right type, an allowed value and a valid range.
3. No unknown keys, which catches a typo that would leave a rule unset.
4. No placeholder value.
5. Cross-checks between sections and against the code.
6. Hash: the SHA-256 of the file bytes goes in the arming record.
"""

import hashlib
import math
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from handover.policy import contract
from handover.policy.crosschecks import cross_check
from handover.policy.schema import RulesDocument

PLACEHOLDER = re.compile(r"^\s*(?:to\s*do|tbd|fix\s*me|change\s*me)\s*$", re.IGNORECASE)


class RulesError(Exception):
    """The rules file failed its start-up checks. `problems` lists every one."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = list(problems)
        count = len(self.problems)
        header = f"the rules file has {count} problem{'s' if count != 1 else ''}:"
        super().__init__("\n".join([header, *(f"  - {p}" for p in self.problems)]))


@dataclass(frozen=True)
class Rules:
    """A validated rules file. `data` is read-only, and `sha256` fingerprints the bytes."""

    path: Path
    sha256: str
    data: RulesDocument
    raw: dict[str, Any]

    @property
    def version(self) -> str:
        return self.data.meta.rules_version

    def with_clock(self, clock: Any) -> "Rules":
        """The same rules with a newer `clock` section. Nothing else changes, and the
        fingerprint stays the one of the file read at start-up."""
        if clock == self.data.clock:
            return self
        return replace(self, data=self.data.model_copy(update={"clock": clock}))

    def clock_today(self) -> str | None:
        """The fixed date for the run, or None when the clock is the system clock."""
        clock = self.data.clock
        return clock.today if clock.mode == "fixed" else None

    def arming(self, cost_cap_usd: float | None = None) -> dict[str, Any]:
        """What the `arming` record says about these rules: their fingerprint and limits.

        `cost_cap_usd` is a lower cap from outside the file, such as RUN_COST_LIMIT_USD.
        The record names the cap that is in force: the lower of the two.
        """
        budgets = self.data.budgets
        cap = effective_cost_cap(budgets.cost_cap_usd_per_run, cost_cap_usd)
        return {
            "rules_hash": self.sha256,
            "rules_version": self.version,
            "budgets": {
                "cost_cap_usd": cap,
                "max_steps": budgets.max_steps_per_run,
                "max_wall_s": budgets.wall_time_seconds_per_run,
                "max_attempts": budgets.model_attempts_per_call,
                "actions_per_decision": budgets.actions_per_decision,
            },
            "scope": {
                "features": list(contract.FEATURES),
                "destinations": list(contract.DESTINATIONS),
                "recipients": "sandbox_allowlist",
            },
        }


def effective_cost_cap(rules_cap: float, env_cap: float | None = None) -> float:
    """The cap in force: the lower of the rules file's cap and a cap from outside the file.

    The rules file is the ceiling. An outside cap can lower it and can never raise it.
    """
    if env_cap is None:
        return rules_cap
    if isinstance(env_cap, bool) or not math.isfinite(env_cap) or env_cap <= 0:
        raise ValueError("the cost cap must be a positive number")
    return min(rules_cap, env_cap)


class _UniqueKeyLoader(yaml.SafeLoader):
    """A safe loader that records every duplicate key. PyYAML keeps the last one silently."""

    def __init__(self, stream: str) -> None:
        super().__init__(stream)
        self.duplicates: list[str] = []

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: set[Any] = set()
        for key_node, _value_node in node.value:
            if not isinstance(key_node, yaml.ScalarNode):
                continue
            key = self.construct_object(key_node, deep=True)
            if key in seen:
                line = key_node.start_mark.line + 1
                self.duplicates.append(f"line {line}: duplicate key {key!r}")
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


CLOCK_BLOCK = re.compile(r"^clock:[ \t]*\n((?:[ \t]+\S.*\n|[ \t]*\n)+)", re.MULTILINE)


# A moved sandbox date, written at run time by the tour's date move. It is under data/, which
# git ignores, so moving the date never changes a tracked file. A reset removes it.
RUN_CLOCK = Path("data") / "clock.yaml"


def run_clock_path(root: Path | str) -> Path:
    return Path(root) / RUN_CLOCK


def write_run_clock(root: Path | str, today: str) -> Path:
    """Move the sandbox date by writing the run-time clock file, replacing it in one step."""
    path = run_clock_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".yaml.tmp")
    temp.write_text(f'mode: fixed\ntoday: "{today}"\n', encoding="utf-8")
    temp.replace(path)
    return path


def _read_run_clock(path: Path) -> Any:
    from handover.policy.schema import Clock

    try:
        return Clock(**yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, yaml.YAMLError, ValidationError):
        return None


def read_clock(path: Path | str, fallback: Any = None, *, run_clock: Path | None = None) -> Any:
    """The sandbox clock as it is on disk now, and nothing else.

    The run-time clock file `run_clock` (data/clock.yaml) wins when it exists and reads as a
    clock. Otherwise it is the `clock` section of the rules file. The sandbox date is not
    policy. It can move while the agent and the portal run, so each poll reads it again. Every
    other rule is read once, at start-up. When neither can be read, `fallback` (the section
    read at start-up) is returned.
    """
    from handover.policy.schema import Clock

    if run_clock is not None and run_clock.is_file():
        moved = _read_run_clock(run_clock)
        if moved is not None:
            return moved
    try:
        text = Path(path).read_text(encoding="utf-8") + "\n"
        found = CLOCK_BLOCK.search(text)
        if found is None:
            return fallback
        return Clock(**yaml.safe_load("clock:\n" + found.group(1))["clock"])
    except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError, ValidationError):
        return fallback


def load_rules(path: Path | str) -> Rules:
    """Read, check and fingerprint the rules file, or raise `RulesError` listing every problem."""
    path = Path(path)
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise RulesError([f"{path.name}: cannot read the file ({type(exc).__name__})"]) from exc
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RulesError([f"{path.name}: the file is not UTF-8 text"]) from exc

    raw, problems = _parse(text)
    if raw is None:
        raise RulesError(problems)

    placeholders = find_placeholders(raw)
    document, schema_problems = _validate(raw, placeholders)
    problems += schema_problems
    problems += [f"{p}: placeholder value, set a real value" for p in placeholders]
    if document is not None:
        problems += cross_check(document, raw)
    if problems or document is None:
        raise RulesError(problems)
    return Rules(
        path=path,
        sha256=hashlib.sha256(content).hexdigest(),
        data=document,
        raw=raw,
    )


def _parse(text: str) -> tuple[dict[str, Any] | None, list[str]]:
    if not text.strip():
        return None, ["the file is empty"]
    loader = _UniqueKeyLoader(text)
    try:
        data = loader.get_single_data()
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}" if mark is not None else ""
        return None, [f"the file is not valid YAML{where}"]
    finally:
        loader.dispose()
    if data is None:
        return None, ["the file is empty"]
    if not isinstance(data, dict):
        return None, ["the top level of the file must be a mapping of sections"]
    return data, list(loader.duplicates)


def _validate(
    raw: dict[str, Any], placeholders: list[str]
) -> tuple[RulesDocument | None, list[str]]:
    try:
        return RulesDocument.model_validate(raw), []
    except ValidationError as exc:
        problems = []
        for error in exc.errors():
            where = format_path(error["loc"])
            # A placeholder is reported once, as a placeholder, not also as a wrong type.
            if any(_covers(p, where) for p in placeholders):
                continue
            problems.append(f"{where}: {_message(error)}")
        return None, problems


def _covers(placeholder: str, where: str) -> bool:
    return where == placeholder or where.startswith((placeholder + ".", placeholder + "["))


def _message(error: Any) -> str:
    if error["type"] == "extra_forbidden":
        return "unknown key"
    if error["type"] == "missing":
        return "missing field"
    return str(error["msg"]).removeprefix("Value error, ")


def format_path(loc: tuple[int | str, ...]) -> str:
    """Write a location as `a.b[2].c`."""
    out = ""
    for part in loc:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += f".{part}" if out else str(part)
    return out


def find_placeholders(node: Any, path: str = "") -> list[str]:
    """Paths of every string value that is a placeholder such as an unset marker."""
    if isinstance(node, dict):
        found: list[str] = []
        for key, value in node.items():
            found += find_placeholders(value, f"{path}.{key}" if path else str(key))
        return found
    if isinstance(node, list):
        found = []
        for index, value in enumerate(node):
            found += find_placeholders(value, f"{path}[{index}]")
        return found
    if isinstance(node, str) and PLACEHOLDER.match(node):
        return [path]
    return []
