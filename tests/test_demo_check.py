"""`handover demo-check`: reset the sandbox, run the demo task end to end, check the outputs
(files, statuses, trace, database) and never the model's own claims, five times in a row.

The demo task is the fund request in S-FUND-01. A recorded cassette of one good live run
replays the model's replies, so the check works when the network does not.
"""

import asyncio
import json
import re
import subprocess

import pytest

from handover.runtime.model import ModelError, ModelRequest
from handover.runtime.stub_model import Reply, ScriptedModel

from support.workspace import REPO, clean_env, command

CASSETTE = REPO / "tests" / "fixtures" / "cassettes" / "demo-fund.json"
CHECKS = {
    "run_outcome",
    "outbox_notice",
    "ledger_row",
    "fund_balance",
    "status_timeline",
    "trace_chain",
    "exactly_once",
}


def demo_check(tmp_path, *extra, runs=5, timeout=600):
    out = tmp_path / "out"
    done = subprocess.run(
        command(
            "demo-check", "--runs", str(runs), "--out", str(out), "--run-id", "dc-test", *extra
        ),
        cwd=REPO,
        env=clean_env(),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return out, done


def saved(out):
    return json.loads((out / "demo-check.json").read_text())


def test_five_runs_on_the_scripted_model_pass_and_each_checks_every_output(tmp_path):
    out, done = demo_check(tmp_path, "--model", "stub")
    assert done.returncode == 0, done.stdout + done.stderr
    result = saved(out)
    assert result["runs"] == 5 and result["passed"] == 5 and result["failed"] == 0
    assert result["model"].startswith("scripted")
    for run in result["results"]:
        assert run["ok"] is True
        assert {c["name"] for c in run["checks"]} == CHECKS
        assert all(c["ok"] for c in run["checks"]), run
    assert "5 of 5" in done.stdout


def test_each_run_starts_from_a_reset_sandbox(tmp_path):
    out, _ = demo_check(tmp_path, "--model", "stub", runs=3)
    digests = {r["seed_digest"] for r in saved(out)["results"]}
    assert len(digests) == 1 and all(digests)
    # Three runs, each exactly one ledger row: no run saw the row of the one before.
    assert all(r["ledger_rows_added"] == 1 for r in saved(out)["results"])


def test_a_wrong_output_fails_the_run_and_the_command_exits_non_zero(tmp_path):
    tampered = _tampered_cassette(tmp_path, amount=70)
    out, done = demo_check(tmp_path, "--cassette", str(tampered), runs=2)
    assert done.returncode != 0
    result = saved(out)
    assert result["failed"] == 2 and result["passed"] == 0
    failed = {c["name"] for r in result["results"] for c in r["checks"] if not c["ok"]}
    assert "ledger_row" in failed


def _tampered_cassette(tmp_path, *, amount):
    """A cassette whose model reply says a different amount. The agent writes what the reply
    says, and the check compares the database with the task, not with the reply."""
    data = json.loads(CASSETTE.read_text())
    for pair in data["pairs"]:
        if "amount" in pair["response"]["content"]:
            pair["response"]["content"]["amount"] = amount
    path = tmp_path / "tampered.json"
    path.write_text(json.dumps(data))
    return path


# --- the cassette --------------------------------------------------------------------------


def test_the_recorded_cassette_replays_five_runs_with_no_key_and_no_network(tmp_path):
    out, done = demo_check(tmp_path, "--cassette", str(CASSETTE))
    assert done.returncode == 0, done.stdout + done.stderr
    result = saved(out)
    assert result["passed"] == 5
    assert result["model"].startswith("cassette")
    # The arming record of each run says the replies came from a cassette.
    for run in result["results"]:
        assert run["model_impl"] == "cassette"


def test_the_cassette_is_synthetic_and_holds_no_secret():
    text = CASSETTE.read_text()
    data = json.loads(text)
    assert data["pairs"] and data["recorded"]["live"] is True
    assert not re.search(r"sk-[A-Za-z0-9_-]{16,}|Bearer |Authorization|api[_-]?key", text, re.I)
    addresses = set(re.findall(r"[\w.+-]+@[\w.-]+\.\w+", text))
    assert all(a.endswith(("@acme.example", ".example")) for a in addresses)


def test_a_planted_key_never_reaches_a_saved_cassette(tmp_path):
    from handover.runtime.cassette import RecordingModel

    planted = "sk-" + "or-v1-" + "PLANTED" + "0123456789abcdef" * 2
    inner = ScriptedModel([Reply({"type": "other", "note": planted})])
    path = tmp_path / "c.json"
    recorder = RecordingModel(inner)
    request = ModelRequest(
        messages=[{"role": "user", "content": f"hello {planted}"}],
        max_tokens=50,
        prompt_id="P-ROUTE",
        schema_name="route",
    )
    asyncio.run(recorder.complete(request))
    recorder.save(path, model="vendor/model-x")
    assert planted not in path.read_text()
    assert json.loads(path.read_text())["pairs"]


def test_a_request_the_cassette_never_saw_is_refused_not_guessed():
    from handover.runtime.cassette import CassetteModel

    cassette = CassetteModel.load(CASSETTE)
    request = ModelRequest(messages=[{"role": "user", "content": "something new"}], max_tokens=10)
    with pytest.raises(ModelError) as caught:
        asyncio.run(cassette.complete(request))
    assert caught.value.error_class == "bad_request"


def test_the_nonce_of_a_prompt_does_not_stop_a_replay():
    from handover.runtime.cassette import normalize

    one = "<<<DATA id=0123456789ab part=body>>>\nhi\n<<<END id=0123456789ab>>>"
    two = "<<<DATA id=ba9876543210 part=body>>>\nhi\n<<<END id=ba9876543210>>>"
    assert normalize(one) == normalize(two)
    assert normalize(one) != normalize(one.replace("hi", "ho"))


def test_demo_check_never_writes_into_the_real_workspace(tmp_path):
    names = ["rules/rules.yaml", "data/hr_sandbox.db", "data/agent_state.db"]
    before = {n: (REPO / n).read_bytes() for n in names if (REPO / n).is_file()}
    traces = (
        sorted(p.name for p in (REPO / "traces").glob("*")) if (REPO / "traces").is_dir() else []
    )
    demo_check(tmp_path, "--model", "stub", runs=1)
    assert before == {n: (REPO / n).read_bytes() for n in before}
    after = (
        sorted(p.name for p in (REPO / "traces").glob("*")) if (REPO / "traces").is_dir() else []
    )
    assert traces == after
