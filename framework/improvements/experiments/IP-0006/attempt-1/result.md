# IP-0006 evaluation

Verdict: **Rejected**

- Evaluated: 2026-12-10T16:25:40+08:00 by `scripts/collab/evaluate.py` (rules only; no model)
- Data kind: measured; samples 228 (min 100)
- Spec frozen: True (`3c05dda441f5`); provenance on trusted ref main: False

Reasons:

- guardrail existing_tests_pass_rate failed (candidate=0.9091, baseline=None)

| Kind | Metric | Baseline | Candidate | Change | Pass |
| --- | --- | --- | --- | --- | --- |
| guardrail | subagent_attribution_agreement | None | 1.0 |  | yes |
| guardrail | main_task_attribution_agreement | None | 0.8866 |  | yes |
| guardrail | token_conservation_error | None | 0 |  | yes |
| guardrail | existing_tests_pass_rate | None | 0.9091 |  | NO |
| target | subagent_tokens_attributed_rate | 0.0 | 0.8963 | 0.896 | NO |
| target | main_tokens_attributed_to_job_rate | 0.0 | 0.9801 | 0.98 | yes |
| target | tasks_with_run_duration_rate | 0.0 | 0.9661 | 0.966 | yes |
| target | codex_runs_with_model_rate | 0.0 | 0.6343 | 0.634 | NO |
