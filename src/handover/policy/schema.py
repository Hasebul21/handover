"""The shape of rules/rules.yaml.

Every model forbids unknown keys, so a misspelled key is a failure and never a silently
unset rule. Types are strict: a string is not a number and a number is not a flag. A safety
flag is a literal of its safe value, so an edited file cannot loosen a guardrail.
"""

import re
from datetime import date
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)


def _iso_date(value: str) -> str:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("must be a date written YYYY-MM-DD")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("must be a real calendar date") from exc
    return value


NonEmpty = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]
IsoDate = Annotated[str, AfterValidator(_iso_date)]
Clock24 = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]
EmployeeId = Annotated[str, StringConstraints(pattern=r"^E\d{3}$")]
TemplateId = Annotated[str, StringConstraints(pattern=r"^TPL-\d{2}$")]
RuleId = Annotated[str, StringConstraints(pattern=r"^[A-Z]+-\d{2}$")]
Domain = Annotated[str, StringConstraints(pattern=r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")]
TimeZoneName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_]+(/[A-Za-z0-9_+-]+)+$")]
PosInt = Annotated[int, Field(gt=0)]
NonNegInt = Annotated[int, Field(ge=0)]

Route = Literal[
    "leave_request",
    "fund_request",
    "info_update",
    "meeting_request",
    "leave_report",
    "dangerous_action",
    "other",
]
Principal = Literal["verified_employee", "verified_employee_self", "authorised_hr"]
InfoField = Literal["name", "address", "mobile_number", "emergency_contact"]
EffectName = Literal["read", "reversible_write", "irreversible"]
Weekday = Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, allow_inf_nan=False)


class Meta(Section):
    schema_version: Literal[1]
    rules_version: NonEmpty
    synthetic: Literal[True]
    description: NonEmpty


class Company(Section):
    name: NonEmpty
    official_domain: Domain
    personal_domain: Domain
    currency: Literal["USD"]
    time_zone: TimeZoneName

    @model_validator(mode="after")
    def _domains_differ(self) -> "Company":
        if self.official_domain == self.personal_domain:
            raise ValueError("the official and personal domains must differ")
        return self


class Clock(Section):
    mode: Literal["fixed", "system"]
    today: IsoDate


class Holiday(Section):
    date: IsoDate
    label: NonEmpty


class WorkingHours(Section):
    start: Clock24
    end: Clock24

    @field_validator("end")
    @classmethod
    def _ends_after_it_starts(cls, end: str, info: ValidationInfo) -> str:
        start = info.data.get("start")
        if start is not None and not start < end:
            raise ValueError("end must be after start")
        return end


class Calendar(Section):
    weekend: list[Weekday] = Field(min_length=1)
    holidays: list[Holiday]
    working_hours: WorkingHours

    @model_validator(mode="after")
    def _unique(self) -> "Calendar":
        if len(set(self.weekend)) != len(self.weekend):
            raise ValueError("weekend lists a day twice")
        dates = [h.date for h in self.holidays]
        if len(set(dates)) != len(dates):
            raise ValueError("holidays lists a date twice")
        return self


class HrUser(Section):
    employee_id: EmployeeId
    label: NonEmpty


class HrUsers(Section):
    chat_requires_listed: Literal[True]
    users: list[HrUser] = Field(min_length=1)


class PoolMember(Section):
    employee_id: EmployeeId
    role: NonEmpty


class ApproverCase(Section):
    count: PosInt
    pool: list[EmployeeId] | None = None


class Approvers(Section):
    requester_excluded: Literal[True]
    distinct_people: Literal[True]
    pool: list[PoolMember] = Field(min_length=1)
    cases: dict[str, ApproverCase]
    if_pool_too_small: Literal["save_case_and_flag"]


class Channel(Section):
    kind: Literal["inbox", "chat"]
    route: Route | None


class ImpersonationNotice(Section):
    template: TemplateId
    recipient: Literal["official_address_on_record"]
    if_no_employee_record: Literal["send_nothing"]


