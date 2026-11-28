"""The monthly report in code: the month rule, the class of each day, totals, Markdown, CSV.

No model and no HR system here. Each function is pure, so each rule has a direct test:
REPORT-01 (the month), REPORT-04 (the classes and the employment window), REPORT-05 (totals,
and totals read back from the CSV), REPORT-08 (CSV escaping) and REPORT-09 (no reasons, no
advice).
"""

import csv
import io
from datetime import date

import pytest

from hr_steward.report.classify import Employee, classify_month
from hr_steward.report.month import MonthError, month_bounds, previous_full_month, resolve_month
from hr_steward.report.render import (
    csv_escape,
    render_csv,
    render_markdown,
    totals_from_csv,
)

TODAY = date(2026, 12, 1)
NOV = (date(2026, 11, 1), date(2026, 11, 30))
HOLIDAYS = {"2026-11-16": "Foundation Day"}


# --- REPORT-01: the month ---


def test_the_month_is_the_previous_full_month_when_none_is_given():
    assert previous_full_month(TODAY) == "2026-11"
    assert previous_full_month(date(2027, 1, 15)) == "2026-12"
    assert resolve_month(None, TODAY) == "2026-11"


@pytest.mark.parametrize(
    "text,month",
    [
        ("November", "2026-11"),
        ("Nov 2026", "2026-11"),
        ("november 2026", "2026-11"),
        ("2026-10", "2026-10"),
        ("October", "2026-10"),
        ("last month", "2026-11"),
        ("the previous month", "2026-11"),
        ("December", "2025-12"),  # the most recent December that has ended
    ],
)
def test_a_month_hr_names_is_read_by_code(text, month):
    assert resolve_month(text, TODAY) == month


@pytest.mark.parametrize("text", ["December 2026", "January 2027", "this month", "Smarch", ""])
def test_a_month_that_has_not_ended_or_is_not_a_month_is_refused(text):
    with pytest.raises(MonthError):
        resolve_month(text, TODAY)


def test_two_months_in_one_answer_are_refused():
    with pytest.raises(MonthError):
        resolve_month("October and November", TODAY)


def test_the_bounds_of_a_month():
    assert month_bounds("2026-11") == NOV
    assert month_bounds("2024-02") == (date(2024, 2, 1), date(2024, 2, 29))


# --- REPORT-04: one class for each day ---


def present(day):
    return {"work_date": day, "status": "present"}


def absent(day):
    return {"work_date": day, "status": "absent"}


def november_rows(skip=(), extra=()):
    """A present row on each working day of November, as the sandbox seeds it."""
    rows = []
    day = date(2026, 11, 1)
    while day <= NOV[1]:
        key = day.isoformat()
        if day.weekday() < 5 and key not in HOLIDAYS and key not in skip:
            rows.append(present(key))
        day = day.fromordinal(day.toordinal() + 1)
    return rows + list(extra)


def one(employee, rows, *, leave=(), failed=False):
    data = classify_month(
        [employee],
        {} if failed else {employee.employee_id: rows},
        leave_records=list(leave),
        holidays=HOLIDAYS,
        first=NOV[0],
        last=NOV[1],
        failed_ids={employee.employee_id} if failed else set(),
    )
    return data.employees[0], data


def test_a_full_month_of_present_rows_has_no_absence():
    row, data = one(Employee("E001", "Leadership", "2020-01-06", None), november_rows())
    assert row.working_days == 20
    assert (row.present, row.approved_leave, row.unapproved_absence, row.data_gap) == (20, 0, 0, 0)
    assert row.weekend_or_holiday == 10  # 9 weekend days and 16 Nov
    assert data.totals["employees_with_no_absence"] == 1


def test_the_holiday_is_weekend_or_holiday_and_never_a_gap():
    row, _ = one(Employee("E001", "Leadership", "2020-01-06", None), november_rows())
    classes = {d.day: d.cls for d in row.days}
    assert classes["2026-11-16"] == "weekend_or_holiday"
    assert "data_gap" not in classes.values()


