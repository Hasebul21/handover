"""The single path: only src/hr_steward/runtime/ may reach a model, the network or a process.

This fails if any other module imports a model SDK, an HTTP client, `socket` or
`subprocess`, or imports a module by name at run time, which could hide such an import.
"""

import ast
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "hr_steward"
RUNTIME = PACKAGE / "runtime"
BANNED = (
    "httpx",
    "httpx2",
    "openai",
    "anthropic",
    "requests",
    "urllib3",
    "aiohttp",
    "urllib.request",
    "http.client",
    "socket",
    "subprocess",
    "asyncio.subprocess",
)
DYNAMIC_IMPORTS = ("importlib.import_module", "__import__")


def _is_banned(module: str) -> bool:
    return any(module == b or module.startswith(b + ".") for b in BANNED)


def _dotted(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else None
    return None


def banned_imports(source: str) -> list[tuple[int, str]]:
    """Return (line, what) for each banned import or dynamic import in the source."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [(node.lineno, a.name) for a in node.names if _is_banned(a.name)]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
            found += [(node.lineno, n) for n in names if _is_banned(n)]
        elif isinstance(node, ast.Call) and _dotted(node.func) in DYNAMIC_IMPORTS:
            found.append((node.lineno, _dotted(node.func)))
    return found


def modules_outside_runtime() -> list[Path]:
    return sorted(p for p in PACKAGE.rglob("*.py") if RUNTIME not in p.parents)


def test_no_module_outside_runtime_reaches_a_model_the_network_or_a_process():
    findings = [
        f"{path.relative_to(PACKAGE.parent)}:{line} imports {what}"
        for path in modules_outside_runtime()
        for line, what in banned_imports(path.read_text())
    ]
    assert findings == []


def test_the_scan_covers_the_package_and_skips_only_runtime():
    scanned = {p.relative_to(PACKAGE).as_posix() for p in modules_outside_runtime()}
    assert {"cli.py", "__init__.py", "__main__.py"} <= scanned
    assert not any(name.startswith("runtime/") for name in scanned)
    assert (RUNTIME / "dispatcher.py").exists()


@pytest.mark.parametrize(
    "source",
    [
        "import httpx",
        "import httpx2",
        "import openai.types",
        "from anthropic import Anthropic",
        "from urllib import request",
        "import urllib.request as r",
        "from http.client import HTTPSConnection",
        "import socket",
        "from subprocess import run",
        "from asyncio import subprocess",
        "import importlib\nimportlib.import_module('httpx')",
        "__import__('socket')",
        "def f():\n    import requests",
    ],
)
def test_the_scan_catches_each_way_out(source):
    assert banned_imports(source) != []


@pytest.mark.parametrize(
    "source",
    [
        "import socketserver",
        "import subprocess_helpers",
        "from urllib import parse",
        "from hr_steward.runtime import dispatcher",
        "from .runtime import run",
        "import json, asyncio",
    ],
)
def test_the_scan_allows_safe_imports(source):
    assert banned_imports(source) == []
