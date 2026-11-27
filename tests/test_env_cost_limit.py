"""RUN_COST_LIMIT_USD: read from .env or the process environment, never anything else.

The same file holds the model key. Nothing here may return it, print it or put it in an error.
"""

import math
from pathlib import Path

import pytest

from hr_steward.env import COST_LIMIT_VARIABLE, read_cost_limit
from hr_steward.policy.rules import effective_cost_cap

PLANTED = "planted-secret-value"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    """A limit exported in the shell that runs the tests must not leak into them."""
    monkeypatch.delenv(COST_LIMIT_VARIABLE, raising=False)


def env_file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / ".env"
    path.write_text(text)
    return path


def test_the_variable_is_named_as_the_docs_name_it():
    assert COST_LIMIT_VARIABLE == "RUN_COST_LIMIT_USD"


def test_no_file_and_no_variable_means_no_limit(tmp_path):
    assert read_cost_limit(tmp_path / "missing.env") == (None, [])


def test_a_limit_in_the_file_is_read(tmp_path):
    assert read_cost_limit(env_file(tmp_path, "RUN_COST_LIMIT_USD=2.0\n")) == (2.0, [])


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("RUN_COST_LIMIT_USD=2", 2.0),
        ('RUN_COST_LIMIT_USD="1.5"', 1.5),
        ("RUN_COST_LIMIT_USD='0.25'", 0.25),
        ("RUN_COST_LIMIT_USD = 3.75", 3.75),
        ("RUN_COST_LIMIT_USD=10  # a comment", 10.0),
        ("export RUN_COST_LIMIT_USD=4", 4.0),
    ],
)
def test_the_usual_ways_to_write_a_number_are_read(tmp_path, line, expected):
    assert read_cost_limit(env_file(tmp_path, line + "\n")) == (expected, [])


def test_an_empty_value_means_no_limit(tmp_path):
    assert read_cost_limit(env_file(tmp_path, "RUN_COST_LIMIT_USD=\n")) == (None, [])


def test_other_lines_in_the_file_are_ignored(tmp_path):
    text = f"MODEL_API_KEY={PLANTED}\nMODEL_NAME=some-model\nRUN_COST_LIMIT_USD=2.0\nOTHER=1\n"

    limit, problems = read_cost_limit(env_file(tmp_path, text))

    assert (limit, problems) == (2.0, [])


def test_the_process_environment_beats_the_file(tmp_path, monkeypatch):
    monkeypatch.setenv(COST_LIMIT_VARIABLE, "1.0")

    assert read_cost_limit(env_file(tmp_path, "RUN_COST_LIMIT_USD=2.0\n")) == (1.0, [])


def test_the_variable_alone_is_enough(tmp_path, monkeypatch):
    monkeypatch.setenv(COST_LIMIT_VARIABLE, "0.5")

    assert read_cost_limit(tmp_path / "missing.env") == (0.5, [])


@pytest.mark.parametrize("value", ["abc", "-1", "0", "0.0", "nan", "inf", "-inf", "1,5", "2 USD"])
def test_a_value_that_is_not_a_positive_number_is_a_problem(tmp_path, value):
    limit, problems = read_cost_limit(env_file(tmp_path, f"RUN_COST_LIMIT_USD={value}\n"))

    assert limit is None
    assert len(problems) == 1
    assert problems[0].startswith("RUN_COST_LIMIT_USD:")
    assert "positive number" in problems[0]


def test_a_problem_never_repeats_another_line_of_the_file(tmp_path):
    text = f"MODEL_API_KEY={PLANTED}\nRUN_COST_LIMIT_USD=oops\n"

    limit, problems = read_cost_limit(env_file(tmp_path, text))

    assert limit is None
    assert PLANTED not in " ".join(problems)


def test_a_file_that_cannot_be_read_is_a_problem_that_does_not_echo_it(tmp_path):
    folder = tmp_path / "a-folder.env"
    folder.mkdir()

    limit, problems = read_cost_limit(folder)

    assert limit is None
    assert len(problems) == 1 and "cannot be read" in problems[0]


# --- the effective cap is the lower of the two ---


@pytest.mark.parametrize(
    ("rules_cap", "env_cap", "expected"),
    [
        (2.0, None, 2.0),
        (2.0, 1.5, 1.5),
        (2.0, 2.0, 2.0),
        (2.0, 10.0, 2.0),
        (0.5, 1.0, 0.5),
    ],
)
def test_the_effective_cap_is_the_lower_of_the_two(rules_cap, env_cap, expected):
    assert effective_cost_cap(rules_cap, env_cap) == expected


@pytest.mark.parametrize("bad", [0, 0.0, -1.0, math.nan, math.inf, -math.inf])
def test_an_env_cap_that_is_not_a_positive_number_is_refused(bad):
    with pytest.raises(ValueError, match="positive"):
        effective_cost_cap(2.0, bad)
