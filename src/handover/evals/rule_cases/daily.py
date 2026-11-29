"""Rule cases for the daily agent-wide cap (DAILY-01).

The cap is decided inside the fund and leave handlers, so each case runs a whole request on
the scripted stub model. The row `S-FUND-16` holds eleven fund requests from eleven employees
on one day, each for USD 50. The daily count is ten.
"""

from handover.evals.rule_cases import fires, harness, quiet

ROW = "S-FUND-16"
COUNT = 10  # rules/rules.yaml: daily_cap.fund.max_count


@fires("DAILY-01", via="request")
def daily_01_fires() -> str:
    # The eleventh approval of the day would pass the daily count, so it goes to HR.
    return harness.decided_by(harness.run(harness.extra_scenario(ROW)), request=COUNT)


@quiet("DAILY-01", via="request", expect="FUND-06")
def daily_01_quiet() -> str:
    # The tenth approval of the day is the last one under the count, so it is approved.
    row = harness.extra_scenario(ROW)
    row["inbox"] = row["inbox"][:COUNT]
    return harness.decided_by(harness.run(row), request=COUNT - 1)
