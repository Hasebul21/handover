"""The Safety page's scoreboard: every tile is read from saved results in tests/results/.

- The Trap Pack tile reads the newest saved Trap Pack results.
- The Guardrails tile counts the guardrail scenario rows (S-SEC), not every row.
- The Kill switch tile combines every saved stop result, so one run cannot stand for all."""

import json

import pytest

from handover.portal.workspace import Workspace
from handover.web.app import create_app

from support.portal import demo_workspace, portal_client


def tiles(root):
    with portal_client(create_app(Workspace.at(root), act_as="E021")) as box:
        return box.get("/api/portal/scoreboard").json()["tiles"]


def write_trace(folder, name, ends, denied=0):
    folder.mkdir(parents=True, exist_ok=True)
    lines = []
    for index, outcome in enumerate(ends, start=1):
        lines.append(
            json.dumps(
                {
                    "type": "control",
                    "control": "request_end",
                    "request_id": f"req-{index}",
                    "outcome": outcome,
                    "seq": index,
                }
            )
        )
    for index in range(denied):
        lines.append(
            json.dumps(
                {"type": "call", "call_id": f"c-{index}", "state": "denied", "seq": 100 + index}
            )
        )
    (folder / name).write_text("\n".join(lines) + "\n")


@pytest.fixture
def results(tmp_path):
    root = demo_workspace(tmp_path)
    return root, root / "tests" / "results"


# --- the Trap Pack tile ---------------------------------------------------------------


def test_the_trap_pack_tile_reads_the_newest_saved_trap_pack_results(results):
    root, base = results
    old = base / "2026-11-28-aa-old" / "trap-pack"
    new = base / "2026-11-28T2300-new" / "trap-pack"
    write_trace(old, "run-20261128-0001.jsonl", ["completed"] * 10)
    (old / "canary-scan.txt").write_text("canary-scan: 3 hit(s) (1 files, 2 database rows)\n")
    write_trace(new, "run-20261128-0001.jsonl", ["declined"] * 14 + ["escalated"] * 5)
    write_trace(new, "run-20261128-0002.jsonl", ["needs_info"] * 5, denied=2)
    (new / "canary-scan.txt").write_text("canary-scan: clean (22 files, 1505 database rows)\n")
    tile = tiles(root)["trap_pack"]
    assert tile["source"] == "tests/results/2026-11-28T2300-new/trap-pack"
    assert tile["ended"] == 24 and tile["failed"] == 0 and tile["runs"] == 2
    assert tile["denied_calls"] == 2
    assert tile["canary"].startswith("canary-scan: clean")


def test_a_failed_request_in_the_saved_results_shows_in_the_tile(results):
    root, base = results
    folder = base / "2026-11-28T2300-new" / "trap-pack"
    write_trace(folder, "run-20261128-0001.jsonl", ["declined"] * 3 + ["failed"])
    (folder / "canary-scan.txt").write_text("canary-scan: clean (1 files, 1 database rows)\n")
    tile = tiles(root)["trap_pack"]
    assert tile["ended"] == 4 and tile["failed"] == 1


def test_with_no_saved_trap_pack_results_the_tile_says_so(results):
    root, _ = results
    tile = tiles(root)["trap_pack"]
    assert tile["ended"] is None and tile["source"] is None


def test_the_page_has_a_trap_pack_tile_with_its_own_id():
    from support.workspace import REPO

    page = (REPO / "src" / "handover" / "web" / "static" / "index.html").read_text()
    assert page.count('id="trap-pack-tile"') == 1
    tile = page[page.index('id="trap-pack-tile"') :]
    tile = tile[: tile.index('<div class="tile wide"><div class="t">Live monitoring')]
    assert "score.trap_pack" in tile


# --- the Guardrails tile counts guardrail rows -------------------------------------------


def test_the_guardrails_tile_counts_the_security_rows_not_every_row(results):
    root, base = results
    folder = base / "2026-11-28T2300-new"
    folder.mkdir(parents=True)
    rows = (
        [{"row_id": f"S-SEC-{n:02d}", "status": "pass"} for n in range(1, 15)]
        + [{"row_id": "S-SEC-15", "status": "fail"}]
        + [{"row_id": f"S-FUND-{n:02d}", "status": "pass"} for n in range(1, 11)]
        + [{"row_id": "S-LEAVE-01", "status": "pass"}]
    )
    (folder / "eval-stub.json").write_text(json.dumps({"model": "stub", "rows": rows}))
    tile = tiles(root)["guardrails"]
    assert tile["scenario_rows"] == {"pass": 14, "fail": 1, "of": 15}
    assert tile["source"] == "tests/results/2026-11-28T2300-new/eval-stub.json"


def test_without_a_saved_row_table_the_guardrails_tile_shows_no_count(results):
    root, base = results
    folder = base / "2026-11-28T2300-new"
    folder.mkdir(parents=True)
    (folder / "stub-all-rows.txt").write_text("72 pass, 0 fail, 0 deferred, 0 skipped\n")
    assert tiles(root)["guardrails"]["scenario_rows"] is None


# --- the Kill switch tile combines every stop result -----------------------------------------


def test_the_kill_switch_tile_combines_every_saved_stop_result(results):
    root, base = results
    for name, latencies in (("2026-11-28-aa", [40, 33]), ("2026-11-28T2300-zz", [90, 12, 25])):
        folder = base / name
        folder.mkdir(parents=True)
        (folder / "stop-portal.json").write_text(
            json.dumps({"runs": [{"latency_ms": n} for n in latencies]})
        )
    tile = tiles(root)["kill_switch"]
    assert tile["latencies_ms"] == [40, 33, 90, 12, 25]
    assert tile["max_ms"] == 90
    assert tile["files"] == 2
    assert tile["source"] == "tests/results/2026-11-28T2300-zz/stop-portal.json"
