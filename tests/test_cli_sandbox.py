"""`hr-steward sandbox seed` and `hr-steward sandbox serve`.

The last tests start the service as its own process, so the reads go over a real socket and
can be slow, which is what lets a stop request cancel a read that is in flight.
"""

import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
import yaml

import hr_steward.cli as cli
from hr_steward.cli import main
from hr_steward.sandbox.seed import table_digest
from hr_steward.state import AgentState

ROOT = Path(__file__).resolve().parents[1]
SHIPPED = ROOT / "rules" / "rules.yaml"
SEED_DIGEST = "82b836d7010debf810a230331c48fbe9298b630343937ab8ea3ac5c975093f6f"


@pytest.fixture(autouse=True)
def no_real_server_in_process(monkeypatch):
    """A test that reaches `uvicorn.run` by mistake fails at once and never blocks the suite.

    A test that wants to see the call patches it again. The process tests start the service
    in a child process, which this does not touch.
    """

    def refuse(app, **kwargs):
        raise AssertionError("the service must not start in the test process")

    monkeypatch.setattr(cli.uvicorn, "run", refuse)


def seed_args(tmp_path, *extra):
    return [
        "sandbox",
        "seed",
        "--db",
        str(tmp_path / "hr_sandbox.db"),
        "--state",
        str(tmp_path / "agent_state.db"),
        "--rules",
        str(SHIPPED),
        *extra,
    ]


def test_seed_builds_both_databases_and_prints_the_digest_and_counts(tmp_path, capsys):
    assert main(seed_args(tmp_path)) == 0

    out = capsys.readouterr().out
    assert f"digest: {SEED_DIGEST}" in out
    assert "attendance=1014" in out and "calendar_busy=258" in out and "employees=25" in out
    assert (tmp_path / "hr_sandbox.db").is_file()
    with AgentState.create(tmp_path / "agent_state.db") as state:
        assert state.query("SELECT COUNT(*) FROM processed_messages") == [(0,)]


def test_seeding_again_resets_both_databases(tmp_path, capsys):
    main(seed_args(tmp_path))
    with AgentState.create(tmp_path / "agent_state.db") as state:
        state.claim_message(
            "msg-0001", "chat:hr", "2026-12-01T10:00:00+06:00", "run-20261201-0001", "req-1"
        )
    capsys.readouterr()

    assert main(seed_args(tmp_path)) == 0

    assert f"digest: {SEED_DIGEST}" in capsys.readouterr().out
    with AgentState.create(tmp_path / "agent_state.db") as state:
        assert state.query("SELECT COUNT(*) FROM processed_messages") == [(0,)]


def test_the_seed_takes_its_values_from_the_rules_file(tmp_path, capsys):
    data = yaml.safe_load(SHIPPED.read_text())
    data["fund"]["yearly_limit"] = 800
    data["fund"]["cap_per_request"] = 400
    rules = tmp_path / "rules.yaml"
    rules.write_text(yaml.safe_dump(data, sort_keys=False))
    args = seed_args(tmp_path)
    args[args.index("--rules") + 1] = str(rules)

    assert main(args) == 0

    out = capsys.readouterr().out
    assert f"digest: {SEED_DIGEST}" not in out


def test_seed_refuses_to_start_on_a_bad_rules_file_and_builds_nothing(tmp_path, capsys):
    bad = tmp_path / "rules.yaml"
    bad.write_text("meta: {}\n")
    args = seed_args(tmp_path)
    args[args.index("--rules") + 1] = str(bad)

    assert main(args) == 1

    assert "refusing to start" in capsys.readouterr().err
    assert not (tmp_path / "hr_sandbox.db").exists()
    assert not (tmp_path / "agent_state.db").exists()


def test_seed_never_replaces_a_file_that_is_not_a_database(tmp_path, capsys):
    notes = tmp_path / "hr_sandbox.db"
    notes.write_text("my notes")

    assert main(seed_args(tmp_path)) == 1

    assert "not a SQLite database" in capsys.readouterr().err
    assert notes.read_text() == "my notes"
    assert not (tmp_path / "agent_state.db").exists()


def test_a_foreign_file_at_the_state_path_stops_the_seed_before_it_builds_anything(
    tmp_path, capsys
):
    notes = tmp_path / "agent_state.db"
    notes.write_text("my notes")

    assert main(seed_args(tmp_path)) == 1

    assert "not a SQLite database" in capsys.readouterr().err
    assert notes.read_text() == "my notes"
    assert not (tmp_path / "hr_sandbox.db").exists()


def test_the_service_has_no_host_option_because_it_listens_on_loopback_only(tmp_path):
    with pytest.raises(SystemExit) as exit_info:
        main(["sandbox", "serve", "--db", str(tmp_path / "x.db"), "--host", "0.0.0.0"])

    assert exit_info.value.code == 2


