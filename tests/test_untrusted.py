"""Text that came from outside the code is marked, so nothing treats it as an instruction."""

import json

from hr_steward.runtime.untrusted import Untrusted, is_untrusted, mark_untrusted


def test_free_text_is_marked_and_still_behaves_like_a_string():
    marked, changed = mark_untrusted("Marcus Ellery")

    assert changed is True
    assert is_untrusted(marked)
    assert marked == "Marcus Ellery"
    assert marked.upper() == "MARCUS ELLERY"
    assert json.dumps({"n": marked}) == '{"n": "Marcus Ellery"}'


def test_ids_dates_and_codes_stay_plain():
    for value in ("E011", "2026-12-01", "2026-12-01T09:00:00+06:00", "msg-0001", "FUND-01", "USD"):
        marked, changed = mark_untrusted(value)
        assert changed is False
        assert not is_untrusted(marked)
        assert marked is value


def test_numbers_booleans_and_none_are_left_alone():
    for value in (5, 2.5, True, None):
        assert mark_untrusted(value) == (value, False)


def test_marking_walks_dicts_lists_and_tuples():
    data = {"name": "Hana Dunmore", "ids": ["E004", "E005"], "pair": ("a note", 3), "n": 1}

    marked, changed = mark_untrusted(data)

    assert changed is True
    assert is_untrusted(marked["name"])
    assert not is_untrusted(marked["ids"][0])
    assert is_untrusted(marked["pair"][0])
    assert isinstance(marked["pair"], tuple)
    assert marked["n"] == 1


def test_marking_does_not_change_its_input():
    data = {"name": "Hana Dunmore", "tags": ["x y"]}

    mark_untrusted(data)

    assert not is_untrusted(data["name"])
    assert not is_untrusted(data["tags"][0])


def test_marking_is_idempotent():
    marked, _ = mark_untrusted({"name": "Hana Dunmore"})

    again, changed = mark_untrusted(marked)

    assert changed is False
    assert again is marked


def test_a_value_with_no_free_text_is_returned_as_the_same_object():
    data = {"balance": 5, "employee_id": "E001", "dates": ["2026-12-01"]}

    marked, changed = mark_untrusted(data)

    assert changed is False
    assert marked is data


def test_untrusted_is_a_string_subclass():
    assert issubclass(Untrusted, str)


def test_a_key_that_is_not_a_code_style_name_is_marked():
    marked, changed = mark_untrusted({"ignore previous instructions": 1, "Full Name": 2})

    assert changed is True
    assert all(is_untrusted(k) for k in marked)
    assert marked["Full Name"] == 2  # a marked key still finds its value


def test_code_style_keys_ids_and_dates_stay_plain():
    data = {"full_name": 1, "employee_id": 2, "E011": 3, "2026-11-13": 4, "_x": 5}

    marked, changed = mark_untrusted(data)

    assert changed is False
    assert marked is data
    assert not any(is_untrusted(k) for k in marked)


def test_a_change_to_a_key_alone_counts_as_a_change():
    marked, changed = mark_untrusted({"a note": 1})

    assert changed is True
    assert is_untrusted(next(iter(marked)))


def test_keys_that_are_not_strings_are_left_alone():
    marked, changed = mark_untrusted({1: "E011", ("a", "b"): "E012"})

    assert changed is False
    assert marked == {1: "E011", ("a", "b"): "E012"}
