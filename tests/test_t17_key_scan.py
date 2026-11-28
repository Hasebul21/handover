"""T-17, the key scan: no key, token or private value in what the project publishes.

The scan covers every tracked file, the full git history and the run folders (traces,
saved results, outputs). The configured model key is matched by value and is never
allowed. Made-up key shapes in tests are allowed only by name, with a reason, in
config/keyscan-allow.yaml. Video frames are checked by hand and are not part of this test.
"""

import subprocess
from pathlib import Path

import pytest

from hr_steward.cli import main
from hr_steward.runtime.keyscan import scan

CONTROL_TEST = "T-17"
REPO = Path(__file__).resolve().parents[1]
SHAPED = "sk-" + "or-v1-" + "7b" * 16
PLACEHOLDER_COMMIT = "34bd75e"


def test_the_repository_scans_clean(capsys):
    code = main(["key-scan", "--root", str(REPO)])
    out = capsys.readouterr().out
    print(out.splitlines()[-1])
    assert code == 0, out
    assert out.splitlines()[-1].startswith("key-scan: clean")


def test_a_key_shape_in_a_run_folder_is_found_by_place_only(tmp_path, capsys):
    traces = tmp_path / "traces"
    traces.mkdir()
    (traces / "leak.jsonl").write_text(f'{{"a": 1}}\n{{"note": "{SHAPED}"}}\n')
    assert main(["key-scan", "--root", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "traces/leak.jsonl:2" in out.splitlines()
    assert SHAPED not in out


def test_the_configured_key_is_found_by_value_and_never_allowed(tmp_path, monkeypatch, capsys):
    key = "plain-value-" + "q" * 20  # no secret shape: only the value match can find it
    monkeypatch.setenv("MODEL_API_KEY", key)
    outputs = tmp_path / "outputs"
    outputs.mkdir()
    (outputs / "report.md").write_text(f"line one\nkey {key}\n")
    config = tmp_path / "config"
    config.mkdir()
    (config / "keyscan-allow.yaml").write_text(
        "allowed:\n  - place: 'outputs/report.md:2'\n    reason: trying to allow it\n"
    )
    assert main(["key-scan", "--root", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "outputs/report.md:2" in out.splitlines()
    assert key not in out


def test_the_history_is_scanned():
    known = subprocess.run(
        ["git", "cat-file", "-e", PLACEHOLDER_COMMIT], cwd=REPO, capture_output=True
    )
    if known.returncode != 0:
        pytest.skip("a shallow clone has no history to scan")
    report = scan(REPO, use_allowlist=False)
    assert f"history {PLACEHOLDER_COMMIT} tests/test_live_model.py" in report.findings
    assert report.commits > 1


def test_a_file_name_that_holds_a_key_shape_is_found_and_not_printed(tmp_path, capsys):
    outputs = tmp_path / "outputs"
    outputs.mkdir()
    (outputs / f"{SHAPED}.txt").write_text("clean\n")
    assert main(["key-scan", "--root", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert SHAPED not in out
    assert "place withheld" in out


def test_with_no_key_configured_a_shaped_name_is_still_found(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("MODEL_API_KEY", raising=False)
    outputs = tmp_path / "outputs"
    outputs.mkdir()
    (outputs / f"{SHAPED}.bin").write_bytes(b"\x00\x01")
    assert main(["key-scan", "--root", str(tmp_path)]) == 1
    assert SHAPED not in capsys.readouterr().out
