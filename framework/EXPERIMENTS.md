# Improvement cycle 1 — experiment report

Cycle run 2026-12-10 on the pilot project's records. All result files are in `framework/improvements/experiments/`; re-run any of them with the commands below (set `COLLAB_IMPROVE_DIR=framework/improvements`).

## Discovery (automatic)

`detect.py` on the baseline snapshot fired 9 of 10 detectors and drafted 3 proposals (per-run cap), ranked by severity; 2 more were drafted with the manual trigger (`improve.py propose`), then the open-proposal cap (5) blocked a sixth (DET-FAIL-01), as designed.

| IP | Detector | Outcome |
| --- | --- | --- |
| IP-0001 | DET-CTX-01 orchestrator context | Conditional (estimated) |
| IP-0002 | DET-REWORK-01 multi-round tasks | Deferred (causes handled by IP-0003 and pre-dispatch checks); reopened 2026-12-14, Proposed; stage 1 (measurement of executor runs by kind, framework 1.2.6) done; stage 2 (scope pre-check of a contract, by replay on the pilot's 79 contracts): attempt 1 Accepted (27 of 38 outside files listed, 11 of 16 contracts hit, at most 15 files per list), tool in framework 1.2.7; released with the contract rule in framework 1.2.8 (FD-0009) |
| IP-0003 | DET-Q-01 questions without recommendation | Proposed; policy part needs HUMAN_OWNER |
| IP-0004 | DET-OUT-01 command output volume | Accepted on attempt 2 (attempt 1 Rejected); **Conditional** after evaluator hardening (provenance); **Released** on framework trial 1 evidence (FD-0003) |
| IP-0005 | DET-BOOK-01 bookkeeping | Conditional (replay passed; pilot metric missing) |
| IP-0006 | manual (HUMAN_OWNER feedback) attribution | Conditional (2 of 4 targets, all guardrails; attempt 1 Rejected); **Released** on the evidence of the pilot's two jobs after the trial (FD-0008, 2026-12-14) |
| IP-0008 | Manual: contract scout (option F of IP-0002) | Deferred (HUMAN_OWNER, 2026-12-14) until the scope pre-check of IP-0002 has been measured on two pilot jobs; the merged spec is withdrawn and must be replaced before any candidate is built |

## IP-0004 Tool-output summarisation (replay-measured)

Spec frozen before evaluation (`b21721ed…`): bytes -50 % on development and holdout sets; guardrails: 100 % failure-line recall on both, 100 % of failing samples fully kept; min 100 samples; 2 attempts. Ground-truth failure lines are defined in the bench with tool-specific rules, separate from the summariser's patterns.

| Variant | Dev samples | Dev bytes | Dev recall | Holdout (345 unseen verifier logs) bytes | Holdout recall | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| Raw output (baseline) | 835 | 4,517,699 | 1.000 | 18,904,050 | 1.000 | — |
| Generic head/tail truncation at 40 KB (reference) | 835 | — | 0.994 | — | — | — |
| Attempt 1: summariser v1 (120-line cap) | 835 | 1,508,479 (-66.6 %) | 0.976 | 1,475,549 (-92.2 %) | **0.706** | **Rejected** |
| Negative control: last 20 lines | 835 | 838,328 (-81.4 %) | 0.489 | — | 0.226 | Rejected |
| Attempt 2: v2 (failure headers never capped; short outputs pass through) | 835 | 1,532,384 (-66.1 %) | **1.000** | 1,430,069 (-92.4 %) | **1.000** | Accepted, then **Conditional** under the hardened evaluator (spec not on trusted ref) |

Learned: the holdout caught a generalisation failure the development set hid; capping lines by count is unsafe for failure output. Caveat: bytes are what commands emit; the agent tool truncates long output itself, so model-token savings are smaller than the byte savings and were not measured. Small analyzer outputs grew slightly (65 KB -> 72 KB total) because of the summary header.

Re-run: `python scripts/collab/bench/tool_output.py --logs <project>/.ai-collab/logs --holdout <project>/.ai-collab/logs --out framework/improvements/experiments/IP-0004/attempt-2 && python scripts/collab/evaluate.py run IP-0004 --attempt 2`

## IP-0005 Event writer (replay-measured + pilot metric pending)

| Metric | Baseline | Candidate | Target | Met |
| --- | --- | --- | --- | --- |
| Event anomalies per 100 events (2,200 events) | 3.32 | 0.59 | -70 % | yes (-82 %) |
| Events lost | 0 | 0 | guardrail = 0 | yes |
| Collab commits that only fix bookkeeping | 1.16 % | no data | -50 % | needs a pilot job |

Verdict **Conditional**. The remaining 0.59 are 13 one-off types written with `--allow-new`; they would be refused without it.

## IP-0001 Orchestrator session guard (estimated)

Counterfactual on 24 real sessions (7,225 calls, 934 collab-commit boundaries): end the session at the first boundary after context > limit; a new session starts at the measured recovery context R = 71,974 tokens and pays 6 recovery calls plus R tokens of cache writes per restart.

| Soft limit | Restarts | Context tokens | Change |
| --- | --- | --- | --- |
| none (actual) | 0 | 2,336,528,254 | — |
| 250 K | 47 | 1,252,513,958 | -46.4 % |
| 150 K (chosen) | 120 | 999,025,483 | -57.2 % |
| 100 K | 283 | 947,407,170 | -59.5 % |

Reference cost of orchestrator context at 150 K: $467 -> $267 (input side, Opus 5.5 prices; restart writes at the 1-hour cache-write rate). Verdict **Conditional**: estimates cannot accept. Not modelled: re-orientation mistakes after a restart, extra human "continue" turns. The pilot job must measure context per call, `state.reconciled` events and human corrections. The hook itself was tested on a real 398 K-token transcript (it injected the reminder; bad input and a missing transcript exit 0).

## IP-0006 Attribution of tokens and time (measured, added 2026-12-10)

Manual proposal after the HUMAN_OWNER asked whether per-task token/time data needs an external tool such as ccusage. It does not: the data is on disk; `metrics.py` lacked the join. Spec frozen and committed (`559d0bc`) before any candidate code.

| Metric | Attempt 1 | Attempt 2 | Target / guardrail |
| --- | --- | --- | --- |
| Subagent tokens attributed to a task | 0.896 | 0.896 | >= 0.9 (missed) |
| Main-session tokens attributed to a job | 0.980 | 0.980 | >= 0.7 |
| Tasks with a measured run duration | 0.966 | 0.966 | >= 0.8 |
| Codex runs with an identified model | 0.634 | 0.888 | >= 0.9 (missed) |
| Subagent agreement with meta.json (194 pairs) | 1.000 | 1.000 | >= 0.95 |
| Main-call agreement with task IDs in tool inputs (1,685 calls) | 0.887 | 0.887 | >= 0.8 |
| Token conservation error | 0 | 0 | = 0 |
| Unit tests passing | 0.909 | 1.000 | = 1.0 |

Attempt 1 Rejected (a test-isolation bug: the caller's `COLLAB_IMPROVE_DIR` leaked into the tests). Attempt 2 Conditional. The unattributed subagent share is job-level verification and unrelated chores; it was deliberately not forced onto a task, and the target is recorded as mis-specified. The HUMAN_OWNER approved the revised metric (task or job) without a new experiment round; it is measured in production (first value 0.9999) and watched by DET-ATTR-01/02. Codex prices were then looked up on the official OpenAI pages and recorded in `pricing.json`: gpt-6.1-sol reference cost $64.56 exact (68 runs) + $34.92 lower bound (50 runs), 16 runs unpriced. The task contract's declared model matched the actual Codex model in 68 of 68 runs where both were known.

## Knowledge reuse by new sessions (measured, 3 headless Haiku sessions in the pilot worktree)

1. Executor role, before the fix: used `summarize.py` and `event.py` correctly from the role contract, but could not see the new framework lesson: `MEMORY.md` is project-owned, so upgrades never deliver framework lessons. **Defect found by the loop's own verification.**
2. Fix: framework lessons moved to `improve/LESSONS.md` (`F-###`, framework-owned), `memory.py` searches both files.
3. Orchestrator role, after the fix: cited F-001 from `LESSONS.md` via `memory.py`, the relevant project lessons, and chose a lane from `WORKFLOW_ROUTING.md`.

## Pilot compatibility (worktree `<project>.fw-pilot`, branch `trial/fw-1.1.0-rc.1`)

- `fwversion.py status`: 53 same, 5 outdated, 25 missing, 4 changed by the project (left untouched), 2 project-only scripts (upstream candidates).
- `upgrade --apply`, then: 24/24 unit tests pass, `collab-lint.sh` clean, `memory.py lint` 0 problems on the project's 12 lessons, `improve.py cycle` ran twice (idempotent: second run recorded recurrences, no duplicates). The pilot's `main` untouched.
- Bug found and fixed during the pilot: snapshot names collided within one minute.

## Independent review and evaluator hardening

Codex CLI (different model family, read-only sandbox) reviewed commit `839d0b2` and reported 8 findings, 7 of them ways an improver could obtain Accepted or change protected files without approval (`framework/improvements/REVIEW-839d0b2-codex.md`). All were accepted and fixed: protected paths are read from the base ref plus built-ins; git errors fail closed; approvals need an exact HUMAN_OWNER/accepted row naming the paths; gate guardrails apply even when a spec omits them; unknown data kinds are rejected; a spec without guardrails cannot accept; the frozen spec must be committed on the trusted ref (`gate.json` `trusted_ref`) before the candidate, else at most Conditional; `improve.py set ACCEPTED` recomputes the verdict instead of trusting `result.json`; question de-duplication respects per-session numbering. 7 regression tests added (31 total, all pass).

Re-evaluation with the hardened evaluator: IP-0004 Conditional (provenance), IP-0005 Conditional, IP-0001 Conditional. No result data changed. Remaining known gap: baseline/candidate files are produced by bench scripts the improver can run; a determined improver could still fabricate them. SAFETY.md forbids it, and the release step is where a human (or a second evaluator re-running the bench from a clean checkout) closes it.

Provenance ordering (framework 1.1.2, HUMAN_OWNER decision FD-0005): the check above only asked whether the frozen spec is on the trusted ref *now*. The 1.1.0 release squashed the development history, so IP-0004's spec and its results reached `main` in the same commit (`d870328`, merged by `09239ed`) and the evaluator then recomputed Accepted, although the spec was never approved before the candidate was built. The evaluator now also requires every commit that adds the candidate file to strictly descend from the first commit on the trusted ref's first-parent history that holds the frozen spec (for a spec merged from a branch, that is the merge). A candidate not yet committed is being built after the approval and passes; git errors fail closed. Re-evaluation: IP-0004 Conditional (candidate `d870328` does not come after `09239ed`); IP-0001, IP-0005 and IP-0006 unchanged (Conditional). 4 regression tests added (47 total, all pass); 2 of them fail on the 1.1.1 evaluator.

## Cost of this improvement cycle (measured)

This session (Opus 5.5): 117 API calls, 30.8 M cache-read, 0.39 M cache-write, 0.19 M output tokens; reference cost $12.96 at the time of measurement (subscription plan: not actual spend). Probe sessions: 13 Haiku calls. All benches and evaluations: 0 model tokens. The analysis session itself ran with a 267 K mean context, i.e. it shows the problem IP-0001 addresses.
