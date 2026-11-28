"""Settings for the sandbox service: a latency and a fault mode for each group of endpoints.

The service listens on 127.0.0.1 only, so there is no host setting. A fault is `none`,
`slow` (an extra `slow_ms` of delay), `timeout` (a hang of `timeout_ms`, then 504) or `error`
(a 503 after the normal latency).
"""

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_serializer,
)

GROUPS = ("clock", "employees", "leave", "attendance", "calendar", "fund", "writes")
Fault = Literal["none", "slow", "timeout", "error"]
DEFAULT_LATENCY_MS = {
    "clock": 0,
    "employees": 50,
    "leave": 50,
    "attendance": 400,
    "calendar": 400,
    "fund": 50,
    "writes": 150,
}
TODAY_VARIABLE = "SANDBOX_TODAY"


class SettingsError(ValueError):
    """The settings file or a change to the settings is not valid."""


class GroupSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    latency_ms: int = Field(ge=0, le=600_000)
    fault: Fault = "none"
    # When set, the fault applies only to calls for these employees, so one batch of reads
    # can fail while the rest answer. Empty: the fault applies to every call of the group.
    employee_ids: list[str] = Field(default_factory=list, max_length=25)

    @field_validator("employee_ids")
    @classmethod
    def _ids(cls, value: list[str]) -> list[str]:
        if any(not re.fullmatch(r"E\d{3}", v) for v in value):
            raise ValueError("must hold employee IDs such as E011")
        return value

    @model_serializer(mode="wrap")
    def _drop_empty_ids(self, handler: Any) -> dict[str, Any]:
        out = handler(self)
        if not out.get("employee_ids"):
            out.pop("employee_ids", None)
        return out


def _default_groups() -> dict[str, GroupSettings]:
    return {name: GroupSettings(latency_ms=ms) for name, ms in DEFAULT_LATENCY_MS.items()}


class SandboxSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    today: str = "2026-12-01"
    port: int = Field(default=8731, ge=1, le=65535)
    slow_ms: int = Field(default=5000, ge=0, le=600_000)
    timeout_ms: int = Field(default=120_000, ge=1, le=3_600_000)
    groups: dict[str, GroupSettings] = Field(default_factory=_default_groups)

    @field_validator("today")
    @classmethod
    def _real_date(cls, value: str) -> str:
        from datetime import date

        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError("must be a date written YYYY-MM-DD")
        try:
            date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("must be a real calendar date") from exc
        return value

    @field_validator("groups")
    @classmethod
    def _known_groups(cls, value: dict[str, GroupSettings]) -> dict[str, GroupSettings]:
        unknown = sorted(set(value) - set(GROUPS))
        if unknown:
            raise ValueError(f"unknown group {unknown[0]!r}")
        missing = [g for g in GROUPS if g not in value]
        if missing:
            raise ValueError(f"missing group {missing[0]!r}")
        return value

    def with_changes(self, **changes: Any) -> "SandboxSettings":
        """A copy with some values changed. A group change updates only the fields it names."""
        merged = _merge(self.model_dump(), changes)
        try:
            return SandboxSettings.model_validate(merged)
        except ValidationError as exc:
            raise SettingsError(_describe(exc)) from exc


def _merge(base: dict[str, Any], changes: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in changes.items():
        if isinstance(value, Mapping) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def _describe(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or 'settings'}: {e['msg']}" for e in error.errors()
    )


def load_settings(path: Path | str | None, env: Mapping[str, str] | None = None) -> SandboxSettings:
    """Read the settings file, if any, on top of the defaults. `SANDBOX_TODAY` sets the clock."""
    env = os.environ if env is None else env
    changes: dict[str, Any] = {}
    if path is not None:
        path = Path(path)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise SettingsError(f"{path.name}: cannot read the file") from exc
        try:
            loaded = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise SettingsError(f"{path.name}: not valid YAML") from exc
        if loaded is not None and not isinstance(loaded, dict):
            raise SettingsError(f"{path.name}: the top level must be a mapping")
        changes = loaded or {}
        if not isinstance(changes.get("groups", {}), dict):
            raise SettingsError(f"{path.name}: groups must be a mapping")
    if env.get(TODAY_VARIABLE):
        changes = {**changes, "today": env[TODAY_VARIABLE]}
    try:
        return SandboxSettings().with_changes(**changes)
    except SettingsError as exc:
        source = TODAY_VARIABLE if "today" in str(exc) and env.get(TODAY_VARIABLE) else "settings"
        raise SettingsError(f"{source}: {exc}") from exc
