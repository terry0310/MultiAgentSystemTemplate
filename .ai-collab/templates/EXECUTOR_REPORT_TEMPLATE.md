# TASK-XXX Executor Report

## Task

TASK-XXX

## Role

EXECUTOR

## Agent

[Agent name]

## Branch

[branch name]

## Worktree

[path]

## Round

1

## Status

REPORT_READY / BLOCKED / NEEDS_CLARIFICATION

## Stop Reason

N/A (status is not NEEDS_CLARIFICATION) / scope / spec / other

<!-- One word, only for NEEDS_CLARIFICATION; the same word goes on your report.ready event.
     scope = the change needs a file outside Allowed Files (code, an existing test, a fixture).
     spec  = a behaviour is not decided, or two recorded decisions, or the contract and the code or design, conflict.
     other = anything else; say what under Blockers.
     If both scope and spec apply, write the one that stopped you first and list the other under Blockers. -->

## Commit Status

Committed by executor / Left uncommitted for the orchestrator (git writes denied) / N/A

## Sandbox Denials

None / [exact command and exact error for each denied action]

## Summary

[What was done?]

## Files Changed

- [path] - [short description]
- [path] - [short description]

## Diff Summary

[Summarize the important diff. Do not paste huge diff unless necessary.]

## Git Status

```bash
[Paste git status --short output]
```

## Git Diff Stat

```bash
[Paste git diff --stat output]
```

## Commands Run

```bash
[command 1]
[command 2]
```

## Test Results

<!-- Add one row for each applicable rule, even when unassigned.
- Rule | ID@version | read/missing/unassigned | PASS/FAIL/UNKNOWN | test: command, result and evidence path
Use test:, review: or output: for behavioral evidence. Check the actual
artifact independently. A successful show alone leaves behavior UNKNOWN.
An in-memory database alone fails a disk reopen rule. An unassigned rule
can pass when the test proves a persisted row survives reopening.

Record observations below or in Memory Candidates. Link each candidate
to evidence. The orchestrator records a decision at arbitration or close.
- Candidate | ID | adopt/merge/defer/reject | reason and target if applicable
Leave unresolved decisions pending. No private text. -->

- [command 1]: PASS / FAIL / NOT RUN
- [command 2]: PASS / FAIL / NOT RUN

## Relevant Failure Logs

[Only the relevant lines. Put full logs in `.ai-collab/logs/` if large.]

## Acceptance Criteria Status

- [ ] [Criterion 1]
- [ ] [Criterion 2]
- [ ] [Criterion 3]

## Remaining Risks

- [Risk 1]
- [Risk 2]

## Blockers

None

## Memory Candidates

None

<!-- Only what another agent would otherwise have to find out again: a root
     cause, a fix that did not work, an environment trap, a listed memory
     entry that turned out wrong or out of date (name its ID). One line each:
     what happened -> what to do, and where the evidence is. Most tasks have
     none. The orchestrator decides what is stored. -->

## Suggested Next Step

[Review / Verify / Follow-up task / Human decision]

## Notes

[Anything important for Orchestrator.]
