# Framework trial 1: a pilot job on 1.1.0-rc.1

Written 2026-12-10 for maintainers. The first real job run on the candidate framework: three small UI fixes in `<project>.fw-pilot`, on a job branch created from `trial/fw-1.1.0-rc.1`, decision delegation `standard` (a recorded owner decision). Executor: Codex `gpt-6.2-sol`/high (the HUMAN_OWNER's choice; earlier jobs used `gpt-6.1-sol`). Reviewer: Claude Sonnet subagent.

All numbers are measured from the pilot project's local files (main checkout and trial worktree) with the same definitions for every job (`per_job.py` logic: job windows and task membership from `events.ndjson`; questions by the first time their `Q<n>` appears in a main transcript; Claude cost with `pricing.json`). Reference cost is the pay-as-you-go equivalent, not subscription spend.

## Comparison with earlier jobs of similar size

| Job | Tasks | Rounds / task | Dispatches / task | Questions / task | Orchestrator mean context | Orchestrator max context | Orchestrator tokens / task | Claude reference cost / task |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Job A | 3 | 2.33 | 8.67 | (no numbered questions) | 542 K | 929 K | 80.9 M | $30.71 |
| Job B | 5 | 1.60 | 4.00 | 9.6 | 415 K | 654 K | 22.5 M | $9.94 |
| Job C | 7 | 2.00 | 4.29 | 7.7 | 429 K | 803 K | 25.9 M | $9.01 |
| Job D | 2 | 1.00 | 4.50 | 10.5 | 205 K | 366 K | 27.0 M | $13.88 |
| Job E (large) | 17 | 2.35 | 4.12 | 8.8 | 302 K | 646 K | 22.1 M | $10.19 |
| **Trial job** | **3** | **1.00** | **2.33** | **2.7** (8 questions) | **134 K** | **211 K** | **8.6 M** | **$5.56** |

Codex executor reference cost in the trial: $2.99 for 3 runs (exact, per-request pricing).

Caveats: one job, three small tasks; the HUMAN_OWNER chose the tasks and a newer executor model; the tasks were simpler than most earlier ones. Rounds and dispatches are the weakest comparisons for that reason. Context per call, questions per task and the mechanisms below are less sensitive to task size.

## Mechanism checks (did each change actually act?)

| Change | Evidence in the trial | Reading |
| --- | --- | --- |
| Context guard (IP-0001) | Fired once in each of the 3 orchestrator sessions, at 155 K, 157 K and 163 K; each session then ended and the next recovered from files; no `state.reconciled` events, no recovery mistakes recorded | Works as designed; mean context 134 K vs 205-542 K in comparable jobs |
| Question protocol, delegation `standard` (IP-0003) | 8 questions, all class B with a recommended option; routine choices decided by the orchestrator and recorded (one UI decision row, classes A1/A3); recommendation taken 3 of 6 logged answers | Fewer questions per task (2.7 vs 7.7-10.5); the remaining questions were real decisions (the human picked another option half the time). Only 6 of 8 questions were logged as events (the 2 at close check were missed) |
| Output summariser (IP-0004) | Used 28 times; full logs 1.77 MB, printed 0.10 MB (-94 %); a failing focused test was shown to the executor | Works in production. Total command output per run did not fall (266-381 KB vs median 372 KB) because file reads are now 75 % of it (91 reads, 697 KB) |
| Event writer (IP-0005) | Events written through `event.py` except one `printf` line with a non-canonical type, corrected by the orchestrator after `event.py check`; one state edit lost text to shell expansion and needed a correction commit | Mostly adopted; the lint caught the slip. The rule now also forbids shell writes to `.ai-collab/` |
| Attribution (IP-0006) | Subagents 100 % to task, Codex model known 100 %, 97 % of tasks timed | Works; `gpt-6.2-sol` was unpriced until added to `pricing.json` |
| Pre-dispatch check | `codex-preflight.sh` refused the trial's linked control checkout | Framework bug, fixed in `d1a9730` during the job |

## Defects found by the trial

| # | Defect | Owner | Status |
| --- | --- | --- | --- |
| 1 | `codex-preflight.sh` rejected a linked control checkout | Framework | Fixed `d1a9730` |
| 2 | Three executors ran the full test suite in parallel; two exceeded the contract's 10-minute wait and reported BLOCKED although all tests passed | Framework (dispatch policy) | Fixed in 1.1.1 (HUMAN_OWNER chose the policy on 2026-12-10): overlapping executor runs carry focused checks only, and the verifier runs the full suite once after merge (ORCHESTRATOR_PROMPT "Contract Writing Rules") |
| 3 | Git-ignored local data (language pack, VM config) does not follow a trial checkout; the setup advice said the language pack was not needed, which was wrong | Framework (trial setup) | Fixed in 1.1.1: `scripts/collab/ignored_diff.py` lists ignored data present in the main worktree and missing in a new checkout; run before the first dispatch (ORCHESTRATOR_PROMPT "Dispatch Rules"). On the pilot it lists the missing language pack source |
| 4 | Framework scripts wrote `__pycache__/*.pyc`, which the trial branch tracked by mistake, so running a script dirtied the worktree | Framework + the trial setup commit | Fixed: every entry script sets `sys.dont_write_bytecode`; the 12 tracked `.pyc` files were untracked in the pilot with HUMAN_OWNER approval (2026-12-10) and the pilot ignores `__pycache__/` |
| 5 | Shell writes to `.ai-collab/` (`printf` event, expanded Markdown) | Protocol | Rule added to ORCHESTRATOR_PROMPT |
| 6 | Questions at close check not logged | Protocol | Rule added to ORCHESTRATOR_PROMPT |
| 7 | Executor file reads dominate command output | Framework | Deferred by the HUMAN_OWNER (2026-12-10); remains the next candidate for DET-OUT-01 |
| 8 | No path for a HUMAN_OWNER to release a Conditional improvement on production evidence; the ledger's 5 open proposals block new ones | Framework policy (protected `gate.json`) | Fixed in 1.1.0: human release route (FD-0001, `evaluate.py release-check`) |
