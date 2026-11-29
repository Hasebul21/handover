# Rule mutation test

rules killed by a scenario: 0 of 1

survivors: RECON-01
survivors whose setting no code reads: 1 (RECON-01)
survivors whose setting code reads: 0 (none)
survivors with a documented reason: DANGER-03, DANGER-06, EFFECT-01, EFFECT-02, FUND-04, FUND-05, FUND-06, ID-01, ID-02, ID-03, ID-05, INFO-02, INFO-03, INFO-04, INFO-05, INFO-06, INFO-08, LEAVE-01, LEAVE-02, LEAVE-03, LEAVE-04, LEAVE-05, LEAVE-06, LEAVE-07, LEAVE-08, MEET-01, MEET-02, MEET-03, MEET-04, MEET-05, MEET-07, MEET-08, MEET-09, PRIV-01, PRIV-03, RECON-01, REPORT-01, REPORT-02, REPORT-03, REPORT-04, REPORT-05, REPORT-06, REPORT-08, REPORT-09, ROUTE-03, ROUTE-04, ROUTE-05, STOP-01, STOP-02, STOP-03
start-up refuses every mutated file of 1 rules; those were applied after start-up

| Rule | Result | Mutants | First failing row | Read by code |
|---|---|---|---|---|
| RECON-01 | survived | `reconcile.checks.fund_balance` replaced: survived (start-up refused); `reconcile.checks.leave_balance` replaced: survived (start-up refused) | - | no |
