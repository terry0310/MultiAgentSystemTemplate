# IP-0004 evaluation

Verdict: **Rejected**

- Evaluated: 2026-12-10T15:18:02+08:00 by `scripts/collab/evaluate.py` (rules only; no model)
- Data kind: replay-measured; samples 835 (min 100)
- Spec frozen: True (`b21721ed859e`); provenance on trusted ref main: False

Reasons:

- guardrail failure_signal_recall failed (candidate=0.976, baseline=1.0)
- guardrail failing_samples_full_recall_rate failed (candidate=0.9387, baseline=1.0)
- guardrail holdout_failure_signal_recall failed (candidate=0.7055, baseline=1.0)

| Kind | Metric | Baseline | Candidate | Change | Pass |
| --- | --- | --- | --- | --- | --- |
| guardrail | failure_signal_recall | 1.0 | 0.976 |  | NO |
| guardrail | failing_samples_full_recall_rate | 1.0 | 0.9387 |  | NO |
| guardrail | holdout_failure_signal_recall | 1.0 | 0.7055 |  | NO |
| target | bytes_emitted_total | 4517699 | 1508479 | 66.61 | yes |
| target | holdout_bytes_emitted_total | 18904050 | 1475549 | 92.195 | yes |
