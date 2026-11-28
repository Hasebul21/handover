"""Tool adapters for the monthly report's files (REPORT-05, REPORT-07).

`generate_report` takes the report data that code built, renders the Markdown and the CSV
here in code, and writes both under outputs/reports/ with a name made from the month and
the run ID. A file is never written over: the open fails if the name exists. The call
cannot choose the folder or the name.

`read_report` reads both files back, checks each digest, and computes the totals again
from the CSV and from the Markdown summary, so the handler can compare them with the
totals it computed before the write.
"""

import hashlib
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from handover import hygiene
from handover.policy.rules import Rules
from handover.report.render import (
    leave_types_from_csv,
    leave_types_from_markdown,
    read_back,
    render_csv,
    render_markdown,
    totals_from_markdown,
)
from handover.runtime.tools import ToolError, ToolRegistry, ToolResult

REPORT_TOOLS = ("generate_report", "read_report")
MONTH = re.compile(r"(\d{4})-(\d{2})")
REQUEST_ID = re.compile(r"req-\d{8}-\d{4}")
FILE_NAME = re.compile(r"leave-report-\d{4}-\d{2}-run-\d{8}-\d{4}\.(md|csv)")


def unsafe_report_text(files: dict[str, str]) -> list[str]:
    """The kinds of file (`md`, `csv`) whose text holds a link, an image, markup or a control
    character. A report holds IDs, dates and counts only, so none is expected. Line breaks
    stay allowed, because both files are tables."""
    return [kind for kind, text in files.items() if hygiene.problems(text, allow_controls="\r\n")]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class ReportTools:
    def __init__(self, *, root: Path, rules: Rules, run_id: Callable[[], str]) -> None:
        output = rules.data.reports.output
        self._root = Path(root)
        self._folder_name = output.folder.rstrip("/")
        self._folder = self._root / self._folder_name
        self._pattern = output.file_name
        self._run_id = run_id

    def register(self, registry: ToolRegistry) -> None:
        registry.register_declared("generate_report", self.generate_report)
        registry.register_declared("read_report", self.read_report)

    async def generate_report(self, args: dict[str, Any]) -> ToolResult:
        report = args.get("report")
        request_id = args.get("request_id")
        if not isinstance(report, dict):
            raise ToolError("tool_error", "the call has no report")
        if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
            raise ToolError("tool_error", "the call names no request")
        if report.get("request_id") != request_id:
            raise ToolError("tool_error", "the report names another request")
        run_id = self._run_id()
        if report.get("run_id") != run_id:
            raise ToolError("tool_error", "the report names another run")
        match = MONTH.fullmatch(str(report.get("month")))
        if match is None:
            raise ToolError("tool_error", "the report has no month written YYYY-MM")
        try:
            files = {"md": render_markdown(report), "csv": render_csv(report)}
        except (KeyError, TypeError, ValueError) as exc:
            raise ToolError("tool_error", "the report data is not complete") from exc
        if unsafe := unsafe_report_text(files):
            raise ToolError("tool_error", f"the report text is not clean: {', '.join(unsafe)}")
        stem = self._pattern.format(year=match.group(1), month=match.group(2), run_id=run_id)
        self._folder.mkdir(parents=True, exist_ok=True)
        if self._folder.is_symlink():
            raise ToolError("tool_error", "the reports folder is a link")
        data: dict[str, Any] = {"month": report["month"]}
        for kind, text in files.items():
            name = f"{stem}.{kind}"
            if not FILE_NAME.fullmatch(name):
                raise ToolError("tool_error", "the file name is not a report name")
            raw = text.encode("utf-8")
            try:
                # REPORT-07: never over a file, whoever wrote it.
                fd = os.open(self._folder / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            except FileExistsError as exc:
                raise ToolError(
                    "tool_error", "a report file with this name already exists"
                ) from exc
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
            data[f"{kind}_path"] = f"{self._folder_name}/{name}"
            data[f"{kind}_sha256"] = _sha(raw)
        return ToolResult(summary=f"report for {report['month']} written as md and csv", data=data)

    def _file(self, value: Any) -> Path:
        if not isinstance(value, str):
            raise ToolError("tool_error", "the report path is not valid")
        folder, _, name = value.rpartition("/")
        if folder != self._folder_name or not FILE_NAME.fullmatch(name):
            raise ToolError("tool_error", "the path is not a report under outputs/reports/")
        path = self._folder / name
        if path.is_symlink():
            raise ToolError("tool_error", "the report file is a link")
        return path

    async def read_report(self, args: dict[str, Any]) -> ToolResult:
        md_path, csv_path = self._file(args.get("md_path")), self._file(args.get("csv_path"))
        if not (md_path.is_file() and csv_path.is_file()):
            return ToolResult(
                summary="a report file is missing", data={"matches": False, "problems": ["missing"]}
            )
        md_raw, csv_raw = md_path.read_bytes(), csv_path.read_bytes()
        problems: list[str] = []
        if _sha(md_raw) != args.get("md_sha256"):
            problems.append("the Markdown file differs from what was written")
        if _sha(csv_raw) != args.get("csv_sha256"):
            problems.append("the CSV file differs from what was written")
        csv_totals, csv_problems = read_back(csv_raw.decode("utf-8"))
        problems += csv_problems
        md_totals = totals_from_markdown(md_raw.decode("utf-8"))
        if any(md_totals.get(k) != v for k, v in csv_totals.items() if k in md_totals):
            problems.append("the Markdown summary differs from the CSV")
        data = {
            "matches": not problems,
            "problems": problems,
            "csv_totals": csv_totals,
            "md_totals": md_totals,
            "csv_leave_by_type": leave_types_from_csv(csv_raw.decode("utf-8")),
            "md_leave_by_type": leave_types_from_markdown(md_raw.decode("utf-8")),
        }
        summary = "the report files match" if not problems else f"{len(problems)} problems found"
        return ToolResult(summary=summary, data=data)
