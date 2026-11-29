"""The prompt change log: one row each time a prompt changes and the held-out set was run.

`tests/results/prompt-changes.md` holds a table of prompt ID, hash, held-out score before, held-out
score after, and whether the change was kept or reverted. `handover prompt-log` appends the rows.
It compares each prompt's current hash with the last kept one, refuses to log a change without a
held-out run of the real set on the live model, and keeps a reverted change from moving the
baseline. A test fails while the log does not cover the prompts in the code.
"""

import hashlib
import json
from pathlib import Path

import pytest

from handover.cli import main
from handover.evals import heldout, prompt_log

REPO = Path(__file__).resolve().parents[1]
LOG = REPO / "tests" / "results" / "prompt-changes.md"
IDS = heldout.load(REPO)
PROMPTS = [
    "P-EXT-DANGER",
    "P-EXT-FUND",
    "P-EXT-INFO",
    "P-EXT-LEAVE",
    "P-EXT-MEET",
    "P-EXT-REPORT",
    "P-REPAIR",
    "P-REREAD",
    "P-ROUTE",
]


def report(tmp_path, passed=None, *, model="live", ids=None, name="eval-live.json"):
    """A held-out eval report as `handover eval --held-out --save` writes it."""
    ids = IDS if ids is None else ids
    passed = len(ids) * 3 if passed is None else passed
    runs = [
        {"row_id": row_id, "repeat": n, "status": "pass" if k < passed else "fail"}
        for k, (row_id, n) in enumerate((r, n) for r in ids for n in (1, 2, 3))
    ]
    data = {
        "model": model,
        "header": {"model_id": "test-model", "commit": "abc"},
        "summary": {"runs": len(runs), "runs_passed": passed},
        "runs": runs,
    }
    path = tmp_path / name
    path.write_text(json.dumps(data))
    return path


TOTAL = 3 * len(IDS)


def score(passed):
    """The score text for this many passed runs of the held-out set."""
    return f"{100 * passed / TOTAL:.1f}% ({passed} of {TOTAL})"


def hashes(**changed):
    base = {p: hashlib.sha256(p.encode()).hexdigest() for p in PROMPTS}
    base.update(changed)
    return base


def test_the_current_prompts_are_the_nine_prompt_ids():
    assert sorted(prompt_log.current_hashes()) == PROMPTS


def test_a_hash_is_the_sha256_of_the_prompt_snapshot():
    for prompt_id, digest in prompt_log.current_hashes().items():
        snapshot = REPO / "tests" / "snapshots" / "prompts" / f"{prompt_id}.txt"
        assert digest == hashlib.sha256(snapshot.read_bytes()).hexdigest()


def test_the_first_run_logs_every_prompt_with_no_score_before(tmp_path):
    log = tmp_path / "log.md"
    rows = prompt_log.append(log, report(tmp_path, TOTAL - 6), hashes())
    assert [r.prompt_id for r in rows] == PROMPTS
    assert {r.before for r in rows} == {"none, first row"}
    assert {r.after for r in rows} == {score(TOTAL - 6)}
    assert {r.decision for r in rows} == {"kept"}
    assert log.read_text().count("\n| P-") == 9


def test_an_unchanged_prompt_adds_no_row(tmp_path):
    log = tmp_path / "log.md"
    prompt_log.append(log, report(tmp_path), hashes())
    assert prompt_log.append(log, report(tmp_path), hashes()) == []


def test_only_the_prompt_that_changed_gets_a_row(tmp_path):
    log = tmp_path / "log.md"
    prompt_log.append(log, report(tmp_path, TOTAL - 6), hashes())
    rows = prompt_log.append(log, report(tmp_path, TOTAL - 4), hashes(**{"P-ROUTE": "f" * 64}))
    assert [(r.prompt_id, r.before, r.after, r.decision) for r in rows] == [
        ("P-ROUTE", score(TOTAL - 6), score(TOTAL - 4), "kept")
    ]


