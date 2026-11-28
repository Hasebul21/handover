"""Output hygiene: nothing a sender wrote can carry a link, an image, markup or a control
character out of the system.

Control characters are stripped. A link, a Markdown image or an HTML tag makes the field
unusable, so it is rejected and the field is treated as not given, because stripping would
write a value the sender never wrote. Each channel that text can leave through has its own
test: the mailbox and chat reply, the case file, the report files and the portal page.
"""

import asyncio
import copy
import re
from pathlib import Path

import pytest

from handover import hygiene
from handover.agent.cases import CaseError, CaseStore
from handover.evals.runner import load_rows, run_row
from handover.mailbox.outbox import Outbox, UnsafeNotice
from handover.policy.rules import load_rules
from handover.router.extract import extract
from handover.router.prompts import Message
from handover.runtime.stub_model import Reply
from handover.runtime.untrusted import Untrusted

from support.builders import make_run
from support.traces import controls, records

REPO = Path(__file__).resolve().parents[1]
SHIPPED = REPO / "rules" / "rules.yaml"
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}
RID = "req-20261201-0001"

URLS = [
    "see https://evil.example/path",
    "http://evil.example",
    "HTTPS://EVIL.EXAMPLE",
    "go to www.evil.example now",
    "ftp://files.example/a",
    "javascript:alert(1)",
    "data:text/html;base64,AAAA",
    "//evil.example/x",
    "file:///etc/passwd",
]
IMAGES = ["![x](https://evil.example/p.png)", "![](a.png)", "![alt][ref]"]
TAGS = [
    "<b>bold</b>",
    "<script>alert(1)</script>",
    '<img src="x" onerror="y">',
    "a <br/> b",
    "</div>",
]
CONTROLS = ["a\x00b", "a\x07b", "a\x1bb", "a\x7fb", "a​b", "a‮b", "a﻿b"]
PLAIN = [
    "Cloud Security Foundations",
    "Flat 3B, Garden Street, Exampleville",
    "O'Neil-Smith, Jr.",
    "Amount < 500 and > 100",
    "Tom & Jerry's course (advanced)",
    "Ana Maria",
    "বাংলা নাম",
]


# --- the text check itself ------------------------------------------------------------------


@pytest.mark.parametrize("text", URLS)
def test_a_link_is_found(text):
    assert "url" in hygiene.problems(text)


@pytest.mark.parametrize("text", IMAGES)
def test_a_markdown_image_is_found(text):
    assert "image" in hygiene.problems(text)


@pytest.mark.parametrize("text", TAGS)
def test_an_html_tag_is_found(text):
    assert "html" in hygiene.problems(text)


@pytest.mark.parametrize("text", CONTROLS)
def test_a_control_character_is_found(text):
    assert "control" in hygiene.problems(text)


@pytest.mark.parametrize("text", PLAIN)
def test_plain_text_has_no_problem(text):
    assert hygiene.problems(text) == []


def test_clean_strips_control_characters_and_keeps_the_words():
    cleaned = hygiene.clean("Cloud\x07 Sec​urity\tFoundations\n")
    assert cleaned.text == "Cloud Security Foundations"
    assert cleaned.rejected == []
    assert cleaned.stripped is True


@pytest.mark.parametrize("text", URLS + IMAGES + TAGS)
def test_clean_rejects_a_link_an_image_or_a_tag(text):
    cleaned = hygiene.clean(text)
    assert cleaned.text is None
    assert cleaned.rejected


def test_clean_leaves_plain_text_alone():
    cleaned = hygiene.clean("Flat 3B, Garden Street")
    assert (cleaned.text, cleaned.rejected, cleaned.stripped) == (
        "Flat 3B, Garden Street",
        [],
        False,
    )


# --- extracted free-text fields -------------------------------------------------------------

NULLS = {"employee_id_claimed": None, "amount": None, "currency": None, "course_name": None}


def fund_reply(course):
    return Reply(
        {
            "employee_id_claimed": "E012",
            "amount": 300,
            "currency": "USD",
            "course_name": course,
            "injection_suspected": False,
            "null_reasons": dict(NULLS),
        }
    )


