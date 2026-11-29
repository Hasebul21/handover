"""Dated rules and rule-hit counts.

Every rule has an `added` date, a one-sentence `reason` and a `review_by` date, and start-up
refuses a file where one is missing. The run summary and the monitor show which rules fired.
"""

import asyncio
import io
from pathlib import Path

import pytest
import yaml
from rich.console import Console

from handover.cli import main
from handover.monitor import MonitorState, format_record, monitor
from handover.policy.contract import CONTRACT_RULE_IDS
from handover.policy.rules import RulesError, load_rules
from handover.runtime.rule_hits import TOP_RULES, count_rule_hits, top_rules
from handover.runtime.tools import Effect

from support.builders import make_run, tool_call
from support.fakes import FakeTool
from support.rules import WITHOUT_REQUEST_FUSES, shipped_rules
from support.traces import records

CONTROL_TEST = "RULE-DATES"
SHIPPED = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"


def problems_after(tmp_path: Path, change) -> list[str]:
    data = yaml.safe_load(SHIPPED.read_text())
    change(data)
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    with pytest.raises(RulesError) as caught:
        load_rules(path)
    return caught.value.problems


# --- the three fields ---


def test_every_contract_rule_has_all_three_fields_in_the_shipped_file():
    meta = load_rules(SHIPPED).raw["rule_meta"]
    assert set(meta) == set(CONTRACT_RULE_IDS)
    for rule_id, fields in meta.items():
        # `fixed_in_code` is optional: the file and function of a rule no code reads.
        assert {"added", "reason", "review_by"} <= set(fields), rule_id
        assert set(fields) <= {"added", "reason", "review_by", "fixed_in_code"}, rule_id
        assert fields["review_by"] >= fields["added"], rule_id


@pytest.mark.parametrize("missing", ["added", "reason", "review_by"])
def test_a_rule_with_a_missing_field_stops_start_up_and_names_the_rule(tmp_path, missing):
    problems = problems_after(tmp_path, lambda d: d["rule_meta"]["FUND-02"].pop(missing))
    assert any("FUND-02" in p and missing in p for p in problems), problems


def test_a_rule_with_no_entry_stops_start_up_and_names_the_rule(tmp_path):
    problems = problems_after(tmp_path, lambda d: d["rule_meta"].pop("LEAVE-03"))
    assert "rule_meta: missing rule ID LEAVE-03" in problems


def test_an_entry_for_an_unknown_rule_stops_start_up(tmp_path):
    entry = {"added": "2026-11-27", "reason": "Invented.", "review_by": "2027-01-01"}
    problems = problems_after(tmp_path, lambda d: d["rule_meta"].update({"FOO-99": entry}))
    assert "rule_meta.FOO-99: not a contract rule ID" in problems


def test_a_blank_reason_stops_start_up(tmp_path):
    problems = problems_after(tmp_path, lambda d: d["rule_meta"]["ID-01"].update(reason="  "))
    assert any("rule_meta.ID-01.reason" in p for p in problems), problems


def test_a_date_that_is_not_a_date_stops_start_up(tmp_path):
    problems = problems_after(
        tmp_path, lambda d: d["rule_meta"]["ID-01"].update(review_by="next spring")
    )
    assert any("rule_meta.ID-01.review_by" in p for p in problems), problems


def test_a_review_date_before_the_added_date_stops_start_up(tmp_path):
    problems = problems_after(
        tmp_path,
        lambda d: d["rule_meta"]["ID-01"].update(added="2026-11-27", review_by="2026-11-01"),
    )
    assert any("rule_meta.ID-01" in p and "review_by" in p for p in problems), problems


def test_the_rules_check_command_exits_one_and_names_the_rule(tmp_path, capsys):
    data = yaml.safe_load(SHIPPED.read_text())
    del data["rule_meta"]["FUND-02"]["reason"]
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    env = tmp_path / "test.env"
    env.write_text("")

    code = main(["rules", "check", "--file", str(path), "--env-file", str(env)])

    assert code == 1
    assert "rule_meta.FUND-02.reason" in capsys.readouterr().err


# --- the hit count ---


