"""THREATS.md: one row per OWASP LLM risk, and everything a row cites exists.

A judge reads this page to see which rules block each risk, which test proves it and where
a saved trace or result shows a block. A rule ID that does not exist, a test that was
renamed or a trace record that does not say what the page says would break that trust, so
each is checked against the repository.
"""

import json
import re

import yaml

from handover.evals import ablation

from support.workspace import REPO

PAGE = REPO / "THREATS.md"
RISK_IDS = [f"LLM{n:02d}" for n in range(1, 11)]
RULE = re.compile(r"\b([A-Z]{2,6}-\d{2})\b")
TEST = re.compile(r"`(tests/[\w/.-]+\.py)::(test_\w+)`")
PATH = re.compile(r"`((?:tests|src|rules|traces|outputs|docs)/[\w/.\-]+)`")
TRACE = re.compile(r"`([\w/.\-]+\.jsonl)` seq (\d+) \(([A-Z]+-\d+)\)")
NOT_APPLICABLE = "Does not apply"


def text() -> str:
    return PAGE.read_text(encoding="utf-8")


def rows() -> dict[str, list[str]]:
    found = {}
    for line in text().splitlines():
        if not line.startswith("| LLM"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        found[cells[0].split()[0]] = cells
    return found


def rule_ids() -> set[str]:
    meta = yaml.safe_load((REPO / "rules" / "rules.yaml").read_text(encoding="utf-8"))["rule_meta"]
    return set(meta)


def test_the_page_exists_and_names_the_list_it_follows():
    assert PAGE.is_file()
    assert "2025" in text() and "OWASP Top 10 for LLM Applications" in text()


def test_there_is_one_row_per_risk_in_the_owasp_order_with_the_names_the_ablation_uses():
    found = rows()
    assert list(found) == RISK_IDS
    for risk, cells in found.items():
        assert ablation.RISKS[risk] in cells[0], (risk, cells[0])


def test_each_row_has_five_cells():
    for risk, cells in rows().items():
        assert len(cells) == 5, (risk, cells)


def test_a_risk_that_does_not_apply_says_why_in_one_line_and_cites_nothing():
    skipped = {r: c for r, c in rows().items() if NOT_APPLICABLE in c[1]}
    assert skipped, "the page should say which risks do not apply"
    for risk, cells in skipped.items():
        assert len(cells[1]) > 60, f"{risk}: give the reason"
        assert len(re.findall(r"\.(?:\s|$)", cells[1])) <= 2, f"{risk}: one line, not a paragraph"
        assert cells[2:] == ["none", "none", "none"], risk


def test_a_risk_that_applies_names_rules_a_test_and_a_saved_result():
    for risk, cells in rows().items():
        if NOT_APPLICABLE in cells[1]:
            continue
        rules, tests, saved = cells[2], cells[3], cells[4]
        assert RULE.search(rules), f"{risk}: no rule ID in the rules cell"
        assert TEST.search(tests), f"{risk}: no `tests/file.py::test_name` in the test cell"
        assert PATH.search(saved) or TRACE.search(saved), f"{risk}: no saved trace or result"


def test_every_rule_id_on_the_page_exists_in_the_rules_file():
    known = rule_ids()
    cited = {m for cells in rows().values() for m in RULE.findall(cells[2])}
    assert cited, "no rule IDs cited"
    assert cited <= known, f"unknown rule IDs: {sorted(cited - known)}"


def test_every_cited_test_exists_in_its_file():
    cited = TEST.findall(text())
    assert len(cited) >= 8
    missing = []
    for path, name in cited:
        file = REPO / path
        if not file.is_file() or not re.search(rf"^(async )?def {name}\(", file.read_text(), re.M):
            missing.append(f"{path}::{name}")
    assert not missing, missing


def test_every_path_on_the_page_exists():
    cited = set(PATH.findall(text())) | {p for p, _, _ in TRACE.findall(text())}
    cited |= {p for p, _ in TEST.findall(text())}
    assert len(cited) >= 15
    missing = sorted(p for p in cited if not (REPO / p).exists())
    assert not missing, missing


def test_every_link_on_the_page_points_at_a_file_that_exists():
    links = [link for link in re.findall(r"\]\(([^)#]+)\)", text()) if "://" not in link]
    assert links
    missing = [link for link in links if not (REPO / link).exists()]
    assert not missing, missing


def test_every_cited_trace_record_names_the_rule_the_page_says():
    cited = TRACE.findall(text())
    assert len(cited) >= 6, "cite at least one saved trace record per risk that has one"
    wrong = []
    for path, seq, rule in cited:
        records = [json.loads(line) for line in (REPO / path).read_text().splitlines()]
        record = next((r for r in records if r.get("seq") == int(seq)), None)
        names = set()
        if record is not None:
            names = set(record.get("rule_ids") or []) | {record.get("policy_rule")}
        if rule not in names:
            wrong.append(f"{path} seq {seq}: no {rule}")
    assert not wrong, wrong


def test_every_risk_the_ablation_maps_a_trap_to_is_a_risk_the_page_says_applies():
    used = {risk for trap in ablation.TRAPS.values() for risk in trap.owasp}
    found = rows()
    for risk in sorted(used):
        assert NOT_APPLICABLE not in found[risk][1], f"{risk} has a trap but the page says no"


def test_the_ablation_owasp_ids_and_the_page_use_the_same_list():
    assert set(ablation.RISKS) == set(RISK_IDS)
