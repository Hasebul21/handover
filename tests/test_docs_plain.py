"""The public docs say what the agent is and does, never when or by whom a part was built."""

import re

import pytest

from support.workspace import REPO

DOCS = [
    "README.md",
    "AGENT.md",
    "SAFETY.md",
    "RUBRIC.md",
    "RESULTS.md",
    "THREATS.md",
    "ARCHITECTURE.md",
]
# Split, so this file does not hold the phrases it bans.
OWNER = "own" + "er"
HELPER = "assis" + "tant"
MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
BANNED = [
    re.compile(rf"\bas of\s+({MONTHS})\b", re.IGNORECASE),
    re.compile(r"also built", re.IGNORECASE),
    re.compile(rf"\({OWNER}", re.IGNORECASE),
    re.compile(rf"{OWNER} decided", re.IGNORECASE),
    re.compile(rf"{OWNER} chose", re.IGNORECASE),
    re.compile(rf"the {HELPER} decided", re.IGNORECASE),
    re.compile(r"hours 0 to", re.IGNORECASE),
    re.compile(r"feature freeze", re.IGNORECASE),
]


def existing_docs():
    return [name for name in DOCS if (REPO / name).is_file()]


def test_the_core_docs_exist():
    assert {"README.md", "AGENT.md", "SAFETY.md"} <= set(existing_docs())


@pytest.mark.parametrize("name", existing_docs())
def test_no_build_diary_phrase_in_the_doc(name):
    text = (REPO / name).read_text(encoding="utf-8")
    found = [
        f"{name}:{text.count(chr(10), 0, m.start()) + 1}: {m.group(0)!r}"
        for pattern in BANNED
        for m in pattern.finditer(text)
    ]
    assert not found, "build diary phrases:\n" + "\n".join(found)


def test_the_check_catches_each_phrase():
    samples = [
        "As of November 28, 2026, the core is built.",
        "Also built: the router.",
        f"Chosen ({OWNER}, 22 Oct).",
        f"The {OWNER} decided to cut it.",
        f"The {OWNER} chose this.",
        f"The {HELPER} decided the order.",
        "Core work is hours 0 to 5.",
        "The Feature Freeze is at hour 10.",
    ]
    for sample in samples:
        assert any(p.search(sample) for p in BANNED), sample
    assert not any(p.search("Results are in tests/results/2026-11-28-step3/.") for p in BANNED)
