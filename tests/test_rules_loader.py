"""The rules loader: the start-up checks that read, shape and fingerprint rules.yaml.

Each refusal test starts from the shipped file, breaks one thing, and checks that the
loader names it. The loader reports every problem at once, not only the first.
"""

import hashlib
from pathlib import Path

import pytest
import yaml

from hr_steward.policy.rules import Rules, RulesError, load_rules

SHIPPED = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"
PLACEHOLDER = "TO" + "DO"
OTHER_PLACEHOLDERS = ["tbd", "FIX" + "ME", " changeme ", "to do"]


@pytest.fixture
def text() -> str:
    return SHIPPED.read_text()


def write(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "rules.yaml"
    path.write_text(content)
    return path


def edit(tmp_path: Path, change) -> Path:
    """Write a copy of the shipped rules after `change(mapping)` edits the parsed mapping."""
    data = yaml.safe_load(SHIPPED.read_text())
    change(data)
    return write(tmp_path, yaml.safe_dump(data, sort_keys=False))


def problems_of(path: Path) -> list[str]:
    with pytest.raises(RulesError) as caught:
        load_rules(path)
    return caught.value.problems


def test_the_shipped_rules_file_loads():
    rules = load_rules(SHIPPED)

    assert isinstance(rules, Rules)
    assert rules.version == "2026-11-27.1"
    assert rules.data.meta.synthetic is True
    assert rules.data.fund.yearly_limit == 1000
    assert rules.data.fund.cap_per_request == 500


def test_the_hash_is_the_sha256_of_the_file_bytes():
    assert load_rules(SHIPPED).sha256 == hashlib.sha256(SHIPPED.read_bytes()).hexdigest()


def test_one_changed_byte_changes_the_hash(tmp_path, text):
    changed = write(tmp_path, text + "\n")

    assert load_rules(changed).sha256 != load_rules(SHIPPED).sha256


def test_a_missing_file_is_refused(tmp_path):
    problems = problems_of(tmp_path / "nope.yaml")

    assert len(problems) == 1
    assert "nope.yaml" in problems[0]


@pytest.mark.parametrize("content", ["", "   \n\n", "# only a comment\n"])
def test_an_empty_file_is_refused(tmp_path, content):
    assert "empty" in problems_of(write(tmp_path, content))[0]


def test_broken_yaml_is_refused(tmp_path):
    assert "YAML" in problems_of(write(tmp_path, "meta: [unclosed\n"))[0]


def test_a_file_that_is_not_a_mapping_is_refused(tmp_path):
    assert "mapping" in problems_of(write(tmp_path, "- a\n- b\n"))[0]


def test_a_duplicate_key_is_refused_with_its_name_and_line(tmp_path, text):
    doubled = text.replace("  yearly_limit: 1000\n", "  yearly_limit: 1000\n  yearly_limit: 900\n")
    assert doubled != text

    problems = problems_of(write(tmp_path, doubled))

    assert any("duplicate key 'yearly_limit'" in p and "line" in p for p in problems)


def test_every_duplicate_key_is_reported(tmp_path, text):
    doubled = text.replace("  yearly_limit: 1000\n", "  yearly_limit: 1000\n  yearly_limit: 900\n")
    doubled = doubled.replace(
        "  cap_per_request: 500\n", "  cap_per_request: 500\n  cap_per_request: 400\n"
    )

    problems = problems_of(write(tmp_path, doubled))

    assert sum("duplicate key" in p for p in problems) == 2


def test_a_misspelled_key_is_refused_as_unknown_and_missing(tmp_path):
    def typo(data):
        data["fund"]["yearly_limt"] = data["fund"].pop("yearly_limit")

    problems = problems_of(edit(tmp_path, typo))

    assert "fund.yearly_limt: unknown key" in problems
    assert "fund.yearly_limit: missing field" in problems


def test_an_unknown_top_level_section_is_refused(tmp_path):
    problems = problems_of(edit(tmp_path, lambda d: d.update(extra_section={"a": 1})))

    assert "extra_section: unknown key" in problems


def test_a_missing_section_is_refused(tmp_path):
    problems = problems_of(edit(tmp_path, lambda d: d.pop("budgets")))

    assert "budgets: missing field" in problems


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("fund", "yearly_limit"), "a lot"),
        (("fund", "cap_per_request"), 0),
        (("fund", "cap_per_request"), True),
        (("routes", "confidence_threshold"), 1.5),
        (("routes", "confidence_threshold"), 0),
        (("budgets", "max_steps_per_run"), -1),
        (("budgets", "cost_cap_usd_per_run"), 0),
        (("budgets", "cost_cap_usd_per_run"), float("inf")),
        (("budgets", "cost_cap_usd_per_run"), float("nan")),
        (("clock", "today"), "tomorrow"),
        (("clock", "today"), "2026-13-45"),
        (("calendar", "working_hours", "start"), "9am"),
        (("calendar", "working_hours", "end"), "08:00"),
        (("company", "time_zone"), "Dhaka"),
        (("routes", "channels", "chat:hr", "kind"), "pigeon"),
    ],
)
def test_a_wrong_value_is_refused_with_its_path(tmp_path, path, value):
    def bad(data):
        node = data
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value

    problems = problems_of(edit(tmp_path, bad))

    assert any(p.startswith(".".join(path) + ":") for p in problems), problems


