# Workflow routing

The orchestrator picks a **lane** for every task at planning time and writes it in the task file (first word under `## Workflow`). The lane decides which steps run. Lanes are a starting policy: `metrics.py` reports rounds, dispatches and review outcomes per lane, and changes to this table go through an improvement proposal with that evidence ([improve/README.md](improve/README.md)). The goal is the cheapest workflow that still meets the task's acceptance criteria, not the shortest one.

## Lanes

| Lane | Use when (all must hold) | Steps | Model / effort (see MODELS.md) |
| --- | --- | --- | --- |
| `QUICK` | Docs, config, copy or a single-file change; reversible; covered by existing automated checks; no user-visible behaviour change | Executor -> deterministic verify (tests/lint via `summarize.py`) -> orchestrator diff check. LLM review only if the diff leaves the allowed files or a check fails. | LIGHT |
| `STANDARD` | Normal feature or bug fix with tests | Executor -> verify -> review -> arbitration | STANDARD |
| `UI` | User-visible interaction or layout, with a UI grant | [UI-POLICY.md](UI-POLICY.md): interaction matrix, research of conventions before asking, T1/T2 verification | STANDARD; HEAVY for arbitration of conflicting findings |
| `HIGH_RISK` | Security, permissions, data migration, deletion, licensing, anything irreversible, or a module with repeated failures | STANDARD plus: review is mandatory and cannot be skipped by budget; human-only checks listed in the task; rollback written in the contract | HEAVY |

When two lanes fit, use the stricter one. A lane never removes a check required by the job's acceptance criteria, and a budget never moves a task to a cheaper lane.

## Before every dispatch (all lanes)

Every coordinator starts with [Dispatch Rules](ORCHESTRATOR_PROMPT.md#dispatch-rules)
and the [common memory check](memory/README.md#dispatch-memory). Apply the
same check to a new attempt after a retry, resume, tool switch or handoff.
Select the preflight by the receiving tool and role, independently of which
agent coordinates. Check scope before making any inputs available.

From the pilot's rework analysis (`framework/improvements/proposals/IP-0002.md`): a third of extra rounds came from tool and environment failures and a quarter from undecided specification gaps.

1. Decidable gaps decided: walk the contract's open points through the delegation classes (A1-A4 in UI-POLICY.md, generalised by the project's `Decision delegation` setting in ASSIGNMENT.md). Ask the human only class B questions, in one batch, in the question format of ORCHESTRATOR_PROMPT.md.
2. Tool quota: if the executor tool reported a usage limit in the last day, check it is reset or pick the fallback executor recorded in ASSIGNMENT.md before dispatch.
3. Environment: no running build or app process holds files in the target worktree (Windows file locks); a clean worktree.
4. Noisy commands named in the contract run through `scripts/collab/summarize.py`.
5. Local data: a new checkout has the git-ignored data its task needs (`scripts/collab/ignored_diff.py --target <worktree>`).
6. Parallel runs: executor runs that may overlap carry focused checks only; the full test suite is the verifier's, after merge (ORCHESTRATOR_PROMPT.md "Contract Writing Rules").

## Deterministic first

Use a script, not a model, for: event writing (`event.py`), metrics, cost and token counts, test/build output triage (`summarize.py`), memory lookup (`memory.py recall`, `show`), framework drift (`fwversion.py`), missing local data in a new checkout (`ignored_diff.py`), protected-path and acceptance checks (`evaluate.py`). Use a model for diagnosis, design, review judgement, arbitration and writing contracts.
