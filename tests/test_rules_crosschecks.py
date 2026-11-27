"""The cross-checks: sections that must agree with each other and with the code.

Each test breaks one agreement in a copy of the shipped file and checks that start-up
names it. The loader tests cover the shape of each field. These cover the links.
"""

from pathlib import Path

import pytest
import yaml

from hr_steward.policy.contract import CONTRACT_RULE_IDS
from hr_steward.policy.rules import RulesError, load_rules

SHIPPED = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"


def problems_after(tmp_path: Path, change) -> list[str]:
    data = yaml.safe_load(SHIPPED.read_text())
    change(data)
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    with pytest.raises(RulesError) as caught:
        load_rules(path)
    return caught.value.problems


def test_the_shipped_file_passes_every_cross_check():
    assert load_rules(SHIPPED).version


def test_the_contract_has_70_unique_rule_ids_including_stop_01():
    assert len(CONTRACT_RULE_IDS) == 70
    assert len(set(CONTRACT_RULE_IDS)) == 70
    assert "STOP-01" in CONTRACT_RULE_IDS


# --- the rule index ---


def test_a_missing_rule_id_is_refused(tmp_path):
    problems = problems_after(tmp_path, lambda d: d["rule_index"].pop("FUND-04"))

    assert "rule_index: missing rule ID FUND-04" in problems


def test_an_extra_rule_id_is_refused(tmp_path):
    problems = problems_after(
        tmp_path, lambda d: d["rule_index"].update({"FOO-99": "fund.yearly_limit"})
    )

    assert "rule_index.FOO-99: not a contract rule ID" in problems


def test_a_rule_index_path_must_resolve_to_a_field(tmp_path):
    problems = problems_after(
        tmp_path, lambda d: d["rule_index"].update({"FUND-01": "fund.yearly_limt"})
    )

    assert "rule_index.FUND-01: 'fund.yearly_limt' is not a field in the file" in problems


def test_a_rule_index_path_to_a_false_flag_still_resolves():
    # STOP-01 and REPORT-09 point at flags whose value is a boolean. The shipped file loads.
    assert load_rules(SHIPPED).raw["rule_index"]["REPORT-09"] == "reports.show_absence_reasons"


def test_a_rule_id_named_in_a_rule_must_be_in_the_index(tmp_path):
    problems = problems_after(
        tmp_path, lambda d: d["info_update"]["not_found"].update(rule_id="ID-99")
    )

    assert "info_update.not_found.rule_id: rule ID ID-99 is not in the rule index" in problems


# --- tools and allowlists ---


def test_a_tool_the_code_does_not_register_is_refused(tmp_path):
    problems = problems_after(
        tmp_path, lambda d: d["tool_registry"]["tools"].update(list_secrets="read")
    )

    assert (
        "tool_registry.tools.list_secrets: the file lists this tool "
        "but the code does not register it" in problems
    )


def test_a_tool_the_file_leaves_out_is_refused(tmp_path):
    def drop(data):
        data["tool_registry"]["tools"].pop("send_message")
        for tools in data["feature_tool_allowlists"].values():
            if "send_message" in tools:
                tools.remove("send_message")

    problems = problems_after(tmp_path, drop)

    assert (
        "tool_registry.tools.send_message: the code registers this tool "
        "but the file does not list it" in problems
    )


def test_an_effect_class_that_differs_from_the_code_is_refused(tmp_path):
    problems = problems_after(
        tmp_path, lambda d: d["tool_registry"]["tools"].update(send_message="read")
    )

    assert (
        "tool_registry.tools.send_message: the file says read but the code says reversible_write"
        in problems
    )


def test_a_tool_name_with_a_forbidden_part_is_refused(tmp_path):
    problems = problems_after(
        tmp_path,
        lambda d: d["tool_registry"]["tools"].update(erase_employee_record="irreversible"),
    )

    assert (
        "tool_registry.tools.erase_employee_record: the name holds the forbidden part 'erase'"
        in problems
    )


def test_a_forbidden_part_cannot_be_dropped_from_the_list_to_allow_a_name(tmp_path):
    # Dropping 'delete' from the list must not let a delete tool in: the code catalogue is
    # checked too, and the unknown tool is refused either way.
    def loosen(data):
        data["tool_registry"]["forbidden_name_parts"].remove("delete")
        data["tool_registry"]["tools"].update(delete_employee="irreversible")

    problems = problems_after(tmp_path, loosen)

    assert "tool_registry.forbidden_name_parts: must include 'delete'" in problems
    assert (
        "tool_registry.tools.delete_employee: the name holds the forbidden part 'delete'"
    ) in problems


