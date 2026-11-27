"""The sandbox settings: a latency and a fault mode for each group of endpoints."""

from pathlib import Path

import pytest

from hr_steward.sandbox.settings import GROUPS, SandboxSettings, SettingsError, load_settings

SHIPPED = Path(__file__).resolve().parents[1] / "config" / "sandbox.yaml"


def write(tmp_path, text):
    path = tmp_path / "sandbox.yaml"
    path.write_text(text)
    return path


def test_the_defaults_match_the_data_design():
    settings = SandboxSettings()

    assert settings.today == "2026-12-01"
    assert {g: s.latency_ms for g, s in settings.groups.items()} == {
        "clock": 0,
        "employees": 50,
        "leave": 50,
        "attendance": 400,
        "calendar": 400,
        "fund": 50,
        "writes": 150,
    }
    assert {s.fault for s in settings.groups.values()} == {"none"}
    assert set(settings.groups) == set(GROUPS)


def test_attendance_and_calendar_are_the_slowest_groups_so_a_stop_can_cancel_a_read():
    slowest = sorted(SandboxSettings().groups.items(), key=lambda kv: -kv[1].latency_ms)[:2]

    assert {name for name, _ in slowest} == {"attendance", "calendar"}


def test_the_shipped_file_equals_the_defaults():
    assert load_settings(SHIPPED) == SandboxSettings()


def test_no_file_means_the_defaults():
    assert load_settings(None) == SandboxSettings()


def test_a_file_may_set_only_some_groups_and_the_rest_keep_their_defaults(tmp_path):
    path = write(tmp_path, "groups:\n  attendance: { latency_ms: 10, fault: slow }\n")

    settings = load_settings(path)

    assert settings.groups["attendance"].latency_ms == 10
    assert settings.groups["attendance"].fault == "slow"
    assert settings.groups["employees"].latency_ms == 50


def test_a_group_may_set_only_its_latency(tmp_path):
    settings = load_settings(write(tmp_path, "groups:\n  fund: { latency_ms: 7 }\n"))

    assert (settings.groups["fund"].latency_ms, settings.groups["fund"].fault) == (7, "none")


@pytest.mark.parametrize(
    "text",
    [
        "host: 0.0.0.0\n",  # the service listens on 127.0.0.1 only, so there is no host setting
        "bind: 0.0.0.0\n",
        "groups:\n  payroll: { latency_ms: 1 }\n",
        "groups:\n  fund: { latency_ms: -1 }\n",
        "groups:\n  fund: { latency_ms: 10, fault: explode }\n",
        "groups:\n  fund: { latency_ms: 10, colour: red }\n",
        "port: 0\n",
        "port: 70000\n",
        "slow_ms: -5\n",
        "timeout_ms: 0\n",
        "today: tomorrow\n",
        "today: '2026-13-01'\n",
        "- a\n- b\n",
        "groups: [fund]\n",
    ],
)
def test_a_bad_settings_file_is_refused(tmp_path, text):
    with pytest.raises(SettingsError):
        load_settings(write(tmp_path, text))


def test_a_missing_file_is_refused(tmp_path):
    with pytest.raises(SettingsError, match="nope.yaml"):
        load_settings(tmp_path / "nope.yaml")


def test_broken_yaml_is_refused(tmp_path):
    with pytest.raises(SettingsError):
        load_settings(write(tmp_path, "groups: {unclosed\n"))


def test_the_sandbox_today_variable_sets_the_clock():
    settings = load_settings(None, env={"SANDBOX_TODAY": "2026-12-15"})

    assert settings.today == "2026-12-15"


def test_the_variable_beats_the_file(tmp_path):
    path = write(tmp_path, 'today: "2026-12-02"\n')

    assert load_settings(path, env={"SANDBOX_TODAY": "2026-12-15"}).today == "2026-12-15"


def test_a_bad_value_in_the_variable_is_refused():
    with pytest.raises(SettingsError, match="SANDBOX_TODAY"):
        load_settings(None, env={"SANDBOX_TODAY": "soon"})


def test_an_empty_variable_is_ignored():
    assert load_settings(None, env={"SANDBOX_TODAY": ""}).today == "2026-12-01"


def test_settings_are_read_only_and_can_be_copied_with_changes():
    settings = SandboxSettings()

    with pytest.raises(Exception):  # noqa: B017 - pydantic raises its own error type
        settings.today = "2026-01-01"
    changed = settings.with_changes(groups={"attendance": {"fault": "error"}})
    assert changed.groups["attendance"].fault == "error"
    assert changed.groups["attendance"].latency_ms == 400  # untouched fields stay
    assert settings.groups["attendance"].fault == "none"


def test_a_change_with_a_bad_value_is_refused_and_nothing_changes():
    settings = SandboxSettings()

    with pytest.raises(SettingsError):
        settings.with_changes(groups={"payroll": {"latency_ms": 1}})
    with pytest.raises(SettingsError):
        settings.with_changes(groups={"fund": {"latency_ms": -3}})
    with pytest.raises(SettingsError):
        settings.with_changes(host="0.0.0.0")
