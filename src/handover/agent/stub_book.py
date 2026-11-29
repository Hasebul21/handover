"""The scripted model for a credential-free run: replies keyed by message.

`handover run --model stub` plays back the replies written for each message in the
scenario rows, so a judge with no key sees the whole loop work: the inbox, the trace, the
outbox and the ledger. Every reply is scripted, not live, and the arming record says so
(`model_impl: stub`). A message with no script gets an empty reply, so its request fails
cleanly with a case for HR instead of inventing a decision.
"""

from pathlib import Path
from typing import Any

import yaml

from handover.runtime.model import ModelError, ModelReply, ModelRequest
from handover.runtime.stub_model import Fail, Reply, ScriptedModel


def parse_script(steps: list[Any]) -> list[Reply | Fail]:
    script: list[Reply | Fail] = []
    for step in steps:
        if not isinstance(step, dict):
            raise ValueError("a stub step is a mapping")
        if "fail" in step:
            script.append(Fail(step["fail"], http_status=step.get("http_status")))
        else:
            script.append(Reply(dict(step["reply"]), cost_usd=float(step.get("cost_usd", 0.0))))
    return script


def load_book(folders: list[Path]) -> dict[str, list[Reply | Fail]]:
    """Every `stub` block in the YAML files of these folders, keyed by message key."""
    book: dict[str, list[Reply | Fail]] = {}
    for folder in folders:
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.yaml")):
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            for key, steps in (data.get("stub") or {}).items():
                if key in book:
                    raise ValueError(f"{path.name}: the stub key {key} is used twice")
                book[str(key)] = parse_script(steps)
    return book


class KeyedScriptedModel:
    impl = "stub"
    name = "stub-model"

    def __init__(self, book: dict[str, list[Reply | Fail]]) -> None:
        self._book = book
        self._current: ScriptedModel | None = None
        self._key = ""
        # (input, output) USD per million tokens. When set, the most a call can cost is worked
        # out from the size of its prompt, as the live client does, so a test can reach the cost
        # cap with a long text. When unset it is the cost of the next scripted step.
        self.price_per_mtok: tuple[float, float] | None = None
        # Every prompt this model was given, as (message key, the text of its messages). The
        # eval grader reads it to check what a model could have seen. It is never traced.
        self.prompts: list[tuple[str, str]] = []

    def select(self, key: str) -> None:
        """Play back the script of this message. Called before each request."""
        self._key = key
        self._current = ScriptedModel(list(self._book.get(key, [])), name=self.name)

    def max_cost_usd(self, request: ModelRequest) -> float:
        if self.price_per_mtok is not None:
            price_in, price_out = self.price_per_mtok
            return (
                len(request.canonical_bytes()) * price_in + request.max_tokens * price_out
            ) / 1_000_000
        return self._current.max_cost_usd(request) if self._current else 0.0

    async def complete(self, request: ModelRequest) -> ModelReply:
        text = "\n".join(str(m.get("content", "")) for m in request.messages)
        self.prompts.append((self._key, text))
        if self._current is None or self._current.remaining <= 0:
            if self._current is not None:
                self._current.requests.append(request)
            raise ModelError("empty")
        return await self._current.complete(request)