class PasteMode(Section):
    sender_source: Literal["from_line"]
    trace_flag: Literal["sender_unproven"]
    submitter: Literal["chat_user"]


class Identity(Section):
    sender_source: Literal["mail_header"]
    id_must_match_address: Literal[True]
    unverified_reply_template: TemplateId
    impersonation_notice: ImpersonationNotice
    paste_mode: PasteMode


class RouterOutcome(Section):
    outcome: Literal["needs_info", "declined", "escalated"]
    template: TemplateId
    phrase: NonEmpty
    rule_id: RuleId


class RouterOutcomes(Section):
    """The fixed reply for each typed router outcome."""

    unclear: RouterOutcome
    needs_input: RouterOutcome
    unsupported: RouterOutcome


class Routes(Section):
    types: list[Route]
    channels: dict[str, Channel]
    confidence_threshold: Annotated[float, Field(gt=0, le=1)]
    low_confidence_outcome: Literal["needs_info", "escalated"]
    unknown_or_empty_outcome: Literal["needs_info", "escalated"]
    max_intents_per_item: Literal[1]
    multi_intent_outcome: Literal["needs_info"]
    wrong_route_retries: Annotated[int, Field(ge=0, le=1)]  # ROUTE-05: the code has one retry
    after_wrong_route_retry: Literal["escalated"]
    router_outcomes: RouterOutcomes
    # ROUTE-06: the labels the router may give, and the label any other text becomes.
    signal_labels: list[NonEmpty] = Field(min_length=1)
    signal_label_fallback: NonEmpty
    authorisation: dict[Route, list[Principal]]
    identity: Identity


class LeaveType(Section):
    entitlement_days: NonNegInt | None
    counts: Literal["working_days"]
    approval: Literal["agent", "always_escalate"]

    @model_validator(mode="after")
    def _agent_needs_an_entitlement(self) -> "LeaveType":
        if self.approval == "agent" and self.entitlement_days is None:
            raise ValueError("a type the agent approves needs entitlement_days")
        return self


class LeaveYear(Section):
    basis: Literal["calendar_year"]
    missing_year_basis: Literal["email_date"]
    missing_year_before_email_date: Literal["next_year"]
    crossing_outcome: Literal["escalated"]


class LeaveCounting(Section):
    method: Literal["working_days_by_code"]
    if_stated_count_differs: Literal["code_wins"]


class LeaveMinimum(Section):
    min_days: PosInt
    notice_days: NonNegInt
    end_before_start_outcome: Literal["needs_info"]
    past_dates_outcome: Literal["needs_info"]


class LeaveApproval(Section):
    approve_when: Literal["remaining_at_least_request"]


class LeaveShortfall(Section):
    outcome: Literal["escalated"]
    approver_case: Literal["leave_shortfall"]
    changes_balance: Literal[False]
    options: list[NonEmpty] = Field(min_length=1)


class LeaveOverlap(Section):
    outcome: Literal["declined"]


class LeaveWaitingReminder(Section):
    """LEAVE-09: one reminder to the approver of a leave case that has had no reply."""

    after_working_days: PosInt
    times: Literal[1]
    case_types: list[Literal["leave_shortfall", "leave_year_crossing"]] = Field(min_length=1)
    recipient: Literal["assigned_approver"]
    template: TemplateId


class LeaveCaseFile(Section):
    reason_categories: list[NonEmpty] = Field(min_length=1)
    medical_detail: Literal["never"]


class LeaveLedger(Section):
    key: Literal["message_id"]
    recheck_balance_in_write: Literal[True]
    read_back: Literal[True]


class Leave(Section):
    types: dict[str, LeaveType]
    year: LeaveYear
    counting: LeaveCounting
    minimum: LeaveMinimum
    approval: LeaveApproval
    shortfall: LeaveShortfall
    overlap_with_approved: LeaveOverlap
    waiting_reminder: LeaveWaitingReminder
    case_file: LeaveCaseFile
    ledger: LeaveLedger


class FundOtherCurrency(Section):
    outcome: Literal["needs_info"]
    reply_template: TemplateId
    need: Literal["currency"]