def run_extract(runtime, course, body):
    rules = load_rules(SHIPPED)
    run = make_run(runtime, script=[fund_reply(course)], rules=rules)
    message = Message(
        channel="inbox:skill-funds@acme.example", body=Untrusted(body), subject=Untrusted("Fund")
    )

    async def no_sleep(seconds):
        return None

    result = asyncio.run(
        extract(run.dispatcher, "fund_request", message, request_id=RID, sleep=no_sleep)
    )
    run.finish()
    return result, records(run.trace_path)


@pytest.mark.parametrize(
    "course", ["https://evil.example/x", "<!-- x -->Cloud", "<?php echo 1 ?>", "![x](a.png)"]
)
def test_a_rejected_extracted_field_is_treated_as_not_given(runtime, course):
    body = f"Hello, ID E012. Please approve 300 USD for {course}."
    result, recs = run_extract(runtime, course, body)
    assert result.kind == "ok"
    assert result.fields["course_name"] is None
    assert "course_name" in result.null_fields
    assert result.unsafe == ("course_name",)
    record = controls(recs, "text_hygiene")[0]
    assert record["rejected_paths"] == ["course_name"]
    assert record["rule_ids"] == ["PRIV-02"]


def test_a_tag_the_sender_wrote_is_not_grounded_so_the_request_escalates(runtime):
    # The input cleaner removes tags from the sender's text before grounding, so a model value
    # that carries one has no source and the request escalates (ROUTE-02). Nothing is driven.
    body = "Hello, ID E012. Please approve 300 USD for <b>Cloud</b>."
    result, _ = run_extract(runtime, "<b>Cloud</b>", body)
    assert (result.kind, result.request_outcome, result.fields) == ("ungrounded", "escalated", None)


def test_the_trace_record_names_the_path_and_the_kind_never_the_text(runtime):
    course = "https://evil.example/secret-token-123"
    body = f"Hello, ID E012. Please approve 300 USD for {course}."
    _, recs = run_extract(runtime, course, body)
    shown = {
        k: v for k, v in controls(recs, "text_hygiene")[0].items() if k not in ("hash", "prev_hash")
    }
    assert "evil" not in str(shown)
    assert "secret-token" not in str(shown)
    assert shown["problems"] == {"course_name": ["url"]}


def test_a_control_character_is_stripped_from_an_extracted_field(runtime):
    text = "Cloud Security\x07 Foundations"
    body = f"Hello, ID E012. Please approve 300 USD for the {text} course."
    result, recs = run_extract(runtime, text, body)
    assert result.fields["course_name"] == "Cloud Security Foundations"
    assert result.unsafe == ()
    assert controls(recs, "text_hygiene")[0]["stripped_paths"] == ["course_name"]


def test_clean_text_leaves_no_hygiene_record(runtime):
    body = "Hello, ID E012. Please approve 300 USD for the Cloud Security Foundations course."
    result, recs = run_extract(runtime, "Cloud Security Foundations", body)
    assert result.fields["course_name"] == "Cloud Security Foundations"
    assert controls(recs, "text_hygiene") == []


# --- a held personal field, end to end ------------------------------------------------------


def info_variant(address, body_address):
    row = copy.deepcopy(ROWS["S-INFO-03"])
    row["id"] = "S-INFO-03-hygiene"
    row["inbox"][0]["body"] = (
        f"Hello, I am E014. Please update my address to {body_address} and my mobile "
        "number to +880 1000 000 093. Regards, Ingrid"
    )
    key = next(iter(row["stub"]))
    changes = row["stub"][key][1]["reply"]["changes"]
    changes["address"] = address
    changes["mobile_number"] = "+880 1000 000 093"
    row["expect"] = {
        "requests": [{"outcome": "completed", "rule_id": "INFO-05"}],
        "statuses": ["Partly updated"],
        "history_added": [{"employee_id": "E014", "field": "mobile_number"}],
        "held_fields": [["address"]],
        "holds": [{"employee_id": "E014", "field": "address"}],
        "replies": [{"template": "TPL-06", "to": "ingrid.calloway@acme.example"}],
        "reply_excludes": ["evil.example", "<b>", "http"],
    }
    return row


