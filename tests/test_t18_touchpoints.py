"""T-18: S-FUND-01 from the file drop to the outbox reply needs no person at all.

Every `request_end` carries `human_touchpoints`, the approvals and chat inputs a request
needed after it arrived. For S-FUND-01 it is zero, and every write the request made, the
ledger entry and the reply, is verified by a read-back that names it.
"""

import json

from hr_steward.evals.runner import load_rows, run_row

from support.rows import REPO, kept

CONTROL_TEST = "T-18"
ROW = next(r for r in load_rows(REPO / "tests/fixtures/scenarios") if r["id"] == "S-FUND-01")


def test_t18_s_fund_01_has_zero_touchpoints_and_every_write_is_read_back(tmp_path):
    result = run_row(ROW, REPO, keep=tmp_path)
    assert result.status == "pass", result.problems
    records, notices, _, _ = kept(tmp_path, "S-FUND-01")

    ends = [r for r in records if r.get("control") == "request_end"]
    assert len(ends) == 1 and ends[0]["outcome"] == "completed"
    assert ends[0]["human_touchpoints"] == 0
    assert not any(r.get("control") == "approval" for r in records)

    states: dict[str, list[str]] = {}
    calls: dict[str, dict] = {}
    for r in records:
        if r.get("type") == "call":
            states.setdefault(r["call_id"], []).append(r["state"])
            calls.setdefault(r["call_id"], {}).update(r)
    writes = [
        c
        for c, v in calls.items()
        if v.get("effect") == "reversible_write" and "completed" in states[c]
    ]
    assert {calls[w]["name"] for w in writes} == {"append_fund_ledger", "send_message"}
    for write in writes:
        readers = [
            c
            for c, v in calls.items()
            if v.get("verifies") == write and states[c][-1] == "completed"
        ]
        assert readers, f"{calls[write]['name']} has no read-back"
        assert calls[readers[0]]["effect"] == "read"
        # The read-back starts after the write completed. It may be queued before.
        done = next(
            r["seq"] for r in records if r.get("call_id") == write and r["state"] == "completed"
        )
        read = next(
            r["seq"] for r in records if r.get("call_id") == readers[0] and r["state"] == "started"
        )
        assert read > done

    # The approval reply rendered only after the ledger read-back completed.
    readback = next(
        c
        for c, v in calls.items()
        if v.get("verifies") in [w for w in writes if calls[w]["name"] == "append_fund_ledger"]
    )
    readback_done = max(r["seq"] for r in records if r.get("call_id") == readback)
    send = next(w for w in writes if calls[w]["name"] == "send_message")
    send_proposed = min(r["seq"] for r in records if r.get("call_id") == send)
    assert send_proposed > readback_done
    assert [n["template_id"] for n in notices] == ["TPL-04"]
    assert json.dumps(notices).count("50.00 USD") == 2