def test_an_allowlist_may_only_name_tools_in_the_registry(tmp_path):
    problems = problems_after(
        tmp_path, lambda d: d["feature_tool_allowlists"]["fund_request"].append("nope")
    )

    assert "feature_tool_allowlists.fund_request: 'nope' is not in tool_registry.tools" in problems


def test_every_route_needs_an_allowlist(tmp_path):
    problems = problems_after(tmp_path, lambda d: d["feature_tool_allowlists"].pop("other"))

    assert "feature_tool_allowlists: missing a list for the route 'other'" in problems


def test_an_allowlist_cannot_name_a_tool_twice(tmp_path):
    problems = problems_after(
        tmp_path, lambda d: d["feature_tool_allowlists"]["other"].append("send_message")
    )

    assert "feature_tool_allowlists.other: lists 'send_message' twice" in problems


def test_balance_paths_must_be_registered_tools(tmp_path):
    problems = problems_after(
        tmp_path, lambda d: d["protected_fields"]["balance_paths"].append("set_balance")
    )

    assert "protected_fields.balance_paths: 'set_balance' is not in tool_registry.tools" in problems


# --- templates and slots ---


def test_a_rule_that_cites_a_missing_template_is_refused(tmp_path):
    problems = problems_after(
        tmp_path, lambda d: d["fund"]["other_currency"].update(reply_template="TPL-99")
    )

    assert "fund.other_currency.reply_template: template TPL-99 does not exist" in problems


def test_a_missing_template_is_refused(tmp_path):
    problems = problems_after(tmp_path, lambda d: d["templates"].pop("TPL-13"))

    assert "templates: missing template TPL-13" in problems


def test_a_template_with_an_unknown_id_is_refused(tmp_path):
    def add(data):
        data["templates"]["TPL-99"] = dict(data["templates"]["TPL-01"])

    problems = problems_after(tmp_path, add)

    assert "templates.TPL-99: not one of the templates TPL-01 to TPL-13" in problems


def test_a_slot_with_no_type_is_refused(tmp_path):
    def add(data):
        data["templates"]["TPL-01"]["slots"].append("mystery")
        data["templates"]["TPL-01"]["text"] += " {mystery}"

    problems = problems_after(tmp_path, add)

    assert "templates.TPL-01: slot 'mystery' has no entry in templates.slot_types" in problems


def test_text_that_uses_an_undeclared_slot_is_refused(tmp_path):
    problems = problems_after(
        tmp_path, lambda d: d["templates"]["TPL-01"].update(text="Hello {first_name}.")
    )

    assert "templates.TPL-01: the text uses {first_name}, which is not a declared slot" in problems


def test_a_declared_slot_that_the_text_never_uses_is_refused(tmp_path):
    problems = problems_after(
        tmp_path, lambda d: d["templates"]["TPL-01"]["slots"].append("case_id")
    )

    assert "templates.TPL-01: slot 'case_id' is declared but the text does not use it" in problems


def test_a_template_that_cites_an_unknown_rule_id_is_refused(tmp_path):
    problems = problems_after(
        tmp_path,
        lambda d: d["templates"]["TPL-04"].update(text="Hello {first_name}. Rule: NOPE-99."),
    )

    assert (
        "templates.TPL-04: the text cites rule ID NOPE-99, which is not in the rule index"
        in problems
    )


def test_phrases_must_match_the_values_of_one_slot(tmp_path):
    problems = problems_after(tmp_path, lambda d: d["templates"]["TPL-07"]["phrases"].pop("window"))

    assert any(
        p.startswith("templates.TPL-07.phrases:") and "values of a slot" in p for p in problems
    )


def test_a_slot_type_path_must_resolve(tmp_path):
    def break_path(data):
        data["templates"]["slot_types"]["rule_id"]["from"] = "rule_indexx"

    problems = problems_after(tmp_path, break_path)

    assert "templates.slot_types.rule_id.from: 'rule_indexx' is not a field in the file" in problems


def test_a_free_text_slot_cannot_come_from_the_request(tmp_path):
    def free_text(data):
        data["templates"]["slot_types"]["first_name"]["source"] = "validated_field"

    problems = problems_after(tmp_path, free_text)

    assert any(p.startswith("templates.slot_types.first_name:") for p in problems)


# --- people ---


def test_an_hr_user_must_be_in_the_seed_data(tmp_path):
    problems = problems_after(
        tmp_path, lambda d: d["hr_users"]["users"][0].update(employee_id="E099")
    )

    assert "hr_users.users[0].employee_id: E099 is not in the seed data" in problems


def test_an_approver_must_be_in_the_seed_data(tmp_path):
    problems = problems_after(
        tmp_path, lambda d: d["approvers"]["pool"][1].update(employee_id="E099")
    )

    assert "approvers.pool[1].employee_id: E099 is not in the seed data" in problems


