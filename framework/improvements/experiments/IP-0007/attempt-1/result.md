# IP-0007 evaluation

Verdict: **Conditional**

- Evaluated: 2026-12-11T01:26:42+08:00 by `scripts/collab/evaluate.py` (rules only; no model)
- Data kind: measured; samples 2192 (min 200)
- Spec frozen: True (`61c62f91a97e`); provenance on trusted ref main: True

Reasons:

- 1/3 targets met

| Kind | Metric | Baseline | Candidate | Change | Pass |
| --- | --- | --- | --- | --- | --- |
| guardrail | masked_task_precision | 0.8911 | 0.95 |  | yes |
| guardrail | trial_masked_task_precision | 0.3333 | 0.8 |  | yes |
| guardrail | token_conservation_error | 0 | 0 |  | yes |
| guardrail | existing_tests_pass_rate | None | 1.0 |  | yes |
| guardrail | main_tokens_attributed_to_job_rate | 0.9594 | 0.9594 |  | yes |
| guardrail | subagent_tokens_attributed_task_or_job_rate | 0.9999 | 0.9999 |  | yes |
| guardrail | tasks_with_run_duration_rate | 0.9677 | 0.9677 |  | yes |
| guardrail | codex_runs_with_model_rate | 0.8881 | 0.8881 |  | yes |
| target | masked_task_recall | 0.5415 | 0.6934 | 0.152 | yes |
| target | parallel_masked_task_recall | 0.0 | 0.4022 | 0.402 | NO |
| target | parallel_tokens_resolved_rate | 0.0 | 0.4887 | 0.489 | NO |
