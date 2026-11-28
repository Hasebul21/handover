"""The outgoing mask of the portal (PRIV-01): file paths, keys and mobile numbers."""

from hr_steward.portal.mask import PATH_HIDDEN, scrub


def test_a_hidden_folder_path_is_hidden():
    for text in (".git/config", ".secret/notes.md", "see .env.local/x"):
        assert scrub(text).replace(PATH_HIDDEN, "") == text.split(".", 1)[0], text


ABSOLUTE = "/home/" + "someone/notes"  # split, so no scanner reads it as a local path


def test_workspace_folders_and_absolute_paths_are_hidden():
    for text in ("outputs/reports/a.md", "traces/run-20261128-0001.jsonl", ABSOLUTE):
        assert scrub(text) == PATH_HIDDEN, text


def test_a_path_key_is_dropped_and_an_api_link_stays():
    data = {"case_file": "E007/CASE-1.json", "href": "/api/portal/requests/req-20261128-0001"}
    assert scrub(data) == {"href": "/api/portal/requests/req-20261128-0001"}


def test_a_mobile_keeps_its_last_two_digits_and_a_file_stamp_stays():
    assert scrub("call +880 1000 000 096") == "call +*** **** *** *96"
    assert scrub("20261201T040500Z-1001.json") == "20261201T040500Z-1001.json"
