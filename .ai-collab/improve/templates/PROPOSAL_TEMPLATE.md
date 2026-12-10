# {{id}} {{title}}

- Status: `DRAFT`
- Signature: `{{signature}}`
- Detector: {{detector}} ({{category}}, severity {{severity}})
- Scope: {{scope}}
- Created: {{created}}
- Updated: {{created}}
- Source: snapshot `{{snapshot}}` of `{{repo}}` at `{{head}}`, framework {{framework}}
- Recurrence: seen {{recurrence}} time(s)

Status values: `DRAFT` (detector wrote it) -> `PROPOSED` (IMPROVER filled the analysis) -> `APPROVED_FOR_EXPERIMENT` -> `EXPERIMENTING` -> `EVALUATED` -> `ACCEPTED` | `CONDITIONAL` | `REJECTED` | `DEFERRED` | `INCONCLUSIVE` -> `RELEASED` | `ROLLED_BACK`.

## Problem

{{metric}} = {{value}} ({{op}} {{threshold}}).

Detector hint: {{hint}}

## Evidence (measured; filled by detect.py)

```json
{{evidence_json}}
```

## Root cause (IMPROVER)

<!-- Name the mechanism, not the symptom. Cite files, events or log lines. Say what is still an assumption. -->

## Hypothesis (IMPROVER)

<!-- If we change X, metric Y moves by at least Z without guardrail G regressing. -->

## Candidate solutions (IMPROVER)

| Option | What changes | Quality | Workflow | Tokens / cost | Human involvement | Effort | Risk |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A | | | | | | | |
| B (do nothing) | | | | | | | |

## Recommendation and reason (IMPROVER)

## Impact and cost (IMPROVER)

- Affected files / roles:
- Implementation cost:
- Evaluation cost:
- Maintenance cost:
- Expected long-term benefit:
- Risks:
- Confidence and open assumptions:

## Plan

1. Write `experiments/{{id}}/spec.json` and run `python scripts/collab/evaluate.py freeze {{id}}` BEFORE building the candidate.
2. Build the candidate on branch `improve/{{id}}` in its own worktree.
3. Produce `baseline.json` and `candidate.json` with a bench script or a pilot.
4. `python scripts/collab/evaluate.py run {{id}}` and `python scripts/collab/evaluate.py guard --base main --head improve/{{id}}`.

## Acceptance criteria and verification

<!-- Copied from the frozen spec: targets, guardrails, minimum samples, data kind. -->

## Rollback

<!-- The commit or file set to revert, and how a project pinned to the previous framework version stays unaffected. -->

## Outcome

<!-- Filled after evaluation: verdict, result.md pointer, what was learned (also when rejected). -->
