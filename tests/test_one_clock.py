"""One function decides "today", and no other module reads the clock for a date.

`hr_steward.clock` is the only place that reads the wall clock and the only place
that holds the company time zone. Every other module asks it.
"""

import re
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from hr_steward import clock
from hr_steward.agent import leave
from hr_steward.runtime.run import Runtime
from hr_steward.runtime.stub_model import ScriptedModel
from hr_steward.runtime.tools import ToolRegistry
from hr_steward.runtime.trace import read_trace

SRC = Path(__file__).resolve().parents[1] / "src" / "hr_steward"
CLOCK_FILE = SRC / "clock.py"

# A direct read of the wall clock, or a second copy of the company time zone.
CLOCK_READ = re.compile(
    r"datetime\.now\(|datetime\.today\(|date\.today\(|\.utcnow\(|"
    r"time\.localtime\(|time\.gmtime\(|time\.strftime\(|time\.ctime\(|"
    r"fromtimestamp\(\s*time\.time\(|timezone\(\s*timedelta\(\s*hours\s*="
)


def clock_reads(text: str) -> list[int]:
    return [n for n, line in enumerate(text.splitlines(), 1) if CLOCK_READ.search(line)]


def test_the_scan_finds_each_kind_of_direct_clock_read():
    planted = [
        "x = datetime.now(UTC)",
        "x = datetime.today()",
        "x = date.today()",
        "x = datetime.utcnow()",
        "x = time.localtime()",
        "x = time.strftime('%Y')",
        "x = datetime.fromtimestamp(time.time())",
        "TZ = timezone(timedelta(hours=6))",
    ]
    for line in planted:
        assert clock_reads(line) == [1], line
    assert clock_reads("elapsed = time.monotonic() - start") == []


def test_no_module_but_the_clock_module_reads_the_clock_for_a_date():
    assert CLOCK_FILE.is_file()
    found = []
    for path in sorted(SRC.rglob("*.py")):
        if path == CLOCK_FILE:
            continue
        for line in clock_reads(path.read_text(encoding="utf-8")):
            found.append(f"{path.relative_to(SRC)}:{line}")
    assert found == []


def test_the_clock_module_reads_the_wall_clock_in_one_place():
    assert len(clock_reads(CLOCK_FILE.read_text(encoding="utf-8"))) == 2  # now() and the zone


def test_a_fixed_clock_gives_the_rules_date_whatever_the_time():
    fixed = SimpleNamespace(mode="fixed", today="2026-12-01")
    late = datetime(2027, 6, 30, 23, 0, tzinfo=UTC)
    assert clock.today(fixed, at=late) == date(2026, 12, 1)


def test_the_system_clock_gives_the_date_in_asia_dhaka():
    system = SimpleNamespace(mode="system", today="2026-12-01")
    # 19:30 UTC on 30 Nov is 01:30 on 1 Dec in Dhaka.
    moment = datetime(2026, 11, 30, 19, 30, tzinfo=UTC)
    assert clock.today(system, at=moment) == date(2026, 12, 1)
    assert clock.today(at=moment) == date(2026, 12, 1)


def test_now_is_in_the_company_time_zone():
    assert clock.COMPANY_TZ.utcoffset(None) == timedelta(hours=6)
    assert clock.now().utcoffset() == timedelta(hours=6)
    assert clock.utc_now().utcoffset() == timedelta(0)


def test_the_id_day_comes_from_the_same_today(monkeypatch):
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 11, 30, 19, 30, tzinfo=UTC))
    assert clock.day_stamp() == "20261201"


def test_leave_asks_the_clock_module_for_today(monkeypatch):
    seen = []

    def fake_today(rule=None, *, at=None):
        seen.append((rule, at))
        return date(2031, 1, 7)

    monkeypatch.setattr(clock, "today", fake_today)
    rule = SimpleNamespace(mode="system", today="2026-12-01")
    moment = datetime(2026, 12, 2, 10, 0, tzinfo=timezone(timedelta(hours=6)))
    rules = SimpleNamespace(data=SimpleNamespace(clock=rule))
    ctx = SimpleNamespace(rules=rules, now=lambda: moment)
    assert leave._today(ctx) == date(2031, 1, 7)
    assert seen == [(rule, moment)]


def test_the_run_arming_record_takes_today_from_the_clock_module(tmp_path, monkeypatch):
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 11, 30, 19, 30, tzinfo=UTC))
    run = Runtime(tmp_path).start_run(model=ScriptedModel([]), tools=ToolRegistry())
    try:
        arming = read_trace(run.trace_path).records[0]
        assert arming["control"] == "arming"
        assert arming["clock_today"] == "2026-12-01"
        assert run.run_id.startswith("run-20261201-")
    finally:
        run.finish()


@pytest.mark.parametrize("name", ["COMPANY_TZ"])
def test_the_old_import_names_still_point_at_the_one_zone(name):
    from hr_steward.runtime import run as run_module

    assert getattr(run_module, name) is clock.COMPANY_TZ
