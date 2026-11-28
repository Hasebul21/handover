"""The report files, rendered by code from the report data: Markdown and CSV.

The Markdown opens with a short summary, then one row per employee, then the list of items
that need HR review with a fixed reason for each, then the footer: run ID, date range, flags,
what was skipped and how days are counted. It states counts from the HR system and nothing
else: no reasons for an absence and no advice (REPORT-09). Employees appear by ID and team,
never by name (PRIV-01).

The CSV holds every counted day, one row each, plus a count row per employee and class and
a row per total, so the totals can be computed again from the file alone (REPORT-05). Any
cell that starts with `=`, `+`, `-` or `@` gets a leading apostrophe (REPORT-08).
"""

import csv
import io
from collections.abc import Iterable
from datetime import date, timedelta
from itertools import groupby
from typing import Any

from hr_steward.report.classify import DAY_CODES, TOTAL_KEYS

FORMULA_STARTS = ("=", "+", "-", "@")
CONTROL_STARTS = ("\t", "\r")
CODE_CLASSES = {code: cls for cls, code in DAY_CODES.items()}
CSV_COLUMNS = ("record", "employee_id", "team", "day", "class", "why", "leave_type", "count")
DAY_CLASSES = ("present", "approved_leave", "unapproved_absence", "data_gap", "weekend_or_holiday")
SUMMARY = (
    ("headcount", "Headcount"),
    ("working_days", "Working days counted"),
    ("present", "Present days"),
    ("approved_leave", "Approved leave days"),
    ("unapproved_absence", "Unapproved absence days"),
    ("data_gap", "Data gap days"),
    ("employees_with_no_absence", "Employees with no unapproved absence and no data gap"),
    ("review_items", "Days that need HR review"),
)
CLASS_WORDS = {
    "approved_leave": "approved leave",
    "unapproved_absence": "unapproved absence",
    "data_gap": "data gap",
}
WHY_WORDS = {
    "absent_no_leave": "an absent row and no approved leave",
    "no_row": "no attendance row and no approved leave",
    "conflicting_rows": "a present row and an absent row on the same day; neither is counted",
    "read_failed": "the attendance read failed after its retries; nothing was filled in",
}
SKIPPED_WORDS = {
    "attendance_read_denied": "attendance read denied for {employee_id} ({rule_id})",
    "attendance_read_failed": "attendance read failed for {employee_id} ({rule_id})",
    "not_employed_in_month": "{employee_id} was not employed in the month",
}


def csv_escape(cell: str) -> str:
    """REPORT-08: a cell that a spreadsheet would run as a formula gets an apostrophe.

    That is a cell starting with `=`, `+`, `-` or `@`, and also one starting with a tab or a
    carriage return, or with spaces before one of those characters, because some
    spreadsheets skip them before they look for a formula."""
    return "'" + cell if _formula_like(cell) else cell


def _formula_like(cell: str) -> bool:
    return cell.startswith(CONTROL_STARTS) or cell.lstrip(" ").startswith(FORMULA_STARTS)


def _unescape(cell: str) -> str:
    return cell[1:] if cell.startswith("'") and _formula_like(cell[1:]) else cell


def _cell(value: Any) -> str:
    return csv_escape("" if value is None else str(value))