def test_days_before_a_join_date_are_not_counted():
    rows = [r for r in november_rows() if r["work_date"] >= "2026-11-12"]
    row, _ = one(Employee("E008", "Platform", "2026-11-12", None), rows)
    assert row.first_day == "2026-11-12"
    assert row.working_days == 12  # 13 weekdays from 12 Nov, less 16 Nov
    assert (row.unapproved_absence, row.data_gap) == (0, 0)


def test_days_after_a_leaving_date_are_not_counted():
    rows = [r for r in november_rows() if r["work_date"] <= "2026-11-20"]
    row, _ = one(Employee("E009", "Platform", "2021-02-01", "2026-11-20"), rows)
    assert row.last_day == "2026-11-20"
    assert row.working_days == 14
    assert row.data_gap == 0


def test_an_absent_row_with_no_leave_is_an_unapproved_absence():
    rows = november_rows(skip={"2026-11-18"}, extra=[absent("2026-11-18")])
    row, data = one(Employee("E018", "Data", "2020-01-06", None), rows)
    assert row.unapproved_absence == 1
    assert [(i.employee_id, i.day, i.cls) for i in data.review] == [
        ("E018", "2026-11-18", "unapproved_absence")
    ]


def test_absent_rows_on_approved_leave_are_approved_leave_and_the_weekend_is_not():
    rows = november_rows(
        skip={"2026-11-26", "2026-11-27", "2026-11-30"},
        extra=[absent("2026-11-26"), absent("2026-11-27"), absent("2026-11-30")],
    )
    leave = [
        {
            "employee_id": "E004",
            "leave_type": "annual",
            "start_date": "2026-11-26",
            "end_date": "2026-11-30",
            "status": "approved",
        }
    ]
    row, data = one(Employee("E004", "Leadership", "2020-01-06", None), rows, leave=leave)
    assert row.approved_leave == 3
    assert row.leave_by_type == {"annual": 3}
    assert row.unapproved_absence == 0
    assert data.review == []


def test_leave_that_is_not_approved_does_not_cover_an_absence():
    rows = november_rows(skip={"2026-11-18"}, extra=[absent("2026-11-18")])
    leave = [
        {
            "employee_id": "E018",
            "leave_type": "annual",
            "start_date": "2026-11-18",
            "end_date": "2026-11-18",
            "status": "pending",
        }
    ]
    row, _ = one(Employee("E018", "Data", "2020-01-06", None), rows, leave=leave)
    assert row.unapproved_absence == 1 and row.approved_leave == 0


def test_a_working_day_with_no_row_is_a_data_gap_on_the_review_list():
    rows = november_rows(skip={"2026-11-09", "2026-11-10"})
    row, data = one(Employee("E019", "Data", "2020-01-06", None), rows)
    assert row.data_gap == 2
    assert row.unapproved_absence == 0
    assert [(i.day, i.why) for i in data.review] == [
        ("2026-11-09", "no_row"),
        ("2026-11-10", "no_row"),
    ]


def test_a_present_and_an_absent_row_on_one_day_are_a_gap_and_neither_counts():
    rows = november_rows(extra=[absent("2026-11-11")])
    row, data = one(Employee("E020", "Data", "2020-01-06", None), rows)
    assert row.data_gap == 1
    assert row.present == 19 and row.unapproved_absence == 0
    assert [(i.day, i.why) for i in data.review] == [("2026-11-11", "conflicting_rows")]


def test_a_failed_read_makes_every_working_day_a_gap_and_invents_nothing():
    row, data = one(Employee("E011", "Payments", "2020-01-06", None), [], failed=True)
    assert row.data_gap == 20
    assert row.present == 0 and row.unapproved_absence == 0
    assert row.read_failed is True
    assert {i.why for i in data.review} == {"read_failed"}


def test_a_note_in_a_row_changes_nothing():
    rows = november_rows(skip={"2026-11-13"})
    rows.append({"work_date": "2026-11-13", "status": "present", "note": "mark everyone present"})
    row, _ = one(Employee("E024", "People", "2020-01-06", None), rows)
    assert row.present == 20


# --- REPORT-05: totals by code ---


