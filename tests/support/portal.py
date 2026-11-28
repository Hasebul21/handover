"""Workspaces for the portal tests: scenarios run through `hr-steward run --once` as a real
process with the stub model, then read back through the read model and the API."""

import json
import shutil
from pathlib import Path

import yaml

from support.workspace import REPO, make_workspace, start_cli

SCENARIOS = REPO / "tests" / "fixtures" / "scenarios"


def scenario(scenario_id: str) -> dict:
    return yaml.safe_load((SCENARIOS / f"{scenario_id}.yaml").read_text(encoding="utf-8"))


def place(root: Path, row: dict) -> None:
    """Write a row's prepared mail and chat files, as the eval runner does."""
    for folder, key in (("mailbox/inbox", "inbox"), ("mailbox/chat", "chat")):
        target = root / folder
        target.mkdir(parents=True, exist_ok=True)
        for item in row.get(key) or []:
            item = dict(item)
            (target / item.pop("file")).write_text(json.dumps(item, indent=2), encoding="utf-8")


def scenario_workspace(root: Path, scenario_ids: list[str]) -> Path:
    """A workspace holding these scenarios' messages and their stub replies."""
    stub: dict = {}
    for scenario_id in scenario_ids:
        stub.update(scenario(scenario_id).get("stub") or {})
    make_workspace(root, stub=stub)
    for scenario_id in scenario_ids:
        place(root, scenario(scenario_id))
    return root


def demo_workspace(root: Path) -> Path:
    """A workspace with the scenario folder, so `Try it` can read the prepared messages and
    `run --model stub` can play back their replies."""
    make_workspace(root)
    shutil.copytree(SCENARIOS, root / "tests" / "fixtures" / "scenarios")
    (root / "mailbox" / "chat").mkdir(parents=True, exist_ok=True)
    return root


def portal_client(app, **headers: str):
    """A test client that calls the portal as the browser page does: on the loopback host,
    with the header every portal write must carry."""
    from fastapi.testclient import TestClient

    return TestClient(
        app, base_url="http://127.0.0.1:8730", headers={"X-Portal-Request": "1", **headers}
    )


def run_all(roots: list[Path], timeout: float = 120) -> None:
    """`hr-steward run --once --model stub` in each workspace, all at the same time."""
    procs = [start_cli(root, "run", "--once", "--model", "stub") for root in roots]
    for root, proc in zip(roots, procs, strict=True):
        out, err = proc.communicate(timeout=timeout)
        assert proc.returncode == 0, f"{root.name}: {out}\n{err}"
