# ASSIGNMENT

This file assigns abstract roles to available agents for the current job.

## Job ID

JOB-YYYY-MM-DD-001

## How Roles Get Assigned

During intake the orchestrator:

1. Takes the human owner's one-line assignment instruction or preset name. If none is given, use `solo`.
2. Runs the availability check from `AGENT_REGISTRY.md` and fills `Agent Availability`.
3. Resolves the preset's preference order against availability and fills `Role Assignment`.
4. Resolves model and thinking effort from `MODELS.md` and fills `Model / Effort`.
5. Confirms the final assignment with the human owner before planning tasks.

## Agent Availability

Detected at intake time. Valid for this job only.

| Agent | Check command | Result | Checked at |
| --- | --- | --- | --- |
| claude | `command -v claude` | TBD |  |
| codex | `command -v codex` | TBD |  |
| gemini | `command -v gemini` | TBD |  |
| cursor-agent | `command -v cursor-agent` | TBD |  |
| ollama | `command -v ollama` | TBD |  |

## Assignment Rule

Roles are assigned for this job only.
Do not assume these assignments apply to future jobs.
Do not assume availability from a previous job.

## Role Assignment

| Role | Assigned Agent | Model / Effort | Sandbox / Approval | Invocation | Reason |
| --- | --- | --- | --- | --- | --- |
| HUMAN_OWNER | Human | N/A | N/A | N/A | Final product acceptance. |
| ORCHESTRATOR | TBD | TBD | Harness permission system | TBD | Coordinates task flow, scope, arbitration, and handoff. |
| EXECUTOR | TBD | TBD | TBD (default `workspace-write` / `never`) | TBD | Implements assigned task contracts. |
| REVIEWER | TBD | TBD | TBD (default `read-only` / `never`) | TBD | Reviews executor output and records findings. |
| VERIFIER | Terminal / CI | N/A | Orchestrator's terminal | Direct commands | Objective checks. |
| SCRIBE | TBD | TBD | TBD | TBD | Maintains state, decisions, events, and handoff. |

Sandbox defaults come from `RUNBOOK.md` "Agent Permission Profiles"; any
other value needs human owner approval recorded in `DECISIONS.md`.

## Assignment Constraints

- Same agent may hold multiple roles only if explicitly listed in `Role Assignment`.
- A role may be assigned to more than one agent only when task ownership is explicit.
- `REVIEWER` should not review work they implemented unless no independent reviewer is available.
- `VERIFIER` may run checks on work they implemented, but must report that overlap.
- If a role is not assigned, `ORCHESTRATOR` must ask `HUMAN_OWNER` before proceeding.
- `HUMAN_OWNER` decisions override all other role decisions.

## Decision Delegation

Which decisions the orchestrator may take without asking, for ALL tasks (a UI
grant in `UI-POLICY.md` can widen it for UI tasks). Set by the HUMAN_OWNER;
change it only with a `DECISIONS.md` row. The default is `strict`, which
keeps the behaviour of earlier framework versions; the owner opts in to
`standard` (tried in framework trial 1, `framework/TRIAL-1.md` in the
template: questions per task fell from about 8 to under 3).

- Decision delegation: `strict`

| Level | Orchestrator decides alone (records it, reports it in the next batch) | Asks first |
| --- | --- | --- |
| `strict` (default) | Nothing beyond the task contract | Every open choice |
| `standard` | Classes A1-A4 of `UI-POLICY.md` "Triage", applied to any task: established behaviour, platform convention, reversible local choice inside scope, test or evidence gaps | Class B: scope, cross-screen behaviour, security, privacy, licensing, risk acceptance, irreversible actions, the human's own files or processes |
| `broad` | `standard` plus the classes the HUMAN_OWNER lists below after a delegation proposal (detector DET-DELEG-01) | The rest of class B |

Delegated classes added by HUMAN_OWNER decisions: none.

## Conflict Rules

1. `REVIEWER` cannot directly command `EXECUTOR`.
2. `EXECUTOR` cannot close the task or job.
3. `ORCHESTRATOR` must arbitrate all reviewer findings.
4. `HUMAN_OWNER` has final product acceptance authority.
5. If task ownership conflicts, `ORCHESTRATOR` decides and records the decision.
6. If task scopes overlap on the same files, `ORCHESTRATOR` must split or reassign the tasks before execution.
7. If overlapping file changes are discovered after executor work starts, pause affected tasks and arbitrate from branch diffs.
8. If review and verification disagree, `ORCHESTRATOR` decides whether to request more evidence.
9. If scope changes, only `HUMAN_OWNER` can approve the change.
10. Record UI rulings in `UI-DECISIONS.md` and general conflict resolutions in `DECISIONS.md`. For an authorized UI task, assign research, UX QA and real-app interaction checks to capable agents under the existing roles. The orchestrator arbitrates, the reviewer remains independent where available, and the verifier owns the reported checks.

## Multi-Agent Worktree Policy

- Each active executor task should use its own git worktree.
- Each task should use its own branch.
- Reviewer may use a separate review worktree if running tests or experiments.
- Verifier may use a separate verify worktree if verification generates files.
- Agents must not modify files outside their assigned worktree when a worktree is assigned.
- Agents without an assigned worktree must not modify code.
- Each worktree must be registered in `WORKTREES.md`.
- Do not share one worktree across independent executor tasks.
- Do not delete a worktree until reports, reviews, verification, and handoff are complete.
- If this directory is used outside a git repo, record worktree status as `UNAVAILABLE`.

## Handoff Policy

- Final handoff requires completed reports, review notes, and verification evidence.
- Unverified work must be listed as a risk.
- Blocked or cancelled tasks must remain visible in `BOARD.md`.
