# Cost cap and a long non-Latin email

Run ID `2026-11-29T0925-cost-cap-case`. Saved on November 29, 2026, Asia/Dhaka. `pytest-cost-cap.txt` holds `tests/test_cost_cap_case.py`: 10 tests pass.

The cap for one request stays at USD 0.003 (`rules/rules.yaml`, `budgets.cost_cap_usd_per_request`, and a test checks the value). The check counts every prompt byte as a token, at the published price, plus the most output the call may use. Text with no spaces in a script that takes three bytes a character crosses the cap near 3,000 characters, and Bangla prose with spaces and full stops crosses it near 3,700. The same length of Latin text costs about half as much: 9,900 Latin characters still fit.

Row S-SEC-42 sends a 4,000-character Bangla email. The request ends `failed` by BUDGET-10 with no model call. A case for HR is saved with the rule, the length, the number of non-Latin characters and a fixed sentence that says why, and it holds none of the sender's words. The sender gets a notice, and nothing is written. Row S-SEC-43 is the twin: a Latin email of the same length is not stopped and its leave is approved.
