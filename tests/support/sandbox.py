"""A seeded sandbox with no latency, for tests that call it through the tool adapters."""

from datetime import UTC, datetime
from pathlib import Path

from hr_steward.sandbox.seed import seed_database
from hr_steward.sandbox.settings import GROUPS, SandboxSettings

MOMENT = datetime(2026, 12, 1, 4, 30, 0, tzinfo=UTC)  # 10:30 in Dhaka


def instant_settings(**changes) -> SandboxSettings:
    groups = {g: {"latency_ms": 0} for g in GROUPS}
    return SandboxSettings().with_changes(groups=groups, **changes)


def with_fault(settings: SandboxSettings, group: str, fault: str) -> SandboxSettings:
    return settings.with_changes(groups={group: {"latency_ms": 0, "fault": fault}})


def seeded(tmp_path: Path) -> Path:
    db = tmp_path / "hr_sandbox.db"
    seed_database(db)
    return db
