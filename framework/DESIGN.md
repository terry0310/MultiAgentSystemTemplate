# Design: self-improvement for the collaboration framework

Written 2026-12-10 for maintainers. Motivation and evidence: [ANALYSIS.md](ANALYSIS.md). Operating manual: [.ai-collab/improve/README.md](../.ai-collab/improve/README.md).

## Principles

1. Measure before changing; every number labelled measured / estimated / judged.
2. Deterministic scripts for everything that is counting, comparing or checking; a model only for diagnosis and building candidates.
3. The improver never controls its own acceptance: frozen spec, rule-based evaluator, protected gate, human release.
4. Lessons end in an executable asset (script, hook, lint, clause), because prose did not prevent recurrence in the pilot.
5. Minimal complexity: no new agents, services or databases. One new role contract (IMPROVER), which any existing agent can take in a separate session.

## Architecture

```
project work (unchanged roles)                         template repo
  events.ndjson, git, tool logs, transcripts             framework/improvements/
          |                                                  (framework-level IPs,
          v                                                   experiments, snapshots)
  metrics.py ──> snapshot (counts only) ──> detect.py ──> signals.ndjson
                                               |  (rules, caps, dedup by signature)
                                               v
                                         proposals/IP-####.md  (DRAFT)
                                               |  IMPROVER (model): root cause, options
                                               v
                       spec.json ──freeze (sha256 in proposal)──> candidate on improve/IP-#### branch
                                               |
                            bench/*.py or pilot job -> attempt-N/{baseline,candidate}.json
                                               v
                     evaluate.py run (gate.json rules) + guard (protected paths)
                                               v
               Accepted / Conditional / Rejected / Deferred / Inconclusive
                                               | (human approval for release)
                                               v
         FRAMEWORK.json + manifest + CHANGELOG ──fwversion.py upgrade──> projects
                                               |
                               LESSONS.md (F-###, shipped)  /  MEMORY.md (M-###, project)
```

Persistent state: `loop-state.json` (cycle checkpoints, status history), proposal files (status line), experiment folders, signals. Every step is a file write followed by a commit, so any session resumes with `improve.py next`.

## Components

| Component | File | Notes |
| --- | --- | --- |
| Observability | `scripts/collab/metrics.py` | Events, git, Codex JSONL usage, Claude transcripts (dedup by message id; cache reads/writes separated), ledgers, per-lane stats, question protocol, reference cost, executor runs by kind (clarification stop, first implementation, rework) with stops by reason code. No content copied. |
| Event writer | `scripts/collab/event.py` | System clock, canonical vocabulary (`improve/event-types.json`), alias mapping, check mode; a clarification stop is refused without a reason code. |
| Detection | `scripts/collab/detect.py`, `improve/detectors.json` | Threshold rules on snapshot paths (`len:`, `max:`, `ratio:`); severity ranking; per-run and open-proposal caps; signature de-duplication; cooldown after rejection. |
| Proposal schema | `improve/templates/PROPOSAL_TEMPLATE.md` | Status, signature, evidence (auto), root cause, hypothesis, options table on four axes, impact and cost, plan, acceptance, rollback, outcome. |
| Loop driver | `scripts/collab/improve.py` | `cycle`, `next`, `status`, `set` (checked transitions; ACCEPTED requires an Accepted result), `propose` (manual trigger), `pause/resume`. |
| Evaluation | `scripts/collab/evaluate.py`, `improve/gate.json` | `freeze`, `run --attempt N`, `guard`. The frozen spec must be on the trusted ref before the candidate (every commit adding the candidate descends strictly from the first first-parent commit of the ref holding the spec, FD-0005); protected paths come from the base ref plus built-ins; git errors fail closed; gate guardrails apply even if a spec omits them; unknown data kinds are rejected. Guardrails absolute or vs baseline; targets relative/absolute; min samples; data kind caps (estimated -> at most Conditional); max attempts; partial success -> Conditional. |
| Benches | `scripts/collab/bench/` | Replay harnesses that produce baseline/candidate files from real logs. |
| Token hygiene | `summarize.py`, `context_guard.py` | Tool-output summariser (never drops failure headers); PostToolUse hook for orchestrator context. |
| Knowledge | `memory.py`, `improve/LESSONS.md`, `MEMORY.md` | Status lifecycle, `Enforced by`, search instead of whole-file reads, lint (missing fields, duplicates, staleness, validated without enforcement). |
| Adaptive workflow | `WORKFLOW_ROUTING.md` | Lanes QUICK / Standard / UI / HIGH_RISK, pre-dispatch checks from the rework analysis, deterministic-first list; lane recorded per task and measured. |
| Decision delegation | `ASSIGNMENT.md` "Decision Delegation", ORCHESTRATOR "Asking The Human Owner" | strict / standard / broad; question format with class and recommendation; answers logged; DET-DELEG-01 proposes widening, the owner decides. |
| Versioning | `FRAMEWORK.json`, `framework-manifest.json`, `fwversion.py`, `framework/CHANGELOG.md` | framework vs seed ownership; status/upgrade/drift; git-history fallback for projects without a manifest. |
| Safety | `improve/SAFETY.md`, `gate.json` protected paths, `budgets.json` | What the improver may and may not change; approval levels; stop rules. |
| Release routes | `gate.json` `release_routes`, `evaluate.py release-check`, `improve.py set RELEASED --decision` | Evaluated (verdict Accepted) or human release on measured evidence for a Conditional proposal (FD-0001); both need a HUMAN_OWNER decision row naming the proposal. |
| Release on merge, CI | `gate.json` `release_mode`, `improve.py verify`, `evaluate.py guard --approved auto`, `.github/workflows/collab-checks.yml` | FD-0006: decision, evidence and `RELEASED` in one change read from `HEAD`; the HUMAN_OWNER's merge is the release; `verify` re-checks every release on the trusted ref and refuses edited decision rows; CI runs tests, the guard (a protected change needs a HUMAN_OWNER row added by the same change) and `verify` on pull requests and pushes to `main`. `two_step` keeps the old order. |

