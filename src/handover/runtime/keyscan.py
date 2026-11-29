"""The key scan (T-17): no key, token or private value in what the project publishes.

It scans every tracked file, the full git history (every patch on every branch), and the
folders a run writes: traces/, tests/results/ and outputs/. It looks for two things:

- text with the shape of a secret, such as an API key, a token or a private key header,
  with the same patterns the trace masking uses
- the exact value of the configured model key, `MODEL_API_KEY`, from the environment or
  the `.env` file, if one is set. The value is compared, never printed.

Each finding is printed as a place only: a file and line, or a commit and file. It lives
in the runtime package because it starts `git`, and only the runtime may start a process.
Video frames are checked by hand before submission; this scan does not read images, and
the content of binary files in history is not scanned, only their names.
"""

import hashlib
import os
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import yaml

from handover.runtime.redact import SECRET

RUN_FOLDERS = ("traces", "tests/results", "outputs")
KEY_VARIABLE = "MODEL_API_KEY"
MIN_KEY_CHARS = 12
MAX_FILE_BYTES = 20_000_000
ALLOW_FILE = Path("config") / "keyscan-allow.yaml"


@dataclass(frozen=True)
class KeyScanReport:
    findings: list[str]
    allowed: list[str]
    files: int
    commits: int


def allowed_places(root: Path) -> set[str]:
    path = root / ALLOW_FILE
    if not path.is_file():
        return set()
    data = yaml.safe_load(path.read_text()) or {}
    return {
        str(entry["place"])
        for entry in data.get("allowed", [])
        if isinstance(entry, dict) and entry.get("place") and entry.get("reason")
    }


def configured_key(root: Path) -> str | None:
    """The model key from the environment, or else from root/.env. None when unset."""
    value = os.environ.get(KEY_VARIABLE)
    env_file = root / ".env"
    if not value and env_file.is_file():
        for line in env_file.read_text(errors="replace").splitlines():
            name, _, raw = line.partition("=")
            if name.strip() == KEY_VARIABLE:
                value = raw.strip().strip('"').strip("'")
    return value if value and len(value) >= MIN_KEY_CHARS else None


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, errors="replace", check=False
    )
    return done.stdout if done.returncode == 0 else ""


def _holds_secret(text: str, key: str | None) -> bool:
    return (key is not None and key in text) or SECRET.search(text) is not None


def safe_place(place: str, key: str | None) -> str:
    """A place that is safe to print. A name that holds a secret is replaced by a short hash,
    and control characters are escaped."""
    if _holds_secret(place, key):
        digest = hashlib.sha256(place.encode("utf-8", errors="replace")).hexdigest()[:12]
        return f"[place withheld, its name holds a secret, sha={digest}]"
    return "".join(ch if ch.isprintable() else f"\\x{ord(ch):02x}" for ch in place)


def _line_findings(text: str, where: str, key: str | None) -> Iterator[tuple[str, bool]]:
    """(place, is the configured key) for each line that holds a secret. A file name that
    holds one is a finding too."""
    if _holds_secret(where, key):
        yield where, key is not None and key in where
    for number, line in enumerate(text.splitlines(), start=1):
        if key is not None and key in line:
            yield f"{where}:{number}", True
        elif SECRET.search(line):
            yield f"{where}:{number}", False


def scan(root: Path, *, history: bool = True, use_allowlist: bool = True) -> KeyScanReport:
    key = configured_key(root)
    found: list[tuple[str, bool]] = []
    paths: set[Path] = set()
    tracked = _git(root, "ls-files", "-z").split("\0")
    paths.update(root / p for p in tracked if p)
    for folder in RUN_FOLDERS:
        base = root / folder
        if base.is_dir():
            paths.update(p for p in base.rglob("*") if p.is_file())
    files = 0
    for path in sorted(paths):
        if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            continue
        files += 1
        text = path.read_bytes().decode("utf-8", errors="replace")
        found.extend(_line_findings(text, str(path.relative_to(root)), key))
    commits = 0
    if history:
        log = _git(
            root,
            "-c",
            "core.quotePath=false",
            "log",
            "-p",
            "--all",
            "--no-color",
            "--abbrev=7",  # git lengthens its default as the repository grows
            "--format=commit %h",
        )
        commit, current_file = "?", "?"
        for line in log.splitlines():
            if line.startswith("commit "):
                commit, commits = line.split()[1], commits + 1
            elif line.startswith("+++ "):
                current_file = line[4:].strip('"').removeprefix("b/")
            elif line.startswith("+") and not line.startswith("+++"):
                if key is not None and key in line:
                    found.append((f"history {commit} {current_file}", True))
                elif SECRET.search(line):
                    found.append((f"history {commit} {current_file}", False))
        # Every path ever stored, unquoted: a file name can hold a secret too, including
        # binary, empty and renamed files, whose content lines the patch does not show.
        for line in _git(root, "rev-list", "--all", "--objects").splitlines():
            _, _, name = line.partition(" ")
            if name and _holds_secret(name, key):
                found.append((f"history path {name}", key is not None and key in name))
    allow = allowed_places(root) if use_allowlist else set()
    # The configured key is never allowed, wherever it is found. Every place is made safe
    # to print before it leaves this function.
    findings = sorted({safe_place(p, key) for p, is_key in found if is_key or p not in allow})
    allowed = sorted({safe_place(p, key) for p, is_key in found if not is_key and p in allow})
    return KeyScanReport(findings, allowed, files, commits)


def key_scan_command(root: Path) -> int:
    report = scan(root)
    for finding in report.findings:
        print(finding)
    for place in report.allowed:
        print(f"allowed, a made-up value: {place}")
    state = f"{len(report.findings)} finding(s)" if report.findings else "clean"
    print(
        f"key-scan: {state} ({report.files} files, {report.commits} commits,"
        f" {len(report.allowed)} allowed)"
    )
    return 1 if report.findings else 0
