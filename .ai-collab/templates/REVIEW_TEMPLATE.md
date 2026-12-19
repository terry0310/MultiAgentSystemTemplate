# TASK-XXX Review

## Task

TASK-XXX

## Role

REVIEWER

## Agent

[Agent name]

## Review Status

REVIEW_READY / BLOCKED

## Inputs Reviewed

- `.ai-collab/JOB.md`
- `.ai-collab/tasks/TASK-XXX.md`
- `.ai-collab/reports/TASK-XXX-R<n>-EXECUTOR-REPORT.md`
- `git diff <base>..<head>` (the commit range from the review request)
- `.ai-collab/verification/TASK-XXX-R<n>-VERIFY.md`

## Review Scope

Review for:

- Real bugs
- Edge cases
- Test gaps
- Contract risks
- Security risks
- Scope creep
- Forbidden file modification
- Missing verification
- Unexplained diff

For UI reviews, cite the stable defect ID (or identify a distinct new finding), affected platform, precondition, action, expected next outcome and evidence type. Include the applicable UD-ID and the verification artifact.

## Findings

### Finding REVIEW-XXX-001

#### Severity

P0 / P1 / P2 / P3

#### Type

Bug / Test Gap / Contract Risk / Security Risk / Scope Creep / Forbidden File / Missing Verification / Style / Question

#### Claim

[What is the issue?]

#### Evidence

[File, diff, command output, or behavior supporting the claim.]

#### Why It Matters

[Explain impact.]

#### How To Verify

[How can Orchestrator or Verifier confirm this?]

#### Suggested Action

[Optional. Reviewer may suggest, but does not decide.]

### Finding REVIEW-XXX-002

#### Severity

P0 / P1 / P2 / P3

#### Type

[Type]

#### Claim

[Claim]

#### Evidence

[Evidence]

#### Why It Matters

[Impact]

#### How To Verify

[Verification method]

#### Suggested Action

[Optional]

## Non-Blocking Notes

- [Style or cleanup suggestions that should not block task close.]

## Review Summary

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

- Total findings:
- Blocking findings:
- Non-blocking findings:
- Recommended status: PASS / NEEDS_ARBITRATION / BLOCKED
