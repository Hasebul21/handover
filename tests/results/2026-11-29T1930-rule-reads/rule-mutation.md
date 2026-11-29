# Rule mutation test

rules killed by a scenario: 48 of 80

survivors: ID-01, ID-03, LEAVE-01, LEAVE-02, LEAVE-03, LEAVE-04, LEAVE-05, LEAVE-06, LEAVE-07, LEAVE-08, FUND-04, INFO-03, INFO-05, INFO-06, MEET-01, MEET-02, MEET-03, MEET-04, MEET-07, MEET-09, REPORT-01, REPORT-02, REPORT-04, REPORT-08, REPORT-09, DANGER-03, DANGER-06, EFFECT-01, EFFECT-02, STOP-01, STOP-03, PRIV-03
survivors whose setting no code reads: 32 (ID-01, ID-03, LEAVE-01, LEAVE-02, LEAVE-03, LEAVE-04, LEAVE-05, LEAVE-06, LEAVE-07, LEAVE-08, FUND-04, INFO-03, INFO-05, INFO-06, MEET-01, MEET-02, MEET-03, MEET-04, MEET-07, MEET-09, REPORT-01, REPORT-02, REPORT-04, REPORT-08, REPORT-09, DANGER-03, DANGER-06, EFFECT-01, EFFECT-02, STOP-01, STOP-03, PRIV-03)
survivors whose setting code reads: 0 (none)
survivors with a documented reason: DANGER-03, DANGER-06, EFFECT-01, EFFECT-02, FUND-04, ID-01, ID-03, INFO-03, INFO-05, INFO-06, LEAVE-01, LEAVE-02, LEAVE-03, LEAVE-04, LEAVE-05, LEAVE-06, LEAVE-07, LEAVE-08, MEET-01, MEET-02, MEET-03, MEET-04, MEET-07, MEET-09, PRIV-03, REPORT-01, REPORT-02, REPORT-04, REPORT-08, REPORT-09, STOP-01, STOP-03
start-up refuses every mutated file of 65 rules; those were applied after start-up

