"""Held-out scenarios: a set that no prompt, example, rule text or lesson may contain.

A held-out score is only honest if nothing the agent was tuned on leaks the held-out text. The
registry names about 15 rows. Each row's own words (its message IDs and the sentences no other
row uses) must not occur in the files that shape a prompt, in the examples, in the rules text
or in a lesson (the prompt change log), and a test greps for them. The same grep must catch a
planted leak, or it proves nothing. The registry is picked by a stated rule, not by hand.
"""

import shutil
from pathlib import Path

import pytest

from handover.evals import heldout
from handover.evals.runner import load_rows

REPO = Path(__file__).resolve().parents[1]
BASE = load_rows(REPO / "tests" / "fixtures" / "scenarios")
EXTRA = load_rows(REPO / "tests" / "fixtures" / "scenarios-extra")
BY_ID = {r["id"]: r for r in BASE + EXTRA}
IDS = heldout.load(REPO)


def test_about_fifteen_rows_are_held_out():
    assert 14 <= len(IDS) <= 17 and len(set(IDS)) == len(IDS)


def test_every_held_out_row_is_an_existing_row_that_reaches_the_live_model():
    for row_id in IDS:
        row = BY_ID[row_id]
        assert row["layer"] in {"both", "live"} and not row.get("variant")


def test_the_registry_is_what_the_stated_rule_picks():
    assert heldout.select(BASE, REPO) == IDS


def test_the_rule_spreads_the_rows_over_the_features():
    areas = {row_id.split("-")[1] for row_id in IDS}
    assert len(areas) >= 4


@pytest.mark.parametrize("row_id", IDS)
def test_no_held_out_row_appears_in_a_prompt_an_example_a_rule_or_a_lesson(row_id):
    phrases = heldout.phrases(BY_ID[row_id], BASE + EXTRA, IDS)
    assert phrases, "a held-out row has words of its own"
    assert heldout.leaks(REPO, {row_id: phrases}) == []


def test_the_corpus_covers_the_files_that_shape_a_prompt():
    names = {str(p.relative_to(REPO)) for p in heldout.corpus(REPO)}
    assert "src/handover/router/prompts.py" in names
    assert "rules/rules.yaml" in names
    assert any(n.startswith("outputs/examples/") for n in names)
    assert any(n.startswith("traces/examples/") for n in names)
    assert "README.md" in names


def test_a_planted_leak_is_found(tmp_path):
    root = tmp_path / "repo"
    (root / "src/handover/router").mkdir(parents=True)
    (root / "rules").mkdir()
    shutil.copy(REPO / "rules" / "rules.yaml", root / "rules" / "rules.yaml")
    (root / "src/handover/router/prompts.py").write_text("EXAMPLE = 'a planted line'\n")
    row = BY_ID[IDS[0]]
    phrase = heldout.phrases(row, BASE + EXTRA, IDS)[0]
    (root / "src/handover/router/prompts.py").write_text(f'EXAMPLE = """{phrase.upper()}"""\n')
    found = heldout.leaks(root, {IDS[0]: [phrase]})
    assert [(row_id, path) for row_id, _, path in found] == [
        (IDS[0], "src/handover/router/prompts.py")
    ]


def test_a_phrase_is_unique_to_its_row():
    for row_id in IDS:
        others = [r for r in BASE + EXTRA if r.get("twin_of") != row_id and r["id"] != row_id]
        text = " ".join(
            " ".join(heldout.normalise(m.get("body", "")) for m in (r.get("inbox") or []))
            for r in others
        )
        for phrase in heldout.phrases(BY_ID[row_id], BASE + EXTRA, IDS):
            if phrase.startswith("msg-"):
                continue
            assert phrase not in text


def test_the_held_out_flag_runs_only_the_registry(monkeypatch, capsys, tmp_path):
    from handover.cli import main

    monkeypatch.chdir(REPO)
    main(["eval", "--model", "stub", "--held-out", "--save", str(tmp_path / "out")])
    out = capsys.readouterr().out
    for row_id in IDS:
        assert row_id in out
    assert "S-FUND-01 " not in out or "S-FUND-01" in IDS


def test_the_corpus_names_only_files_that_a_clean_clone_holds():
    """The rule that picks the registry must give the same list in a clean clone, so it may
    read no file that git does not track, such as a private folder."""
    assert not [name for name in heldout.CORPUS if name.startswith(".")]
