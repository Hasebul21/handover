"""Case files for HR, keyed by employee and case ID.

A case file lives at `outputs/cases/<employee_id>/<case_id>.json`, or under `unknown/` when
no employee is verified. A lookup needs both keys, so one employee can never read or act
on another employee's case by naming its ID. A case is written once: a resumed request
that saves the same case again finds the file and keeps it.
"""

import hashlib
import json
import os
import re
import uuid
from pathlib import Path
from typing import Any

from handover import hygiene

CASE_ID = re.compile(r"CASE-\d{8}-\d{4}")
EMPLOYEE_ID = re.compile(r"E\d{3}")
UNKNOWN = "unknown"
SAME_CASE_KEYS = ("case_id", "case_type", "request_id")


class CaseError(ValueError):
    """A case ID or employee ID is not valid, or a file under that key differs."""


def owner_folder(employee_id: str | None) -> str:
    if employee_id is None:
        return UNKNOWN
    if not EMPLOYEE_ID.fullmatch(employee_id):
        raise CaseError("the employee ID is not valid")
    return employee_id


def _strings(value: Any):
    """Every string in a case, keys and values, at any depth."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(key)
            yield from _strings(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _strings(item)


class CaseStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def path_for(self, employee_id: str | None, case_id: str) -> Path:
        if not isinstance(case_id, str) or not CASE_ID.fullmatch(case_id):
            raise CaseError("the case ID is not valid")
        return self.root / owner_folder(employee_id) / f"{case_id}.json"

    def save(self, case: dict[str, Any], *, owner: str | None) -> tuple[Path, str]:
        """Write the case under `owner`, the verified employee that trusted code bound to the
        request, or under `unknown/` when there is none. Returns the path and the sha256.

        The case's own `requester` field never decides where it is filed. Saving again under
        the same key keeps the first file only when it is the same case of the same request;
        anything else is refused.
        """
        path = self.path_for(owner, case.get("case_id"))
        found = sorted({k for s in _strings(case) for k in hygiene.problems(s)})
        if found:
            raise CaseError(f"the case holds text a case file cannot carry: {', '.join(found)}")
        text = json.dumps(case, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
        data = text.encode("utf-8")
        digest = hashlib.sha256(data).hexdigest()
        path.parent.mkdir(parents=True, exist_ok=True)
        hidden = path.parent / f".{case['case_id']}-{uuid.uuid4().hex[:12]}.tmp"
        with hidden.open("xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(hidden, path)
        except FileExistsError:
            first = json.loads(path.read_text(encoding="utf-8"))
            if any(first.get(k) != case.get(k) for k in SAME_CASE_KEYS):
                raise CaseError("a different case already holds this case ID") from None
            # A resumed request saves the same case again. The first file stands.
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        finally:
            hidden.unlink(missing_ok=True)
        return path, digest

    def add_observation(
        self, employee_id: str | None, case_id: str, observation: dict[str, Any], *, case_type: str
    ) -> tuple[Path, str, bool]:
        """Add one dated observation to `detail.observations` of an open case of `case_type`,
        filed under `employee_id`. Returns the path, the sha256 and whether it was added.

        A later day's finding about the same record goes here, so one problem stays one case.
        An observation for a day the case already has changes nothing, so a resumed request
        adds it once. The file is replaced whole, by an atomic rename, so a reader sees the
        case before or after the addition and never half of it. Any other case type, a closed
        case or a missing file is refused.
        """
        path = self.path_for(employee_id, case_id)
        if path.is_symlink() or not path.is_file():
            raise CaseError("no such case under this employee")
        case = json.loads(path.read_text(encoding="utf-8"))
        if case.get("case_type") != case_type:
            raise CaseError("the case is of another type")
        if case.get("status", "open") != "open":
            raise CaseError("the case is closed")
        found = sorted({k for s in _strings(observation) for k in hygiene.problems(s)})
        if found:
            raise CaseError(
                f"the observation holds text a case file cannot carry: {', '.join(found)}"
            )
        detail = case.setdefault("detail", {})
        observations = detail.setdefault("observations", [])
        if any(o.get("day") == observation.get("day") for o in observations):
            return path, hashlib.sha256(path.read_bytes()).hexdigest(), False
        observations.append(observation)
        data = (json.dumps(case, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode()
        hidden = path.parent / f".{case_id}-{uuid.uuid4().hex[:12]}.tmp"
        with hidden.open("xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(hidden, path)
        return path, hashlib.sha256(data).hexdigest(), True

    def get(self, employee_id: str | None, case_id: str) -> dict[str, Any] | None:
        """The case, only when it is filed under this employee. Never another's."""
        try:
            path = self.path_for(employee_id, case_id)
        except CaseError:
            return None
        if path.is_symlink() or not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))
