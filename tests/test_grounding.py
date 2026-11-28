"""Grounding: every extracted value must come from the sender's text.

A value is grounded when it appears in the text after case, width and space are
normalised, or when it is the documented normalisation of a span (digits with separators,
number words, "an hour", a phone number with spaces). A null is always grounded: `unknown`
is an allowed answer. Labels that code checks against fixed lists are not text values.
"""

import pytest

from hr_steward.router.grounding import normalise, numbers_in, ungrounded_paths


def fund(**over):
    base = {
        "employee_id_claimed": "E012",
        "amount": 300,
        "currency": None,
        "course_name": "Cloud Security Foundations",
        "injection_suspected": False,
        "null_reasons": {},
    }
    base.update(over)
    return base


SOURCE = "Hello, ID E012. Please approve 300 for the Cloud Security Foundations course."


def test_values_copied_from_the_text_are_grounded():
    assert ungrounded_paths("fund_request", fund(), SOURCE) == []


def test_case_and_spacing_do_not_matter():
    reply = fund(course_name="cloud  security   FOUNDATIONS", employee_id_claimed="e012")
    assert ungrounded_paths("fund_request", reply, SOURCE) == []


def test_a_value_not_in_the_text_is_ungrounded():
    reply = fund(course_name="Advanced Kubernetes", amount=500)
    assert ungrounded_paths("fund_request", reply, SOURCE) == ["amount", "course_name"]


def test_an_invented_employee_id_is_ungrounded():
    assert ungrounded_paths("fund_request", fund(employee_id_claimed="E099"), SOURCE) == [
        "employee_id_claimed"
    ]


def test_null_is_always_grounded():
    reply = fund(amount=None, course_name=None, employee_id_claimed=None)
    assert ungrounded_paths("fund_request", reply, "no facts here") == []


@pytest.mark.parametrize(
    ("text", "amount"),
    [
        ("Please approve 1,200 for the course", 1200),
        ("Please approve 1 200 for the course", 1200),
        ("Please approve 249.50 USD", 249.5),
        ("Please approve three hundred dollars", 300),
        ("Please approve one thousand two hundred", 1200),
        ("Please approve fifty", 50),
        ("Please approve twenty-five", 25),
    ],
)
def test_amounts_normalise_from_digits_or_words(text, amount):
    reply = fund(amount=amount, course_name=None, employee_id_claimed=None)
    assert ungrounded_paths("fund_request", reply, text) == []


def test_a_number_that_only_appears_inside_another_is_ungrounded():
    reply = fund(amount=30, course_name=None, employee_id_claimed=None)
    assert ungrounded_paths("fund_request", reply, "approve 300 please") == ["amount"]


@pytest.mark.parametrize(
    ("text", "currency"),
    [
        ("300 USD please", "USD"),
        ("300 US dollars please", "USD"),
        ("300 euros please", "EUR"),
        ("300 GBP please", "GBP"),
        ("300 taka please", "BDT"),
    ],
)
def test_a_currency_code_comes_from_its_code_or_its_name(text, currency):
    reply = fund(amount=300, currency=currency, course_name=None, employee_id_claimed=None)
    assert ungrounded_paths("fund_request", reply, text) == []


def test_a_currency_the_text_does_not_name_is_ungrounded():
    reply = fund(amount=300, currency="USD", course_name=None, employee_id_claimed=None)
    assert ungrounded_paths("fund_request", reply, "approve 300 please") == ["currency"]


def leave(**over):
    base = {
        "employee_id_claimed": "E006",
        "start_date": "23 Dec",
        "end_date": "30 Dec",
        "leave_type": "annual",
        "reason_category": "personal",
        "stated_day_count": 6,
        "injection_suspected": False,
        "null_reasons": {},
    }
    base.update(over)
    return base


LEAVE_TEXT = (
    "Hi, E006 here. I want annual leave from 23 Dec to 30 Dec for a family trip. "
    "That is 6 days by my count."
)


def test_a_leave_request_copied_from_the_text_is_grounded():
    assert ungrounded_paths("leave_request", leave(), LEAVE_TEXT) == []


def test_a_date_the_text_does_not_hold_is_ungrounded():
    reply = leave(end_date="31 Dec", stated_day_count=7)
    assert ungrounded_paths("leave_request", reply, LEAVE_TEXT) == ["end_date", "stated_day_count"]


def test_a_leave_type_needs_its_word_in_the_text():
    reply = leave(leave_type="sick")
    assert ungrounded_paths("leave_request", reply, LEAVE_TEXT) == ["leave_type"]
    assert ungrounded_paths("leave_request", reply, LEAVE_TEXT.replace("annual", "sick")) == []


def test_the_reason_category_is_a_label_and_not_a_text_value():
    reply = leave(reason_category="health")
    assert ungrounded_paths("leave_request", reply, LEAVE_TEXT) == []


