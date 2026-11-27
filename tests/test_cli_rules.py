"""`hr-steward rules check`: the start-up checks, run from the shell."""

from pathlib import Path

import yaml

from hr_steward.cli import main
from hr_steward.policy.rules import load_rules

SHIPPED = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"


def broken(tmp_path: Path, change) -> Path:
    data = yaml.safe_load(SHIPPED.read_text())
    change(data)
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return path


def test_a_good_file_exits_zero_and_prints_the_version_and_hash(capsys):
    assert main(["rules", "check", "--file", str(SHIPPED)]) == 0

    out = capsys.readouterr().out
    assert "rules ok" in out
    assert "2026-11-27.1" in out
    assert load_rules(SHIPPED).sha256 in out


def test_a_bad_file_exits_one_and_prints_every_problem(tmp_path, capsys):
    def two_faults(data):
        data["fund"]["yearly_limit"] = "lots"
        data["recipients"]["mode"] = "open"

    assert main(["rules", "check", "--file", str(broken(tmp_path, two_faults))]) == 1

    captured = capsys.readouterr()
    assert "fund.yearly_limit" in captured.err
    assert "recipients.mode" in captured.err
    assert "refusing to start" in captured.err
    assert "rules ok" not in captured.out


def test_a_missing_file_exits_one(tmp_path, capsys):
    assert main(["rules", "check", "--file", str(tmp_path / "nope.yaml")]) == 1

    assert "nope.yaml" in capsys.readouterr().err


def test_the_default_file_is_rules_slash_rules_dot_yaml(monkeypatch, capsys):
    monkeypatch.chdir(SHIPPED.parents[1])

    assert main(["rules", "check"]) == 0
    assert "rules ok" in capsys.readouterr().out
