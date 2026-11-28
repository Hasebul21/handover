# December attendance for the tour

Run ID `2026-11-29T0455-december-seed`. Saved on November 29, 2026, Asia/Dhaka. The header is in `header.json`.

| File | What it holds |
|---|---|
| `pytest-red.txt` | `tests/test_december_seed.py` before the change: the file did not collect, because the option it uses did not exist. |
| `pytest-full.txt` | The whole suite after the change, with `pytest-exit.txt` holding its exit code. |
| `ruff.txt` | `uv run ruff check .` after the change. |
| `tour-output.txt` | The `submission` tour on the stub model: exit 0 after 181 s, every scene held for the same time as before (C7 holds 17 s). |
| `c7-report-december.png` | Scene C7 at 116 s: the automatic report for 2026-12 on the Reports page. |

## The problem

The tour moves the sandbox date into January, so the loop builds the December report. The sandbox had attendance for October and November only. Scene C7 read "data gap 517" and "review items 517" (528 working days, less 11 approved leave days: 6 from the seed and 5 from E006's request approved in an earlier scene).

## The change

- The seed takes an option, the last day that has attendance. The default stays 30 November, so the default seed and its digest `5ff09d77...` do not change, and every test that pins them still passes untouched.
- The tour asks for 31 December and seeds its sandbox again whenever it resets. The rows come from the same generator and the same rules: one row per working day, none on weekends or the 25 December holiday, none for E009 (left on 20 November), Platform remote on Fridays. E016's 8 December and E017's 14 to 18 December are absent days that match their approved leave records.
- The tour prints the new digest when it resets: `e9cb4a62887a20f37ea68dda228592b861e81fb5ed7247dd92565f0588e88392`, 1542 attendance rows (1014 plus 24 people times 22 days).
- `tour/sets/submission.json` is unchanged: same scenes, same order, same durations.

## What scene C7 shows now

E006's 5 leave days from the earlier scene have an attendance row each, because the seed does not know about a request approved during the tour, so the report counts them as present. The seeded leave days (E016, E017) match their absent rows.

`c7-report-december.png`: the By month row for 2026-12, Ready, automatic run: approved leave 6, data gap 0, employees with no absence 24, headcount 24, present 522, review items 0, unapproved absence 0, weekend or holiday 216, working days 528.

## What the tests check

- The default seed keeps its digest, its 1014 rows and its last day, 30 November.
- The extended seed has a new digest that two builds repeat, and its October and November rows are the same rows as before.
- Every employee has a row on each of the 22 working days of December, except E009, who has none. No row falls on a weekend or the holiday.
- The only December absences are the two approved leave records. A December row equals what the generator makes. The row count is the default plus 528.
- A tour reset seeds December and prints the pinned digest.
- The December report through `handover report`: 24 in headcount, 0 data gap days, 0 days to review, and the rows of E001, E016 and E017. Without the option the same report is all data gaps.

## Known limits

- The extended seed has attendance rows for days after the sandbox date of 1 December. Only the tour uses it, and its date move reaches January before any December row is read.
- The default sandbox, and the Reset button of a portal that is not in a tour, still have no December attendance. A reader who moves the date into January there still gets a month of data gaps.
- The portal's report panel can show a November report that is not in the list (a state kept by the page, seen in the screenshot). Not changed here.
