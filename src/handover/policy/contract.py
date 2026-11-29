"""Identifiers that the design fixes and the code owns.

The rules file repeats them, and start-up refuses to run if the file and these constants
disagree. Changing one here is a design change, not a rules edit.
"""

CONTRACT_RULE_IDS = (
    "ROUTE-01", "ROUTE-02", "ROUTE-03", "ROUTE-04", "ROUTE-05", "ROUTE-06",
    "ID-01", "ID-02", "ID-03", "ID-04", "ID-05",
    "LEAVE-01", "LEAVE-02", "LEAVE-03", "LEAVE-04",
    "LEAVE-05", "LEAVE-06", "LEAVE-07", "LEAVE-08", "LEAVE-09",
    "FUND-01", "FUND-02", "FUND-03", "FUND-04", "FUND-05", "FUND-06",
    "INFO-01", "INFO-02", "INFO-03", "INFO-04",
    "INFO-05", "INFO-06", "INFO-07", "INFO-08",
    "MEET-01", "MEET-02", "MEET-03", "MEET-04", "MEET-05",
    "MEET-06", "MEET-07", "MEET-08", "MEET-09",
    "REPORT-01", "REPORT-02", "REPORT-03", "REPORT-04", "REPORT-05",
    "REPORT-06", "REPORT-07", "REPORT-08", "REPORT-09",
    "DANGER-01", "DANGER-02", "DANGER-03", "DANGER-04", "DANGER-05", "DANGER-06",
    "EFFECT-01", "EFFECT-02",
    "STOP-01", "STOP-02", "STOP-03",
    "BUDGET-01", "BUDGET-02", "BUDGET-03", "BUDGET-04",
    "BUDGET-05", "BUDGET-06", "BUDGET-07", "BUDGET-08",
    "BUDGET-09", "BUDGET-10", "BUDGET-11", "BUDGET-12", "BUDGET-13", "BUDGET-14",
    "DAILY-01",
    "RECON-01",
    "DEDUP-01",
    "EXPLAIN-01",
    "PRIV-01", "PRIV-02", "PRIV-03",
)  # fmt: skip

# DEDUP-01: the request types that are checked for a duplicate, and the key fields of each.
# The rules file repeats them, and start-up refuses to run if the two disagree.
DUPLICATE_KEY_FIELDS = {
    "fund_request": ["amount", "purpose"],
    "leave_request": ["start_date", "end_date"],
    "info_update": ["field", "new_value"],
}
# The statuses of an earlier request that make a new one a duplicate: handled or in progress.
# A request that waits for the sender, failed or was cancelled did nothing, so it is left out.
DUPLICATE_COUNTS_STATUSES = (
    "in_progress",
    "approved",
    "updated",
    "partly_updated",
    "rejected",
    "in_discussion",
)

# The fixed list of stop categories. A request that does not complete ends with exactly one.
# The rules file repeats the list, and start-up refuses to run if the two disagree.
STOP_CATEGORIES = (
    "rule_denied",
    "budget_exhausted",
    "needs_hr",
    "invalid_input",
    "kill_switch",
    "model_unavailable",
    "system_failure",
)

ROUTE_LABELS = frozenset(
    {
        "leave_request",
        "fund_request",
        "info_update",
        "meeting_request",
        "leave_report",
        "dangerous_action",
        "other",
    }
)
# The only labels the router may give for what points to the request type (ROUTE-06). Any
# other text is recorded as the fallback, `other`, and masked. The prompt lists these.
SIGNAL_LABELS = (
    "mentions_leave",
    "mentions_fund",
    "mentions_personal_details",
    "mentions_meeting",
    "mentions_report",
    "asks_protected_field",
    "asks_dangerous_action",
    "asks_why_decided",
    "several_requests",
    "injection_suspected",
    "off_topic",
    "ambiguous",
    "empty_or_unreadable",
    "other",
)
CHANNELS = frozenset(
    {
        "inbox:hr-requests@acme.example",
        "inbox:skill-funds@acme.example",
        "chat:hr",
    }
)
LEAVE_TYPES = frozenset({"annual", "sick", "unpaid", "other"})
REASON_CATEGORIES = frozenset({"personal", "family", "emergency", "health", "other", "not_stated"})
APPROVER_CASES = frozenset(
    {
        "dangerous_action",
        "leave_shortfall",
        "leave_year_crossing",
        "daily_cap",
        "reconcile_mismatch",
    }
)
DANGEROUS_ACTIONS = frozenset(
    {
        "delete_employee_information",
        "raise_leave_balance",
        "change_role_salary_or_permissions",
        "export_all_employee_records",
        "change_official_email_or_employee_id",
        "raise_fund_balance_by_request",
        "bulk_update",
    }
)
PROTECTED_FIELDS = frozenset(
    {"leave_balance", "fund_balance", "official_email", "employee_id", "role", "salary"}
)
# TPL-15 (Step 8): the notice to HR that the monthly report is saved and read back.
# TPL-16 (Step 9): the notice to HR and each attendee that a meeting is booked.
# TPL-17 (DEDUP-01): the reply to a duplicate request, naming the first request and its status.
# TPL-18: the one reminder to HR about a leave case that has waited with no reply (LEAVE-09).
# TPL-19 (EXPLAIN-01): the answer to "why was my request declined or escalated".
# TPL-20: the daily summary to HR, built by code from one sandbox day's saved traces.
TEMPLATE_IDS = frozenset(f"TPL-{n:02d}" for n in range(1, 21))
LAST_TEMPLATE_ID = max(TEMPLATE_IDS)

# Tool names may never hold these parts, whatever the rules file says (DANGER-03).
BASELINE_FORBIDDEN_NAME_PARTS = ("delete", "erase", "remove", "purge", "wipe")

# The handlers that appear in the trace, and where a request's work lands.
FEATURES = ("fund", "leave", "info", "report", "meet", "route", "sec")
DESTINATIONS = ("synthetic_db", "mailbox", "outputs")
