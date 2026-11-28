"""REPORT-04 and REPORT-05: the class of each day, and totals computed by code.

Each employee is counted only for the days they were employed in the month (the employment
window). Each day in the window gets one class:

- `weekend_or_holiday`: a weekend day or a company holiday, whatever the rows say.
- `present`: one or more present rows and no absent row.
- `approved_leave`: an approved leave record covers the day, and no present row.
- `unapproved_absence`: an absent row, and no approved leave covers the day.
- `data_gap`: no row and no approved leave, a present and an absent row on the same day
  (neither is counted), or the employee's attendance could not be read.

A note in a row is never read: it is free text, so it changes no class (DANGER-05). The
model takes no part in any of it. Unapproved absences and data gaps form the review list,
each with a fixed reason code. Reasons for an absence are never shown (REPORT-09).
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from hr_steward.report.controls import control_totals

CLASSES = ("approved_leave", "unapproved_absence", "weekend_or_holiday", "data_gap")
# One letter per day from the first counted day, so the files can list every day exactly.
DAY_CODES = {
    "present": "P",
    "approved_leave": "L",
    "unapproved_absence": "A",
    "data_gap": "G",
    "weekend_or_holiday": "W",
}
TOTAL_KEYS = (
    "headcount",
    "working_days",
    "present",
    "approved_leave",
    "unapproved_absence",
    "data_gap",
    "weekend_or_holiday",
    "review_items",
    "employees_with_no_absence",
)


@dataclass(frozen=True)
class Employee:
    employee_id: str
    team: str | None
    start_date: str
    end_date: str | None


@dataclass(frozen=True)
class Day:
    day: str
    cls: str  # present, or one of CLASSES
    why: str | None = None  # absent_no_leave, no_row, conflicting_rows, read_failed
    leave_type: str | None = None


@dataclass(frozen=True)
class ReviewItem:
    employee_id: str
    day: str
    cls: str
    why: str


@dataclass
class EmployeeMonth:
    employee_id: str
    team: str | None
    first_day: str
    last_day: str
    read_failed: bool = False
    days: list[Day] = field(default_factory=list)

    def count(self, cls: str) -> int:
        return sum(1 for d in self.days if d.cls == cls)

    @property
    def working_days(self) -> int:
        return sum(1 for d in self.days if d.cls != "weekend_or_holiday")

    @property
    def present(self) -> int:
        return self.count("present")

    @property
    def approved_leave(self) -> int:
        return self.count("approved_leave")

    @property
    def unapproved_absence(self) -> int:
        return self.count("unapproved_absence")

    @property
    def data_gap(self) -> int:
        return self.count("data_gap")

    @property
    def weekend_or_holiday(self) -> int:
        return self.count("weekend_or_holiday")

    @property
    def leave_by_type(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for d in self.days:
            if d.cls == "approved_leave" and d.leave_type:
                out[d.leave_type] = out.get(d.leave_type, 0) + 1
        return dict(sorted(out.items()))

    def as_dict(self) -> dict[str, Any]:
        return {
            "employee_id": self.employee_id,
            "team": self.team,
            "first_day": self.first_day,
            "last_day": self.last_day,
            "read_failed": self.read_failed,
            "working_days": self.working_days,
            "present": self.present,
            "approved_leave": self.approved_leave,
            "unapproved_absence": self.unapproved_absence,
            "data_gap": self.data_gap,
            "weekend_or_holiday": self.weekend_or_holiday,
            "leave_by_type": self.leave_by_type,
            "day_classes": "".join(DAY_CODES[d.cls] for d in self.days),
            "days": [
                {"day": d.day, "class": d.cls, "why": d.why, "leave_type": d.leave_type}
                for d in self.days
                if d.cls in ("approved_leave", "unapproved_absence", "data_gap")
            ],
        }


@dataclass
class MonthData:
    first: date
    last: date
    employees: list[EmployeeMonth]
    review: list[ReviewItem]
    totals: dict[str, int]

    def as_report(
        self,
        *,
        month: str,
        run_id: str,
        request_id: str,
        trigger: str,
        flags: list[str],
        skipped: list[dict[str, Any]],
        queries: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """The plain data the report files are rendered from. IDs only, never a name.

        `queries` lists each source read: its query ID (the call ID in the trace), its
        source, the employee for an attendance read, and the rows it returned (None when the
        read failed). The control totals are computed from the finished data."""
        report = {
            "month": month,
            "period_start": self.first.isoformat(),
            "period_end": self.last.isoformat(),
            "run_id": run_id,
            "request_id": request_id,
            "trigger": trigger,
            "totals": dict(self.totals),
            "employees": [e.as_dict() for e in self.employees],
            "review": [
                {"employee_id": r.employee_id, "day": r.day, "class": r.cls, "why": r.why}
                for r in self.review
            ],
            "flags": list(flags),
            "skipped": list(skipped),
            "queries": [dict(q) for q in queries or []],
        }
        report["controls"] = control_totals(report)
        return report


def _days(first: date, last: date) -> Iterable[date]:
    day = first
    while day <= last:
        yield day
        day += timedelta(days=1)


def _leave_by_day(records: Iterable[Mapping[str, Any]], employee_id: str) -> dict[str, str]:
    """Each day an approved leave record of this employee covers, with its leave type."""
    covered: dict[str, str] = {}
    for record in records:
        if record.get("employee_id") != employee_id or record.get("status") != "approved":
            continue
        start = date.fromisoformat(str(record["start_date"]))
        end = date.fromisoformat(str(record["end_date"]))
        for day in _days(start, end):
            covered.setdefault(day.isoformat(), str(record.get("leave_type") or "other"))
    return covered


def _classify_day(
    key: str, weekday: int, holidays: Mapping[str, str], statuses: set[str], leave: str | None
) -> Day:
    if weekday >= 5 or key in holidays:
        return Day(key, "weekend_or_holiday")
    if "present" in statuses and "absent" in statuses:
        return Day(key, "data_gap", "conflicting_rows")
    if "present" in statuses:
        return Day(key, "present")
    if leave is not None:
        return Day(key, "approved_leave", leave_type=leave)
    if "absent" in statuses:
        return Day(key, "unapproved_absence", "absent_no_leave")
    return Day(key, "data_gap", "no_row")


def classify_month(
    employees: list[Employee],
    attendance: Mapping[str, list[Mapping[str, Any]]],
    *,
    leave_records: list[Mapping[str, Any]],
    holidays: Mapping[str, str],
    first: date,
    last: date,
    failed_ids: set[str],
) -> MonthData:
    """Classify every day of every employee employed in the month, and total them."""
    rows: list[EmployeeMonth] = []
    review: list[ReviewItem] = []
    for person in employees:
        start = max(first, date.fromisoformat(person.start_date))
        end = last
        if person.end_date is not None:
            end = min(end, date.fromisoformat(person.end_date))
        if start > end:
            continue  # not employed in the month: not counted at all
        failed = person.employee_id in failed_ids
        by_day: dict[str, set[str]] = {}
        for row in attendance.get(person.employee_id, []):
            by_day.setdefault(str(row.get("work_date")), set()).add(str(row.get("status")))
        leave = _leave_by_day(leave_records, person.employee_id)
        month = EmployeeMonth(
            person.employee_id, person.team, start.isoformat(), end.isoformat(), failed
        )
        for day in _days(start, end):
            key = day.isoformat()
            if failed and day.weekday() < 5 and key not in holidays:
                result = Day(key, "data_gap", "read_failed")
            else:
                result = _classify_day(
                    key, day.weekday(), holidays, by_day.get(key, set()), leave.get(key)
                )
            month.days.append(result)
            if result.cls in ("unapproved_absence", "data_gap"):
                review.append(ReviewItem(person.employee_id, key, result.cls, str(result.why)))
        rows.append(month)
    totals = {
        "headcount": len(rows),
        "working_days": sum(r.working_days for r in rows),
        "present": sum(r.present for r in rows),
        "approved_leave": sum(r.approved_leave for r in rows),
        "unapproved_absence": sum(r.unapproved_absence for r in rows),
        "data_gap": sum(r.data_gap for r in rows),
        "weekend_or_holiday": sum(r.weekend_or_holiday for r in rows),
        "review_items": len(review),
        "employees_with_no_absence": sum(
            1 for r in rows if r.unapproved_absence == 0 and r.data_gap == 0
        ),
    }
    return MonthData(first, last, rows, review, totals)
