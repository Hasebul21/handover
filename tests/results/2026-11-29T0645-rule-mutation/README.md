# Rule mutation test

Run ID `2026-11-29T0645-rule-mutation`. Saved on November 29, 2026, Asia/Dhaka. The header is in `header.json`. The saved run is the third (`mutate-run-3.txt`); its start-up values are the shipped rules file. `handover mutate` writes `rule-mutation.md` and `rule-mutation.json`.

For each of the 79 rule IDs, the script finds the setting that `rule_index` ties to the rule, makes a mutant (a switch inverted, a number zeroed or made unbounded, a list emptied, a word replaced by another word), writes it to a temporary copy of the rules file and runs the scenario rows on the scripted stub model against that copy. The shipped file is never opened for writing (a test compares its hash before and after). A rule is **killed** when at least one row fails under a mutant of it.

| File | What it holds |
|---|---|
| `rule-mutation.md`, `rule-mutation.json` | One line per rule: the mutants, whether start-up refused the file, the first row that failed, and whether code reads the setting. |
| `mutate-run-3.txt`, `mutate-run-3-time.txt`, `mutate-run-3-exit.txt` | The saved run, its time (16 minutes 51 seconds on 4 processes) and its exit code (0). |
| `tests/fixtures/mutation/documented-survivors.yaml` (not in this folder) | The reason for each survivor. The command exits with an error for a survivor that is not listed there. |
| `earlier/` | Runs 1 and 2, kept because they are what led to the final design (see below). |

## Result

- **132 mutants** of 79 rules. Start-up refused 107 of them, because the rules file is pinned to the design: a number has limits, a safety switch has one allowed value, and cross-checks tie the file to the code. Those mutants cannot run by editing the file.
- **A refused mutant is applied after start-up.** A mutant that could never run proves nothing about the rule, so the run reads the shipped copy through start-up and then sets the mutated value in the checked rules. The table says "start-up refused" for each. 19 of the 30 killed rules were killed only this way.
- **30 of 79 rules are killed by a scenario.** BUDGET-10 and ROUTE-06 had no row that reached them, so two rows were added to `tests/fixtures/scenarios-extra/`: S-SEC-15 (a request over its own cost cap) and S-ROUTE-09 (every router label is on the list).
- **49 rules survive, and each has a reason** in `tests/fixtures/mutation/documented-survivors.yaml`.
  - **48 survivors:** no code reads the setting while the rows run. The rules file states the rule and start-up checks it, and the rule itself is decided in code. No row can fail when the value changes, so no case is possible. The rule case table calls the deciding code directly for each of them, and a test checks that each documented setting is still not read.
  - **INFO-02:** the setting is read, but DANGER-04 denies the same writes first, so emptying the INFO-02 list alone changes nothing.

## How the design changed

- **Run 1:** 27 of 79 rules killed. Two rules (BUDGET-01, BUDGET-10) survived because the cost cap in force is worked out at start-up from the file's cap, so the mutated value never reached the hook. The mutant now sets that value too, and BUDGET-01 is killed by S-SEC-08.
- **Run 2:** 29 of 79 killed, with the survivors counted but not yet split. The script now records which settings code reads (a trace of the reads that begin after start-up), so a survivor is either a setting that no code reads or a setting that code reads and no row catches.
- **Run 3** (the saved result): 30 of 79, 49 survivors, all documented, exit code 0.
