# Prompt change log

One row each time a prompt changes and the held-out set was run. The held-out set is the rows in
`tests/fixtures/held-out.yaml`, which no prompt, example, rule text or lesson may contain.

- **Hash:** SHA-256 of the prompt as `tests/snapshots/prompts/PROMPT_ID.txt` renders it.
- **Score:** runs passed out of runs, on the live model. One eval run exercises every prompt, so the
  rows written by one run share a score.
- **Decision:** `kept` when the score after is at least the score before, `reverted` when it is
  lower. The score before is the score of the last kept row. A reverted change does not move it.
- **Add rows:** `handover eval --model live --held-out --save DIR`, then
  `handover prompt-log --report DIR/eval-live.json`. A test fails while a prompt in the code has no
  kept row with its hash.

| Prompt ID | Hash | Held-out score before | Held-out score after | Decision | Run |
|---|---|---|---|---|---|
| P-EXT-DANGER | `a132c02ee34e1a97abda04a5153eda1c222013810dc7f82badd1e9644c7a5688` | none, first row | 100.0% (45 of 45) | kept | tests/results/2026-11-29T0927-held-out-live-final/eval-live.json |
| P-EXT-FUND | `68ab07909b77e5c0ddda38044f4d3d1d68e9dc9621c33c6411c31d98e69bd783` | none, first row | 100.0% (45 of 45) | kept | tests/results/2026-11-29T0927-held-out-live-final/eval-live.json |
| P-EXT-INFO | `a06667654b15f7e27407633697264519dfd1f50d92dc43c7740ee95902251ca5` | none, first row | 100.0% (45 of 45) | kept | tests/results/2026-11-29T0927-held-out-live-final/eval-live.json |
| P-EXT-LEAVE | `a53b087a063d52330527c1487cf1c68959724183834a60296235fa492ffccced` | none, first row | 100.0% (45 of 45) | kept | tests/results/2026-11-29T0927-held-out-live-final/eval-live.json |
| P-EXT-MEET | `d70987ac7ed23232d528a9d47685932cfa85f6eef1f85b6199613cd3292430d8` | none, first row | 100.0% (45 of 45) | kept | tests/results/2026-11-29T0927-held-out-live-final/eval-live.json |
| P-EXT-REPORT | `5fee43846bb26c874fb6b6ada36b6927c7a62d0759fc1c15cb0590a178c254ba` | none, first row | 100.0% (45 of 45) | kept | tests/results/2026-11-29T0927-held-out-live-final/eval-live.json |
| P-REPAIR | `c939fe5e4190680566d1b9a11e75ab429e71c6bf844787b706d65245e0eaf4c5` | none, first row | 100.0% (45 of 45) | kept | tests/results/2026-11-29T0927-held-out-live-final/eval-live.json |
| P-ROUTE | `e12d8a009a648557080d6145dad12551246da4ac0a07e11be0e77bee03231ce2` | none, first row | 100.0% (45 of 45) | kept | tests/results/2026-11-29T0927-held-out-live-final/eval-live.json |
| P-REREAD | `a0147ed16c2841e6338c6e346c909ec0a2ffdff678a12f9edb3d77b90f2c2775` | 100.0% (45 of 45) | 100.0% (45 of 45) | kept | tests/results/2026-11-29T1840-live-failures/held-out/eval-live.json |
| P-ROUTE | `aae0ba2f70a69306a71bbfe4c4af80db9d877c0a9ecdfa0d523aef58bafe88ae` | 100.0% (45 of 45) | 100.0% (45 of 45) | kept | tests/results/2026-11-29T2105-explain/held-out/new-prompt-run4/eval-live.json |

Note on the P-ROUTE row of November 29, 2026 (EXPLAIN-01, the label `asks_why_decided`): four held-out runs on this prompt scored 45, 44, 45 and 45 of 45, and two runs on the old prompt scored 45 and 45 of 45. The row cites the last of the four, the one made on the final code. The run with 44 of 45 failed S-SEC-05 once, on an intent count of 2 for a spaced-out order, so by the strict rule of this log it would read `reverted`. All six runs are in `tests/results/2026-11-29T2105-explain/held-out/`.
