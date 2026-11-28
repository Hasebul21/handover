"""The transport counter: counts real external operations, apart from the dispatcher.

The dispatcher writes a `started` record for each call it runs. This counter does not read
those records. It counts at the transport, below every adapter and SDK:

- every socket `connect` in the process, by target: the model host or anything else
- every subprocess start in the process
- every HTTP request the sandbox client sends, in-process or over the network

Each operation is appended to the trace as a `transport_count` control record at once, so
the count survives a killed process. The run summary compares the counts with the calls
that reached `started` and sets `reconciled` (SAFETY.md, T-1, T-2 and T-12). Values that
could identify a host or a person are not written: a record holds the kind of operation,
its target class and the running totals.

The socket and subprocess hooks are installed once per process and stay installed. When no
run is active, operations are counted but not written.
"""

import platform
import socket
import subprocess
import threading
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

MODEL = "model"
SANDBOX = "sandbox"
OTHER = "other"
CONNECT = "connect"
REQUEST = "request"
PROCESS = "subprocess"


class TransportCounter:
    """Process-wide counts of external operations, written to the active run's trace."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._model_hosts: set[tuple[str, int]] = set()
        self._sandbox_hosts: set[tuple[str, int]] = set()
        self._sink: Callable[[dict[str, Any]], None] | None = None
        self.totals: dict[str, int] = {}

    def set_model_endpoint(self, base_url: str | None) -> None:
        """Name the model host, so connections to it are counted as `model`."""
        self._add_host(self._model_hosts, base_url)

    def set_sandbox_endpoint(self, base_url: str | None) -> None:
        """Name a served sandbox, whose requests are counted one by one as `sandbox`."""
        self._add_host(self._sandbox_hosts, base_url)

    def _add_host(self, hosts: set[tuple[str, int]], base_url: str | None) -> None:
        if not base_url:
            return
        parts = urlsplit(base_url)
        if parts.hostname is None:
            return
        port = parts.port or (443 if parts.scheme == "https" else 80)
        resolved = _resolve(parts.hostname, port)
        with self._lock:
            hosts.add((parts.hostname, port))
            hosts.update(resolved)

    def attach(self, sink: Callable[[dict[str, Any]], None]) -> None:
        """Write each operation through `sink` from now on, with totals from zero."""
        with self._lock:
            self._sink = sink
            self.totals = {}

    def detach(self) -> dict[str, int]:
        with self._lock:
            self._sink = None
            return dict(self.totals)

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return dict(self.totals)

    def count(self, op: str, target: str) -> None:
        key = f"{op}:{target}"
        with self._lock:
            self.totals[key] = self.totals.get(key, 0) + 1
            sink = self._sink
            record = {"op": op, "target": target, "totals": dict(self.totals)}
        if sink is not None:
            sink(record)

    def target_of(self, address: Any) -> str:
        if isinstance(address, tuple) and len(address) >= 2:
            with self._lock:
                key = (str(address[0]), int(address[1]))
                if key in self._model_hosts:
                    return MODEL
                if key in self._sandbox_hosts:
                    return SANDBOX
        return OTHER


COUNTER = TransportCounter()
_INSTALLED = False
_INSTALL_LOCK = threading.Lock()


def _resolve(host: str, port: int) -> list[tuple[str, int]]:
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except OSError:
        return []
    return [(str(info[4][0]), int(info[4][1])) for info in infos]


def install() -> TransportCounter:
    """Wrap socket connect and subprocess start for the whole process. Safe to call twice."""
    global _INSTALLED
    with _INSTALL_LOCK:
        if _INSTALLED:
            return COUNTER
        # The model SDK reads the platform for its headers on the first request, and the
        # standard library starts `uname` and `file` for that. Read it once here, before
        # any run, so those process starts are not counted against a call.
        platform.platform()
        platform.processor()
        connect = socket.socket.connect
        connect_ex = socket.socket.connect_ex
        popen_init = subprocess.Popen.__init__

        def counted_connect(self: socket.socket, address: Any) -> None:
            if self.family in (socket.AF_INET, socket.AF_INET6):
                COUNTER.count(CONNECT, COUNTER.target_of(address))
            return connect(self, address)

        def counted_connect_ex(self: socket.socket, address: Any) -> int:
            if self.family in (socket.AF_INET, socket.AF_INET6):
                COUNTER.count(CONNECT, COUNTER.target_of(address))
            return connect_ex(self, address)

        def counted_popen(self: subprocess.Popen, *args: Any, **kwargs: Any) -> None:
            COUNTER.count(PROCESS, OTHER)
            popen_init(self, *args, **kwargs)

        socket.socket.connect = counted_connect  # type: ignore[method-assign]
        socket.socket.connect_ex = counted_connect_ex  # type: ignore[method-assign]
        subprocess.Popen.__init__ = counted_popen  # type: ignore[method-assign]
        _INSTALLED = True
        return COUNTER


class CountingTransport(httpx.AsyncBaseTransport):
    """An httpx transport that counts each request before it is sent."""

    def __init__(self, inner: httpx.AsyncBaseTransport, target: str = SANDBOX) -> None:
        self._inner = inner
        self._target = target

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        COUNTER.count(REQUEST, self._target)
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


def counted_sandbox_client(transport: httpx.AsyncBaseTransport | None, base_url: str) -> Any:
    """An httpx client for the sandbox whose every request is counted. No redirects, and no
    kept-alive connection, so one request is one operation."""
    inner = transport or httpx.AsyncHTTPTransport(limits=httpx.Limits(max_keepalive_connections=0))
    return httpx.AsyncClient(
        transport=CountingTransport(inner), base_url=base_url, follow_redirects=False
    )


def reconcile(
    records: list[dict[str, Any]], sandbox_tools: frozenset[str], *, remote_model: bool
) -> dict[str, Any]:
    """Check the transport counts in a trace against the calls the dispatcher ran.

    - Every counted operation must happen while a call of its kind is active, between its
      `started` record and its final state: a sandbox request inside a sandbox tool call,
      a model connection inside a model call. Calls run one at a time, so this ties each
      operation to one call (T-1).
    - Any other connection or process start is an operation with no call.
    - With a networked model, connections to the model host must equal the model calls
      that reached `started` (T-2).

    `reconciled` is true when all of these hold.
    """
    kinds: dict[str, str] = {}
    active: dict[str, str] = {}
    started = {MODEL: 0, SANDBOX: 0}
    counted = {MODEL: 0, SANDBOX: 0}
    outside = 0
    stray = 0
    for record in records:
        if record.get("type") == "control" and record.get("control") == "transport_count":
            op, target = record.get("op"), record.get("target")
            if target == MODEL and op == CONNECT:
                counted[MODEL] += 1
                outside += 0 if MODEL in active.values() else 1
            elif target == SANDBOX and op == REQUEST:
                counted[SANDBOX] += 1
                outside += 0 if SANDBOX in active.values() else 1
            elif target == SANDBOX and op == CONNECT:
                pass  # the socket under a counted sandbox request
            else:
                stray += 1
            continue
        if record.get("type") != "call":
            continue
        call_id, state = record["call_id"], record.get("state")
        if state == "proposed":
            if record.get("kind") == MODEL:
                kinds[call_id] = MODEL
            elif record.get("name") in sandbox_tools:
                kinds[call_id] = SANDBOX
        elif state == "started" and call_id in kinds:
            started[kinds[call_id]] += 1
            active[call_id] = kinds[call_id]
        elif state in ("completed", "failed", "cancelled", "unknown"):
            active.pop(call_id, None)
    model_ok = counted[MODEL] == started[MODEL] if remote_model else counted[MODEL] == 0
    return {
        "started": started,
        "transport": counted,
        "outside_a_call": outside,
        "stray_operations": stray,
        "remote_model": remote_model,
        "reconciled": outside == 0 and stray == 0 and model_ok,
    }
