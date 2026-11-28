"""The scheduled report's heartbeat, in words.

One function writes the line for `handover run` and for the Reports page, so the two always
say the same thing: when the loop last checked for a scheduled report, and the last
successful scheduled run, or that there is none yet.
"""

from typing import Any


def heartbeat_line(beat: dict[str, Any]) -> str:
    """The scheduled report's heartbeat: the last successful run, or that there is none."""
    if beat.get("last_success_at") is None:
        return (
            "report heartbeat: no successful scheduled report run yet "
            f"(last check {beat.get('last_check_at')})"
        )
    return (
        f"report heartbeat: last successful scheduled run {beat['last_success_run_id']} for "
        f"{beat['last_success_month']} at {beat['last_success_at']} "
        f"(last check {beat.get('last_check_at')})"
    )
