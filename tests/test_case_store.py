"""Case files are keyed by employee and case ID, and are written once."""

import json

import pytest

from hr_steward.agent.cases import CaseError, CaseStore


def case(case_id="CASE-20261201-0001", employee_id="E013", verified=True, **detail):
    return {
        "case_id": case_id,
        "case_type": "tool_failure",
        "requester": {"employee_id": employee_id, "verified": verified},
        "detail": detail or {"tool": "get_fund_balance"},
    }


def test_a_case_is_filed_under_its_verified_employee(tmp_path):
    store = CaseStore(tmp_path)
    path, digest = store.save(case(), owner="E013")

    assert path == tmp_path / "E013" / "CASE-20261201-0001.json"
    assert json.loads(path.read_text())["case_id"] == "CASE-20261201-0001"
    assert len(digest) == 64


def test_the_owner_comes_from_the_caller_never_from_the_case(tmp_path):
    # The payload claims E011 and verified, but trusted code bound no employee.
    path, _ = CaseStore(tmp_path).save(case(employee_id="E011", verified=True), owner=None)
    assert path.parent.name == "unknown"


def test_another_employee_cannot_read_a_case_by_naming_its_id(tmp_path):
    store = CaseStore(tmp_path)
    store.save(case(employee_id="E011"), owner="E011")

    assert store.get("E011", "CASE-20261201-0001") is not None
    assert store.get("E013", "CASE-20261201-0001") is None
    assert store.get(None, "CASE-20261201-0001") is None
    assert store.get("E011", "../E013/CASE-20261201-0001") is None


def test_saving_the_same_case_again_keeps_the_first_file(tmp_path):
    store = CaseStore(tmp_path)
    path, first = store.save(case(), owner="E013")
    again, second = store.save(case(note="changed on a resumed run"), owner="E013")

    assert again == path and second == first
    assert "note" not in json.loads(path.read_text())["detail"]


def test_a_different_case_under_a_used_id_is_refused(tmp_path):
    store = CaseStore(tmp_path)
    store.save(case(), owner="E013")
    other = {**case(), "request_id": "req-20261201-0002"}
    with pytest.raises(CaseError):
        store.save(other, owner="E013")


@pytest.mark.parametrize("bad", ["CASE-1", "../x", "CASE-20261201-0001/../../x"])
def test_a_bad_case_id_is_refused(tmp_path, bad):
    with pytest.raises(CaseError):
        CaseStore(tmp_path).save(case(case_id=bad), owner="E013")