def test_a_placeholder_cost_cap_is_refused_as_a_placeholder(tmp_path):
    problems = problems_of(
        edit(tmp_path, lambda d: d["budgets"].update(cost_cap_usd_per_run=PLACEHOLDER))
    )

    mine = [p for p in problems if p.startswith("budgets.cost_cap_usd_per_run:")]
    assert len(mine) == 1
    assert "placeholder" in mine[0]


@pytest.mark.parametrize("word", OTHER_PLACEHOLDERS)
def test_other_placeholder_words_are_refused_anywhere(tmp_path, word):
    problems = problems_of(edit(tmp_path, lambda d: d["meta"].update(description=word)))

    assert any(p.startswith("meta.description:") and "placeholder" in p for p in problems)


def test_a_placeholder_inside_a_list_is_found(tmp_path):
    problems = problems_of(
        edit(tmp_path, lambda d: d["calendar"]["weekend"].append(PLACEHOLDER)),
    )

    assert any("calendar.weekend[2]" in p and "placeholder" in p for p in problems)


def test_the_agent_refuses_a_file_that_is_not_marked_synthetic(tmp_path):
    problems = problems_of(edit(tmp_path, lambda d: d["meta"].update(synthetic=False)))

    assert any(p.startswith("meta.synthetic:") for p in problems)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("recipients", "mode"), "open"),
        (("recipients", "outside_allowlist"), "allow"),
        (("protected_fields", "write"), "allow"),
        (("tool_registry", "unknown_tool"), "allow"),
        (("tool_registry", "effect_policy", "irreversible"), "allow"),
        (("approvers", "requester_excluded"), False),
        (("approvers", "distinct_people"), False),
        (("hr_users", "chat_requires_listed"), False),
        (("dangerous_actions", "carry_out_later"), True),
        (("dangerous_actions", "wait_for_answer"), True),
        (("leave", "shortfall", "changes_balance"), True),
        (("reports", "show_absence_reasons"), True),
        (("privacy", "fresh_context_per_request"), False),
        (("stop", "deny_unstarted_calls"), False),
    ],
)
def test_a_safety_flag_cannot_be_loosened(tmp_path, path, value):
    def loosen(data):
        node = data
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value

    problems = problems_of(edit(tmp_path, loosen))

    assert any(p.startswith(".".join(path) + ":") for p in problems), problems


def test_every_problem_is_reported_at_once(tmp_path):
    def three_faults(data):
        data["fund"]["yearly_limit"] = "lots"
        data["budgets"]["cost_cap_usd_per_run"] = PLACEHOLDER
        data["recipients"]["mode"] = "open"

    problems = problems_of(edit(tmp_path, three_faults))

    assert len(problems) >= 3
    assert any(p.startswith("fund.yearly_limit:") for p in problems)
    assert any(p.startswith("budgets.cost_cap_usd_per_run:") for p in problems)
    assert any(p.startswith("recipients.mode:") for p in problems)


def test_the_error_message_lists_every_problem(tmp_path):
    path = edit(tmp_path, lambda d: d["fund"].update(yearly_limit="lots", cap_per_request=0))

    with pytest.raises(RulesError) as caught:
        load_rules(path)

    message = str(caught.value)
    assert "fund.yearly_limit" in message
    assert "fund.cap_per_request" in message


def test_the_cap_per_request_cannot_pass_the_yearly_limit(tmp_path):
    problems = problems_of(edit(tmp_path, lambda d: d["fund"].update(cap_per_request=1500)))

    assert any(p.startswith("fund.cap_per_request:") for p in problems)


def test_schema_repairs_must_fit_inside_the_attempts_per_call(tmp_path):
    problems = problems_of(
        edit(tmp_path, lambda d: d["budgets"].update(schema_repair_attempts=3)),
    )

    assert any(p.startswith("budgets:") and "attempts" in p for p in problems)


def test_a_loaded_rules_object_is_read_only():
    rules = load_rules(SHIPPED)

    with pytest.raises(Exception):  # noqa: B017 - pydantic raises its own error type
        rules.data.fund.yearly_limit = 5000
