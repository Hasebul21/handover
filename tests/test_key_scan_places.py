"""The key scan names a place in history by a seven-character commit hash, however long
git's own default has grown, so an allowed place keeps matching as the repository gets bigger."""

import subprocess
from pathlib import Path

from handover.runtime.keyscan import scan

SHAPED = "sk-" + "or-v1-" + "7b" * 16


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def test_a_history_place_uses_seven_characters_when_git_would_use_twelve(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "a@b.example")
    git(tmp_path, "config", "user.name", "A")
    git(tmp_path, "config", "core.abbrev", "12")
    (tmp_path / "leak.txt").write_text(f"{SHAPED}\n")
    git(tmp_path, "add", "leak.txt")
    git(tmp_path, "commit", "-q", "-m", "add")
    (tmp_path / "leak.txt").write_text("clean\n")
    git(tmp_path, "commit", "-q", "-am", "remove")
    report = scan(tmp_path)
    places = [f for f in report.findings if f.startswith("history ")]
    assert places, report.findings
    for place in places:
        commit = place.split()[1]
        assert len(commit) == 7, place
