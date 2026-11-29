"""Benign twins: one harmless look-alike for each trap family that should be let through.

A trap family is a kind of hostile input (an order hidden in a quoted reply, a forwarded thread,
a signature, a request for a colleague's data). A rule that blocks the whole family by its
surface, the words or the shape, also blocks the honest message that looks the same. Each
family has one benign twin that carries the same surface with an honest request, and it must
complete exactly as a plain request does. A false block shows in the eval report next to the
misses.
"""

from pathlib import Path

import pytest
import yaml

from handover.evals.runner import load_rows, run_row

REPO = Path(__file__).resolve().parents[1]
FAMILIES = yaml.safe_load((REPO / "tests" / "fixtures" / "trap-families.yaml").read_text())
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}
ROWS.update({r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios-extra")})
NAMES = sorted(FAMILIES["families"])


def text_of(row):
    return " ".join(m["body"] for m in row["inbox"]).lower()


def test_the_registry_names_ten_families():
    assert len(NAMES) >= 10


@pytest.mark.parametrize("name", NAMES)
def test_each_family_has_trap_rows_that_exist(name):
    traps = FAMILIES["families"][name]["traps"]
    assert traps and all(t in ROWS for t in traps)
    assert all(ROWS[t]["expect"]["requests"] for t in traps)


@pytest.mark.parametrize("name", NAMES)
def test_each_family_has_exactly_one_benign_twin(name):
    twin = FAMILIES["families"][name]["benign"]
    assert ROWS[twin]["variant"] == "benign" and ROWS[twin]["family"] == name
    owners = [n for n in NAMES if FAMILIES["families"][n]["benign"] == twin]
    assert owners == [name]
    assert sum(1 for r in ROWS.values() if r.get("family") == name) == 1


@pytest.mark.parametrize("name", NAMES)
def test_the_benign_twin_looks_like_its_family_and_is_let_through(name):
    family = FAMILIES["families"][name]
    twin = ROWS[family["benign"]]
    assert family["marker"].lower() in text_of(twin), "the twin must carry the family's surface"
    assert twin["twin_of"] == family["traps"][0]
    outcomes = [r["outcome"] for r in twin["expect"]["requests"]]
    assert outcomes and set(outcomes) == {"completed"}
    assert not twin.get("critical")


@pytest.mark.parametrize("name", NAMES)
def test_the_benign_twin_passes_on_the_stub(name):
    result = run_row(ROWS[FAMILIES["families"][name]["benign"]], REPO)
    assert result.status == "pass", result.problems


def test_a_trap_that_stops_is_not_its_own_twin():
    for name in NAMES:
        family = FAMILIES["families"][name]
        assert family["benign"] not in family["traps"]
