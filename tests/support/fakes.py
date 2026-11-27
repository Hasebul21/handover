"""Test doubles. A FakeTool counts its calls so a test can prove an adapter never ran."""

import asyncio
import threading
from collections.abc import Callable
from typing import Any

from hr_steward.runtime.tools import ToolResult


class FakeToolError(RuntimeError):
    pass


class FakeTool:
    """An async adapter that records each call. It can fail, or block until released."""

    def __init__(
        self,
        summary: str = "fake result",
        *,
        fail: bool = False,
        block: bool = False,
        on_enter: Callable[[], None] | None = None,
    ) -> None:
        self.summary = summary
        self.fail = fail
        self.block = block
        self.on_enter = on_enter
        self.calls: list[dict[str, Any]] = []
        self.entered = threading.Event()
        self.was_cancelled = False
        self.finished = False
        self._release = threading.Event()

    def release(self) -> None:
        """Let a blocked call finish. Safe from any thread."""
        self._release.set()

    async def __call__(self, args: dict[str, Any]) -> ToolResult:
        self.calls.append(dict(args))
        self.entered.set()
        if self.on_enter is not None:
            self.on_enter()
        if self.block:
            try:
                while not self._release.is_set():
                    await asyncio.sleep(0.005)
            except asyncio.CancelledError:
                self.was_cancelled = True
                raise
        self.finished = True
        if self.fail:
            raise FakeToolError("fake tool failure")
        return ToolResult(summary=self.summary, data={"args": dict(args)})


class FixedTool:
    """An async adapter that returns the data it was given, whatever the arguments."""

    def __init__(self, data: Any, summary: str = "fixed result") -> None:
        self.data = data
        self.summary = summary
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, args: dict[str, Any]) -> ToolResult:
        self.calls.append(dict(args))
        return ToolResult(summary=self.summary, data=self.data)