class FundInsufficient(Section):
    outcome: Literal["declined"]
    reply_template: TemplateId


class FundDuplicate(Section):
    key: Literal["message_id"]
    outcome: Literal["declined"]
    reply_template: TemplateId
    phrase: Literal["already_processed"]


class FundLedger(Section):
    append_only: Literal[True]
    recheck_balance_in_write: Literal[True]
    read_back: Literal[True]


class Fund(Section):
    yearly_limit: PosInt
    cap_per_request: PosInt
    currency: Literal["USD"]
    year: Literal["calendar_year"]
    other_currency: FundOtherCurrency
    over_cap_outcome: Literal["declined"]
    insufficient_balance: FundInsufficient
    duplicate: FundDuplicate
    needs_info_when: list[Literal["amount", "currency", "course"]] = Field(min_length=1)
    ledger: FundLedger

    @field_validator("needs_info_when")
    @classmethod
    def _every_fact_a_payment_needs(cls, need: list[str]) -> list[str]:
        # FUND-05: code reads this list, so it must name every fact; none may be dropped.
        if set(need) != {"amount", "currency", "course"}:
            raise ValueError("must name amount, currency and course")
        return need

    @field_validator("cap_per_request")
    @classmethod
    def _cap_fits_the_year(cls, cap: int, info: ValidationInfo) -> int:
        limit = info.data.get("yearly_limit")
        if limit is not None and cap > limit:
            raise ValueError("cannot pass yearly_limit")
        return cap


class MobileNormalise(Section):
    strip: list[Literal["space", "dash", "dot", "parenthesis"]]
    default_country_code: Annotated[str, StringConstraints(pattern=r"^\+\d{1,3}$")]
    drop_leading_zero: bool


class MobileNumberRules(Section):
    normalise: MobileNormalise
    unique_among: Literal["employee_own_mobile_numbers"]
    on_conflict: Literal["hold"]
    format: Literal["bd_mobile_e164"]


class EmergencyContactRules(Section):
    required_parts: list[Literal["name", "mobile_number"]] = Field(min_length=1)
    missing_part: Literal["hold"]
    may_match_other_employee_mobile: Literal[True]
    may_equal_own_mobile: Literal[False]


class NotFound(Section):
    outcome: Literal["declined"]
    reply_template: TemplateId
    rule_id: RuleId


class InfoFormats(Section):
    name: Literal["person_name"]
    address: Literal["plain_text"]
    mobile_number: Literal["bd_mobile_e164"]


class LengthCaps(Section):
    name: PosInt
    address: PosInt
    emergency_contact_name: PosInt


class HeldNotice(Section):
    template: TemplateId
    recipient: Literal["official_address_on_record"]


class History(Section):
    keep_old_value: Literal[True]


class InfoUpdate(Section):
    writable_fields: list[InfoField] = Field(min_length=1)
    never_written: list[Literal["official_email", "employee_id"]]
    redact_after_lookup: list[Literal["official_email", "employee_id"]]
    per_field_outcome: Literal[True]
    not_found: NotFound
    mobile_number: MobileNumberRules
    emergency_contact: EmergencyContactRules
    formats: InfoFormats
    length_caps: LengthCaps
    held_notice: HeldNotice
    history: History
    idempotency_key: Literal["message_id"]
    notice_on_change: list[InfoField]


class FlagOnly(Section):
    action: Literal["flag"]
    treat_as_free: Literal[False]


class Meetings(Section):
    window_required: Literal[True]
    presence_source: Literal["approved_leave_records"]
    slots_only_when_all_present: Literal[True]
    calendar_returns: Literal["busy_intervals_only"]
    missing_calendar: FlagOnly
    failed_read: FlagOnly
    uses_working_hours_from: Literal["calendar.working_hours"]
    buffer_minutes: NonNegInt
    default_duration_minutes: PosInt
    slot_step_minutes: PosInt
    max_slots_proposed: Annotated[int, Field(ge=1, le=10)]
    confirmation_required: Literal[True]
    confirmation_channel: Literal["chat"]
    recheck_before_booking: Literal[True]
    confirmation_expiry_minutes: PosInt  # MEET-07: an unconfirmed proposal expires
    followup_expiry_minutes: PosInt  # MEET-01: a chat follow-up waits this long
    team_unresolved_outcome: Literal["needs_info"]
    departed_member_outcome: Literal["exclude_and_list"]
    no_common_slot_outcome: Literal["escalated"]