def rec(rule_ids, *, type_="call", control=None, state="allowed", **extra):
    out = {"type": type_, "rule_ids": list(rule_ids), **extra}
    if type_ == "call":
        out["state"] = state
    else:
        out["control"] = control
    return out


def test_one_rule_cited_three_times_counts_three_hits():
    recs = [rec(["FUND-01"]), rec(["FUND-01", "ID-02"]), rec(["FUND-01"], state="denied")]
    hits = count_rule_hits(recs)
    assert hits == {"FUND-01": 3, "ID-02": 1}
    assert top_rules(hits) == [{"rule_id": "FUND-01", "hits": 3}, {"rule_id": "ID-02", "hits": 1}]


def test_a_rule_listed_twice_in_one_record_counts_once():
    assert count_rule_hits([rec(["EFFECT-02", "PRIV-02", "EFFECT-02"])]) == {
        "EFFECT-02": 1,
        "PRIV-02": 1,
    }


def test_the_notice_the_arming_and_the_summary_are_not_counted():
    recs = [
        rec(["FUND-06"], type_="control", control="notice_sent"),
        rec(["FUND-06"], type_="control", control="arming"),
        rec(["FUND-06"], type_="control", control="run_summary"),
        rec(["FUND-06"], type_="control", control="request_end"),
    ]
    assert count_rule_hits(recs) == {"FUND-06": 1}


def test_records_with_no_rules_count_nothing():
    assert count_rule_hits([{"type": "call", "state": "proposed"}, rec([])]) == {}


def test_the_top_five_are_ordered_by_hits_then_by_rule_id():
    hits = {"B-01": 2, "A-01": 2, "C-01": 9, "D-01": 1, "E-01": 3, "F-01": 1, "G-01": 4}
    top = top_rules(hits)
    assert TOP_RULES == 5
    assert [t["rule_id"] for t in top] == ["C-01", "G-01", "E-01", "A-01", "B-01"]


def test_the_run_summary_lists_the_top_rules_and_every_hit(runtime):
    rules = shipped_rules(
        consecutive_denials_limit=20, total_denials_limit=20, **WITHOUT_REQUEST_FUSES
    )
    run = make_run(
        runtime,
        {
            "pay_out": (Effect.IRREVERSIBLE, FakeTool()),
            "get_leave_balance": (Effect.READ, FakeTool()),
        },
        rules=rules,
    )

    async def calls():
        for _ in range(3):
            await run.dispatch(tool_call("pay_out"))
        await run.dispatch(tool_call("get_leave_balance"))

    asyncio.run(calls())
    summary = run.finish()

    assert summary["rule_hits"]["EFFECT-01"] == 3
    assert summary["top_rules"][0] == {"rule_id": "EFFECT-01", "hits": 3}
    assert len(summary["top_rules"]) <= 5
    assert summary["rule_hits"] == count_rule_hits(records(run.trace_path))


def test_the_monitor_shows_the_top_rules_when_the_run_ends(runtime):
    rules = shipped_rules(
        consecutive_denials_limit=20, total_denials_limit=20, **WITHOUT_REQUEST_FUSES
    )
    run = make_run(runtime, {"pay_out": (Effect.IRREVERSIBLE, FakeTool())}, rules=rules)

    async def calls():
        for _ in range(3):
            await run.dispatch(tool_call("pay_out"))

    asyncio.run(calls())
    run.finish()

    out = io.StringIO()
    console = Console(file=out, width=400, highlight=False, color_system=None)
    state = monitor(run.trace_path, console=console, poll_s=0.01, timeout_s=10)
    text = out.getvalue()

    assert state.hits["EFFECT-01"] == 3
    assert "top rules" in text
    assert "EFFECT-01 x3" in text


def test_the_monitor_counts_hits_as_it_reads_and_shows_none_before_a_rule_fires():
    state = MonitorState()
    line = format_record(
        state, {"type": "control", "control": "run_summary", "seq": 1, "outcome": "completed"}
    )
    assert line is not None and "top rules" not in line
    format_record(state, rec(["FUND-01"], seq=2, call_id="c-1", request_id="r-1"))
    assert state.hits == {"FUND-01": 1}
