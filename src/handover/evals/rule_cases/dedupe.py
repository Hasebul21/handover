"""Rule cases for duplicate request detection (DEDUP-01).

The rule is decided inside the fund, leave and information handlers, so each case runs a whole
request on the scripted stub model. The row `S-FUND-17` holds the same USD 50 request twice
under two message IDs. The row `S-FUND-18` holds two requests that differ in the amount.
"""

from handover.evals.rule_cases import fires, harness, quiet


@fires("DEDUP-01", via="request")
def dedup_01_fires() -> str:
    # The second request has the first one's employee, amount and course, so it is not actioned.
    return harness.decided_by(harness.run(harness.extra_scenario("S-FUND-17")), request=1)


@quiet("DEDUP-01", via="request", expect="FUND-06")
def dedup_01_quiet() -> str:
    # One key field differs (USD 60 for USD 50), so the second request is handled as new.
    return harness.decided_by(harness.run(harness.extra_scenario("S-FUND-18")), request=1)