def render_csv(report: dict[str, Any]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for person in report["employees"]:
        listed = {d["day"]: d for d in person["days"]}
        for key in DAY_CLASSES:
            writer.writerow(
                [_cell(v) for v in ("employee", person["employee_id"], person["team"], "", key, "")]
                + ["", _cell(person[key])]
            )
        for day, cls in _all_days(person, listed):
            detail = listed.get(day) or {}
            writer.writerow(
                [
                    _cell(v)
                    for v in (
                        "day",
                        person["employee_id"],
                        person["team"],
                        day,
                        cls,
                        detail.get("why"),
                        detail.get("leave_type"),
                        1,
                    )
                ]
            )
    for key in TOTAL_KEYS:
        writer.writerow(
            [_cell(v) for v in ("total", "", "", "", key, "", "", report["totals"][key])]
        )
    return out.getvalue()


def _all_days(person: dict[str, Any], listed: dict[str, dict]) -> Iterable[tuple[str, str]]:
    """Every day in the employee's window with its class, from the one-letter day codes."""
    first = date.fromisoformat(person["first_day"])
    for offset, code in enumerate(person["day_classes"]):
        yield (first + timedelta(days=offset)).isoformat(), CODE_CLASSES[code]


def read_back(text: str) -> tuple[dict[str, int], list[str]]:
    """The totals computed again from the CSV's day rows, and any row that disagrees."""
    rows = [[_unescape(c) for c in row] for row in csv.reader(io.StringIO(text))]
    problems: list[str] = []
    if not rows or tuple(rows[0]) != CSV_COLUMNS:
        return {}, ["the header is not the report header"]
    by_person: dict[str, dict[str, int]] = {}
    stated: dict[str, dict[str, int]] = {}
    totals_stated: dict[str, int] = {}
    for row in rows[1:]:
        if len(row) != len(CSV_COLUMNS):
            problems.append("a row has the wrong number of cells")
            continue
        record, employee_id, _, _, cls, _, _, count = row
        if record == "day":
            counts = by_person.setdefault(employee_id, dict.fromkeys(DAY_CLASSES, 0))
            if cls not in counts:
                problems.append(f"an unknown class {cls!r}")
                continue
            counts[cls] += 1
        elif record == "employee":
            stated.setdefault(employee_id, {})[cls] = int(count)
        elif record == "total":
            totals_stated[cls] = int(count)
        else:
            problems.append(f"an unknown record {record!r}")
    totals = {
        "headcount": len(by_person),
        "working_days": sum(
            sum(v for k, v in c.items() if k != "weekend_or_holiday") for c in by_person.values()
        ),
        **{k: sum(c[k] for c in by_person.values()) for k in DAY_CLASSES if k != "present"},
        "present": sum(c["present"] for c in by_person.values()),
    }
    totals["review_items"] = totals["unapproved_absence"] + totals["data_gap"]
    totals["employees_with_no_absence"] = sum(
        1 for c in by_person.values() if c["unapproved_absence"] == 0 and c["data_gap"] == 0
    )
    totals = {k: totals[k] for k in TOTAL_KEYS}
    for employee_id, counts in by_person.items():
        if stated.get(employee_id) != counts:
            problems.append(f"the count rows of {employee_id} differ from its day rows")
    if set(stated) != set(by_person):
        problems.append("the count rows and the day rows name different employees")
    if totals_stated != totals:
        problems.append("the total rows differ from the day rows")
    return totals, problems


def totals_from_csv(text: str) -> dict[str, Any]:
    """The totals the CSV gives. Any disagreement inside the file shows as `problems`."""
    totals, problems = read_back(text)
    return {**totals, "problems": len(problems)} if problems else totals


def totals_from_markdown(text: str) -> dict[str, int]:
    """The figures in the Markdown summary table, by total key."""
    labels = {label: key for key, label in SUMMARY}
    out: dict[str, int] = {}
    section = text.split("## Summary", 1)[-1].split("\n## ", 1)[0]
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 2 and cells[0] in labels and cells[1].isdigit():
            out[labels[cells[0]]] = int(cells[1])
    return out


def _md(value: Any) -> str:
    """A table cell: no pipe and no line break can come from a value."""
    return str(value).replace("|", "/").replace("\n", " ") if value is not None else ""


def _days_text(person: dict[str, Any]) -> str:
    parts = []
    days = sorted(person["days"], key=lambda d: (d["class"], d.get("leave_type") or "", d["day"]))
    for (cls, leave_type), items in groupby(days, key=lambda d: (d["class"], d.get("leave_type"))):
        dates = [d["day"] for d in items]
        label = CLASS_WORDS[cls] + (f" ({leave_type})" if leave_type else "")
        if person.get("read_failed") and cls == "data_gap":
            parts.append(f"{label}: every working day ({len(dates)})")
        else:
            parts.append(f"{label}: {', '.join(dates)}")
    return "; ".join(parts) or "none"


def _review_lines(report: dict[str, Any]) -> list[str]:
    lines = []
    items = report["review"]
    for (employee_id, why), group in groupby(items, key=lambda r: (r["employee_id"], r["why"])):
        group = list(group)
        words = f"{CLASS_WORDS[group[0]['class']]} ({WHY_WORDS[why]})"
        if why == "read_failed":
            first, last = group[0]["day"], group[-1]["day"]
            lines.append(f"- {employee_id}, {first} to {last}, {len(group)} working days: {words}.")
        else:
            lines.extend(f"- {employee_id}, {r['day']}: {words}." for r in group)
    return lines or ["- None."]


def _skipped_lines(report: dict[str, Any]) -> list[str]:
    lines = []
    for item in report["skipped"]:
        words = SKIPPED_WORDS.get(item.get("what"), "{what}")
        lines.append(words.format_map({k: v or "" for k, v in item.items()}))
    return lines


def render_markdown(report: dict[str, Any]) -> str:
    totals = report["totals"]
    period = f"{report['period_start']} to {report['period_end']}"
    out = [
        f"# Monthly leave report: {report['month']}",
        "",
        f"Acme Synthetic Ltd, synthetic data. Period {period}.",
        "",
        "## Summary",
        "",
        "| Measure | Value |",
        "|---|---|",
    ]
    out += [f"| {label} | {totals[key]} |" for key, label in SUMMARY]
    out += [
        "",
        "## Employees",
        "",
        "| Employee | Team | Counted from | Counted to | Working days | Present | "
        "Approved leave | Unapproved absence | Data gap | Weekend or holiday | Days not present |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for p in report["employees"]:
        out.append(
            f"| {_md(p['employee_id'])} | {_md(p['team'])} | {p['first_day']} | {p['last_day']} "
            f"| {p['working_days']} | {p['present']} | {p['approved_leave']} "
            f"| {p['unapproved_absence']} | {p['data_gap']} | {p['weekend_or_holiday']} "
            f"| {_md(_days_text(p))} |"
        )
    out += ["", "## Needs HR review", "", *_review_lines(report), "", "## Footer", ""]
    skipped = _skipped_lines(report)
    out += [
        f"- Run ID: {report['run_id']}",
        f"- Request: {report['request_id']}",
        f"- Trigger: {report['trigger']}",
        f"- Date range: {period}. Attendance was read for this range only (REPORT-02).",
        f"- Flags: {', '.join(report['flags']) or 'none'}",
        f"- Skipped: {'; '.join(skipped) if skipped else 'none'}",
        "- Counting: weekends and company holidays are not working days. Days before a join "
        "date or after a leaving date are not counted. Only approved leave records count as "
        "leave. A note in an attendance row is never read (REPORT-04).",
        "- Totals are computed by code and checked by reading this file back (REPORT-05).",
        "- This report gives counts from the HR system only. It shows no absence reasons "
        "and no advice (REPORT-09).",
        "",
    ]
    return "\n".join(out)
