set -e
echo '$ uv run handover rules check'
uv run handover rules check
echo '$ uv run handover sandbox seed'
uv run handover sandbox seed
echo '$ drop the S-FUND-01 email (README quick start, step 4)'
uv run python -c "import json,yaml; r=yaml.safe_load(open('tests/fixtures/scenarios/S-FUND-01.yaml'))['inbox'][0]; n=r.pop('file'); open('mailbox/inbox/'+n,'w').write(json.dumps(r))"
ls mailbox/inbox
echo '$ uv run handover run --once --model stub'
uv run handover run --once --model stub
echo '$ ls mailbox/outbox'
ls mailbox/outbox
RUN_ID=$(ls traces | grep '^run-.*\.jsonl$' | head -1 | sed 's/\.jsonl$//')
echo "\$ uv run handover trace verify $RUN_ID"
uv run handover trace verify "$RUN_ID"
echo "\$ uv run handover replay $RUN_ID"
uv run handover replay "$RUN_ID"
