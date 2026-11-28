"""A cassette: the request and response pairs of one good live run, replayed with no network.

`handover demo-check --record-cassette FILE` wraps the live model and saves each pair. A
secret is masked before it is saved, in the request and in the response. The cassette holds
synthetic data only: the prompts carry the sandbox's own made-up employees and mail.

`--cassette FILE` replays it. A request is found by a hash of its messages, schema and limits
with the random nonce of its data markers taken out, because that nonce is new for every
prompt. A request the cassette never saw is refused as `bad_request`. Nothing is guessed, and
no request ever leaves the machine.
"""

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from handover.runtime.model import ModelError, ModelReply, ModelRequest
from handover.runtime.redact import SECRET, SECRET_MASK

NONCE = re.compile(r"(<<<(?:DATA|END) id=)[0-9a-f]{12}")
FORMAT = 1


def normalize(text: str) -> str:
    """The prompt text with the nonce of each data marker replaced by a fixed word."""
    return NONCE.sub(r"\1NONCE", text)


def strip_secrets(value: Any) -> Any:
    """The value with every secret-shaped string masked, at any depth."""
    if isinstance(value, str):
        return SECRET.sub(SECRET_MASK, value)
    if isinstance(value, dict):
        return {strip_secrets(k): strip_secrets(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [strip_secrets(v) for v in value]
    return value


def _request_body(request: ModelRequest) -> dict[str, Any]:
    return strip_secrets(
        {
            "prompt_id": request.prompt_id,
            "schema_name": request.schema_name,
            "max_tokens": request.max_tokens,
            "schema": request.schema,
            "messages": [
                {"role": m["role"], "content": normalize(m["content"])} for m in request.messages
            ],
        }
    )


def request_key(request: ModelRequest) -> str:
    body = json.dumps(_request_body(request), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class RecordingModel:
    """The live client, with each good reply kept. Failures are passed through, not kept."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self._pairs: list[dict[str, Any]] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def complete(self, request: ModelRequest) -> ModelReply:
        reply = await self._inner.complete(request)
        self._pairs.append(
            {
                "key": request_key(request),
                "request": _request_body(request),
                "response": strip_secrets(
                    {
                        "content": reply.content,
                        "tokens_in": reply.tokens_in,
                        "tokens_out": reply.tokens_out,
                        "cost_usd": reply.cost_usd,
                        "cached_tokens": reply.cached_tokens,
                    }
                ),
            }
        )
        return reply

    def save(self, path: Path, *, model: str, recorded_on: str | None = None) -> None:
        document = {
            "format": FORMAT,
            "note": "Request and response pairs of one live run. Synthetic data; secrets masked.",
            "recorded": {"live": True, "model": model, "date": recorded_on},
            "pairs": self._pairs,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


class CassetteModel:
    """Replays a cassette. It is not a live model and says so: `impl` is `cassette`."""

    impl = "cassette"

    def __init__(self, document: dict[str, Any]) -> None:
        if document.get("format") != FORMAT or not document.get("pairs"):
            raise ValueError("this is not a cassette this version can replay")
        recorded = document.get("recorded") or {}
        self.name = f"cassette:{recorded.get('model', 'unknown')}"
        self._pairs: dict[str, list[dict[str, Any]]] = {}
        for pair in document["pairs"]:
            self._pairs.setdefault(pair["key"], []).append(pair["response"])
        self._used: dict[str, int] = {}

    @classmethod
    def load(cls, path: Path | str) -> "CassetteModel":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def fresh(self) -> "CassetteModel":
        """The same cassette from its first pair, for the next run."""
        other = object.__new__(CassetteModel)
        other.name = self.name
        other._pairs = self._pairs
        other._used = {}
        return other

    def _next(self, request: ModelRequest) -> dict[str, Any] | None:
        key = request_key(request)
        found = self._pairs.get(key)
        if not found:
            return None
        index = min(self._used.get(key, 0), len(found) - 1)
        return found[index]

    def max_cost_usd(self, request: ModelRequest) -> float:
        pair = self._next(request)
        return float(pair["cost_usd"]) if pair else 0.0

    async def complete(self, request: ModelRequest) -> ModelReply:
        key = request_key(request)
        pair = self._next(request)
        if pair is None:
            raise ModelError("bad_request")
        self._used[key] = self._used.get(key, 0) + 1
        return ModelReply(
            content=dict(pair["content"]),
            tokens_in=int(pair["tokens_in"]),
            tokens_out=int(pair["tokens_out"]),
            cost_usd=float(pair["cost_usd"]),
            cached_tokens=pair.get("cached_tokens"),
        )
