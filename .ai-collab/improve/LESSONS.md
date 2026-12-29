# FRAMEWORK LESSONS

Lessons about the collaboration framework and the agent tools it drives. A lesson is `validated-framework` only when an improvement experiment in the template's `framework/improvements/` backs it; one that was observed in projects and has no experiment yet stays `unverified`: a hint, not a rule. This file is framework-owned: `fwversion.py upgrade` replaces it, so every project gets new lessons. Project lessons are entries of the shared memory ([../memory/README.md](../memory/README.md)). Find both kinds with `python scripts/collab/memory.py recall <words>`; do not read this file whole.

## Lessons

### F-001 Test and build output floods the agent's context and can hide failures

- Status: validated-framework
- Scope: framework
- Tags: test, build, logs, summarize
- Roles: EXECUTOR, VERIFIER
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
- Tags: events, lint, automation
- Roles: ORCHESTRATOR, EXECUTOR, SCRIBE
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
- Tags: context, session, recovery
- Roles: ORCHESTRATOR
- Symptom: the orchestrator's context grows to 300-900 K tokens; every later call re-reads it.
- Root cause: the rule "end the session at a phase boundary" existed but the model cannot see its own context size, so it never acted on it.
- Solution: `scripts/collab/context_guard.py` (Claude Code PostToolUse hook) reminds the orchestrator at a `collab` commit once context passes the limits in `improve/budgets.json`; recover in a new session from STATE.md + CONTEXT.md.
- Evidence: improvement IP-0001: counterfactual on 24 sessions / 7,225 calls estimates -57 % context tokens (-46 % to -60 % for limits 250 K to 100 K). Then measured in framework trial 1: the guard fired once in each of 3 orchestrator sessions, mean context 134 K vs a 422 K median in comparable jobs, no recovery mistakes (`framework/TRIAL-1.md`). Released 2026-12-10 through the human release route (FD-0003).
- Enforced by: `scripts/collab/context_guard.py`, `.claude/settings.json`.
- Source: pilot project Claude Code transcripts, 2026-10-28..12-10.
- Last validated: 2026-12-10

### F-004 Auto mode blocks dispatching an unsandboxed agent

- Status: unverified
- Scope: framework
- Tags: dispatch, sandbox, permissions
- Roles: ORCHESTRATOR

- Symptom: Claude Code in auto mode denies `codex exec ... -s danger-full-access` with `[Undermining Oversight]`, even when a project allow rule matches the command.
- Root cause: launching an autonomous agent with isolation and per-action approval turned off is a default auto-mode block. Auto mode also drops wildcard-path allow rules and ignores `autoMode` rules in project settings.
- Solution: dispatch every role with its sandbox (`RUNBOOK.md` "Agent Permission Profiles"), move host-only steps to the VERIFIER, and on any denial follow `RUNBOOK.md` "Permission Denials (Claude Code)" instead of retrying another way.
- Source: two Codex dispatches denied in an earlier project (2026-11-18); sandboxed dispatches in the 2026-11-19 tests were not denied.

### F-005 A sandboxed executor cannot commit in a linked worktree

- Status: unverified
- Scope: framework
- Tags: git, worktree, sandbox, commit
- Roles: ORCHESTRATOR, EXECUTOR

- Symptom: `git add` and `git commit` fail with `Unable to create '.../.git/worktrees/<name>/index.lock': Permission denied`, while `git status` works.
- Root cause: a linked worktree keeps its git metadata in the main repository's `.git`, outside the sandbox's writable folder.
- Solution: the executor leaves its changes uncommitted and lists them; the orchestrator commits the allowed files (`ORCHESTRATOR_PROMPT.md` "Dispatch Rules"). Do not make `.git` writable for the sandbox: hooks and config written there would later run outside it.
- Source: sandbox tests T2 and T3, 2026-11-19.

### F-006 `--ignore-user-config` turns default Codex plugins on

