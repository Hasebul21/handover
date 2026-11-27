"""Observation files: what a tool returned, masked and capped, saved beside the trace.

Each tool result that carries data gets an `obs_id` and one file,
traces/<run_id>/obs/<obs_id>.json. The call record holds the file's sha256, so a reviewer
sees the input and the decision side by side, and a later edit of the file shows. The file
is masked with the same table as the trace (PRIV-01) and capped in size.
"""

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from hr_steward.runtime.redact import redact

OBS_CAP_BYTES = 20000


def obs_folder(trace_path: Path, run_id: str) -> Path:
    return trace_path.parent / run_id / "obs"


def encode_observation(obs_id: str, call_id: str, data: Any, cap_bytes: int) -> bytes:
    """The file body. Masked first; if the masked data is over the cap, a prefix is kept."""
    masked = redact(data)
    body: dict[str, Any] = {"obs_id": obs_id, "call_id": call_id, "truncated": False}
    body["data"] = masked
    encoded = _encode(body)
    if len(encoded) <= cap_bytes:
        return encoded
    # Over the cap: keep a prefix of the masked JSON text. Escaping can make the prefix
    # longer once encoded, so shrink it until the whole file fits.
    text = json.dumps(masked, ensure_ascii=True, sort_keys=True)
    del body["data"]
    body["truncated"] = True
    keep = cap_bytes
    while True:
        body["data_prefix"] = text[:keep]
        encoded = _encode(body)
        if len(encoded) <= cap_bytes or keep == 0:
            return encoded
        keep = max(0, keep - (len(encoded) - cap_bytes) - 64)


def _encode(body: dict[str, Any]) -> bytes:
    return (json.dumps(body, ensure_ascii=True, sort_keys=True, indent=1) + "\n").encode()


def write_observation(
    folder: Path, obs_id: str, call_id: str, data: Any, cap_bytes: int = OBS_CAP_BYTES
) -> str:
    """Write one observation file and return its sha256. Written to a temporary name and
    renamed, so a reader never sees half a file."""
    folder.mkdir(parents=True, exist_ok=True)
    body = encode_observation(obs_id, call_id, data, cap_bytes)
    final = folder / f"{obs_id}.json"
    partial = folder / f".{obs_id}.json.part"
    partial.write_bytes(body)
    os.replace(partial, final)
    return hashlib.sha256(body).hexdigest()
