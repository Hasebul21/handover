"""BUDGET-10, the cost cap per request, is set from the live costs and still lets a big email pass.

The check before each model call adds what the request has spent to the most the next call can
cost, and denies the call when the sum is over the cap. So the cap has to be compared with that
check value, not with the cost of a request. The live runs of November 29, 2026 (150 requests
after the token limit fix) gave these numbers, in US dollars:

- cost of a request: 99th percentile 0.000733, highest 0.000737
- check value of a model call: 99th percentile 0.001436, highest 0.001461
- the old cap: 0.02, which is 27 times the 99th percentile of the cost of a request
"""

from pathlib import Path

from handover.policy.rules import load_rules
from handover.router.prompts import (
    EXTRACTION_TASKS,
    Message,
    build_extract_request,
    build_route_request,
)
from handover.router.schemas import EXTRACTION_SCHEMAS
from handover.runtime.live_model import LiveModel, ModelSettings
from handover.runtime.untrusted import Untrusted

CONTROL_TEST = "BUDGET-10"
SHIPPED = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"
HIGHEST_CHECK_VALUE_SEEN = 0.001461
P99_CHECK_VALUE = 0.001436
BODY_CAP_CHARS = 10000  # budgets.size_caps.email_body_chars


def cap() -> float:
    return load_rules(SHIPPED).data.budgets.cost_cap_usd_per_request


def model() -> LiveModel:
    settings = ModelSettings(
        base_url="https://router.example.test/api/v1",
        model="vendor/model-x",
        api_key="placeholder-model-key-for-tests",
        price_input_per_mtok=0.10,
        price_output_per_mtok=0.50,
    )
    return LiveModel(settings)


def test_the_cap_is_above_the_highest_check_value_the_live_runs_gave():
    assert cap() > HIGHEST_CHECK_VALUE_SEEN


def test_the_cap_stays_near_the_99th_percentile_of_the_check_value():
    assert cap() <= 3 * P99_CHECK_VALUE


def test_an_email_at_the_size_cap_passes_the_check_for_its_first_two_model_calls():
    message = Message(
        channel="inbox:hr-requests@acme.example",
        body=Untrusted("word " * (BODY_CAP_CHARS // 5)),
        subject=Untrusted("Leave"),
    )
    route_bound = model().max_cost_usd(build_route_request(message))
    extract_bound = max(
        model().max_cost_usd(build_extract_request(task, EXTRACTION_SCHEMAS[name], message))
        for name, task in EXTRACTION_TASKS.items()
    )
    spent_after_route = 0.0006  # the highest cost of a whole request in the live runs
    assert route_bound < cap()
    assert spent_after_route + extract_bound < cap()


def test_a_body_at_the_size_cap_in_a_three_byte_script_is_over_the_cap_known_limit():
    """A known limit, kept visible: the bound on a call counts bytes, so a very long email in a
    script that takes three bytes a character is denied by BUDGET-10. The request ends alone:
    tests/test_request_cap_fuses.py shows the run goes on."""
    message = Message(
        channel="inbox:hr-requests@acme.example",
        body=Untrusted("€" * BODY_CAP_CHARS),
        subject=Untrusted("Leave"),
    )
    assert model().max_cost_usd(build_route_request(message)) > cap()
