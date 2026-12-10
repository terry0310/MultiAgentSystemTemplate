# FRAMEWORK LESSONS

Lessons about the collaboration framework itself, each backed by an improvement experiment in the template's `framework/improvements/`. This file is framework-owned: `fwversion.py upgrade` replaces it, so every project gets new lessons. Project lessons go to [../MEMORY.md](../MEMORY.md). Search both with `python scripts/collab/memory.py search <words>`; do not read either file whole.

## Lessons

### F-001 Test and build output floods the agent's context and can hide failures

- Status: validated-framework
- Scope: framework
- Symptom: executor runs carry hundreds of KB of passing-test lines and stack traces; long outputs get truncated by the agent tool, sometimes in the middle where a failure line was.
- Root cause: noisy commands print straight into the conversation; nothing separates the evidence a developer needs from the rest.
- Solution: run tests, analyzers and builds through `scripts/collab/summarize.py run --log <file> -- <command>`; read the full log only when the summary is not enough.
- Applies when: any command whose output can exceed a few KB. Not when: interactive commands, or output that is itself the deliverable.
- Evidence: improvement IP-0004, replay of 835 recorded test/analyze/build outputs plus 345 unseen verifier logs: emitted bytes -66 % / -92 %, failure-line recall 100 % on both (attempt 1 was rejected at 97.6 % / 70.6 % recall; the fix was to never cap failure-header lines). Verdict Conditional only because the bootstrap cycle could not commit the frozen spec to the trusted ref first. Then measured in framework trial 1: 24 measured runs by all three executors, full logs 1.77 MB, printed 0.10 MB (-94 %), no failure signal lost (`framework/TRIAL-1.md`). Released 2026-12-10 through the human release route (FD-0003), after framework 1.1.2 (FD-0005) made the evaluator check that the spec preceded the candidate.
- Enforced by: `scripts/collab/summarize.py`; EXECUTOR_PROMPT "Working Rules"; VERIFIER_PROMPT "Rules".
- Source: pilot project codex logs, 2026-11-14..12-10.
- Last validated: 2026-12-10

### F-002 A lesson written as prose did not stop the same mistake

- Status: unverified
- Scope: framework
- Symptom: event timestamps had to be corrected again (six correction commits in two days) after a memory entry already said "take the time from the system clock".
- Root cause: the rule depended on the model remembering it at the moment it typed a JSON line; nothing executed it.
- Solution: turn recurring bookkeeping rules into tools (`scripts/collab/event.py` stamps the time and checks the vocabulary) and lints, and name the tool under `Enforced by` in the memory entry.
- Evidence: improvement IP-0005 (replay: event anomalies 3.3 -> 0.6 per 100 events; verdict Conditional until a pilot job measures correction commits).
- Enforced by: `scripts/collab/event.py`; `memory.py lint` flags validated entries without an enforcing asset.
- Source: pilot project git history and MEMORY.md, 2026-11-15..12-10.
- Last validated: 2026-12-10

### F-003 One long orchestrator session costs more than several short ones

- Status: validated-framework
- Scope: framework
- Symptom: the orchestrator's context grows to 300-900 K tokens; every later call re-reads it.
- Root cause: the rule "end the session at a phase boundary" existed but the model cannot see its own context size, so it never acted on it.
- Solution: `scripts/collab/context_guard.py` (Claude Code PostToolUse hook) reminds the orchestrator at a `collab` commit once context passes the limits in `improve/budgets.json`; recover in a new session from STATE.md + CONTEXT.md.
- Evidence: improvement IP-0001: counterfactual on 24 sessions / 7,225 calls estimates -57 % context tokens (-46 % to -60 % for limits 250 K to 100 K). Then measured in framework trial 1: the guard fired once in each of 3 orchestrator sessions, mean context 134 K vs a 422 K median in comparable jobs, no recovery mistakes (`framework/TRIAL-1.md`). Released 2026-12-10 through the human release route (FD-0003).
- Enforced by: `scripts/collab/context_guard.py`, `.claude/settings.json`.
- Source: pilot project Claude Code transcripts, 2026-10-28..12-10.
- Last validated: 2026-12-10