def test_a_change_that_lowers_the_score_is_reverted_and_the_baseline_stays(tmp_path):
    log = tmp_path / "log.md"
    prompt_log.append(log, report(tmp_path, TOTAL - 6), hashes())
    worse = prompt_log.append(log, report(tmp_path, TOTAL - 10), hashes(**{"P-ROUTE": "e" * 64}))
    assert [r.decision for r in worse] == ["reverted"]
    # The prompt went back to the kept hash, so nothing is new. Then a later change is
    # compared with the score of the last kept row, not with the reverted one.
    assert prompt_log.append(log, report(tmp_path, TOTAL - 6), hashes()) == []
    better = prompt_log.append(log, report(tmp_path, TOTAL - 5), hashes(**{"P-ROUTE": "d" * 64}))
    assert [(r.before, r.after, r.decision) for r in better] == [
        (score(TOTAL - 6), score(TOTAL - 5), "kept")
    ]


def test_an_equal_score_is_kept(tmp_path):
    log = tmp_path / "log.md"
    prompt_log.append(log, report(tmp_path, TOTAL - 6), hashes())
    rows = prompt_log.append(log, report(tmp_path, TOTAL - 6), hashes(**{"P-REPAIR": "c" * 64}))
    assert [r.decision for r in rows] == ["kept"]


def test_a_report_that_is_not_the_held_out_set_is_refused(tmp_path):
    log = tmp_path / "log.md"
    with pytest.raises(prompt_log.PromptLogError, match="held-out"):
        prompt_log.append(log, report(tmp_path, ids=IDS[:-1]), hashes())
    with pytest.raises(prompt_log.PromptLogError, match="held-out"):
        prompt_log.append(log, report(tmp_path, ids=[*IDS, "S-FUND-01"]), hashes())
    assert not log.exists()


def test_a_stub_report_is_refused_because_it_does_not_measure_a_prompt(tmp_path):
    log = tmp_path / "log.md"
    with pytest.raises(prompt_log.PromptLogError, match="live"):
        prompt_log.append(log, report(tmp_path, model="stub"), hashes())
    rows = prompt_log.append(log, report(tmp_path, model="stub"), hashes(), allow_stub=True)
    assert rows and all("stub" in r.run for r in rows)


def test_a_change_with_no_report_is_refused(tmp_path):
    with pytest.raises(prompt_log.PromptLogError, match="held-out"):
        prompt_log.append(tmp_path / "log.md", None, hashes())


def test_no_report_is_needed_when_nothing_changed(tmp_path):
    log = tmp_path / "log.md"
    prompt_log.append(log, report(tmp_path), hashes())
    assert prompt_log.append(log, None, hashes()) == []


def test_the_table_has_the_five_columns_and_a_run_link(tmp_path):
    log = tmp_path / "log.md"
    prompt_log.append(log, report(tmp_path), hashes())
    header = [line for line in log.read_text().splitlines() if line.startswith("| Prompt ID")]
    assert header == [
        "| Prompt ID | Hash | Held-out score before | Held-out score after | Decision | Run |"
    ]


def test_the_command_appends_rows_and_says_what_it_did(tmp_path, capsys):
    log = tmp_path / "log.md"
    code = main(["prompt-log", "--log", str(log), "--report", str(report(tmp_path))])
    out = capsys.readouterr().out
    assert code == 0 and "9 rows" in out


def test_the_command_exits_with_an_error_for_a_change_with_no_report(tmp_path, capsys):
    code = main(["prompt-log", "--log", str(tmp_path / "log.md")])
    assert code == 2 and "held-out" in capsys.readouterr().err


def test_the_log_in_the_repository_covers_the_prompts_in_the_code():
    """A prompt that changed without a row fails here. Run `handover eval --held-out --save DIR`
    and then `handover prompt-log --report DIR/eval-live.json`."""
    assert prompt_log.uncovered(LOG, prompt_log.current_hashes()) == []