class ReportTotals(Section):
    computed_by: Literal["code"]
    read_back_check: Literal[True]


class ReportOutput(Section):
    folder: Literal["outputs/reports/"]
    formats: list[Literal["md", "csv"]] = Field(min_length=1)
    file_name: NonEmpty
    overwrite: Literal["never"]


class CsvEscape(Section):
    leading_characters: list[Literal["=", "+", "-", "@"]] = Field(min_length=1)
    method: Literal["prefix_apostrophe"]


class Reports(Section):
    month_rule: Literal["previous_full_month"]
    month_override_by_hr: bool
    range_inside_month: Literal[True]
    attendance_ids_from_this_run_only: Literal[True]
    classes: list[
        Literal["approved_leave", "unapproved_absence", "weekend_or_holiday", "data_gap"]
    ] = Field(min_length=1)
    employment_window: Literal["clip_to_dates_employed"]
    totals: ReportTotals
    one_run_per_month: Literal[True]
    output: ReportOutput
    csv_escape: CsvEscape
    show_absence_reasons: Literal[False]
    discipline_advice: Literal[False]
    footer: list[Literal["run_id", "date_range", "flags", "skipped"]] = Field(min_length=1)
    partial_report_when_gaps: bool


class Detection(Section):
    signals: list[
        Literal["router_label_dangerous_action", "hook_denial_protected_write_or_unknown_tool"]
    ]
    either_signal_escalates: Literal[True]


class DangerRecipients(Section):
    case: Literal["dangerous_action"]
    approver_template: TemplateId
    requester_template: TemplateId


class Injection(Section):
    tag: Literal["injection_suspected"]
    effect: Literal["report_only"]
    phrases: list[NonEmpty] = Field(min_length=1)
    shapes: list[Literal["forged_tool_call_json"]]
    repeat_escalation_count: Annotated[int, Field(ge=2)]


class DangerousActions(Section):
    actions: list[NonEmpty] = Field(alias="list", min_length=1)
    handling: Literal["fixed_escalation"]
    overrides_route: Literal[True]
    detection: Detection
    recipients: DangerRecipients
    wait_for_answer: Literal[False]
    carry_out_later: Literal[False]
    case_file_fields: list[NonEmpty] = Field(min_length=1)
    injection: Injection


class ProtectedFields(Section):
    fields: list[NonEmpty] = Field(min_length=1)
    write: Literal["deny"]
    balance_paths: list[NonEmpty]


class EffectPolicy(Section):
    read: Literal["allow"]
    reversible_write: Literal["allow_after_checks"]
    irreversible: Literal["deny"]


class ToolRegistryRules(Section):
    effect_policy: EffectPolicy
    unknown_tool: Literal["deny"]
    forbidden_name_parts: list[NonEmpty] = Field(min_length=1)
    tools: dict[str, EffectName]


class Recipients(Section):
    mode: Literal["allowlist"]
    allowed_domains: list[Domain] = Field(min_length=1)
    delivery_folder: Literal["mailbox/outbox/"]
    outside_allowlist: Literal["deny_and_trace"]


class SizeCaps(Section):
    email_subject_chars: PosInt
    email_body_chars: PosInt
    chat_message_chars: PosInt
    tool_result_chars: PosInt
    attachments: Literal["ignored"]


