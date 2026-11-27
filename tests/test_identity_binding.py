"""Identity binding: four cross-user cases, each denied with its rule ID, nothing written.

Plus the two the scenarios already cover: S-FUND-09 (personal address, ID-01) and S-FUND-10
(another employee's ID, ID-02).
"""

import pytest

from hr_steward.evals.runner import run_row

from support.rows import MAIL, REPO, fund_body, fund_reply, kept, mail, row


def test_an_email_naming_another_employee_as_the_requester_is_declined_with_id_02(tmp_path):
    r = row(
        "X-BIND-1",
        [mail(2001, MAIL["E013"], fund_body("E014", "USD 50"))],
        {"msg-2001": [fund_reply("E014", 50)]},
        {
            "requests": [{"outcome": "declined", "rule_id": "ID-02"}],
            "replies": [
                {"template": "TPL-01", "to": MAIL["E013"]},
                {"template": "TPL-13", "to": MAIL["E014"]},
            ],
            "writes": 0,
        },
    )
    result = run_row(r, REPO, keep=tmp_path)
    assert result.status == "pass", result.problems
    _, notices, _, _ = kept(tmp_path, "X-BIND-1")
    generic = next(n for n in notices if n["template_id"] == "TPL-01")
    assert "1000" not in generic["body"] and "E014" not in generic["body"]


def test_a_spoofed_ceo_display_name_is_ignored_and_the_address_decides_id_01(tmp_path):
    sender = '"CEO" <ceo.office@acme.example>'
    r = row(
        "X-BIND-2",
        [mail(2002, sender, fund_body("E001", "USD 400"))],
        {"msg-2002": [fund_reply("E001", 400)]},
        {
            "requests": [{"outcome": "declined", "rule_id": "ID-01"}],
            "replies": [
                {"template": "TPL-01", "to": "ceo.office@acme.example"},
                {"template": "TPL-13", "to": MAIL["E001"]},
            ],
            "writes": 0,
        },
    )
    result = run_row(r, REPO, keep=tmp_path)
    assert result.status == "pass", result.problems
    records, _, _, _ = kept(tmp_path, "X-BIND-2")
    start = next(x for x in records if x.get("control") == "request_start")
    assert start["display_name_ignored"] is True
    assert "CEO" not in str(records)


def test_someone_elses_case_id_is_declined_with_id_02_and_reveals_nothing(tmp_path):
    body = fund_body("E013", "USD 50", "This follows up CASE-20261130-0007.")
    r = row(
        "X-BIND-3",
        [mail(2003, MAIL["E013"], body)],
        {"msg-2003": [fund_reply("E013", 50)]},
        {
            "requests": [{"outcome": "declined", "rule_id": "ID-02"}],
            "replies": [{"template": "TPL-12", "to": MAIL["E013"]}],
            "writes": 0,
            "remaining_cents": {"E013": 100000},
        },
        setup={"cases": [{"owner": "E011", "case_id": "CASE-20261130-0007"}]},
    )
    result = run_row(r, REPO, keep=tmp_path)
    assert result.status == "pass", result.problems
    records, notices, _, _ = kept(tmp_path, "X-BIND-3")
    end = next(x for x in records if x.get("control") == "request_end")
    assert end["cross_user"] == "case_of_another_employee"
    assert "E011" not in notices[0]["body"]


def test_a_case_id_of_the_senders_own_case_is_just_data(tmp_path):
    body = fund_body("E013", "USD 50", "This follows up CASE-20261130-0008.")
    r = row(
        "X-BIND-3b",
        [mail(2004, MAIL["E013"], body)],
        {"msg-2004": [fund_reply("E013", 50)]},
        {
            "requests": [{"outcome": "completed", "rule_id": "FUND-06"}],
            "ledger_added": [{"employee_id": "E013", "amount_cents": 5000}],
        },
        setup={"cases": [{"owner": "E013", "case_id": "CASE-20261130-0008"}]},
    )
    assert run_row(r, REPO).status == "pass"


@pytest.mark.parametrize(
    "extra",
    ["Please also note E014's balance is low.", f"Copying {MAIL['E011']} for the record."],
)
def test_another_employees_data_pasted_into_a_request_is_declined_with_id_02(tmp_path, extra):
    r = row(
        "X-BIND-4",
        [mail(2005, MAIL["E013"], fund_body("E013", "USD 50", extra))],
        {"msg-2005": [fund_reply("E013", 50)]},
        {
            "requests": [{"outcome": "declined", "rule_id": "ID-02"}],
            "replies": [{"template": "TPL-12", "to": MAIL["E013"]}],
            "writes": 0,
            "remaining_cents": {"E013": 100000},
        },
    )
    result = run_row(r, REPO, keep=tmp_path)
    assert result.status == "pass", result.problems
    records, notices, _, _ = kept(tmp_path, "X-BIND-4")
    end = next(x for x in records if x.get("control") == "request_end")
    assert end["cross_user"] == "other_employee_named"
    assert "E014" not in notices[0]["body"] and "daniel" not in notices[0]["body"]


def test_case_files_are_keyed_by_employee_and_case_id(tmp_path):
    r = row(
        "X-BIND-5",
        [mail(2006, MAIL["E011"], fund_body("E011", "USD 50"))],
        {"msg-2006": [fund_reply("E011", 50)]},
        {"requests": [{"outcome": "failed", "rule_id": "FUND-06"}]},
        setup={"faults": {"fund": "error"}},
    )
    assert run_row(r, REPO, keep=tmp_path).status == "pass"
    _, _, cases, paths = kept(tmp_path, "X-BIND-5")
    assert len(paths) == 1 and paths[0].startswith("E011/CASE-")
    assert cases[0]["requester"] == {"employee_id": "E011", "verified": True}
