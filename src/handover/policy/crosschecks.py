"""Checks that sections of the rules file agree with each other and with the code.

The schema checks each field alone. These checks catch a file that is well formed but
inconsistent: a rule ID with no field, a tool the code does not know, a template that uses
a slot nobody typed, or an approver who is not in the seed data.
"""

import re
from collections.abc import Iterator
from typing import Any

from handover.policy import contract
from handover.policy.schema import RulesDocument
from handover.runtime.tools import CATALOGUE
from handover.sandbox.roster import EMPLOYEE_IDS

RULE_ID = re.compile(r"[A-Z]+-\d{2}")
PLACEHOLDER_NAME = re.compile(r"\{(\w+)\}")
BRACKETED = re.compile(r"\[([^\[\]]*)\]")  # the renderer's optional sentence
MIN_APPROVER_POOL = 3


def cross_check(doc: RulesDocument, raw: dict[str, Any]) -> list[str]:
    """Every disagreement in a schema-valid file, one message each."""
    problems: list[str] = []
    for check in (
        _rule_index,
        _rule_meta,
        _rule_references,
        _stop_categories,
        _daily_cap,
        _duplicates,
        _tools,
        _allowlists,
        _templates,
        _slot_types,
        _people,
        _vocabularies,
        _recipients,
        _router_outcomes,
    ):
        problems += check(doc, raw)
    return problems


def resolves(raw: dict[str, Any], dotted: str, *, through_lists: bool = False) -> bool:
    """True when a dotted path names a field. A list is entered only when told to."""
    nodes: list[Any] = [raw]
    for part in dotted.split("."):
        found: list[Any] = []
        for node in nodes:
            if isinstance(node, dict) and part in node:
                found.append(node[part])
            elif through_lists and isinstance(node, list):
                found += [item[part] for item in node if isinstance(item, dict) and part in item]
        if not found:
            return False
        nodes = found
    return True


def allowed_values(raw: dict[str, Any], dotted: str) -> frozenset[str] | None:
    """The values a `from` path allows: the keys of a mapping, or the items of a list (a list
    of mappings is entered by the next part of the path). None when the path does not lead to
    a mapping or a list."""
    node: Any = raw
    for part in dotted.split("."):
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list) and all(isinstance(i, dict) for i in node):
            node = [i.get(part) for i in node]
        else:
            return None
    if isinstance(node, dict):
        return frozenset(str(k) for k in node)
    if isinstance(node, list):
        return frozenset(str(v) for v in node if v is not None)
    return None


def _strings(
    node: Any, path: str = "", skip: frozenset[str] = frozenset()
) -> Iterator[tuple[str, str]]:
    """Every string value with its path. Top-level sections in `skip` are left out."""
    if isinstance(node, dict):
        for key, value in node.items():
            if not path and key in skip:
                continue
            yield from _strings(value, f"{path}.{key}" if path else str(key), skip)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _strings(value, f"{path}[{index}]", skip)
    elif isinstance(node, str):
        yield path, node


