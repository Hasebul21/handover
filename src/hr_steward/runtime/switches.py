"""The kill switch at two smaller sizes: per feature and per tool.

`hr-steward pause FEATURE` and `hr-steward tool-off NAME` write traces/switches.json, and
`resume` and `tool-on` take the entry out again. Each entry holds the moment of its flip, so
a run measures the switch latency from the flip, not from when its watcher noticed it.

A running run reads the file every WATCH_INTERVAL_S and hands it to the dispatcher, which
holds the switches under the same lock as the stop check and checks them on every call.
The agent has no tool that writes under traces/, so it cannot change a switch.
"""

import fcntl
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from hr_steward.runtime.tools import CATALOGUE
from hr_steward.runtime.trace import format_ts, utc_now

SWITCHES_NAME = "switches.json"
FEATURE_RULE = "STOP-02"
TOOL_RULE = "STOP-03"
# The names an operator types, and the feature label each one stops in the trace.
FEATURE_NAMES = {
    "fund": "fund",
    "leave": "leave",
    "info": "info",
    "report": "report",
    "meeting": "meet",
    "meet": "meet",
}


class SwitchError(ValueError):
    """An unknown feature or tool name."""


@dataclass(frozen=True)
class Switches:
    paused_features: dict[str, datetime] = field(default_factory=dict)
    tools_off: dict[str, datetime] = field(default_factory=dict)


def switches_path(traces_dir: Path) -> Path:
    return Path(traces_dir) / SWITCHES_NAME


def feature_label(name: str) -> str:
    try:
        return FEATURE_NAMES[name]
    except KeyError:
        names = ", ".join(n for n in FEATURE_NAMES if n != "meet")
        raise SwitchError(f"{name!r} is not a feature: use one of {names}") from None


def check_tool(name: str) -> str:
    if name not in CATALOGUE:
        raise SwitchError(f"{name!r} is not a registered tool")
    return name


def read_switches(traces_dir: Path) -> Switches:
    """The switches now in force. A missing or unreadable file means none is set."""
    try:
        data = json.loads(switches_path(traces_dir).read_text())
    except (OSError, ValueError):
        return Switches()
    if not isinstance(data, dict):
        return Switches()
    return Switches(
        paused_features=_moments(data.get("paused_features")),
        tools_off=_moments(data.get("tools_off")),
    )


def set_feature(traces_dir: Path, name: str, paused: bool) -> tuple[str, datetime, bool]:
    """Pause or resume a feature. Returns its label, the flip time and whether it changed."""
    label = feature_label(name)
    return (label, *_flip(traces_dir, "paused_features", label, paused))


def set_tool(traces_dir: Path, name: str, off: bool) -> tuple[str, datetime, bool]:
    """Switch a tool off or on. Returns its name, the flip time and whether it changed."""
    tool = check_tool(name)
    return (tool, *_flip(traces_dir, "tools_off", tool, off))


def _flip(traces_dir: Path, key: str, name: str, on: bool) -> tuple[datetime, bool]:
    path = switches_path(traces_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _locked(path):
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        entries = data.get(key) if isinstance(data.get(key), dict) else {}
        now = utc_now()
        changed = (name in entries) != on
        if on and changed:
            entries[name] = format_ts(now)
        elif not on:
            entries.pop(name, None)
        data[key] = entries
        temporary = path.with_name(f".{SWITCHES_NAME}.{os.getpid()}")
        temporary.write_text(json.dumps(data, sort_keys=True) + "\n")
        os.replace(temporary, path)
    return now, changed


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    """One writer at a time, so two commands never lose each other's flip."""
    with path.with_name(f".{SWITCHES_NAME}.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _moments(value: object) -> dict[str, datetime]:
    if not isinstance(value, dict):
        return {}
    found: dict[str, datetime] = {}
    for name, ts in value.items():
        try:
            moment = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        except ValueError:
            moment = utc_now()
        if moment.tzinfo is None:
            moment = utc_now()
        found[str(name)] = moment
    return found


def switch_command(traces_dir: Path, action: str, name: str, out=print) -> int:
    """`pause`, `resume`, `tool-off` or `tool-on`. Prints the flip time."""
    try:
        if action in ("pause", "resume"):
            label, moment, changed = set_feature(traces_dir, name, action == "pause")
            what = f"feature {name}" + (f" ({label})" if label != name else "")
        else:
            label, moment, changed = set_tool(traces_dir, name, action == "tool-off")
            what = f"tool {label}"
    except SwitchError as exc:
        out(f"hr-steward {action}: {exc}")
        return 2
    state = {"pause": "paused", "resume": "resumed", "tool-off": "off", "tool-on": "on"}[action]
    note = "" if changed else " (it already was)"
    out(f"{what} {state} at {format_ts(moment)}{note}")
    if action in ("pause", "tool-off"):
        rule = FEATURE_RULE if action == "pause" else TOOL_RULE
        out(f"a running run applies it within its watch interval; rule {rule}")
    return 0
