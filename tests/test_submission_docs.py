"""The repository is ready for a stranger: the second route, the manifest, the demo link and
trace, the quick start's first run, and the claims in SAFETY.md and the README match what
the repository holds."""

import json
import re
import tomllib

import pytest

from handover.runtime.keyscan import _holds_secret

from support.workspace import REPO

README = (REPO / "README.md").read_text(encoding="utf-8")
AGENT = (REPO / "AGENT.md").read_text(encoding="utf-8")
SAFETY = (REPO / "SAFETY.md").read_text(encoding="utf-8")


def find_key_like(text: str) -> bool:
    return _holds_secret(text, None)


VIDEO = "https://youtu.be/jyDwzYSHDRQ"
CODESPACES = "https://codespaces.new/Hasebul21/handover"


def section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, f"no section '## {heading}'"
    return match.group(1)


# --- the manifest ---------------------------------------------------------------------


def test_the_manifest_has_exactly_the_keys_track_and_pitch():
    data = tomllib.loads((REPO / ".agentware.toml").read_text(encoding="utf-8"))
    assert set(data) == {"track", "pitch"}
    assert data["track"] == "Open Track"
    assert "\n" not in data["pitch"] and 20 < len(data["pitch"]) < 200


def test_agent_md_says_the_manifest_keys_are_the_authors_choice():
    body = AGENT[AGENT.index(".agentware.toml") - 300 : AGENT.index(".agentware.toml") + 600]
    assert "no schema" in body.lower()
    assert "author's choice" in body


def test_the_manifest_pitch_is_the_readme_pitch():
    data = tomllib.loads((REPO / ".agentware.toml").read_text(encoding="utf-8"))
    assert data["pitch"] in README


# --- the devcontainer -----------------------------------------------------------------


def devcontainer() -> dict:
    return json.loads((REPO / ".devcontainer" / "devcontainer.json").read_text(encoding="utf-8"))


def test_the_devcontainer_uses_the_python_312_image():
    assert devcontainer()["image"] == "mcr.microsoft.com/devcontainers/python:3.12"


def test_the_devcontainer_installs_uv_syncs_and_copies_the_env_example_only_when_missing():
    command = devcontainer()["postCreateCommand"]
    assert isinstance(command, str)
    assert "uv" in command and "install" in command
    assert "uv sync" in command
    assert re.search(r"(\[ -f \.env \]|test -f \.env|-e \.env).*cp \.env\.example \.env", command)


def test_the_devcontainer_holds_no_secret():
    text = (REPO / ".devcontainer" / "devcontainer.json").read_text(encoding="utf-8")
    assert not find_key_like(text)
    assert "MODEL_API_KEY" not in text
    assert "secrets" not in devcontainer()


# --- the README -----------------------------------------------------------------------


def test_the_readme_links_the_video_near_the_top_and_names_the_commit_it_shows():
    top = "\n".join(README.splitlines()[:16])
    assert VIDEO in top
    assert "61653e5" in top
    assert "added at submission" not in README


def test_the_readme_names_the_trace_of_the_run_the_video_shows():
    top = "\n".join(README.splitlines()[:16])
    assert "traces/examples/demo-run.jsonl" in top
    assert "run-20261129-0007" in top
    assert (REPO / "traces" / "examples" / "demo-run.jsonl").is_file()
    assert (REPO / "traces" / "examples" / "demo-run.head").is_file()


def test_the_demo_trace_is_the_unattended_run_of_the_video():
    lines = (REPO / "traces" / "examples" / "demo-run.jsonl").read_text().splitlines()
    assert len(lines) == 57
    records = [json.loads(line) for line in lines]
    assert {r["run_id"] for r in records} == {"run-20261129-0007"}
    assert records[-1]["type"] == "run_summary" or records[-1].get("control") == "run_summary"


def test_the_readme_prerequisites_are_git_and_uv_and_say_docker_is_not_needed():
    body = section(README, "Prerequisites")
    assert re.search(r"^- .*\bgit\b", body, re.M | re.I)
    assert re.search(r"^- .*\buv\b", body, re.M | re.I)
    assert "Python 3.12" in body
    assert re.search(r"docker is not needed", body, re.I)
    assert "main route" in body.lower()


def test_the_first_working_run_uses_a_copy_of_the_env_example_and_no_key():
    start = README.index("## Quick start for a judge")
    end = README.index("\n## ", start + 1)
    quick = README[start:end]
    assert quick.index("cp .env.example .env") < quick.index("handover run --once --model stub")
    # The live model comes after the first run, never before it.
    assert quick.index("handover run --once --model stub") < quick.index("--model live")
    assert "MODEL_API_KEY" in quick