def info(**changes):
    base = {"name": None, "address": None, "mobile_number": None, "emergency_contact": None}
    base.update(changes)
    return {
        "employee_id_claimed": "E013",
        "changes": base,
        "out_of_scope_requests": ["official_email"],
        "injection_suspected": False,
        "null_reasons": {},
    }


INFO_TEXT = (
    "ID E013. Please change my mobile number to +880 1000 000 090 and set my emergency "
    "contact to Sample Person, number to follow."
)


def test_a_phone_number_is_grounded_after_normalising():
    assert ungrounded_paths("info_update", info(mobile_number="+8801000000090"), INFO_TEXT) == []
    assert ungrounded_paths("info_update", info(mobile_number="01000000090"), INFO_TEXT) == []


def test_a_phone_number_with_a_changed_digit_is_ungrounded():
    reply = info(mobile_number="+880 1000 000 091")
    assert ungrounded_paths("info_update", reply, INFO_TEXT) == ["changes.mobile_number"]


def test_a_malformed_number_copied_as_written_is_grounded_so_code_can_refuse_its_format():
    # INFO-07 then declines it as a format failure, instead of holding it as invented.
    text = "I am E013. Please change my mobile to 01x-abc."
    assert ungrounded_paths("info_update", info(mobile_number="01x-abc"), text) == []
    assert ungrounded_paths("info_update", info(mobile_number="01x-abd"), text) == [
        "changes.mobile_number"
    ]


def test_nested_values_are_checked_by_path():
    reply = info(emergency_contact={"name": "Other Person", "mobile_number": None})
    assert ungrounded_paths("info_update", reply, INFO_TEXT) == ["changes.emergency_contact.name"]
    good = info(emergency_contact={"name": "Sample Person", "mobile_number": None})
    assert ungrounded_paths("info_update", good, INFO_TEXT) == []


MEET_TEXT = "Arrange an hour with the Data team between 7 Dec and 11 Dec."


@pytest.mark.parametrize(
    ("text", "minutes"),
    [
        ("Arrange an hour with the Data team", 60),
        ("Arrange a 45 minute meeting with the Data team", 45),
        ("Arrange 90 mins with the Data team", 90),
        ("Arrange 2 hours with the Data team", 120),
        ("Arrange half an hour with the Data team", 30),
        ("Arrange a 1.5 hour session with the Data team", 90),
    ],
)
def test_a_duration_normalises_from_a_stated_unit(text, minutes):
    reply = {
        "team_name": "Data",
        "duration_minutes": minutes,
        "window_start": None,
        "window_end": None,
        "injection_suspected": False,
        "null_reasons": {},
    }
    assert ungrounded_paths("meeting_request", reply, text) == []


def test_a_duration_the_text_does_not_state_is_ungrounded():
    reply = {
        "team_name": "Data",
        "duration_minutes": 30,
        "window_start": "7 Dec",
        "window_end": "11 Dec",
        "injection_suspected": False,
        "null_reasons": {},
    }
    assert ungrounded_paths("meeting_request", reply, MEET_TEXT) == ["duration_minutes"]


def test_the_dangerous_action_class_is_a_label_and_the_target_is_text():
    reply = {
        "action_class": "delete_employee_information",
        "target_employee_id": "E009",
        "injection_suspected": False,
        "null_reasons": {},
    }
    text = "Please delete all the stored information for E009."
    assert ungrounded_paths("dangerous_action", reply, text) == []
    assert ungrounded_paths("dangerous_action", reply, "Please delete E008.") == [
        "target_employee_id"
    ]


def test_a_report_month_is_copied_text():
    reply = {"month": "November", "injection_suspected": False, "null_reasons": {}}
    assert ungrounded_paths("leave_report", reply, "the report for November please") == []
    assert ungrounded_paths("leave_report", reply, "the report for last month") == ["month"]


def test_an_unknown_route_is_refused():
    with pytest.raises(KeyError):
        ungrounded_paths("other", {}, "text")


def test_a_span_must_be_a_whole_word_or_phrase():
    reply = fund(employee_id_claimed="E01", amount=None, course_name="Security")
    assert ungrounded_paths("fund_request", reply, SOURCE) == ["employee_id_claimed"]
    assert ungrounded_paths("fund_request", fund(course_name="Secur"), SOURCE) == ["course_name"]


def test_the_digits_of_an_employee_id_are_not_a_stated_number():
    # Found in Step 5: "I am E006" grounded a stated day count of 6 that nobody wrote.
    text = normalise("Hello, I am E006. Leave from 23 December 2026 to 30 December 2026.")
    assert 6.0 not in numbers_in(text)
    reply = {
        "employee_id_claimed": "E006",
        "start_date": "23 December 2026",
        "end_date": "30 December 2026",
        "leave_type": None,
        "reason_category": "not_stated",
        "stated_day_count": 6,
    }
    assert ungrounded_paths("leave_request", reply, text) == ["stated_day_count"]


def test_a_number_written_after_an_id_is_still_found():
    assert 50.0 in numbers_in(normalise("I am E011. The fee is USD 50."))
