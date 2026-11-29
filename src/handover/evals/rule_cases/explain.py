"""Rule cases for the answer to "why was my request declined" (EXPLAIN-01).

The rule is decided inside the explain handler after the router recognises the question, so
each case runs a whole request on the scripted stub model. The row `S-ROUTE-16` holds a
declined fund request and then E011's question about it.
"""

from handover.evals.rule_cases import fires, harness, quiet

ROW = "S-ROUTE-16"
ASKING = 1  # the second request of the row is the question


@fires("EXPLAIN-01", via="request")
def explain_01_fires() -> str:
    # The router gives the label, so the answer is built from the first request's trace.
    return harness.decided_by(harness.run(harness.extra_scenario(ROW)), request=ASKING)


@quiet("EXPLAIN-01", via="request", expect="ROUTE-02")
def explain_01_quiet() -> str:
    # Without the label the same message is a confident `other`, and the router's fixed reply
    # for a request of no known type decides it. Nothing is looked up.
    row = harness.extra_scenario(ROW)
    row["stub"]["msg-7102"][0]["reply"]["signals"] = ["off_topic"]
    return harness.decided_by(harness.run(row), request=ASKING)
