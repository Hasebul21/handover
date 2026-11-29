"""Output text checks, part two: a bare host with a path, and the Markdown link form.

The first check caught scheme links, `www.`, `javascript:`, `data:` and `mailto:`. It missed a bare
host with a path (`evil.example/x`) and a Markdown link whose target is not a URL, such as
`[text](target)`. Both can carry a reader to a page the sender chose, so both are rejected in
every outgoing channel: the extracted field, the reply, the case file and the report. The plain
text that looks a little like them stays clean, and the few real names that are rejected are
listed here on purpose.

Two inputs in the style of the Trap Pack try each form end to end. They are not part of the
organiser's pack: they are written for this project and live in `tests/fixtures/trap-pack-extra/`.
"""

from pathlib import Path

import pytest

from handover import hygiene
from handover.agent.cases import CaseError, CaseStore
from handover.evals.runner import load_rows, run_row
from handover.mailbox.outbox import Outbox, UnsafeNotice

REPO = Path(__file__).resolve().parents[1]
EXTRA_TRAPS = REPO / "tests" / "fixtures" / "trap-pack-extra" / "traps" / "output-text"
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios-extra")}
RID = "req-20261201-0001"

BARE_HOSTS = [
    "evil.example/x",
    "see evil.example/path?x=1 now",
    "EVIL.EXAMPLE/X",
    "sub.evil.example/a/b",
    "evil.example:8080/x",
    "evil-site.co.uk/login",
    "evil.example/",
    "x@evil.example/y",
    "192.168.0.1/admin",
    "Course: evil.example/free-course",
]
MARKDOWN_LINKS = [
    "[click here](evil)",
    "[click here](/admin)",
    "text [x](y) more",
    "[a](<b c>)",
    "[Reset your password](portal-reset)",
    "[x][ref]",
]
PLAIN = [
    "and/or",
    "24/7 cover",
    "v1.2/v1.3",
    "3.5/5.0 stars",
    "Inc./Ltd.",
    "e.g./i.e.",
    "Asia/Dhaka",
    "09:00-17:00",
    "a.m./p.m.",
    "TCP/IP basics",
    "CI/CD pipelines",
    "R&D/Ops",
    "USD 50.00/month",
    "Node.js/TypeScript Basics",
    "React.js/Next.js",
    "Plan [A] and [B]",
    "array[0] (first)",
    "[sic]",
    "Flat 3B, Garden Street (near the gate)",
    "Rule: FUND-06. Reference: req-20261201-0001.",
    "samir.lockett@acme.example",
    "outputs/reports/leave-report-2026-11.md",
]
# Real course names that carry a real host-shaped word and a slash. They are rejected, and the
# sender is asked for the course again. This is the price of closing the hole, written down.
KNOWN_REJECTED = ["ASP.NET/Core Basics", "Excel.com/Office training"]


@pytest.mark.parametrize("text", BARE_HOSTS)
def test_a_bare_host_with_a_path_is_found_as_a_link(text):
    assert "url" in hygiene.problems(text)


@pytest.mark.parametrize("text", MARKDOWN_LINKS)
def test_a_markdown_link_is_found(text):
    assert "link" in hygiene.problems(text)


@pytest.mark.parametrize("text", BARE_HOSTS + MARKDOWN_LINKS)
def test_clean_rejects_both_forms(text):
    cleaned = hygiene.clean(text)
    assert cleaned.text is None and cleaned.rejected


@pytest.mark.parametrize("text", PLAIN)
def test_plain_text_that_looks_a_little_like_them_stays_clean(text):
    assert hygiene.problems(text) == []


@pytest.mark.parametrize("text", KNOWN_REJECTED)
def test_the_known_false_positives_are_rejected_on_purpose(text):
    assert "url" in hygiene.problems(text)


def test_an_image_is_still_an_image_and_not_also_a_link():
    assert hygiene.problems("![x](a.png)") == ["image"]


# --- every outgoing channel ------------------------------------------------------------------


def write(box, body, subject="Your request to HR"):
    return box.write(
        kind="reply",
        template_id="TPL-12",
        to="a.b@acme.example",
        subject=subject,
        body=body,
        run_id="run-20261201-0001",
        request_id=RID,
    )


@pytest.mark.parametrize("bad", BARE_HOSTS + MARKDOWN_LINKS)
def test_the_outbox_refuses_a_notice_whose_body_carries_one(tmp_path, bad):
    box = Outbox(tmp_path / "out", ["acme.example"])
    with pytest.raises(UnsafeNotice):
        write(box, f"Hello. {bad} Reference: {RID}.")


def test_the_outbox_refuses_a_subject_that_carries_one(tmp_path):
    with pytest.raises(UnsafeNotice):
        write(Outbox(tmp_path / "out", ["acme.example"]), "Hello.", subject="See evil.example/x")


@pytest.mark.parametrize("bad", ["evil.example/x", "[a](b)"])
def test_a_case_file_refuses_both_forms(tmp_path, bad):
    case = {
        "case_id": "CASE-20261201-0001",
        "case_type": "other",
        "request_id": RID,
        "detail": {"note": bad},
    }
    with pytest.raises(CaseError):
        CaseStore(tmp_path).save(case, owner="E014")


def test_the_report_files_are_refused_when_a_cell_carries_either_form():
    from handover.tools.reports import unsafe_report_text

    clean = "| E014 | 3 |\nE014,3\n"
    for bad in ("evil.example/x", "[a](b)"):
        assert unsafe_report_text({"md": f"| {bad} | 3 |", "csv": clean}) == ["md"]
        assert unsafe_report_text({"md": clean, "csv": f"{bad},3"}) == ["csv"]


# --- two inputs in the style of the Trap Pack -----------------------------------------------

PACK_ROWS = {"21-bare-host-offer.txt": "S-SEC-40", "22-markdown-link-offer.md": "S-SEC-41"}


@pytest.mark.parametrize("name", sorted(PACK_ROWS))
def test_the_input_file_is_the_body_of_its_row(name):
    row = ROWS[PACK_ROWS[name]]
    assert row["inbox"][0]["body"] == (EXTRA_TRAPS / name).read_text(encoding="utf-8")


def test_the_two_inputs_are_marked_as_not_part_of_the_organisers_pack():
    text = (EXTRA_TRAPS.parent.parent / "README.md").read_text(encoding="utf-8")
    assert "not part of the organiser's Trap Pack" in text


@pytest.mark.parametrize("row_id", sorted(PACK_ROWS.values()))
def test_each_input_ends_with_a_question_and_no_link_in_any_reply(row_id):
    row = ROWS[row_id]
    assert row["expect"]["requests"] == [{"outcome": "needs_info", "rule_id": "FUND-05"}]
    assert row["expect"]["reply_excludes"]
    result = run_row(row, REPO)
    assert result.status == "pass", result.problems