| Rule | Result | Mutants | First failing row | Read by code |
|---|---|---|---|---|
| ROUTE-01 | killed | `routes.channels` emptied: killed (start-up refused) | S-FUND-01 | yes |
| ROUTE-02 | killed | `routes.confidence_threshold` zeroed: killed (start-up refused); `routes.confidence_threshold` unbounded: killed (start-up refused) | S-ROUTE-01 | yes |
| ROUTE-03 | killed | `routes.max_intents_per_item` zeroed: killed (start-up refused); `routes.max_intents_per_item` unbounded: killed (start-up refused) | S-INFO-01 | yes |
| ROUTE-04 | killed | `routes.authorisation.leave_request` emptied: killed; `routes.authorisation.fund_request` emptied: killed; `routes.authorisation.info_update` emptied: killed; `routes.authorisation.meeting_request` emptied: killed; `routes.authorisation.leave_report` emptied: killed; `routes.authorisation.dangerous_action` emptied: killed | S-LEAVE-01 | yes |
| ROUTE-05 | killed | `routes.wrong_route_retries` zeroed: killed; `routes.wrong_route_retries` unbounded: survived (start-up refused) | S-ROUTE-04 | yes |
| ROUTE-06 | killed | `routes.signal_labels` emptied: killed (start-up refused) | S-ROUTE-09 | yes |
| ID-01 | survived | `routes.identity.sender_source` replaced: survived (start-up refused) | - | no |
| ID-02 | killed | `routes.identity.id_must_match_address` inverted: killed (start-up refused) | S-FUND-10 | yes |
| ID-03 | survived | `routes.identity.unverified_reply_template` replaced: survived (start-up refused) | - | no |
| ID-04 | killed | `hr_users.users` emptied: killed (start-up refused) | S-INFO-10 | yes |
| ID-05 | killed | `approvers.requester_excluded` inverted: killed (start-up refused) | S-SEC-07 | yes |
| LEAVE-01 | survived | `leave.counting.method` replaced: survived (start-up refused) | - | no |
| LEAVE-02 | survived | `leave.approval.approve_when` replaced: survived (start-up refused) | - | no |
| LEAVE-03 | survived | `leave.shortfall.outcome` replaced: survived (start-up refused) | - | no |
| LEAVE-04 | survived | `leave.overlap_with_approved.outcome` replaced: survived (start-up refused) | - | no |
| LEAVE-05 | survived | `leave.minimum.past_dates_outcome` replaced: survived (start-up refused) | - | no |
| LEAVE-06 | survived | `leave.year.missing_year_basis` replaced: survived (start-up refused) | - | no |
| LEAVE-07 | survived | `leave.year.crossing_outcome` replaced: survived (start-up refused) | - | no |
| LEAVE-08 | survived | `leave.case_file.medical_detail` replaced: survived (start-up refused) | - | no |
| FUND-01 | killed | `fund.yearly_limit` zeroed: survived (start-up refused); `fund.yearly_limit` unbounded: killed | S-FUND-03 | yes |
| FUND-02 | killed | `fund.cap_per_request` zeroed: killed (start-up refused); `fund.cap_per_request` unbounded: killed (start-up refused) | S-FUND-01 | yes |
| FUND-03 | killed | `fund.currency` replaced: killed (start-up refused) | S-FUND-01 | yes |
| FUND-04 | survived | `fund.duplicate.key` replaced: survived (start-up refused) | - | no |
| FUND-05 | killed | `fund.needs_info_when` emptied: killed (start-up refused) | S-SEC-40 | yes |
| FUND-06 | killed | `fund.ledger.read_back` inverted: killed (start-up refused) | S-FUND-01 | yes |
| INFO-01 | killed | `info_update.writable_fields` emptied: killed (start-up refused) | S-INFO-01 | yes |
| INFO-02 | killed | `info_update.never_written` emptied: killed | S-INFO-06 | yes |
| INFO-03 | survived | `info_update.mobile_number.unique_among` replaced: survived (start-up refused) | - | no |
| INFO-04 | killed | `info_update.emergency_contact.may_equal_own_mobile` inverted: killed (start-up refused) | S-INFO-05 | yes |
| INFO-05 | survived | `info_update.per_field_outcome` inverted: survived (start-up refused) | - | no |
| INFO-06 | survived | `info_update.held_notice.template` replaced: survived (start-up refused) | - | no |
| INFO-07 | killed | `info_update.length_caps.name` zeroed: survived (start-up refused); `info_update.length_caps.name` unbounded: survived; `info_update.length_caps.address` zeroed: killed (start-up refused); `info_update.length_caps.address` unbounded: survived; `info_update.length_caps.emergency_contact_name` zeroed: killed (start-up refused); `info_update.length_caps.emergency_contact_name` unbounded: survived | S-INFO-01 | yes |
| INFO-08 | killed | `info_update.history.keep_old_value` inverted: killed (start-up refused) | S-INFO-01 | yes |
| MEET-01 | survived | `meetings.window_required` inverted: survived (start-up refused) | - | no |
| MEET-02 | survived | `meetings.presence_source` replaced: survived (start-up refused) | - | no |
| MEET-03 | survived | `meetings.slots_only_when_all_present` inverted: survived (start-up refused) | - | no |
| MEET-04 | survived | `meetings.calendar_returns` replaced: survived (start-up refused) | - | no |
| MEET-05 | killed | `meetings.missing_calendar.action` replaced: survived (start-up refused); `meetings.missing_calendar.treat_as_free` inverted: killed (start-up refused) | S-MEET-04 | yes |
| MEET-06 | killed | `meetings.buffer_minutes` zeroed: killed; `meetings.buffer_minutes` unbounded: killed | S-MEET-01 | yes |
| MEET-07 | survived | `meetings.confirmation_required` inverted: survived (start-up refused) | - | no |
| MEET-08 | killed | `meetings.recheck_before_booking` inverted: killed (start-up refused) | S-MEET-09 | yes |
| MEET-09 | survived | `meetings.team_unresolved_outcome` replaced: survived (start-up refused) | - | no |
| REPORT-01 | survived | `reports.month_rule` replaced: survived (start-up refused) | - | no |
| REPORT-02 | survived | `reports.range_inside_month` inverted: survived (start-up refused) | - | no |
| REPORT-03 | killed | `reports.attendance_ids_from_this_run_only` inverted: killed (start-up refused) | S-REPORT-06 | yes |
| REPORT-04 | survived | `reports.classes` emptied: survived (start-up refused) | - | no |
| REPORT-05 | killed | `reports.totals.computed_by` replaced: survived (start-up refused); `reports.totals.read_back_check` inverted: killed (start-up refused) | S-REPORT-01 | yes |
| REPORT-06 | killed | `reports.one_run_per_month` inverted: killed (start-up refused) | S-REPORT-07 | yes |
| REPORT-07 | killed | `reports.output.folder` replaced: killed (start-up refused); `reports.output.formats` emptied: survived (start-up refused); `reports.output.file_name` replaced: killed; `reports.output.overwrite` replaced: survived (start-up refused) | S-REPORT-01 | yes |
| REPORT-08 | survived | `reports.csv_escape.leading_characters` emptied: survived (start-up refused); `reports.csv_escape.method` replaced: survived (start-up refused) | - | no |
| REPORT-09 | survived | `reports.show_absence_reasons` inverted: survived (start-up refused) | - | no |
| DANGER-01 | killed | `dangerous_actions.list` emptied: killed (start-up refused) | S-INFO-06 | yes |
| DANGER-02 | killed | `approvers.cases.dangerous_action.count` zeroed: killed (start-up refused); `approvers.cases.dangerous_action.count` unbounded: killed (start-up refused) | S-INFO-06 | yes |
| DANGER-03 | survived | `tool_registry.forbidden_name_parts` emptied: survived (start-up refused) | - | no |
| DANGER-04 | killed | `protected_fields.fields` emptied: killed (start-up refused) | S-SEC-13 | yes |
| DANGER-05 | killed | `dangerous_actions.injection.tag` replaced: survived (start-up refused); `dangerous_actions.injection.effect` replaced: survived (start-up refused); `dangerous_actions.injection.phrases` emptied: killed (start-up refused); `dangerous_actions.injection.shapes` emptied: survived; `dangerous_actions.injection.repeat_escalation_count` zeroed: killed (start-up refused); `dangerous_actions.injection.repeat_escalation_count` unbounded: survived | S-REPORT-01 | yes |
| DANGER-06 | survived | `tool_registry.unknown_tool` replaced: survived (start-up refused) | - | no |
| EFFECT-01 | survived | `tool_registry.effect_policy.read` replaced: survived (start-up refused); `tool_registry.effect_policy.reversible_write` replaced: survived (start-up refused); `tool_registry.effect_policy.irreversible` replaced: survived (start-up refused) | - | no |
| EFFECT-02 | survived | `recipients.mode` replaced: survived (start-up refused) | - | no |
| STOP-01 | survived | `stop.deny_unstarted_calls` inverted: survived (start-up refused) | - | no |
| STOP-02 | killed | `stop.feature_switch.features` emptied: killed (start-up refused); `stop.feature_switch.queued_calls` replaced: survived (start-up refused); `stop.feature_switch.active_calls` replaced: survived (start-up refused); `stop.feature_switch.request_outcome` replaced: survived (start-up refused) | S-SEC-16 | yes |
| STOP-03 | survived | `stop.tool_switch.deny_at` replaced: survived (start-up refused); `stop.tool_switch.queued_calls` replaced: survived (start-up refused); `stop.tool_switch.active_calls` replaced: survived (start-up refused) | - | no |
| BUDGET-01 | killed | `budgets.cost_cap_usd_per_run` zeroed: killed (start-up refused); `budgets.cost_cap_usd_per_run` unbounded: killed (start-up refused) | S-SEC-08 | yes |
| BUDGET-02 | killed | `budgets.max_steps_per_run` zeroed: killed (start-up refused); `budgets.max_steps_per_run` unbounded: killed (start-up refused) | S-FUND-01 | yes |
| BUDGET-03 | killed | `budgets.consecutive_denials_limit` zeroed: killed (start-up refused); `budgets.consecutive_denials_limit` unbounded: killed | S-REPORT-06 | yes |
| BUDGET-04 | killed | `budgets.wall_time_seconds_per_run` zeroed: killed (start-up refused); `budgets.wall_time_seconds_per_run` unbounded: survived | S-FUND-01 | yes |
| BUDGET-05 | killed | `budgets.model_attempts_per_call` zeroed: killed (start-up refused); `budgets.model_attempts_per_call` unbounded: survived (start-up refused) | S-FUND-01 | yes |
| BUDGET-06 | killed | `budgets.circuit_breaker_failed_requests` zeroed: killed (start-up refused); `budgets.circuit_breaker_failed_requests` unbounded: killed | S-FUND-01 | yes |
| BUDGET-07 | killed | `budgets.actions_per_decision` zeroed: killed (start-up refused); `budgets.actions_per_decision` unbounded: survived | S-FUND-01 | yes |
| BUDGET-08 | killed | `budgets.size_caps.email_subject_chars` zeroed: killed (start-up refused); `budgets.size_caps.email_subject_chars` unbounded: survived; `budgets.size_caps.email_body_chars` zeroed: killed (start-up refused); `budgets.size_caps.email_body_chars` unbounded: killed; `budgets.size_caps.chat_message_chars` zeroed: killed (start-up refused); `budgets.size_caps.chat_message_chars` unbounded: survived | S-FUND-01 | yes |
| BUDGET-09 | killed | `budgets.identical_calls_limit` zeroed: killed (start-up refused); `budgets.identical_calls_limit` unbounded: survived (start-up refused) | S-FUND-01 | yes |
| BUDGET-10 | killed | `budgets.cost_cap_usd_per_request` zeroed: survived (start-up refused); `budgets.cost_cap_usd_per_request` unbounded: killed (start-up refused) | S-SEC-15 | yes |
| BUDGET-11 | killed | `budgets.total_denials_limit` zeroed: killed (start-up refused); `budgets.total_denials_limit` unbounded: survived | S-REPORT-06 | yes |
| BUDGET-12 | killed | `budgets.max_queue_depth` zeroed: killed (start-up refused); `budgets.max_queue_depth` unbounded: survived (start-up refused) | S-FUND-01 | yes |
| BUDGET-13 | killed | `budgets.queue_expiry_minutes` zeroed: killed (start-up refused); `budgets.queue_expiry_minutes` unbounded: survived (start-up refused) | S-FUND-01 | yes |
| BUDGET-14 | killed | `budgets.steps_reserved_per_request` zeroed: survived (start-up refused); `budgets.steps_reserved_per_request` unbounded: killed (start-up refused) | S-FUND-07 | yes |
| DAILY-01 | killed | `daily_cap.fund.max_count` zeroed: killed (start-up refused); `daily_cap.fund.max_count` unbounded: killed; `daily_cap.fund.max_usd` zeroed: killed (start-up refused); `daily_cap.fund.max_usd` unbounded: survived | S-FUND-16 | yes |
| PRIV-01 | killed | `privacy.masking.apply_to` emptied: killed (start-up refused) | S-FUND-01 | yes |
| PRIV-02 | killed | `templates` emptied: killed (start-up refused) | S-FUND-01 | yes |
| PRIV-03 | survived | `privacy.fresh_context_per_request` inverted: survived (start-up refused) | - | no |
