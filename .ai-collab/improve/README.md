# Self-improvement loop

The loop lets the system improve *how it develops* from its own records: it measures, finds problems, proposes changes, tests them in isolation, accepts or rejects them by rules it cannot change, and turns validated results into executable assets. Requirements: Python 3.8+ (standard library only) and git. No service, database or model API.

Most of the loop is deterministic scripts; a model is used only to analyse a drafted proposal and to build a candidate. Boundaries: [SAFETY.md](SAFETY.md). Role contract for the model step: [IMPROVER_PROMPT.md](IMPROVER_PROMPT.md).

## The cycle

| Step | Who | Command / file |
| --- | --- | --- |
| 1 Observe | script | `python scripts/collab/metrics.py collect` -> `metrics/snapshot-*.json` |
| 2 Detect | script | `python scripts/collab/detect.py` -> `signals.ndjson`, drafts `proposals/IP-####.md` |
| 3 Analyse, research, propose | IMPROVER (model) | fill the proposal; `improve.py set IP-#### PROPOSED` |
| 4 Freeze the spec | IMPROVER, then script | `experiments/IP-####/spec.json`; `python scripts/collab/evaluate.py freeze IP-####` |
| 5 Prioritise, approve experiment | ORCHESTRATOR or HUMAN_OWNER per SAFETY.md | commit the frozen spec and proposal to the trusted ref (`gate.json` `trusted_ref`, default `main`) BEFORE any candidate code; `improve.py set IP-#### APPROVED_FOR_EXPERIMENT`. Without this the evaluator caps the verdict at Conditional. |
| 6 Build the candidate | IMPROVER | branch `improve/IP-####`, own worktree |
| 7 Measure | script (bench) or pilot | `scripts/collab/bench/*.py` -> `attempt-N/{baseline,candidate}.json` |
| 8 Evaluate | script | `python scripts/collab/evaluate.py run IP-#### --attempt N`; `evaluate.py guard` |
| 9 Decide | rules in `gate.json` | Accepted / Conditional / Rejected / Deferred / Inconclusive |
| 10 Release | HUMAN_OWNER | One change (`release_mode` `on_merge`, FD-0006): commit the DECISIONS row naming the proposal (and, for a Conditional proposal, `experiments/IP-####/release-evidence.json`), then `improve.py set IP-#### RELEASED --decision <ID>`, `FRAMEWORK.json` version, `CHANGELOG`; the HUMAN_OWNER's merge is the release. Two routes (SAFETY.md "Release routes"): evaluated (verdict Accepted), or human release on measured evidence for a Conditional proposal (draft the evidence with `release_evidence.py IP-#### --repo <project> --since <date> --write`, which measures the window with the proposal's bench and checks every frozen guardrail; then `evaluate.py release-check IP-#### --decision <ID>`). After the merge `improve.py verify` re-checks it on the trusted ref (CI: `.github/workflows/collab-checks.yml`). |
| 11 Monitor | script | next cycles' snapshots compared with the frozen baseline |
| 12 Consolidate | IMPROVER | `improve/LESSONS.md` (framework, `F-###`) or an entry of the project's shared memory (`memory.py add`), with `Status`, `Evidence`, `Enforced by` |

`python scripts/collab/improve.py cycle` runs steps 1-2 and checkpoints `loop-state.json`. `improve.py next` prints the next step for every open proposal, so a new session can resume without chat history. `improve.py status` lists proposals and their states.

## When to run a cycle (triggers)

Cheap, rule-based triggers; no model call is needed to decide:

- at every job close (the close check runs `improve.py cycle`);
- when the human gives process feedback ("you asked too much", "this keeps breaking") — run a cycle, then write a manual proposal if no detector covers it;
- on `loop.limit_reached`, `agent.failed` or repeated `state.reconciled` events;
- manually: `improve.py cycle`, or `improve.py propose DET-XXX-01` to draft one detector's proposal past the per-run cap.

Detectors only *draft*; the per-run cap, the open-proposal cap and signature de-duplication (`budgets.json`) keep the loop from flooding the team with proposals.

## Where things live

| What | Path | Owner |
| --- | --- | --- |
| Acceptance rules, protected paths | `gate.json` | HUMAN_OWNER (protected) |
| Budgets, stop rules, session limits | `budgets.json` | HUMAN_OWNER (protected) |
| Detectors and thresholds | `detectors.json` | changed through proposals |
| Event vocabulary | `event-types.json` | changed through proposals |
| Reference prices | `pricing.json` | HUMAN_OWNER; reference only, not spend |
| Proposals, experiments, snapshots, signals, loop state | `proposals/`, `experiments/`, `metrics/`, `signals.ndjson`, `loop-state.json` | project data; never copied to other projects |

The template repository keeps its own framework history in `framework/improvements/` (`COLLAB_IMPROVE_DIR=framework/improvements`) so it is not copied into projects. When a repository contains `framework/improvements/` and the variable is not set, the scripts stop instead of guessing: in the template the variable was forgotten (proposals would land in the shipped `.ai-collab/improve/`); in a project created with "Use this template" the folder is the template's history and should be removed.

## Viewing results

- `python scripts/collab/metrics.py show` — the latest snapshot: workflow, autonomy, bookkeeping, tokens, reference cost.
- `python scripts/collab/bench/run_kinds.py --repo <project> [--since D] [--until D] [--runs]` — executor runs by kind (clarification stop, first implementation, rework), stops by reason code (`scope`, `spec`, `other`) and input tokens per kind. Every snapshot carries the same numbers under `executor_runs`. A run is labelled by how it ended: one that implemented and then ended `NEEDS_CLARIFICATION` or `BLOCKED` is a stop or a blocked run, not an implementation.
- `python scripts/collab/contract_check.py TASK-### [--rev REV] [--limit N] [--all]` — scope pre-check of a contract (IP-0002 option E): the tracked files that name a file under Allowed Files and are not allowed themselves, tests first, at most 15. The orchestrator runs it before a contract is confirmed (`ORCHESTRATOR_PROMPT.md` "Contract Writing Rules"). `python scripts/collab/bench/contract_replay.py --repo <project>` replays it on past contracts.
- `experiments/IP-####/result.md` — verdict and every check.
- Token and cost: snapshots record measured tokens per tool and model. `reference_cost` converts Claude usage with `pricing.json`; it is the pay-as-you-go equivalent, NOT what a subscription costs. Codex tokens are reported without a price.

## Release, versioning and rollback

- The framework version is `.ai-collab/FRAMEWORK.json`; `framework-manifest.json` holds the hash of every framework-owned file.
- A project upgrades with `python scripts/collab/fwversion.py upgrade --template <template checkout>` (dry run first, then `--apply`, then one commit). Files the project changed itself are never overwritten; they are listed for review and are the candidates for upstream feedback (`fwversion.py status`).
- A running job keeps its framework: upgrade between jobs, record the version in the job's first event.
- Rollback: `git revert` the upgrade commit in the project; in the template, revert the release merge and bump the patch version.
- Pilot a candidate framework on a real project in a separate worktree of that project (`../<project>.fw-pilot`, branch `trial/fw-<version>`), never in the project's main checkout.

## Pause and resume

`python scripts/collab/improve.py pause --note "why"` / `resume`. State is in files; nothing is lost.

## Adding another project

Install the framework by running `python <template>/scripts/collab/init.py` in the repository (it shows the changes and asks once; `--yes` for scripts; do not keep the template's `framework/` folder). Its own ledgers start empty under `.ai-collab/improve/`. Its improvement proposals with `Scope: framework` are offered upstream by opening a proposal in the template's `framework/improvements/` that cites the project's snapshot and result files.