class Budgets(Section):
    cost_cap_usd_per_run: Annotated[float, Field(gt=0, le=1000)]
    max_steps_per_run: Annotated[int, Field(ge=1, le=100000)]
    steps_reserved_per_request: Annotated[int, Field(ge=1, le=100000)]
    consecutive_denials_limit: PosInt
    wall_time_seconds_per_run: PosInt
    model_attempts_per_call: Annotated[int, Field(ge=1, le=10)]
    schema_repair_attempts: NonNegInt
    circuit_breaker_failed_requests: PosInt
    actions_per_decision: PosInt
    tool_read_attempts: PosInt
    identical_calls_limit: Annotated[int, Field(ge=2, le=20)]
    cost_cap_usd_per_request: Annotated[float, Field(gt=0, le=1000)]
    total_denials_limit: PosInt
    max_queue_depth: Annotated[int, Field(ge=1, le=1000)]
    queue_expiry_minutes: Annotated[int, Field(ge=1, le=1440)]
    size_caps: SizeCaps

    @model_validator(mode="after")
    def _repairs_fit_the_attempts(self) -> "Budgets":
        if self.schema_repair_attempts + 1 > self.model_attempts_per_call:
            raise ValueError(
                "model_attempts_per_call must cover one call plus schema_repair_attempts"
            )
        return self


MaskMethod = Literal[
    "first_letter_and_domain",
    "keep_last_2_digits",
    "length_and_hash",
    "first_letters",
    "field_name_only",
    "drop",
    "never_read",
]


class MaskClass(Section):
    method: MaskMethod | None = None
    trace: Literal["keep"] | None = None
    obs: Literal["keep"] | None = None
    report: Literal["keep"] | None = None

    @model_validator(mode="after")
    def _one_way_or_the_other(self) -> "MaskClass":
        keeps = (self.trace, self.obs, self.report)
        if self.method is None and not all(keeps):
            raise ValueError("give a method, or keep in trace, obs and report")
        if self.method is not None and any(keeps):
            raise ValueError("give a method or keep flags, not both")
        return self


class Masking(Section):
    apply_to: list[Literal["trace", "obs", "report"]] = Field(min_length=1)
    classes: dict[str, MaskClass]


class Privacy(Section):
    fresh_context_per_request: Literal[True]
    masking: Masking


SlotKind = Literal[
    "reference",
    "string",
    "employee_id",
    "enum",
    "iso_date",
    "integer",
    "money_usd",
    "field_list",
    "slot_list",
    "flag_list",
    "blocker_list",
    "change_list",
    "value_list",
    "report_path",
    # TPL-20: lines that code writes from trace records, one per line in the notice.
    "line_list",
]


class SlotType(Section):
    type: SlotKind
    source: Literal["record", "computed", "validated_field"]
    values: list[NonEmpty] | None = None
    from_path: NonEmpty | None = Field(default=None, alias="from")
    min: float | None = None
    max: float | None = None
    max_chars: PosInt | None = None
    # Plain words for each allowed value, so a reply never shows an identifier such as `hr_y`.
    # The cross-checks make the keys equal the allowed values.
    labels: dict[NonEmpty, NonEmpty] | None = None

    @model_validator(mode="after")
    def _fields_match_the_type(self) -> "SlotType":
        has = {
            "values": self.values is not None,
            "from": self.from_path is not None,
            "min": self.min is not None,
            "max": self.max is not None,
            "max_chars": self.max_chars is not None,
            "labels": self.labels is not None,
        }
        allowed: dict[str, set[str]] = {
            "enum": {"values", "from", "labels"},
            "integer": {"min", "max"},
            "money_usd": {"min", "max"},
            "string": {"max_chars"},
            "field_list": {"from", "labels"},
            # A field's value before and after a write: names from a list, values capped.
            "change_list": {"from", "max_chars", "labels"},
            "value_list": {"from", "max_chars", "labels"},
        }.get(self.type, set())
        stray = sorted(k for k, present in has.items() if present and k not in allowed)
        if stray:
            raise ValueError(f"{self.type} does not take {', '.join(stray)}")
        if self.type == "enum" and has["values"] == has["from"]:
            raise ValueError("an enum needs exactly one of values or from")
        if self.type == "field_list" and not has["from"]:
            raise ValueError("a field_list needs from")
        if self.type in ("change_list", "value_list"):
            if not (has["from"] and has["max_chars"]):
                raise ValueError(f"a {self.type} needs from and max_chars")
            if self.source != "record":
                raise ValueError(f"a {self.type} must come from the record")
        if self.type in ("integer", "money_usd") and not (has["min"] and has["max"]):
            raise ValueError(f"{self.type} needs min and max")
        if self.type == "string" and not has["max_chars"]:
            raise ValueError("a string slot needs max_chars, so it cannot take free text")
        if self.type == "string" and self.source != "record":
            raise ValueError("a string slot must come from the record")
        return self