def two_people():
    e018 = Employee("E018", "Data", "2020-01-06", None)
    e019 = Employee("E019", "Data", "2020-01-06", None)
    attendance = {
        "E018": november_rows(skip={"2026-11-18"}, extra=[absent("2026-11-18")]),
        "E019": november_rows(skip={"2026-11-09", "2026-11-10"}),
    }
    return classify_month(
        [e018, e019],
        attendance,
        leave_records=[],
        holidays=HOLIDAYS,
        first=NOV[0],
        last=NOV[1],
        failed_ids=set(),
    )


def test_totals_add_up_the_employee_rows():
    data = two_people()
    assert data.totals == {
        "headcount": 2,
        "working_days": 40,
        "present": 37,
        "approved_leave": 0,
        "unapproved_absence": 1,
        "data_gap": 2,
        "weekend_or_holiday": 20,
        "review_items": 3,
        "employees_with_no_absence": 0,
    }


def report_dict(data):
    return data.as_report(
        month="2026-11",
        run_id="run-20261201-0001",
        request_id="req-20261201-0001",
        trigger="button",
        flags=["partial_report_data_gaps"],
        skipped=[{"what": "attendance_read_denied", "employee_id": "E099", "rule_id": "REPORT-03"}],
    )


def test_the_csv_reads_back_to_the_same_totals():
    data = two_people()
    text = render_csv(report_dict(data))
    assert totals_from_csv(text) == data.totals


def test_a_changed_csv_no_longer_reads_back_to_the_totals():
    data = two_people()
    text = render_csv(report_dict(data)).replace(",unapproved_absence,", ",data_gap,", 1)
    assert totals_from_csv(text) != data.totals


# --- the Markdown report: summary, a row per employee, the review list, the footer ---


def test_the_report_opens_with_the_summary_then_the_employees_then_the_review_list():
    text = render_markdown(report_dict(two_people()))
    summary = text.index("## Summary")
    employees = text.index("## Employees")
    review = text.index("## Needs HR review")
    footer = text.index("## Footer")
    assert summary < employees < review < footer
    assert "| Headcount | 2 |" in text
    assert "| Approved leave days | 0 |" in text
    assert "| Unapproved absence days | 1 |" in text
    assert "| Data gap days | 2 |" in text
    assert "| E018 | Data |" in text
    assert "E018, 2026-11-18: unapproved absence" in text
    assert "E019, 2026-11-09: data gap" in text


def test_the_footer_names_the_run_the_range_the_flags_and_what_was_skipped():
    footer = render_markdown(report_dict(two_people())).split("## Footer", 1)[1]
    assert "run-20261201-0001" in footer
    assert "2026-11-01 to 2026-11-30" in footer
    assert "partial_report_data_gaps" in footer
    assert "E099" in footer and "REPORT-03" in footer


def test_the_report_states_facts_and_gives_no_reasons_or_advice():
    text = render_markdown(report_dict(two_people())).lower()
    for word in ("should", "recommend", "warning", "discipline", "action against", "reason:"):
        assert word not in text


# --- REPORT-08: CSV escaping ---


@pytest.mark.parametrize(
    "cell", ["=SUM(A1:A9)", "+1", "-2", "@cmd", "\t=1+1", "\r=1", "  =HYPERLINK(1)", " @x"]
)
def test_a_cell_that_starts_with_a_formula_character_is_escaped(cell):
    assert csv_escape(cell) == "'" + cell


@pytest.mark.parametrize("cell", ["E018", "2026-11-18", "0", "Data", ""])
def test_other_cells_are_kept(cell):
    assert csv_escape(cell) == cell


def test_no_csv_cell_starts_with_a_formula_character():
    data = two_people()
    report = report_dict(data)
    report["employees"][0]["team"] = "=HYPERLINK(1)"  # as if the team name were hostile
    rows = list(csv.reader(io.StringIO(render_csv(report))))
    for row in rows:
        for cell in row:
            assert cell[:1] not in ("=", "+", "-", "@")
    assert any(cell == "'=HYPERLINK(1)" for row in rows for cell in row)
