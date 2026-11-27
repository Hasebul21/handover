import subprocess
import sys

import pytest

from hr_steward import __version__
from hr_steward.cli import NOT_BUILT, main

STUB_COMMANDS = [
    (["serve"], "serve"),
    (["report"], "report"),
    (["monitor"], "monitor"),
    (["stop", "RUN-1"], "stop"),
    (["trace", "show", "RUN-1"], "trace show"),
]


@pytest.mark.parametrize(("argv", "name"), STUB_COMMANDS)
def test_stub_subcommand_says_not_built(argv, name, capsys):
    assert main(argv) == 0
    assert capsys.readouterr().out.strip() == f"hr-steward {name}: {NOT_BUILT}"


@pytest.mark.parametrize(
    "argv",
    [
        ["unknown"],
        ["stop"],
        ["trace"],
        ["trace", "show"],
        ["eval", "--bogus"],
        ["eval", "--model", "gpt"],
        ["run", "--model", "gpt"],
    ],
)
def test_bad_arguments_are_rejected(argv, capsys):
    with pytest.raises(SystemExit) as exc:
        main(argv)
    assert exc.value.code == 2
    assert NOT_BUILT not in capsys.readouterr().out


def test_no_arguments_prints_help(capsys):
    assert main([]) == 0
    assert "COMMAND" in capsys.readouterr().out


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_module_entry_point_runs():
    result = subprocess.run(
        [sys.executable, "-m", "hr_steward", "serve"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert NOT_BUILT in result.stdout
