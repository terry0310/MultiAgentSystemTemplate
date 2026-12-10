# IP-0004 evaluation

Verdict: **Conditional**

- Evaluated: 2026-12-10T15:18:03+08:00 by `scripts/collab/evaluate.py` (rules only; no model)
- Data kind: replay-measured; samples 835 (min 100)
- Spec frozen: True (`b21721ed859e`); provenance on trusted ref main: False

Reasons:

- frozen spec is not committed on trusted ref 'main' (found nothing); the experiment must be approved by committing the spec there before the candidate is built

| Kind | Metric | Baseline | Candidate | Change | Pass |
| --- | --- | --- | --- | --- | --- |
| guardrail | failure_signal_recall | 1.0 | 1.0 |  | yes |
| guardrail | failing_samples_full_recall_rate | 1.0 | 1.0 |  | yes |
| guardrail | holdout_failure_signal_recall | 1.0 | 1.0 |  | yes |
| target | bytes_emitted_total | 4517699 | 1532384 | 66.08 | yes |
| target | holdout_bytes_emitted_total | 18904050 | 1430069 | 92.435 | yes |