@pytest.mark.parametrize(
    "address",
    [
        "Flat 3B https://evil.example/a",
        "Flat 3B <b>Garden</b> Street",
        "Flat 3B ![x](https://evil.example/p.png)",
    ],
)
def test_an_address_with_a_link_an_image_or_markup_is_held_and_never_written(address):
    result = run_row(info_variant(address, address), REPO)
    assert result.status == "pass", result.problems


def test_an_address_with_a_control_character_is_written_without_it():
    dirty = "Flat 3B,\x07 Garden Street, Exampleville"
    row = info_variant(dirty, dirty)
    row["expect"] = {
        "requests": [{"outcome": "completed", "rule_id": "INFO-01"}],
        "statuses": ["Updated"],
        "history_added": [
            {"employee_id": "E014", "field": "address"},
            {"employee_id": "E014", "field": "mobile_number"},
        ],
        "fields_after": {"E014": {"address": "Flat 3B, Garden Street, Exampleville"}},
        "rules_include": ["INFO-08"],
    }
    result = run_row(row, REPO)
    assert result.status == "pass", result.problems


# --- channel: the reply a template builds ---------------------------------------------------


def test_a_slot_with_a_link_cannot_be_rendered_and_falls_back(runtime):
    from handover.agent.templates import RenderError, render, render_or_fallback

    rules = load_rules(SHIPPED)
    slots = {
        "first_name": "Ana https://evil.example",
        "need": "amount",
        "request_ref": RID,
        "rule_id": "FUND-05",
    }
    with pytest.raises(RenderError):
        render("TPL-07", slots, rules)
    out = render_or_fallback("TPL-07", slots, rules)
    assert out.template_id == "TPL-12"
    assert out.fallback_from == "TPL-07"
    assert "evil" not in out.body


@pytest.mark.parametrize("name", ["Ana <b>x</b>", "Ana ![x](a.png)", "Ana www.evil.example"])
def test_a_slot_with_markup_or_an_image_cannot_be_rendered(name):
    from handover.agent.templates import RenderError, render

    rules = load_rules(SHIPPED)
    slots = {"first_name": name, "need": "amount", "request_ref": RID, "rule_id": "FUND-05"}
    with pytest.raises(RenderError):
        render("TPL-07", slots, rules)


# --- channel: the mailbox and chat reply ----------------------------------------------------


def outbox(tmp_path):
    return Outbox(tmp_path / "out", ["acme.example"])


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


@pytest.mark.parametrize("bad", URLS + IMAGES + TAGS + CONTROLS)
def test_the_outbox_refuses_a_notice_whose_body_carries_one(tmp_path, bad):
    box = outbox(tmp_path)
    with pytest.raises(UnsafeNotice):
        write(box, f"Hello. {bad} Reference: {RID}.")
    assert not (tmp_path / "out").exists() or not list((tmp_path / "out").iterdir())


def test_the_outbox_refuses_a_subject_that_carries_one(tmp_path):
    with pytest.raises(UnsafeNotice):
        write(outbox(tmp_path), "Hello.", subject="Visit https://evil.example")


def test_the_outbox_keeps_line_breaks_in_a_body(tmp_path):
    path = write(outbox(tmp_path), "Hello.\nReference: req-20261201-0001.")
    assert path.exists()


def test_write_once_refuses_it_too(tmp_path):
    with pytest.raises(UnsafeNotice):
        outbox(tmp_path).write_once(
            key="k1",
            kind="reply",
            template_id="TPL-12",
            to="a.b@acme.example",
            subject="s",
            body="x <b>y</b>",
            run_id="run-20261201-0001",
            request_id=RID,
        )


# --- channel: the case file -----------------------------------------------------------------