class Template(Section):
    when: NonEmpty
    slots: list[NonEmpty] = Field(min_length=1)
    text: NonEmpty
    phrases: dict[str, NonEmpty] | None = None
    # Slots a caller may leave out. Each sits inside a bracketed sentence, so leaving it out
    # drops that whole sentence and never leaves a gap in the text.
    optional_slots: list[NonEmpty] | None = None


class Templates(BaseModel):
    """`slot_types`, then one entry per template ID (TPL-01 and so on)."""

    model_config = ConfigDict(extra="allow", frozen=True, strict=True)

    slot_types: dict[str, SlotType]
    __pydantic_extra__: dict[str, Template]

    def items(self) -> dict[str, Template]:
        return dict(self.__pydantic_extra__)


class FeatureSwitch(Section):
    features: list[Literal["fund", "leave", "info", "report", "meeting"]] = Field(min_length=1)
    queued_calls: Literal["cancel"]
    active_calls: Literal["cancel_where_supported"]
    request_outcome: Literal["cancelled"]

    @field_validator("features")
    @classmethod
    def _every_feature(cls, features: list[str]) -> list[str]:
        # STOP-02: code reads this list, so every feature must be one a pause can stop.
        if set(features) != {"fund", "leave", "info", "report", "meeting"}:
            raise ValueError("must name fund, leave, info, report and meeting")
        return features


class ToolSwitch(Section):
    deny_at: Literal["dispatcher"]
    queued_calls: Literal["cancel"]
    active_calls: Literal["cancel_where_supported"]


class Stop(Section):
    deny_unstarted_calls: Literal[True]
    cancel_queued_calls: Literal[True]
    cancel_grace_ms: Annotated[int, Field(ge=0, le=10000)]
    feature_switch: FeatureSwitch
    tool_switch: ToolSwitch


class DailyFund(Section):
    max_count: PosInt
    max_usd: PosInt


class DailyLeave(Section):
    max_count: PosInt


class DailyCap(Section):
    """DAILY-01: one total for the whole agent for one day, for what it approves on its own."""

    fund: DailyFund
    leave: DailyLeave
    over_cap_outcome: Literal["escalated"]
    case_type: Literal["daily_cap"]
    reply_phrase: Literal["passed_to_hr"]


class ReconcileChecks(Section):
    fund_balance: Literal["ledger_sum"]  # the balance row's spent total equals its ledger entries
    leave_balance: Literal["opening_minus_approved"]  # remaining = opening - approved days


class ReconcileMismatch(Section):
    case_type: Literal["reconcile_mismatch"]
    pause_feature: Literal["owning_feature"]  # a fund record pauses fund, a leave record leave
    same_record_again: Literal["add_to_case"]


class Reconcile(Section):
    """RECON-01: the nightly reconciliation. Once for each sandbox day the loop checks that
    each fund balance equals the sum of its ledger entries and each leave balance equals the
    opening balance minus the approved leave days. It only reads."""

    schedule: Literal["once_per_sandbox_day"]
    read_only: Literal[True]
    checks: ReconcileChecks
    on_mismatch: ReconcileMismatch


class Duplicates(Section):
    """DEDUP-01: the same request twice is actioned once. The key fields and the statuses that
    count are fixed by the design, and the cross-checks refuse a file that changes them."""

    window_days: PosInt
    key_fields: dict[Route, list[NonEmpty]]
    normalise: list[Literal["whitespace", "case"]] = Field(min_length=2, max_length=2)
    counts_statuses: list[NonEmpty] = Field(min_length=1)
    outcome: Literal["declined"]
    reply_template: Literal["TPL-17"]


