"""Rule cases for the nightly reconciliation (RECON-01).

The rule is decided inside the check, so each case runs the whole loop on the scripted stub
model over two sandbox days. The row `S-RECON-02` changes one fund balance by hand before the
second day. The row `S-RECON-01` changes nothing. The rule decides when it opens a case.
"""

from handover.evals.rule_cases import NONE, fires, harness, quiet


def _decided(records: list[dict]) -> str:
    """The rule that opened a case, or NONE when the books added up."""
    opened = [r for r in records if r.get("control") == "reconcile_case_opened"]
    return opened[0]["rule_ids"][0] if opened else NONE


@fires("RECON-01", via="request")
def recon_01_fires() -> str:
    # A balance row that differs from its ledger entries opens a case.
    return _decided(harness.run(harness.extra_scenario("S-RECON-02")))


@quiet("RECON-01", via="request", expect=NONE)
def recon_01_quiet() -> str:
    # The same two nights with no change to the books open nothing.
    return _decided(harness.run(harness.extra_scenario("S-RECON-01")))
