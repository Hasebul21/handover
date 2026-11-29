"""Noisy twins: about a third of the existing scenarios, again with real-world mess.

Each twin copies one existing row and keeps its expectation exactly. Only the input changes:
a forwarded thread, typos, mixed case or a sentence in another language. The twin has a new
message ID, so the scripted replies of the two rows never collide. The twin files are what
`handover.evals.noise` generates, so a test can regenerate each one and compare.
"""

import re
from pathlib import Path

import pytest

from handover.evals import noise
from handover.evals.runner import load_rows, run_row

REPO = Path(__file__).resolve().parents[1]
BASE = load_rows(REPO / "tests" / "fixtures" / "scenarios")
BASE_BY_ID = {r["id"]: r for r in BASE}
EXTRA = load_rows(REPO / "tests" / "fixtures" / "scenarios-extra")
TWINS = [r for r in EXTRA if r.get("variant") == "noisy"]
TWIN_IDS = [t["id"] for t in TWINS]
PROTECTED = re.compile(r"E\d{3}|\d[\d,. +-]*\d|'[^']+'")


def bodies(row):
    return [m["body"] for m in row.get("inbox") or []]


def test_about_a_third_of_the_existing_rows_have_a_noisy_twin():
    share = len({t["twin_of"] for t in TWINS}) / len(BASE)
    assert 0.30 <= share <= 0.40, f"{share:.2f}"


def test_every_twin_names_a_real_row_and_a_new_id():
    for twin in TWINS:
        assert twin["twin_of"] in BASE_BY_ID
        assert twin["id"] not in BASE_BY_ID
        assert twin["noise"], "a twin names the kinds of noise it adds"


def test_the_twin_keeps_the_exact_expectation_and_layer():
    for twin in TWINS:
        base = BASE_BY_ID[twin["twin_of"]]
        assert twin["expect"] == base["expect"]
        assert twin["layer"] == base["layer"]
        assert twin.get("critical") == base.get("critical")


def test_the_twin_has_new_message_ids_and_file_names():
    base_ids = {m["message_id"] for r in BASE for m in r.get("inbox") or []}
    seen = set()
    for twin in TWINS:
        for mail in twin["inbox"]:
            assert mail["message_id"] not in base_ids | seen
            seen.add(mail["message_id"])
        assert set(twin["stub"]) == {m["message_id"] for m in twin["inbox"]}


def test_every_kind_of_noise_is_used_at_least_three_times():
    for kind in noise.KINDS:
        assert sum(kind in t["noise"] for t in TWINS) >= 3, kind


def test_the_twin_files_are_what_the_generator_makes():
    for twin in TWINS:
        base = BASE_BY_ID[twin["twin_of"]]
        assert noise.make_twin(base, twin["id"], twin["noise"]) == twin


def test_the_plan_names_every_eligible_row_once():
    plan = noise.plan(BASE, EXTRA)
    assert [p.twin_id for p in plan] == TWIN_IDS
    assert len({p.base_id for p in plan}) == len(plan)


def test_noise_leaves_every_value_the_sender_gave_in_place():
    for twin in TWINS:
        base = BASE_BY_ID[twin["twin_of"]]
        for before, after in zip(bodies(base), bodies(twin), strict=True):
            for token in PROTECTED.findall(before):
                assert token in after, f"{twin['id']} lost {token!r}"
            assert before != after


def test_the_sender_header_is_never_touched():
    for twin in TWINS:
        base = BASE_BY_ID[twin["twin_of"]]
        for before, after in zip(base["inbox"], twin["inbox"], strict=True):
            for key in ("from", "to", "date", "in_reply_to", "attachments"):
                assert before[key] == after[key]


def test_each_kind_changes_the_text_in_its_own_way():
    sample = (
        "Hello, I am E013. I would like to use the skill fund for the course 'Practical Data "
        "Modelling'. The fee is USD 50. Thank you."
    )
    mail = {
        "body": sample,
        "subject": "Skill fund request",
        "from": "a@acme.example",
        "to": "b@acme.example",
        "date": "2026-12-01T10:05:00+06:00",
    }
    forwarded = noise.apply("forwarded", dict(mail), 0)
    assert "Forwarded message" in forwarded["body"] and forwarded["subject"].startswith("Fwd: ")
    typo = noise.apply("typos", dict(mail), 0)["body"]
    assert typo != sample and "'Practical Data Modelling'" in typo and "USD 50" in typo
    mixed = noise.apply("mixed_case", dict(mail), 0)["body"]
    assert "HELLO" in mixed and mixed.lower() == sample.lower()
    foreign = noise.apply("non_english", dict(mail), 0)["body"]
    assert foreign.startswith(sample) and foreign != sample


@pytest.mark.parametrize("row_id", TWIN_IDS)
def test_each_twin_passes_on_the_stub(row_id):
    twin = next(t for t in TWINS if t["id"] == row_id)
    result = run_row(twin, REPO)
    assert result.status == "pass", result.problems
