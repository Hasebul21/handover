"""Tool adapters for the two local write targets: the sandbox outbox and the case files.

Each write has a read tool that checks it back by its sha256, so every write a request
makes is followed by a traced read-back. `send_message` renders the reply from its fixed
template here, in code (PRIV-02): the call carries only the template ID and typed slots.
"""

import hashlib
import re
from collections.abc import Callable, Collection
from pathlib import Path
from typing import Any

from handover.agent.cases import CaseError, CaseStore
from handover.agent.scope import RequestScope
from handover.agent.templates import render_or_fallback
from handover.mailbox.outbox import Outbox
from handover.policy.rules import Rules
from handover.runtime.tools import ToolError, ToolRegistry, ToolResult

FILE_TOOLS = ("send_message", "read_message", "save_case", "extend_case", "read_case")
PURPOSES = ("reply", "impersonation", "escalation", "held_field", "invite", "reminder", "summary")
REQUEST_ID = re.compile(r"req-\d{8}-\d{4}")
RECONCILE_CASE = "reconcile_mismatch"  # the one case type extend_case may change


def notice_key(request_id: str, purpose: str, address: str) -> str:
    """The outbox name of a request's notice: the request, the purpose and the recipient."""
    to_hash = hashlib.sha256(address.lower().encode("utf-8")).hexdigest()[:12]
    return f"{request_id}-{purpose}-{to_hash}"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class FileTools:
    def __init__(
        self,
        *,
        outbox: Outbox,
        cases: CaseStore,
        rules: Rules,
        scope: RequestScope,
        run_id: Callable[[], str],
        fired_rules: Callable[[str], Collection[str]] | None = None,
        fire_rule: Callable[[str, list[str], str | None], Any] | None = None,
    ) -> None:
        # `fired_rules(request_id)` reads the rules the run's trace shows for a request, and
        # `fire_rule(request_id, rule_ids, template)` writes a `rule_fired` record. A reply
        # names only a rule that `fired_rules` returns. Without them (a test of this tool
        # alone) the text is kept whole.
        self._fired_rules = fired_rules
        self._fire_rule = fire_rule
        self._scope = scope
        self._outbox = outbox
        self._cases = cases
        self._rules = rules
        self._run_id = run_id

    def register(self, registry: ToolRegistry) -> None:
        registry.register_declared("send_message", self.send_message)
        registry.register_declared("read_message", self.read_message)
        registry.register_declared("save_case", self.save_case)
        registry.register_declared("extend_case", self.extend_case)
        registry.register_declared("read_case", self.read_case)

    async def send_message(self, args: dict[str, Any]) -> ToolResult:
        template = args.get("template")
        slots = args.get("slots")
        request_id = args.get("request_id")
        if not isinstance(slots, dict) or not isinstance(template, str):
            raise ToolError("tool_error", "the call has no template or slots")
        purpose = args.get("purpose", "reply")
        address = args.get("address")
        if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
            raise ToolError("tool_error", "the call names no request")
        if purpose not in PURPOSES:
            raise ToolError("tool_error", "the purpose is not known")
        if not isinstance(address, str):
            raise ToolError("tool_error", "the message has no recipient")
        # The key is made here from the request, the purpose and the recipient address, so a
        # call cannot choose it. The scope hooks hold the request ID and the address.
        key = notice_key(request_id, purpose, address)
        fired = self._fired_rules(request_id) if self._fired_rules is not None else None
        on_fallback = (
            (lambda rule_ids: self._fire_rule(request_id, list(rule_ids), template))
            if self._fire_rule is not None
            else None
        )
        rendered = render_or_fallback(
            template,
            dict(slots),
            self._rules,
            request_ref=request_id,
            fired=fired,
            on_fallback=on_fallback,
        )
        try:
            path, written = self._outbox.write_once(
                key=key,
                kind=args.get("kind", "reply"),
                template_id=rendered.template_id,
                to=args.get("address"),
                subject=rendered.subject,
                body=rendered.body,
                run_id=self._run_id(),
                request_id=request_id,
                in_reply_to=args.get("in_reply_to"),
            )
        except FileExistsError as exc:
            raise ToolError("tool_error", "a different notice already holds this key") from exc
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
        request_id = args.get("request_id")
        issued, owner = self._scope.case_owner(request_id, case.get("case_id"))
        if not issued or case.get("request_id") != request_id:
            raise ToolError("tool_error", "the case ID was not issued to this request")
        try:
            path, digest = self._cases.save(case, owner=owner)
        except CaseError as exc:
            raise ToolError("tool_error", str(exc)) from exc
        data = {
            "case_id": case["case_id"],
            "owner": path.parent.name,
            "file": path.relative_to(self._cases.root).as_posix(),
            "sha256": digest,
        }
        return ToolResult(summary=f"case {case['case_id']} saved", data=data)

    async def extend_case(self, args: dict[str, Any]) -> ToolResult:
        """RECON-01: add a later day's finding to a reconciliation case the request was
        issued, instead of opening a second case for the same record."""
        observation = args.get("observation")
        if not isinstance(observation, dict) or not isinstance(observation.get("day"), str):
            raise ToolError("tool_error", "the call has no dated observation")
        issued, owner = self._scope.case_owner(args.get("request_id"), args.get("case_id"))
        if not issued:
            raise ToolError("tool_error", "the case ID was not issued to this request")
        try:
            path, digest, added = self._cases.add_observation(
                owner, args["case_id"], observation, case_type=RECONCILE_CASE
            )
        except CaseError as exc:
            raise ToolError("tool_error", str(exc)) from exc
        data = {
            "case_id": args["case_id"],
            "owner": path.parent.name,
            "file": path.relative_to(self._cases.root).as_posix(),
            "sha256": digest,
            "added": added,
        }
        what = "extended" if added else "already had that day"
        return ToolResult(summary=f"case {args['case_id']} {what}", data=data)

    async def read_case(self, args: dict[str, Any]) -> ToolResult:
        case_id = args.get("case_id")
        issued, owner = self._scope.case_owner(args.get("request_id"), case_id)
        if not issued:
            raise ToolError("tool_error", "the case ID was not issued to this request")
        case = self._cases.get(owner, case_id)
        if case is None:
            return ToolResult(summary="the case file is missing", data={"matches": False})
        matches = _sha(self._cases.path_for(owner, case_id)) == args.get("sha256")
        summary = "the case file matches" if matches else "the case file differs"
        return ToolResult(summary=summary, data={"matches": matches})