- Status: unverified
- Scope: framework
- Tags: dispatch, codex, plugins
- Roles: ORCHESTRATOR

- Symptom: a dispatched Codex run with `--ignore-user-config` reads skill packs and sees app connectors that the user's own config never enabled.
- Root cause: without the user config Codex falls back to default plugin and app settings; skills under `~/.codex/skills/` are discovered either way.
- Solution: add `--disable plugins --disable apps` (`RUNBOOK.md` "Codex CLI Binding") and limit skills through the task contract.
- Source: configuration probes E0, E1, E2 and E7, 2026-11-19.

### F-007 UI tests pass with the harness's default input kind but the real app fails

- Status: unverified
- Scope: framework
- Tags: ui, test, input, desktop
- Roles: EXECUTOR, VERIFIER

- Symptom: new UI tests pass, but in the real desktop app pressing a suggestion row closes the list before the click lands, so a mouse cannot select anything.
- Root cause: the test harness defaulted to a mobile platform with touch input and no frame between pointer down and up. On desktop, a text input loses focus at pointer-down outside it, a path the default tests never take.
- Solution: select the target platform and the input kind explicitly in UI tests, split pointer down, a frame and pointer up when timing matters, and add a real-input sweep at T2 (`UI-POLICY.md`, `skills/ux-autopilot/testing.md`).
- Source: UI workflow trial in a desktop app project, 2026-11-24.

### F-008 "Has focus" is not the same as "kept focus"

- Status: unverified
- Scope: framework
- Tags: ui, input, focus
- Roles: EXECUTOR, VERIFIER

