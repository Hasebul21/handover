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
