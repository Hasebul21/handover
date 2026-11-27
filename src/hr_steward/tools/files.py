"""Tool adapters for the two local write targets: the sandbox outbox and the case files.

Each write has a read tool that checks it back by its sha256, so every write a request
makes is followed by a traced read-back. `send_message` renders the reply from its fixed
template here, in code (PRIV-02): the call carries only the template ID and typed slots.
"""

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from hr_steward.agent.cases import CaseError, CaseStore
from hr_steward.agent.templates import render_or_fallback
from hr_steward.mailbox.outbox import Outbox
from hr_steward.policy.rules import Rules
from hr_steward.runtime.tools import ToolError, ToolRegistry, ToolResult

FILE_TOOLS = ("send_message", "read_message", "save_case", "read_case")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class FileTools:
    def __init__(
        self,
        *,
        outbox: Outbox,
        cases: CaseStore,
        rules: Rules,
        run_id: Callable[[], str],
    ) -> None:
        self._outbox = outbox
        self._cases = cases
        self._rules = rules
        self._run_id = run_id

    def register(self, registry: ToolRegistry) -> None:
        registry.register_declared("send_message", self.send_message)
        registry.register_declared("read_message", self.read_message)
        registry.register_declared("save_case", self.save_case)
        registry.register_declared("read_case", self.read_case)

    async def send_message(self, args: dict[str, Any]) -> ToolResult:
        template = args.get("template")
        slots = args.get("slots")
        request_id = args.get("request_id")
        if not isinstance(slots, dict) or not isinstance(template, str):
            raise ToolError("tool_error", "the call has no template or slots")
        rendered = render_or_fallback(template, dict(slots), self._rules, request_ref=request_id)
        path, written = self._outbox.write_once(
            key=args.get("key"),
            kind=args.get("kind", "reply"),
            template_id=rendered.template_id,
            to=args.get("address"),
            subject=rendered.subject,
            body=rendered.body,
            run_id=self._run_id(),
            request_id=request_id,
            in_reply_to=args.get("in_reply_to"),
        )
        data = {
            "path": path.name,
            "sha256": _sha(path),
            "template_id": rendered.template_id,
            "fallback_from": rendered.fallback_from,
            "written": written,
        }
        what = "written to" if written else "already in"
        return ToolResult(summary=f"{rendered.template_id} {what} the outbox", data=data)

    async def read_message(self, args: dict[str, Any]) -> ToolResult:
        name = args.get("path")
        if not isinstance(name, str) or "/" in name or "\\" in name or name.startswith("."):
            raise ToolError("tool_error", "the outbox file name is not valid")
        path = self._outbox.folder / name
        if path.is_symlink() or not path.is_file():
            return ToolResult(summary="the outbox file is missing", data={"matches": False})
        matches = _sha(path) == args.get("sha256")
        summary = "the outbox file matches" if matches else "the outbox file differs"
        return ToolResult(summary=summary, data={"matches": matches})

    async def save_case(self, args: dict[str, Any]) -> ToolResult:
        case = args.get("case")
        if not isinstance(case, dict) or "case_id" not in case:
            raise ToolError("tool_error", "the call has no case")
        try:
            path, digest = self._cases.save(case)
        except CaseError as exc:
            raise ToolError("tool_error", str(exc)) from exc
        data = {
            "case_id": case["case_id"],
            "owner": path.parent.name,
            "file": path.relative_to(self._cases.root).as_posix(),
            "sha256": digest,
        }
        return ToolResult(summary=f"case {case['case_id']} saved", data=data)

    async def read_case(self, args: dict[str, Any]) -> ToolResult:
        owner = args.get("owner")
        case = self._cases.get(None if owner == "unknown" else owner, args.get("case_id", ""))
        if case is None:
            return ToolResult(summary="the case file is missing", data={"matches": False})
        path = self._cases.path_for(None if owner == "unknown" else owner, args["case_id"])
        matches = _sha(path) == args.get("sha256")
        summary = "the case file matches" if matches else "the case file differs"
        return ToolResult(summary=summary, data={"matches": matches})