def test_serve_starts_uvicorn_on_loopback_with_the_settings_port(tmp_path, monkeypatch):
    main(seed_args(tmp_path))
    started = {}
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: started.update(kw, app=app))

    code = main(
        [
            "sandbox",
            "serve",
            "--db",
            str(tmp_path / "hr_sandbox.db"),
            "--rules",
            str(SHIPPED),
            "--settings",
            str(ROOT / "config" / "sandbox.yaml"),
        ]
    )

    assert code == 0
    assert started["host"] == "127.0.0.1"
    assert started["port"] == 8731


def test_a_port_option_beats_the_settings_port(tmp_path, monkeypatch):
    main(seed_args(tmp_path))
    started = {}
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: started.update(kw))

    main(["sandbox", "serve", "--db", str(tmp_path / "hr_sandbox.db"), "--port", "9123"])

    assert started["port"] == 9123 and started["host"] == "127.0.0.1"


def test_serve_without_a_database_says_to_seed_first(tmp_path, capsys):
    assert main(["sandbox", "serve", "--db", str(tmp_path / "missing.db")]) == 1

    assert "sandbox seed" in capsys.readouterr().err


def test_serve_refuses_a_missing_settings_file(tmp_path, capsys):
    main(seed_args(tmp_path))

    code = main(
        [
            "sandbox",
            "serve",
            "--db",
            str(tmp_path / "hr_sandbox.db"),
            "--settings",
            str(tmp_path / "nope.yaml"),
        ]
    )

    assert code == 1
    assert "nope.yaml" in capsys.readouterr().err


# --- the service as its own process ---


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def running(tmp_path):
    """Start `hr-steward sandbox serve` as a child process. Returns its base URL."""
    main(seed_args(tmp_path))
    settings = tmp_path / "sandbox.yaml"
    settings.write_text("groups:\n  employees: { latency_ms: 200 }\n  clock: { latency_ms: 0 }\n")
    port = free_port()
    child = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "hr_steward",
            "sandbox",
            "serve",
            "--db",
            str(tmp_path / "hr_sandbox.db"),
            "--rules",
            str(SHIPPED),
            "--settings",
            str(settings),
            "--port",
            str(port),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if child.poll() is not None:
                pytest.fail(f"the service exited: {child.stderr.read()}")
            try:
                if httpx.get(f"{base}/v1/clock", timeout=1).status_code == 200:
                    break
            except httpx.TransportError:
                time.sleep(0.1)
        else:
            pytest.fail("the service did not start in 20 seconds")
        yield base, child
    finally:
        child.terminate()
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            child.kill()


def test_the_service_runs_as_a_separate_process_and_answers_over_a_socket(running):
    base, child = running

    response = httpx.get(f"{base}/v1/employees/E011", timeout=5)

    assert child.pid != __import__("os").getpid()
    assert response.status_code == 200
    assert response.json()["official_email"] == "daniel.ashby@acme.example"


def test_the_configured_latency_is_real_over_the_socket(running):
    base, _ = running

    start = time.perf_counter()
    httpx.get(f"{base}/v1/employees/E011", timeout=5)
    slow = time.perf_counter() - start
    start = time.perf_counter()
    httpx.get(f"{base}/v1/clock", timeout=5)
    quick = time.perf_counter() - start

    assert slow >= 0.2
    assert quick < slow


def test_a_client_timeout_cancels_a_read_that_is_in_flight(running):
    base, _ = running
    httpx.put(
        f"{base}/admin/settings", json={"groups": {"employees": {"fault": "slow"}}}, timeout=5
    )

    start = time.perf_counter()
    with pytest.raises(httpx.TimeoutException):
        httpx.get(f"{base}/v1/employees/E011", timeout=0.3)
    cancelled_after = time.perf_counter() - start

    assert cancelled_after < 2.0  # the client walked away long before the 5 second slow delay


def test_the_service_listens_on_loopback_only(running):
    base, child = running
    port = int(base.rsplit(":", 1)[1])
    lsof = shutil.which("lsof")
    if lsof is None:
        pytest.skip("lsof is not installed, so the listening address cannot be read")

    listening = subprocess.run(
        [lsof, "-nP", "-a", "-p", str(child.pid), "-iTCP", "-sTCP:LISTEN"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout

    assert f"127.0.0.1:{port}" in listening
    assert f"*:{port}" not in listening and f"0.0.0.0:{port}" not in listening


def test_the_running_service_digest_matches_the_seed(running, tmp_path):
    base, _ = running

    assert httpx.get(f"{base}/admin/digest", timeout=5).json() == {"digest": SEED_DIGEST}
    import sqlite3

    conn = sqlite3.connect(tmp_path / "hr_sandbox.db")
    try:
        assert table_digest(conn) == SEED_DIGEST
    finally:
        conn.close()