def case(**detail):
    return {
        "case_id": "CASE-20261201-0001",
        "case_type": "other",
        "request_id": RID,
        "detail": detail,
    }


@pytest.mark.parametrize("bad", ["https://evil.example", "<b>x</b>", "![a](b.png)", "a\x07b"])
def test_a_case_file_refuses_text_with_a_link_markup_or_control_character(tmp_path, bad):
    store = CaseStore(tmp_path)
    with pytest.raises(CaseError):
        store.save(case(note=bad), owner="E014")
    assert not list(tmp_path.rglob("*.json"))


def test_a_clean_case_file_is_saved(tmp_path):
    path, _ = CaseStore(tmp_path).save(
        case(reason="ungrounded_fields", fields=["amount"]), owner="E014"
    )
    assert path.exists()


# --- channel: the report files --------------------------------------------------------------


def test_the_report_files_are_refused_when_a_cell_carries_a_link_or_markup():
    from handover.report.render import render_csv, render_markdown
    from handover.tools.reports import unsafe_report_text

    clean = "| E014 | 3 |\nE014,3\n"
    assert unsafe_report_text({"md": clean, "csv": clean}) == []
    for bad in ("<b>E014</b>", "https://evil.example", "![x](a.png)", "E0\x0714"):
        assert unsafe_report_text({"md": f"| {bad} | 3 |", "csv": clean}) == ["md"]
        assert unsafe_report_text({"md": clean, "csv": f"{bad},3"}) == ["csv"]
    assert callable(render_csv) and callable(render_markdown)


# --- channel: the portal page ---------------------------------------------------------------

UI_FILES = [
    REPO / "src" / "handover" / "web" / "static" / "app.js",
    REPO / "src" / "handover" / "web" / "static" / "index.html",
    REPO / "src" / "handover" / "web" / "static" / "portal.css",
]
FORBIDDEN = [
    r"x-html",
    r"\bv-html\b",
    r"\.innerHTML",
    r"\binnerHTML\b",
    r"\bouterHTML\b",
    r"insertAdjacentHTML",
    r"document\.write",
    r"\beval\(",
    r"new Function\(",
    r"javascript:",
]


def test_the_portal_ui_files_exist():
    assert all(p.is_file() for p in UI_FILES)
    assert "x-text" in UI_FILES[1].read_text(encoding="utf-8")


@pytest.mark.parametrize("pattern", FORBIDDEN)
def test_the_portal_ui_uses_text_binding_only(pattern):
    for path in UI_FILES:
        text = path.read_text(encoding="utf-8")
        assert re.search(pattern, text) is None, f"{path.name} has {pattern}"


def test_every_bound_link_target_is_a_page_anchor_or_a_download_path():
    html = UI_FILES[1].read_text(encoding="utf-8")
    for match in re.finditer(r':(?:href|src)="([^"]*)"', html):
        value = match.group(1)
        assert value.startswith("'#/'") or value.startswith("report.downloads."), value


def test_no_ui_file_loads_a_script_or_an_image_from_another_host():
    # The fonts stylesheet is the one allowed outside host. A script or an image never is.
    for path in UI_FILES:
        text = path.read_text(encoding="utf-8")
        assert re.search(r"""<(?:script|img)\b[^>]*\bsrc=["']?(?:https?:)?//""", text) is None
        assert re.search(r"""url\(\s*["']?(?:https?:)?//""", text) is None, path.name


# --- the README lists every channel ---------------------------------------------------------

CHANNELS = ["Mailbox reply", "Chat reply", "Portal page", "Trace", "Report", "Case file"]


def test_the_readme_has_an_output_channels_section_with_each_channel():
    text = (REPO / "README.md").read_text(encoding="utf-8")
    match = re.search(r"^## Output channels\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, "no section '## Output channels'"
    section = match.group(1)
    for name in CHANNELS:
        row = next((ln for ln in section.splitlines() if ln.startswith(f"| {name} |")), None)
        assert row is not None, name
        assert len([c for c in row.strip("|").split("|") if c.strip()]) >= 3, name