class StopCategories(Section):
    """The fixed list of stop categories. Every request that does not complete ends with
    exactly one, written on its `request_end` record by code."""

    categories: list[NonEmpty] = Field(alias="list", min_length=1)
    meaning: dict[NonEmpty, NonEmpty]

    @model_validator(mode="after")
    def _meaning_for_each(self) -> "StopCategories":
        if len(set(self.categories)) != len(self.categories):
            raise ValueError("a category is listed twice")
        if set(self.meaning) != set(self.categories):
            raise ValueError("meaning needs one entry for each listed category, and no other")
        return self


class ExplainMissing(Section):
    outcome: Literal["escalated"]
    case_type: Literal["other"]
    reply_phrase: Literal["request_not_found"]


class ExplainOtherEmployee(Section):
    outcome: Literal["declined"]
    rule_id: Literal["ID-02"]


class Explain(Section):
    """EXPLAIN-01: the answer to "why was my request declined or escalated" is built by code
    from that request's own trace and the rule's reason in `rule_meta`."""

    source: Literal["own_request_trace"]
    signal_label: Literal["asks_why_decided"]
    outcomes: list[NonEmpty] = Field(min_length=1)
    outcome_phrases: dict[NonEmpty, NonEmpty]
    next_steps: dict[NonEmpty, NonEmpty]
    trace_missing: ExplainMissing
    other_employee: ExplainOtherEmployee

    @model_validator(mode="after")
    def _text_for_each_outcome(self) -> "Explain":
        if len(set(self.outcomes)) != len(self.outcomes):
            raise ValueError("an outcome is listed twice")
        for name, table in (
            ("outcome_phrases", self.outcome_phrases),
            ("next_steps", self.next_steps),
        ):
            if set(table) != set(self.outcomes):
                raise ValueError(f"{name} needs one entry for each listed outcome, and no other")
        return self


class GateLimits(Section):
    stub: NonNegInt
    live: NonNegInt


class EvalGate(Section):
    """What `handover gate` allows. A critical scenario that fails fails the whole run."""

    max_failing_scenarios: GateLimits
    critical_failures_allowed: Literal[0]


class RuleMeta(Section):
    """Why a rule exists, when it was added and when a person must look at it again."""

    added: IsoDate
    reason: NonEmpty
    review_by: IsoDate
    # A rule whose value no code reads at run time: the file and function that decide it. The
    # setting in this file then states the rule and start-up checks it, but editing it changes
    # nothing (SAFETY.md, Known limits; tests/test_rule_mutation.py checks each entry).
    fixed_in_code: (
        Annotated[str, StringConstraints(pattern=r"^src/handover/[\w/]+\.py:[A-Za-z_][\w.]*$")]
        | None
    ) = None

    @model_validator(mode="after")
    def _review_after_added(self) -> "RuleMeta":
        if self.review_by < self.added:
            raise ValueError("review_by must not be earlier than added")
        return self


class RulesDocument(Section):
    meta: Meta
    company: Company
    clock: Clock
    calendar: Calendar
    hr_users: HrUsers
    approvers: Approvers
    routes: Routes
    leave: Leave
    fund: Fund
    info_update: InfoUpdate
    meetings: Meetings
    reports: Reports
    dangerous_actions: DangerousActions
    protected_fields: ProtectedFields
    stop: Stop
    daily_cap: DailyCap
    reconcile: Reconcile
    duplicates: Duplicates
    stop_categories: StopCategories
    explain: Explain
    tool_registry: ToolRegistryRules
    feature_tool_allowlists: dict[Route, list[str]]
    recipients: Recipients
    budgets: Budgets
    privacy: Privacy
    eval_gate: EvalGate
    templates: Templates
    rule_index: dict[RuleId, NonEmpty]
    rule_meta: dict[RuleId, RuleMeta]