## Multi-objective acceptance

Guardrails (must hold, any regression rejects): failure-signal recall, test pass rate, acceptance criteria, safety rule violations, plus spec-specific ones. Targets (must move by the frozen minimum). Verdict rules in `evaluate.py judge()`. No weighted total score: metrics in different units are never added. Trade-offs that a spec cannot express (for example more tokens for fewer human questions) are written in the proposal's options table and decided by the human at release.

Cost-benefit: proposals record implementation, evaluation and maintenance cost and expected long-term benefit; token-saving proposals report reference cost before/after (input side) and the break-even is immediate for zero-model-cost scripts. Quality/autonomy proposals are judged on their own metrics without a token-payback requirement.

## Self-improvement of the loop itself

Detectors, thresholds, bench scripts, the event vocabulary and the proposal template can be changed by proposals like any other framework file (the fresh-session test in this cycle found and fixed a defect in knowledge distribution this way: framework lessons moved to `LESSONS.md`). The gate, budgets, safety file, evaluator and role hard rules are protected paths and change only with a HUMAN_OWNER decision. No unbounded recursion: attempt limits, proposal caps, cooldowns and a token budget per cycle.

## Isolation and release

| Environment | Where |
| --- | --- |
| Product development | the project's main checkout and its task worktrees (unchanged) |
| Framework development | template branch in a sibling worktree (`../MultiAgentSystemTemplate.<name>`) |
| Improvement experiment | `improve/IP-####` branch in its own worktree; benches read logs read-only |
| Pilot on a real project | `../<project>.fw-pilot` worktree on `trial/fw-<version>`; never the project's main checkout |

Release: Accepted proposals + passing guard + HUMAN_OWNER decision -> merge to template `main`, set `FRAMEWORK.json` channel `stable`, tag `fw-v<version>`, CHANGELOG. Projects upgrade between jobs with `fwversion.py upgrade` (one commit; `git revert` is the rollback). A running job keeps its version. Project-local improvements (files `fwversion.py status` reports as `local` / `project-only`) are offered upstream as proposals in `framework/improvements/`.

## Implementation plan and status

| # | Phase | Deliverable | Acceptance | Status |
| --- | --- | --- | --- | --- |
| 1 | Analysis | ANALYSIS.md | Evidence for each problem, labelled | Done |
| 2 | Observability + baseline | metrics.py, baseline snapshot | Re-runnable on the pilot | Done |
| 3 | Event hygiene | event.py, vocabulary | Replay anomalies -70 %, no loss | Done (Conditional: pilot commit metric) |
| 4 | Detection + proposals | detect.py, detectors, template | Fires on baseline, caps and dedup tested | Done |
| 5 | Evaluation + gate | evaluate.py, gate.json, guard | Rejects bad candidates, moved goalposts | Done (tested, and rejected a real attempt) |
| 6 | Loop state | improve.py, loop-state.json | Resume via `next`; idempotent cycles | Done |
| 7 | Token improvements | summarize.py, context_guard.py | IP-0004 and IP-0001 Released (FD-0003, trial 1 evidence) | Done |
| 8 | Knowledge | memory.py, LESSONS.md, MEMORY fields | New session finds validated lesson | Done (verified with fresh sessions) |
| 9 | Versioning | FRAMEWORK.json, manifest, fwversion.py | Drift + upgrade on the pilot | Done |
| 10 | Adaptive workflow, delegation | WORKFLOW_ROUTING.md, ASSIGNMENT | Lane metrics; question logging | Done (effects need pilot data) |
| 11 | Pilot project | `<project>.fw-pilot`, `trial/fw-1.1.0-rc.1` | Tests, lint, loop cycle pass | Done |
| 12 | Long-term monitoring | cycle at job close | Next pilot job measures IP-0001/0003/0005 | Pending (needs the owner's next job) |

Risks: Python must be available to agents (fallback: hand-written events still pass the lint); the context-guard hook works in Claude Code only; delegation changes need the owner's decision; estimates (IP-0001) may not hold in practice.
