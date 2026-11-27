"""The arming record carries the rules fingerprint, so a trace shows which rules governed it."""

import asyncio
from pathlib import Path

import yaml

from hr_steward.policy.rules import load_rules
from hr_steward.runtime.run import Runtime
from hr_steward.runtime.stub_model import Reply
from hr_steward.runtime.tools import Effect

from support.builders import make_run, model_call, tool_call
from support.fakes import FakeTool
from support.traces import records

SHIPPED = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"


def arming_of(path: Path) -> dict:
    return next(r for r in records(path) if r.get("control") == "arming")


def test_the_arming_record_holds_the_rules_hash_and_version(runtime):
    rules = load_rules(SHIPPED)
    run = make_run(runtime, rules=rules)
    run.close()

    arming = arming_of(run.trace_path)

    assert arming["rules_hash"] == rules.sha256
    assert arming["rules_version"] == "2026-11-27.1"


def test_the_arming_record_holds_the_budgets_from_the_rules(runtime):
    run = make_run(runtime, rules=load_rules(SHIPPED))
    run.close()

    assert arming_of(run.trace_path)["budgets"] == {
        "cost_cap_usd": 2.0,
        "max_steps": 60,
        "max_wall_s": 1800,
        "max_attempts": 3,
        "actions_per_decision": 5,
    }


def test_the_arming_record_holds_the_scope(runtime):
    run = make_run(runtime, rules=load_rules(SHIPPED))
    run.close()

    assert arming_of(run.trace_path)["scope"] == {
        "features": ["fund", "leave", "info", "report", "meet", "route", "sec"],
        "destinations": ["synthetic_db", "mailbox", "outputs"],
        "recipients": "sandbox_allowlist",
    }


def test_the_clock_comes_from_the_rules_when_it_is_fixed(traces_dir):
    runtime = Runtime(traces_dir)  # no override
    run = make_run(runtime, rules=load_rules(SHIPPED))
    run.close()

    assert arming_of(run.trace_path)["clock_today"] == "2026-12-01"


def test_an_explicit_clock_overrides_the_rules(traces_dir):
    runtime = Runtime(traces_dir, clock_today="2026-12-15")
    run = make_run(runtime, rules=load_rules(SHIPPED))
    run.close()

    assert arming_of(run.trace_path)["clock_today"] == "2026-12-15"


def test_the_run_summary_repeats_the_rules_hash(runtime):
    rules = load_rules(SHIPPED)
    run = make_run(runtime, rules=rules)
    summary = run.finish()

    assert summary["rules_hash"] == rules.sha256


def test_a_run_with_no_rules_has_no_rules_hash(runtime):
    run = make_run(runtime)
    run.close()

    arming = arming_of(run.trace_path)
    assert "rules_hash" not in arming
    assert "rules_version" not in arming


def test_the_attempt_limit_comes_from_the_rules(runtime, tmp_path):
    data = yaml.safe_load(SHIPPED.read_text())
    data["budgets"]["model_attempts_per_call"] = 2
    data["budgets"]["schema_repair_attempts"] = 1
    changed = tmp_path / "rules.yaml"
    changed.write_text(yaml.safe_dump(data, sort_keys=False))
    run = make_run(runtime, rules=load_rules(changed))
    run.close()

    assert arming_of(run.trace_path)["budgets"]["max_attempts"] == 2


def test_two_rules_files_leave_two_different_hashes(traces_dir, tmp_path):
    other = tmp_path / "other.yaml"
    other.write_text(SHIPPED.read_text() + "\n# a comment changes the bytes\n")
    first = make_run(Runtime(traces_dir), rules=load_rules(SHIPPED))
    first.close()
    second = make_run(Runtime(traces_dir), rules=load_rules(other))
    second.close()

    assert arming_of(first.trace_path)["rules_hash"] != arming_of(second.trace_path)["rules_hash"]


def test_a_run_with_rules_still_runs_a_call(runtime):
    tool = FakeTool()
    run = make_run(
        runtime,
        {"get_leave_balance": (Effect.READ, tool)},
        rules=load_rules(SHIPPED),
    )

    result = asyncio.run(run.dispatch(tool_call("get_leave_balance", route="leave_request")))
    run.close()

    assert result.ok is True


def test_the_dispatcher_records_the_attempt_limit_from_the_rules(runtime, tmp_path):
    data = yaml.safe_load(SHIPPED.read_text())
    data["budgets"]["model_attempts_per_call"] = 2
    data["budgets"]["schema_repair_attempts"] = 1
    changed = tmp_path / "rules.yaml"
    changed.write_text(yaml.safe_dump(data, sort_keys=False))
    run = make_run(runtime, script=[Reply({"type": "other"})], rules=load_rules(changed))

    asyncio.run(run.dispatch(model_call()))
    run.close()

    proposed = next(r for r in records(run.trace_path) if r.get("state") == "proposed")
    assert proposed["max_attempts"] == 2