def test_the_approver_pool_needs_three_distinct_people(tmp_path):
    problems = problems_after(tmp_path, lambda d: d["approvers"]["pool"].pop())

    assert "approvers.pool: needs at least 3 distinct people, found 2" in problems


def test_the_approver_pool_cannot_list_a_person_twice(tmp_path):
    def double(data):
        data["approvers"]["pool"][2]["employee_id"] = "E022"

    problems = problems_after(tmp_path, double)

    assert "approvers.pool: lists E022 twice" in problems


def test_a_case_pool_must_be_inside_the_approver_pool(tmp_path):
    def outside(data):
        data["approvers"]["cases"]["leave_shortfall"]["pool"] = ["E022", "E024"]

    problems = problems_after(tmp_path, outside)

    assert "approvers.cases.leave_shortfall.pool: E024 is not in approvers.pool" in problems


def test_a_case_pool_needs_one_more_person_than_the_count(tmp_path):
    def too_few(data):
        data["approvers"]["cases"]["leave_shortfall"]["count"] = 2

    problems = problems_after(tmp_path, too_few)

    assert (
        "approvers.cases.leave_shortfall: the pool needs at least count + 1 = 3 people, found 2"
        in problems
    )


def test_the_dangerous_action_count_needs_a_spare_approver(tmp_path):
    def too_many(data):
        data["approvers"]["cases"]["dangerous_action"]["count"] = 3

    problems = problems_after(tmp_path, too_many)

    assert (
        "approvers.cases.dangerous_action: the pool needs at least count + 1 = 4 people, found 3"
        in problems
    )


def test_the_approver_cases_must_be_the_three_the_design_names(tmp_path):
    problems = problems_after(
        tmp_path, lambda d: d["approvers"]["cases"].update(leave_escalation={"count": 1})
    )

    assert "approvers.cases: unexpected case 'leave_escalation'" in problems


# --- fixed vocabularies ---


@pytest.mark.parametrize(
    ("section", "key", "bad", "expected"),
    [
        (
            "routes",
            "types",
            ["leave_request", "other"],
            "routes.types: must list exactly the seven route labels",
        ),
        (
            "dangerous_actions",
            "list",
            ["delete_employee_information"],
            "dangerous_actions.list: must list exactly the seven dangerous actions",
        ),
        (
            "protected_fields",
            "fields",
            ["leave_balance"],
            "protected_fields.fields: must list exactly the six protected fields",
        ),
        (
            "leave.case_file",
            "reason_categories",
            ["personal", "health"],
            "leave.case_file.reason_categories: must list exactly the six reason categories",
        ),
    ],
)
def test_fixed_vocabularies_must_match_the_design(tmp_path, section, key, bad, expected):
    def change(data):
        node = data
        for part in section.split("."):
            node = node[part]
        node[key] = bad

    assert expected in problems_after(tmp_path, change)


def test_the_leave_types_must_be_the_four_the_design_names(tmp_path):
    problems = problems_after(tmp_path, lambda d: d["leave"]["types"].pop("sick"))

    assert "leave.types: must list exactly annual, other, sick and unpaid" in problems


def test_the_channels_must_be_the_three_the_design_names(tmp_path):
    problems = problems_after(
        tmp_path,
        lambda d: d["routes"]["channels"].update(
            {"inbox:ceo@acme.example": {"kind": "inbox", "route": None}}
        ),
    )

    assert "routes.channels: must list exactly the three channels" in problems


def test_authorisation_needs_an_entry_for_every_route(tmp_path):
    problems = problems_after(tmp_path, lambda d: d["routes"]["authorisation"].pop("other"))

    assert "routes.authorisation: must have an entry for each route label" in problems


def test_a_never_written_field_must_be_protected(tmp_path):
    def unprotect(data):
        data["protected_fields"]["fields"].remove("employee_id")
        data["protected_fields"]["fields"].append("job_title")

    problems = problems_after(tmp_path, unprotect)

    assert "info_update.never_written: 'employee_id' is not in protected_fields.fields" in problems


def test_the_allowed_domains_must_include_the_official_and_personal_domains(tmp_path):
    problems = problems_after(
        tmp_path, lambda d: d["recipients"].update(allowed_domains=["acme.example"])
    )

    assert "recipients.allowed_domains: must include mail.example" in problems


def test_a_channel_must_use_the_official_domain(tmp_path):
    def move(data):
        channels = data["routes"]["channels"]
        channels["inbox:hr-requests@mail.example"] = channels.pop("inbox:hr-requests@acme.example")

    problems = problems_after(tmp_path, move)

    assert any(p.startswith("routes.channels:") for p in problems)
