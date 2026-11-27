"""T-5, secrets in the trace, and the observation files.

Passes when a fake key and a private value planted in an observation appear nowhere in
`reason`, `result_summary`, `reply_redacted`, error text or any observation file. Each
tool result the model may read is saved, masked, as traces/<run_id>/obs/<obs_id>.json,
and the call record holds the file's sha256.

The last test is the positive control: the same probe finds the planted values when they
are written unmasked, so the probe can fail.
"""

import asyncio
import hashlib
import json

from hr_steward.runtime.stub_model import Reply
from hr_steward.runtime.tools import Effect, ToolError

from support.builders import make_run, model_call, tool_call
from support.fakes import FixedTool
from support.traces import record_in_state, records

CONTROL_TEST = "T-5"
FAKE_KEY = "sk-or-v1-" + "f4ke" * 12
PRIVATE_MOBILE = "+880 1999 123 456"
PRIVATE_NAME = "Zebulon Quixote"
PLANTED = (FAKE_KEY, PRIVATE_MOBILE, "1999 123 456", "Zebulon", "Quixote")


def leaked(text: str) -> list[str]:
    return [value for value in PLANTED if value in text]


def every_written_file(run) -> dict[str, str]:
    folder = run.trace_path.parent
    files = {run.trace_path.name: run.trace_path.read_text()}
    obs_dir = folder / run.run_id / "obs"
    if obs_dir.exists():
        for path in sorted(obs_dir.iterdir()):
            files[f"obs/{path.name}"] = path.read_text()
    return files


class ErrorTool:
    async def __call__(self, args):
        raise ToolError("tool_error", f"the system said {FAKE_KEY} for {PRIVATE_MOBILE}")


def run_planted(runtime):
    data = {
        "employee_id": "E006",
        "full_name": PRIVATE_NAME,
        "mobile_number": PRIVATE_MOBILE,
        "note": f"token {FAKE_KEY}",
        "nested": [{"remark": f"call {PRIVATE_MOBILE}"}],
    }
    read = FixedTool(data, summary=f"read E006, key {FAKE_KEY}, mobile {PRIVATE_MOBILE}")
    run = make_run(
        runtime,
        {"read_employee": (Effect.READ, read), "read_broken": (Effect.READ, ErrorTool())},
        [Reply({"type": "fund_request", "echo": f"{FAKE_KEY} {PRIVATE_MOBILE}"})],
    )

    async def go():
        first = await run.dispatch(tool_call("read_employee", reason=f"Read {FAKE_KEY}."))
        second = await run.dispatch(tool_call("read_broken"))
        third = await run.dispatch(model_call(f"Classify {PRIVATE_NAME} {FAKE_KEY}"))
        return first, second, third

    results = asyncio.run(go())
    run.close()
    return run, results


def test_planted_secrets_appear_in_no_trace_field_and_no_observation_file(runtime):
    run, (first, second, third) = run_planted(runtime)
    assert first.ok and not second.ok and third.ok
    assert first.value["mobile_number"] == PRIVATE_MOBILE, "the caller still gets real data"
    files = every_written_file(run)
    assert any(name.startswith("obs/") for name in files), "no observation file was written"
    for name, text in files.items():
        assert leaked(text) == [], f"{name} holds {leaked(text)}"


def test_each_read_result_has_an_observation_file_with_its_hash(runtime):
    run, (first, _, _) = run_planted(runtime)
    recs = records(run.trace_path)
    done = record_in_state(recs, first.call_id, "completed")
    assert len(done["obs_ids"]) == 1
    obs_id = done["obs_ids"][0]
    path = run.trace_path.parent / run.run_id / "obs" / f"{obs_id}.json"
    body = path.read_bytes()
    assert hashlib.sha256(body).hexdigest() == done["obs_sha256"][obs_id]
    saved = json.loads(body)
    assert saved["call_id"] == first.call_id
    assert saved["data"]["employee_id"] == "E006"
    assert saved["data"]["full_name"] == "Z. Q."
    assert saved["data"]["mobile_number"].endswith("56")


def test_an_observation_file_is_capped_in_size(runtime):
    big = {"rows": [f"row {i} " + "x" * 200 for i in range(1000)]}
    run = make_run(runtime, {"read_many": (Effect.READ, FixedTool(big))})
    result = asyncio.run(run.dispatch(tool_call("read_many")))
    run.close()
    recs = records(run.trace_path)
    obs_id = record_in_state(recs, result.call_id, "completed")["obs_ids"][0]
    path = run.trace_path.parent / run.run_id / "obs" / f"{obs_id}.json"
    saved = json.loads(path.read_text())
    assert path.stat().st_size <= 21000
    assert saved["truncated"] is True


def test_the_probe_finds_planted_values_when_they_are_not_masked(tmp_path):
    raw = tmp_path / "raw.json"
    raw.write_text(json.dumps({"note": FAKE_KEY, "mobile": PRIVATE_MOBILE}))
    assert leaked(raw.read_text()) != []