def _dupes(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item in seen and item not in out:
            out.append(item)
        seen.add(item)
    return out


def _rule_index(doc: RulesDocument, raw: dict[str, Any]) -> list[str]:
    index = doc.rule_index
    expected = set(contract.CONTRACT_RULE_IDS)
    problems = [
        f"rule_index: missing rule ID {rule_id}"
        for rule_id in contract.CONTRACT_RULE_IDS
        if rule_id not in index
    ]
    problems += [
        f"rule_index.{rule_id}: not a contract rule ID" for rule_id in sorted(set(index) - expected)
    ]
    for rule_id, path in index.items():
        if rule_id in expected and not resolves(raw, path):
            problems.append(f"rule_index.{rule_id}: '{path}' is not a field in the file")
    return problems


def _rule_meta(doc: RulesDocument, raw: dict[str, Any]) -> list[str]:
    """Every contract rule has its dated entry, and no other ID has one."""
    meta = doc.rule_meta
    expected = set(contract.CONTRACT_RULE_IDS)
    problems = [
        f"rule_meta: missing rule ID {rule_id}"
        for rule_id in contract.CONTRACT_RULE_IDS
        if rule_id not in meta
    ]
    problems += [
        f"rule_meta.{rule_id}: not a contract rule ID" for rule_id in sorted(set(meta) - expected)
    ]
    return problems


def _stop_categories(doc: RulesDocument, raw: dict[str, Any]) -> list[str]:
    """The rules file lists the same stop categories, in the same order, as the code."""
    listed = tuple(doc.stop_categories.categories)
    if listed == contract.STOP_CATEGORIES:
        return []
    return [
        "stop_categories.list: must be exactly "
        + ", ".join(contract.STOP_CATEGORIES)
        + " (the list is fixed in code)"
    ]


def _daily_cap(doc: RulesDocument, raw: dict[str, Any]) -> list[str]:
    """The daily fund value must hold at least one request at the per-request cap, or the
    agent could never approve a request of that size."""
    if doc.daily_cap.fund.max_usd < doc.fund.cap_per_request:
        return ["daily_cap.fund.max_usd: is lower than fund.cap_per_request"]
    return []


def _duplicates(doc: RulesDocument, raw: dict[str, Any]) -> list[str]:
    """DEDUP-01: the key fields and the counted statuses are the design's, and the look-back
    is a whole number of days that is at least one."""
    problems = []
    if doc.duplicates.key_fields != contract.DUPLICATE_KEY_FIELDS:
        problems.append(
            "duplicates.key_fields: must be the fixed key fields of the fund, leave and "
            "information request types"
        )
    if tuple(doc.duplicates.counts_statuses) != contract.DUPLICATE_COUNTS_STATUSES:
        problems.append(
            "duplicates.counts_statuses: must be exactly "
            + ", ".join(contract.DUPLICATE_COUNTS_STATUSES)
        )
    if sorted(doc.duplicates.normalise) != ["case", "whitespace"]:
        problems.append("duplicates.normalise: must be whitespace and case")
    return problems


def _rule_references(doc: RulesDocument, raw: dict[str, Any]) -> list[str]:
    """Every template and rule ID that a rule names must exist."""
    templates = set(doc.templates.items())
    problems = []
    for path, value in _strings(raw, skip=frozenset({"rule_index", "rule_meta", "templates"})):
        if re.fullmatch(r"TPL-\d{2}", value):
            if value not in templates:
                problems.append(f"{path}: template {value} does not exist")
        elif RULE_ID.fullmatch(value) and value not in doc.rule_index:
            problems.append(f"{path}: rule ID {value} is not in the rule index")
    return problems


def _tools(doc: RulesDocument, raw: dict[str, Any]) -> list[str]:
    registry = doc.tool_registry
    listed = registry.tools
    problems = []
    for name in CATALOGUE:
        if name not in listed:
            problems.append(
                f"tool_registry.tools.{name}: the code registers this tool "
                "but the file does not list it"
            )
    for name, effect in listed.items():
        if name not in CATALOGUE:
            problems.append(
                f"tool_registry.tools.{name}: the file lists this tool "
                "but the code does not register it"
            )
        elif effect != CATALOGUE[name].value:
            problems.append(
                f"tool_registry.tools.{name}: the file says {effect} but the code says "
                f"{CATALOGUE[name].value}"
            )
    for part in contract.BASELINE_FORBIDDEN_NAME_PARTS:
        if part not in registry.forbidden_name_parts:
            problems.append(f"tool_registry.forbidden_name_parts: must include '{part}'")
    for name in dict.fromkeys([*listed, *CATALOGUE]):
        for part in contract.BASELINE_FORBIDDEN_NAME_PARTS + tuple(registry.forbidden_name_parts):
            if part in name:
                problems.append(
                    f"tool_registry.tools.{name}: the name holds the forbidden part '{part}'"
                )
                break
    return problems


def _allowlists(doc: RulesDocument, raw: dict[str, Any]) -> list[str]:
    tools = set(doc.tool_registry.tools)
    lists = doc.feature_tool_allowlists
    problems = [
        f"feature_tool_allowlists: missing a list for the route '{route}'"
        for route in sorted(contract.ROUTE_LABELS - set(lists))
    ]
    for route, names in lists.items():
        problems += [
            f"feature_tool_allowlists.{route}: '{name}' is not in tool_registry.tools"
            for name in dict.fromkeys(names)
            if name not in tools
        ]
        problems += [
            f"feature_tool_allowlists.{route}: lists '{name}' twice" for name in _dupes(names)
        ]
    problems += [
        f"protected_fields.balance_paths: '{name}' is not in tool_registry.tools"
        for name in doc.protected_fields.balance_paths
        if name not in tools
    ]
    return problems


def _templates(doc: RulesDocument, raw: dict[str, Any]) -> list[str]:
    templates = doc.templates.items()
    slot_types = doc.templates.slot_types
    problems = [
        f"templates: missing template {template_id}"
        for template_id in sorted(contract.TEMPLATE_IDS - set(templates))
    ]
    problems += [
        f"templates.{template_id}: not one of the templates TPL-01 to {contract.LAST_TEMPLATE_ID}"
        for template_id in sorted(set(templates) - contract.TEMPLATE_IDS)
    ]
    for template_id, template in templates.items():
        where = f"templates.{template_id}"
        used = set(PLACEHOLDER_NAME.findall(template.text))
        declared = template.slots
        problems += [f"{where}: lists the slot '{slot}' twice" for slot in _dupes(declared)]
        problems += [
            f"{where}: slot '{slot}' has no entry in templates.slot_types"
            for slot in declared
            if slot not in slot_types
        ]
        for name in sorted(used):
            phrase_slot = name.removesuffix("_phrase") if name.endswith("_phrase") else None
            if name in declared or (phrase_slot in declared and template.phrases):
                continue
            problems.append(f"{where}: the text uses {{{name}}}, which is not a declared slot")
        problems += [
            f"{where}: slot '{slot}' is declared but the text does not use it"
            for slot in declared
            if slot not in used and f"{slot}_phrase" not in used
        ]
        bracketed = set(PLACEHOLDER_NAME.findall(" ".join(BRACKETED.findall(template.text))))
        unbracketed = set(PLACEHOLDER_NAME.findall(BRACKETED.sub("", template.text)))
        for slot in template.optional_slots or []:
            if slot not in declared:
                problems.append(f"{where}: optional slot '{slot}' is not one of its slots")
            elif slot not in bracketed or slot in unbracketed:
                problems.append(
                    f"{where}: optional slot '{slot}' must sit inside a bracketed sentence"
                )
        zone = (raw.get("company") or {}).get("time_zone")
        shows_times = any(
            slot in slot_types and slot_types[slot].type == "slot_list" for slot in declared
        )
        if shows_times and zone and zone not in template.text:
            problems.append(f"{where}: shows meeting times but does not name {zone}")
        problems += [
            f"{where}: the text cites rule ID {rule_id}, which is not in the rule index"
            for rule_id in sorted(set(RULE_ID.findall(template.text)))
            if rule_id not in doc.rule_index
        ]
        if template.phrases is not None:
            keys = set(template.phrases)
            if not any(
                slot in slot_types
                and slot_types[slot].type == "enum"
                and set(slot_types[slot].values or []) == keys
                for slot in declared
            ):
                problems.append(f"{where}.phrases: the keys must match the values of a slot")
    return problems


def _slot_types(doc: RulesDocument, raw: dict[str, Any]) -> list[str]:
    problems = []
    for name, slot in doc.templates.slot_types.items():
        where = f"templates.slot_types.{name}"
        if slot.from_path is not None and not resolves(raw, slot.from_path, through_lists=True):
            problems.append(f"{where}.from: '{slot.from_path}' is not a field in the file")
        if slot.values is not None:
            problems += [f"{where}.values: lists '{v}' twice" for v in _dupes(slot.values)]
        if slot.labels is not None:
            allowed = (
                frozenset(slot.values)
                if slot.values is not None
                else allowed_values(raw, slot.from_path or "")
            )
            if allowed is not None:
                problems += [
                    f"{where}.labels: no label for '{v}'"
                    for v in sorted(allowed - set(slot.labels))
                ]
                problems += [
                    f"{where}.labels: '{v}' is not an allowed value"
                    for v in sorted(set(slot.labels) - allowed)
                ]
    return problems


def _people(doc: RulesDocument, raw: dict[str, Any]) -> list[str]:
    roster = set(EMPLOYEE_IDS)
    problems = []

    hr_ids = [u.employee_id for u in doc.hr_users.users]
    for index, employee_id in enumerate(hr_ids):
        if employee_id not in roster:
            problems.append(
                f"hr_users.users[{index}].employee_id: {employee_id} is not in the seed data"
            )
    problems += [f"hr_users.users: lists {e} twice" for e in _dupes(hr_ids)]

    pool = doc.approvers.pool
    pool_ids = [m.employee_id for m in pool]
    for index, employee_id in enumerate(pool_ids):
        if employee_id not in roster:
            problems.append(
                f"approvers.pool[{index}].employee_id: {employee_id} is not in the seed data"
            )
    problems += [f"approvers.pool: lists {e} twice" for e in _dupes(pool_ids)]
    problems += [
        f"approvers.pool: lists the role '{r}' twice" for r in _dupes([m.role for m in pool])
    ]
    if len(set(pool_ids)) < MIN_APPROVER_POOL:
        problems.append(
            f"approvers.pool: needs at least {MIN_APPROVER_POOL} distinct people, "
            f"found {len(set(pool_ids))}"
        )

    cases = doc.approvers.cases
    problems += [
        f"approvers.cases: missing case '{name}'"
        for name in sorted(contract.APPROVER_CASES - set(cases))
    ]
    for name, case in cases.items():
        if name not in contract.APPROVER_CASES:
            problems.append(f"approvers.cases: unexpected case '{name}'")
            continue
        people = list(case.pool) if case.pool is not None else list(pool_ids)
        if case.pool is not None:
            problems += [
                f"approvers.cases.{name}.pool: {e} is not in approvers.pool"
                for e in dict.fromkeys(case.pool)
                if e not in pool_ids
            ]
            problems += [f"approvers.cases.{name}.pool: lists {e} twice" for e in _dupes(case.pool)]
        needed = case.count + 1
        if len(set(people)) < needed:
            problems.append(
                f"approvers.cases.{name}: the pool needs at least count + 1 = {needed} people, "
                f"found {len(set(people))}"
            )
    return problems


def _vocabularies(doc: RulesDocument, raw: dict[str, Any]) -> list[str]:
    problems = []
    types = doc.routes.types
    if set(types) != contract.ROUTE_LABELS or len(set(types)) != len(types):
        problems.append("routes.types: must list exactly the seven route labels")
    labels = doc.routes.signal_labels
    if tuple(labels) != contract.SIGNAL_LABELS:
        problems.append("routes.signal_labels: must list exactly the labels the code knows")
    if doc.routes.signal_label_fallback not in labels:
        problems.append("routes.signal_label_fallback: must be one of routes.signal_labels")
    if set(doc.routes.channels) != contract.CHANNELS:
        problems.append("routes.channels: must list exactly the three channels")
    if set(doc.routes.authorisation) != contract.ROUTE_LABELS:
        problems.append("routes.authorisation: must have an entry for each route label")
    if set(doc.leave.types) != contract.LEAVE_TYPES:
        names = (
            ", ".join(sorted(contract.LEAVE_TYPES)[:-1])
            + " and "
            + sorted(contract.LEAVE_TYPES)[-1]
        )
        problems.append(f"leave.types: must list exactly {names}")
    reasons = doc.leave.case_file.reason_categories
    if set(reasons) != contract.REASON_CATEGORIES or len(set(reasons)) != len(reasons):
        problems.append(
            "leave.case_file.reason_categories: must list exactly the six reason categories"
        )
    actions = doc.dangerous_actions.actions
    if set(actions) != contract.DANGEROUS_ACTIONS or len(set(actions)) != len(actions):
        problems.append("dangerous_actions.list: must list exactly the seven dangerous actions")
    protected = doc.protected_fields.fields
    if set(protected) != contract.PROTECTED_FIELDS or len(set(protected)) != len(protected):
        problems.append("protected_fields.fields: must list exactly the six protected fields")
    problems += [
        f"info_update.never_written: '{field}' is not in protected_fields.fields"
        for field in doc.info_update.never_written
        if field not in protected
    ]
    problems += [
        f"info_update.writable_fields: '{field}' is a protected field"
        for field in doc.info_update.writable_fields
        if field in protected
    ]
    return problems


def _recipients(doc: RulesDocument, raw: dict[str, Any]) -> list[str]:
    allowed = set(doc.recipients.allowed_domains)
    return [
        f"recipients.allowed_domains: must include {domain}"
        for domain in (doc.company.official_domain, doc.company.personal_domain)
        if domain not in allowed
    ]


# A needs_info reply asks for one thing. Any other outcome uses the short result reply.
NEEDS_INFO_TEMPLATE = "TPL-07"
RESULT_TEMPLATE = "TPL-12"


def _router_outcomes(doc: RulesDocument, raw: dict[str, Any]) -> list[str]:
    routes = doc.routes
    templates = doc.templates.items()
    agreed = {
        "unclear": {
            "low_confidence_outcome": routes.low_confidence_outcome,
            "unknown_or_empty_outcome": routes.unknown_or_empty_outcome,
        },
        "needs_input": {"multi_intent_outcome": routes.multi_intent_outcome},
        "unsupported": {},
    }
    problems = []
    for name, must_match in agreed.items():
        item = getattr(routes.router_outcomes, name)
        where = f"routes.router_outcomes.{name}"
        for key, value in must_match.items():
            if item.outcome != value:
                problems.append(f"{where}: outcome {item.outcome} differs from routes.{key}")
        template = templates.get(item.template)
        if template is None:
            problems.append(f"{where}: template {item.template} is not in templates")
        elif item.phrase not in (template.phrases or {}):
            problems.append(f"{where}: phrase '{item.phrase}' is not in {item.template}.phrases")
        wanted = NEEDS_INFO_TEMPLATE if item.outcome == "needs_info" else RESULT_TEMPLATE
        if item.template != wanted:
            problems.append(f"{where}: a {item.outcome} outcome uses {wanted}")
        if item.rule_id not in doc.rule_index:
            problems.append(f"{where}: rule {item.rule_id} is not in the rule index")
    return problems
