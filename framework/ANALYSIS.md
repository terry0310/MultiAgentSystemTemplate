# Analysis: how the framework actually performed on a real project

Written 2026-12-10 for the maintainers of MultiAgentSystemTemplate. Evidence comes from a pilot project (a desktop app built with this framework from 2026-10-28 to 2026-12-10). Only aggregated counts appear here; product details stay in the pilot repository. Every number is labelled **measured** (counted by a script from real files), **estimated** (a model on measured data), or **judged** (an analyst's reading of a sample).

The scripts that produced the numbers are part of the deliverable (`scripts/collab/metrics.py`, `bench/*.py`), so every figure can be re-run: `python scripts/collab/metrics.py show framework/improvements/metrics/snapshot-20261210-pilot-baseline.json`.

## 1. Environment (measured)

Windows 10 Home 19045, VS Code, Claude Code 2.1.306, Codex CLI 0.171.0, Git 2.56.1, Python 3.10.9, Node 26.13. The template and the pilot are separate repositories; the pilot received the template by copying `.ai-collab/`, entry files and `scripts/`, without a version record. Its protocol files were byte-identical to the template except `INTAKE.md`, `RUNBOOK.md`, `WORKTREES.md` (project bindings) and three improved VM/UI scripts that never went back upstream.

## 2. Architecture as built (before this change)

A file-based protocol: Markdown role contracts (orchestrator, executor, reviewer, verifier), state files (`STATE`, `CONTEXT`, `BOARD`, `DECISIONS`, `UI-DECISIONS`), an append-only `events.ndjson`, git worktrees per task, a UI policy with delegated decision classes (A1-A4 / B), a cross-project `MEMORY.md`, and tier-2 adapter scripts. Strong points that this work reuses rather than replaces: write-ahead state, session recovery from files, separated powers (executor cannot close, reviewer cannot rule), worktree isolation, tiered reading rules.

| Capability | State before |
| --- | --- |
| Task state, recovery, handoff | Exists, works (recovery happened many times without loss) |
| Review, verification, arbitration | Exists, works |
| Experience memory | Exists as prose (`MEMORY.md`), manual, unversioned; no status, no search |
| Reflection / retrospective | Exists as an instruction at job close; not measured |
| Token discipline | Exists as rules (tiered reading, short sessions); not measured, not enforced |
| Metrics, token accounting | Missing |
| Problem detection, proposals, experiments, acceptance gate | Missing |
| Framework versioning, upgrade, rollback, upstream feedback | Missing (copy by hand) |
| Adaptive workflow | Partial: Standard vs UI only |

## 3. The actual workflow (measured from 2,200 events, 1,286 commits, 28 orchestrator sessions, 134 executor runs)

Request -> intake questions -> job with acceptance criteria -> tasks (59 with rounds) -> Codex executor in a worktree -> Claude subagent reviewer/verifier -> arbitration -> more rounds -> human acceptance (often with amendments) -> merge request.

Differences between the documented and the actual process:

| Documented | Actual |
| --- | --- |
| Prefer several short sessions; end at phase boundaries | 24 long orchestrator sessions; weighted mean context **320 K tokens per call**; 15 sessions averaged > 200 K; max 932 K (measured) |
| Tiered reading keeps context small | Ledgers grew to 617 KB (events), 234 KB (UI decisions), 216 KB (decisions) (measured) |
| Questions only when the answer changes what gets built | **434 question IDs** in 26 working days (~7 per task); 69 % answered with option A; only 31 % of questions stated a recommendation (measured; recommendation detection is a regex, approximate) |
| Events as valid JSON lines with consistent types | 93 distinct event types, 16 aliases of canonical ones, 73 anomalies (measured) |
| Lessons in MEMORY.md prevent recurrence | Lesson "take timestamps from the system clock" recorded 2026-11-15; six timestamp-correction commits on 2026-12-09/10 (measured) |
| Rounds per task driven by review findings | 30 of 59 tasks needed > 1 round; causes of extra rounds: tool/environment failure 33 %, NEEDS_CLARIFICATION 27 %, review findings 13 %, verification failure 11 % (measured counts, keyword attribution) |
| UI policy delegates routine choices | UI tasks: 2.03 rounds / 4.65 dispatches per task vs Standard 1.46 / 3.12 (measured) |

## 4. Token and cost profile (measured; cost is reference API price, NOT what a subscription costs)

| Source | Calls / runs | Input side | Output | Reference cost |
| --- | --- | --- | --- | --- |
| Claude Opus orchestrator (main) | 7,096 calls | 2.26 B cache reads, 20.9 M cache writes | 7.54 M | $769 |
| Claude Sonnet subagents (review/verify/UI) | 5,658 calls | 509 M cache reads, 22.3 M writes | 2.71 M | $167 |
| Claude Fable (main, some sessions) | 343 calls | 118 M cache reads | 0.70 M | $96 |
| Codex executor | 134 runs (7 failed/incomplete) | 478 M input (97 % cached), 14.0 M uncached | 2.64 M (+0.72 M reasoning) | not priced |

Total Claude reference cost $1,034 over the period. The single largest item is the orchestrator re-reading its own long context (cache reads $451). Codex runs: median 2.85 M input per run, 54.6 MB of command output emitted to the executor, of which file reads 51 %, searches 25 %, build 8 %, tests 7 % (command-text classification, approximate). Prices: `.ai-collab/improve/pricing.json` (source and date inside). Subscription plans make actual spend a fixed fee plus usage-limit exhaustion; the usage limit stopped Codex mid-task 4 times (measured).

## 5. Problems found (ranked)

Ranking is ordinal: severity first, then breadth of impact and strength of evidence. No weighted score across different units is used.

| ID | Problem | Kind | Evidence | Impact | Fix status |
| --- | --- | --- | --- | --- | --- |
| P1 | Orchestrator sessions run long; context re-read every call | Framework, workflow + cost | Section 3/4 (measured) | Largest cost item; slower turns | IP-0001: hook built; released on trial-1 evidence (FD-0003) |
| P2 | No measurement of the process at all, so P1/P3/P4 were invisible and rules drifted from practice | Framework, self-improvement | Section 2 | Root cause of most others | Fixed: metrics, detectors, loop |
| P3 | Many human questions without recommendation or class; delegable choices asked | Framework protocol + project standing rule | Section 3 (measured), sample of 29: ~52 % delegable (judged) | Human time, stalls | IP-0003: question protocol and logging built; delegation level is the owner's decision |
| P4 | Rework driven by tool/environment failures and spec gaps, not code quality | Framework workflow | Section 3 (measured, attribution approximate) | 52 % of tasks multi-round | IP-0002 deferred into IP-0003 + pre-dispatch checks in WORKFLOW_ROUTING.md |
| P5 | Noisy command output in executor context; truncation can hide failure lines | Framework, cost + quality | 54.6 MB emitted; head/tail truncation would drop 9 of 1,456 failure lines (measured on replay) | Tokens; missed evidence | IP-0004: summarize.py; released on trial-1 evidence (FD-0003) |
| P6 | Hand-written bookkeeping (events, timestamps); prose lessons do not stop recurrence | Framework | 73 anomalies; 6 correction commits after the lesson existed (measured) | Correction commits, unreliable metrics | IP-0005: event.py, Conditional |
| P7 | No framework version; project improvements never flow back; framework lessons cannot reach existing projects | Framework release process | Drift check found 4 locally improved files + 2 project-only scripts (measured) | Lost improvements, duplicated fixes | Fixed: FRAMEWORK.json, manifest, fwversion.py, LESSONS.md |
| P8 | Ledgers grow without bound and are read whole | Framework, cost | 617/234/216 KB files (measured) | Context cost on every read | Partly: memory.py search; DET-LEDGER-01 open |
| P9 | Template references a non-existent MEMORY entry (`M-008`) | Framework doc bug | ORCHESTRATOR_PROMPT (measured) | Confusion | Fixed |
| P10 | 78 retained worktrees, 646 MB tmp, 107 MB logs in the pilot | Project hygiene | Measured | Disk, slower git | Project decision (owner keeps worktrees by rule); not changed |

Tool/model limits (not framework problems): Codex usage limits, Windows file locks from running test processes, Codex tool-output truncation policy.

## 6. Research: techniques considered

Based on the published papers and docs as known to the analyst; links were not re-fetched in this session.

| Technique | Idea | Used here? | Why |
| --- | --- | --- | --- |
| Reflexion (Shinn et al., 2023) | Verbal self-reflection stored as memory for the next attempt | Partly | The proposal analysis step is a reflection, but the pilot shows prose memory alone does not stop recurrence (F-002), so reflections must end in an executable asset. |
| Voyager (Wang et al., 2023) | Skill library of verified, reusable programs | Yes, as "Enforced by" | Validated lessons point at scripts/hooks (F-001..F-003); scripts are the skill library. |
| Agent Workflow Memory (Wang et al., 2024) | Induce reusable workflows from past trajectories | Partly | Lanes in WORKFLOW_ROUTING.md plus per-lane metrics; workflows change only through evaluated proposals. |
| DSPy / TextGrad / STOP / ADAS | Automatic prompt or agent-design optimisation against a metric | Not adopted now | They need many evaluated runs of the same task; a real development job costs hours and a human. Kept as a future option once a replayable task benchmark exists. |
| Experience replay / historical task replay | Re-run recorded data under a new policy | Yes | `bench/tool_output.py`, `bench/events.py`, `bench/sessions.py` replay real logs. |
| Multi-objective / Pareto acceptance | Do not collapse unlike metrics into one score | Yes | `gate.json`: guardrails must hold, targets must move; no weighted sum. |
| Observability, token accounting | Measure per role, model, stage | Yes | `metrics.py` (dedup by message id, cache-aware). |
| Adaptive model routing, local models (Ollama) | Cheaper models for simple steps | Not changed | No measured evidence yet that a cheaper model holds quality on this project's tasks; MODELS.md already has effort levels. A lane-based experiment is the next step. |
| Context compaction / caching | Smaller or reused context | Yes (session guard), compaction as fallback | P1. |

## 7. What was not available

- No per-task wall-clock time or per-stage token split for Claude (usage is per call, not tagged with task ID); planning vs execution time is therefore not reported. (Largely resolved later on 2026-12-10 by IP-0006: per-task run time, subagent tokens per task/job/stage, main-session tokens per job.)
- No recommendation/answer pairs logged historically, so autonomy improvements cannot be replayed; the new question protocol starts collecting them.
- Codex pricing for the models used was not available; Codex is reported in tokens only. (Resolved later on 2026-12-10 by IP-0006 and the official OpenAI price pages; see EXPERIMENTS.md.)
- Quality of the product (defect rate after release) is not observable from these records; review and verification outcomes are the available proxies.