def test_the_readme_has_the_codespaces_section_with_the_link():
    body = section(README, "Open in Codespaces")
    assert CODESPACES in body
    assert "devcontainer" in body.lower()


def test_the_readme_says_the_devcontainer_route_is_tested_or_untested():
    body = section(README, "Open in Codespaces").lower()
    assert "untested" in body or "tested locally" in body


def test_the_readme_closes_with_the_window_statement_and_the_required_sections():
    assert "All project code in this repository was written during the 72-hour window." in README
    for heading in ("What is stubbed", "Known limits", "What it saves", "Why one agent", "Tests"):
        section(README, heading)


def test_what_it_saves_labels_the_by_hand_estimate_as_an_assumption():
    body = section(README, "What it saves")
    assert "assumption" in body.lower()
    assert "tests/results/EVIDENCE.md" in body


def test_the_readme_names_what_a_test_run_costs():
    body = section(README, "Configuration")
    assert re.search(r"USD 0\.\d+", body)
    assert "tests/results/" in body


# --- the evidence figures agree across the docs ---------------------------------------


def evidence_requests() -> str:
    text = (REPO / "tests" / "results" / "EVIDENCE.md").read_text(encoding="utf-8")
    return re.search(r"(\d+) of (\d+) requests had zero human touchpoints", text).group(2)


def test_the_readme_and_the_rubric_quote_the_request_count_of_the_evidence_page():
    total = evidence_requests()
    rubric = (REPO / "RUBRIC.md").read_text(encoding="utf-8")
    for name, text in (("README.md", README), ("RUBRIC.md", rubric)):
        assert f"{total} of {total} requests had zero human touchpoints" in text, name
    assert re.search(rf"\b{total} requests", AGENT), (
        "AGENT.md does not quote the live eval requests"
    )


# --- SAFETY.md ------------------------------------------------------------------------


def test_safety_says_what_the_agent_can_pay_and_that_deploy_has_no_tool():
    assert "Pay and deploy: no such tools exist" not in SAFETY
    body = section(SAFETY, "The brief's four points")
    for rule in ("FUND-01", "FUND-02", "FUND-04"):
        assert rule in body, rule
    assert "append-only ledger" in body
    assert "balance recheck" in body.replace("re-check", "recheck")
    assert re.search(r"no person confirms", body, re.I)
    assert re.search(r"deploy has no tool", body, re.I)
    assert re.search(r"sandbox addresses", body, re.I)


def test_each_hook_row_is_tested_with_its_result_folder():
    body = section(SAFETY, "Guardrails")
    for hook in ("before_model", "before_tool", "after_tool"):
        row = next(line for line in body.splitlines() if line.startswith(f"| `{hook}` |"))
        assert "`tested`" in row, hook
        assert re.search(r"tests/results/[\w.-]+/", row), hook
    for hook in ("before_model", "before_tool", "after_tool"):
        row = next(line for line in README.splitlines() if line.startswith(f"| Hook: `{hook}`"))
        assert "`tested`" in row and re.search(r"tests/results/[\w.-]+/", row), hook


def test_the_known_gaps_table_states_the_history_placeholder():
    gaps = section(SAFETY, "Known gaps")
    assert "34bd75e" in gaps and "8b65234" in gaps
    assert "sk-test-" in gaps
    assert "never a real key" in gaps


def test_the_demo_section_matches_the_scenes_of_the_video():
    body = section(SAFETY, "The demo")
    assert VIDEO in body and "61653e5" in body
    scenes = json.loads((REPO / "tour" / "sets" / "submission.json").read_text())["scenes"]
    assert len(scenes) == 17
    assert "17 scenes" in body
    assert "run-20261129-0007" in body
    assert "traces/examples/demo-run.jsonl" in body


PATH = re.compile(r"`((?:src|tests)/[A-Za-z0-9_./-]+)`")


@pytest.mark.parametrize("name", ["README.md", "AGENT.md", "SAFETY.md", "RUBRIC.md", "RESULTS.md"])
def test_every_src_and_tests_path_in_the_docs_exists(name):
    text = (REPO / name).read_text(encoding="utf-8")
    missing = []
    for match in PATH.finditer(text):
        path = match.group(1).rstrip("/.")
        if "RUN_ID" in path or "..." in path:
            continue
        if not (REPO / path).exists():
            missing.append(path)
    assert not missing, sorted(set(missing))


def test_a_tested_row_in_the_known_gaps_table_names_a_saved_result():
    gaps = section(SAFETY, "Known gaps")
    bad = []
    for line in gaps.splitlines():
        if not line.startswith("| ") or line.startswith("| Gap") or line.startswith("|---"):
            continue
        if re.search(r"`tested`|\btested\b", line) and "tests/" not in line:
            bad.append(line[:80])
    assert not bad, bad
