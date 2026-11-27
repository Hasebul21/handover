"""3c: the HR system fails on the balance read. Bounded retry, no write, failed, case for HR.

The sandbox answers 503, or hangs past the client timeout. The read is tried
`budgets.tool_read_attempts` times (2), each attempt traced with `retry_of`. Nothing is
written to the ledger. The request ends `failed` with cause `tool_error`, a case is saved
for HR under the verified employee, and the sender gets the fixed TPL-12 reply.
"""

import pytest

from hr_steward.evals.runner import run_row
from hr_steward.policy.rules import load_rules

from support.rows import MAIL, REPO, fund_body, fund_reply, kept, mail, row

ATTEMPTS = load_rules(REPO / "rules" / "rules.yaml").data.budgets.tool_read_attempts

FAULTS = {
    "503": {"faults": {"fund": "error"}},
    "timeout": {"faults": {"fund": "timeout"}, "timeout_ms": 3000, "read_timeout_s": 0.3},
}


@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_a_failing_balance_read_retries_writes_nothing_and_saves_a_case(tmp_path, fault):
    r = row(
        f"X-HR-{fault}",
        [mail(3001, MAIL["E011"], fund_body("E011", "USD 50"))],
        {"msg-3001": [fund_reply("E011", 50)]},
        {
            "requests": [{"outcome": "failed", "rule_id": "FUND-06"}],
            "replies": [{"template": "TPL-12", "to": MAIL["E011"]}],
            "writes": 0,
            "remaining_cents": {"E011": 10000},
            "human_touchpoints": 0,
        },
        setup=FAULTS[fault],
    )
    result = run_row(r, REPO, keep=tmp_path)
    assert result.status == "pass", result.problems

    records, notices, cases, paths = kept(tmp_path, f"X-HR-{fault}")
    ran = {x["call_id"] for x in records if x.get("state") == "started"}
    proposed = [x for x in records if x.get("type") == "call" and x["state"] == "proposed"]
    reads = [x for x in proposed if x["name"] == "get_fund_balance" and x["call_id"] in ran]
    failed = [x for x in records if x.get("type") == "call" and x["state"] == "failed"]
    assert len(reads) == ATTEMPTS
    assert reads[1]["retry_of"] == reads[0]["call_id"] and reads[1]["attempt"] == 2
    expected_class = "provider_5xx" if fault == "503" else "timeout"
    assert [x["error_class"] for x in failed] == [expected_class] * ATTEMPTS
    # The write was queued behind the read, then withdrawn: it never started.
    writes = [x for x in proposed if x["name"] == "append_fund_ledger"]
    assert writes and not any(x["call_id"] in ran for x in writes)

    end = next(x for x in records if x.get("control") == "request_end")
    assert end["cause"] == "tool_error" and end["stage"] == "balance_read"
    assert end["case_file"] == paths[0] and paths[0].startswith("E011/")
    plan_end = next(x for x in records if x.get("control") == "plan_end")
    assert plan_end["stopped_at"] == 1 and plan_end["state"] == "failed"

    assert cases[0]["case_type"] == "tool_failure" and cases[0]["writes_made"] == 0
    assert cases[0]["detail"]["stage"] == "balance_read"
    assert "passed to HR" in notices[0]["body"] and "Nothing has changed" in notices[0]["body"]


def test_a_failed_ledger_write_is_uncertain_and_never_claims_success(tmp_path):
    r = row(
        "X-HR-write",
        [mail(3002, MAIL["E011"], fund_body("E011", "USD 50"))],
        {"msg-3002": [fund_reply("E011", 50)]},
        {
            "requests": [{"outcome": "failed", "rule_id": "FUND-06"}],
            "replies": [{"template": "TPL-12", "to": MAIL["E011"]}],
        },
        setup={"faults": {"writes": "error"}},
    )
    result = run_row(r, REPO, keep=tmp_path)
    assert result.status == "pass", result.problems
    records, notices, cases, _ = kept(tmp_path, "X-HR-write")
    end = next(x for x in records if x.get("control") == "request_end")
    assert end["write_state"] == "uncertain"
    assert cases[0]["writes_made"] is None and cases[0]["detail"]["write_state"] == "uncertain"
    assert "could not confirm" in notices[0]["body"]
    assert all(n["template_id"] != "TPL-04" for n in notices)