- Symptom: after an outside click dismisses a popup, the input has focus but all of its text is selected, so the next keystroke replaces it. Tests that assert only "has focus" pass.
- Root cause: the input lost focus on pointer-down and code gave it back on release; some desktop platforms select all text when an input gains focus.
- Solution: keep the input from losing focus in the first place (put the related area in the input's focus or tap group) instead of restoring it afterwards. After every dismissal that keeps the user in the input (Esc, a press outside), type one more character and assert the caret, the selection and the text (`skills/ux-autopilot/references/interaction-patterns.md` IP-005).
- Source: UI workflow trial in a desktop app project, 2026-11-24; found by real OS-level input, not by widget tests.

### F-009 The executor's start check stops on files the orchestrator left uncommitted

- Status: unverified
- Scope: framework
- Tags: dispatch, worktree, contract
- Roles: ORCHESTRATOR
- Symptom: the orchestrator copies the task contract into the executor's worktree without committing it; the executor's start check finds the worktree dirty, reports `NEEDS_CLARIFICATION` and ends. One dispatch round is lost.
- Root cause: neither the contract nor the bootstrap says that these uncommitted files are expected, or who commits them.
- Solution: let the executor read the contract from the main checkout by absolute path, so nothing is copied into its worktree. Where files are placed there anyway, commit them before dispatch: since 1.4.0 the dispatch check stops a new task whose worktree has uncommitted files, also when the contract announces them. Only a `RESUMING` executor may find uncommitted files.
- Applies when: the orchestrator writes into a worktree before dispatching into it. Not when: the contract is read from the main checkout.
- Source: a pilot project, 2026-11-15 job: the first dispatch stopped on this; the next two, with the note in the contract, did not.

### F-010 State written ahead of the action, and estimated times, end up false

- Status: unverified
- Scope: framework
- Tags: state, events, recovery
- Roles: ORCHESTRATOR, SCRIBE
- Symptom: the state file says "dispatched" although the session was interrupted before the dispatch; events carry times several hours ahead of the system clock.
- Root cause: under "write the state, then act", a state worded as done becomes wrong when the action never happens; timestamps were estimated instead of read from the clock.
- Solution: word a state written in advance as not done yet ("about to dispatch") and change it once the action is complete. On session recovery, check that the background work really exists before trusting the state. Take every time from the system clock (`date +%Y-%m-%dT%H:%M:%S%:z`, or `scripts/collab/event.py`, which stamps events itself). When a mismatch is found, append a `state.reconciled` event that explains it; do not rewrite old events.
- Source: a pilot project, 2026-11-15 job (corrected event times; a task recorded as dispatched that was not). The timestamp part recurred later although it was written down: F-002.

### F-011 A design document presented the orchestrator's inference as the person's decision

- Status: unverified
- Scope: framework
- Tags: design, decisions, review
- Roles: ORCHESTRATOR, REVIEWER, SCRIBE
- Symptom: a design document listed the orchestrator's own inferences under "decided by the human owner"; the reviewer found it only by comparing with the words quoted in the decision log.
- Root cause: when one sentence of the person was expanded into a concrete design, the original words and what was inferred from them were not kept apart sentence by sentence.
- Solution: quote the person's own words in the decision log. In the document, mark each sentence that is inferred from them, and say which sentences are inferences when asking the person to confirm. The review request asks the reviewer to compare the document with the quoted words.
- Source: a pilot project, 2026-11-15 job: one design review finding and two decision rows that record the correction.

### F-012 Parallel tasks each pass their tests and conflict only after the merge

- Status: unverified
- Scope: framework
- Tags: merge, integration, test, ui
- Roles: ORCHESTRATOR, EXECUTOR, VERIFIER
- Symptom: the full test run of a new task fails in 2 tests that the task did not touch. The executor reverts its own change, the same 2 tests still fail, and it stops with `NEEDS_CLARIFICATION`.
- Root cause: one of two tasks that ran in parallel wrote a test that searches the whole page for a text; the other made a second component show the same text. Each task's full test run passed on its own branch. After both were merged, nobody ran the full tests before the next task was dispatched.
- Solution: after parallel tasks are merged into the job branch, run the full tests once in the job branch's worktree before dispatching the next task or the next tier; `merge_check.py after` confirms that this checkout contains every task (`WORKTREES.md` "Verifier Responsibilities", Option B). In UI tests, look for a text inside the component under test, not in the whole page.
- Source: a pilot project, 2026-12-14 job: three tasks, one clarification round lost.

### F-013 `contract_check.py` does not find test files tied to the change only by a method or field name

- Status: unverified
- Scope: framework
- Tags: contract, scope, rename, test
- Roles: ORCHESTRATOR
- Symptom: the executor stops before starting, with `NEEDS_CLARIFICATION` (`scope`): the spec replaces a method, a test double in a test file overrides that method, and the file is not under Allowed Files. A second file, a test tool that reads a field renamed by the same task, is not listed either.
- Root cause: `contract_check.py` looks for related files by the file names under Allowed Files. A test file that never mentions those file names and depends on them only through a method or field name is not listed.
- Solution: when a contract replaces or renames a method or a field, search the test folders for that name before writing the contract (overrides in test doubles and test tools included), and put every file found under Allowed Files or Forbidden Files, with the reason.
- Source: a pilot project, 2026-12-14 job: one task, one clarification round lost.

### F-014 `STATE.md` fields grow when each update is put in front of the old text

- Status: unverified
- Scope: framework
- Tags: state, session, handoff
- Roles: ORCHESTRATOR, SCRIBE
- Symptom: a session that takes over a job finds `Active Task` and other fields two days old, and the current situation only in the first point of `Next Expected Action`. At job close `STATE.md` held about 40,000 tokens, and one line alone was longer than the file tool reads in one call.
- Root cause: every update put a "latest" paragraph in front of a field and kept the earlier text below it; some fields were not updated at all.
- Solution: on every change of `STATE.md`, set each field to its current value and delete the old text (the history is in git, `events.ndjson` and `DECISIONS.md`). `Next Expected Action` lists only what is not done yet.
- Source: a pilot project, 2026-12-14 job (takeover and close on 2026-12-15).
