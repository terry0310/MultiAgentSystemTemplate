# IP-0004 evaluation

Verdict: **Conditional**

- Evaluated: 2026-12-10T23:55:21+08:00 by `scripts/collab/evaluate.py` (rules only; no model)
- Data kind: replay-measured; samples 835 (min 100)
- Spec frozen: True (`b21721ed859e`); provenance on trusted ref main: False

Reasons:

- candidate framework/improvements/experiments/IP-0004/attempt-2/candidate.json was committed in d870328ac35c, which does not come after 09239ed2f260, the commit that brought the frozen spec onto trusted ref 'main'; the spec must be approved before the candidate is built

| Kind | Metric | Baseline | Candidate | Change | Pass |
| --- | --- | --- | --- | --- | --- |
| guardrail | failure_signal_recall | 1.0 | 1.0 |  | yes |
| guardrail | failing_samples_full_recall_rate | 1.0 | 1.0 |  | yes |
| guardrail | holdout_failure_signal_recall | 1.0 | 1.0 |  | yes |
| target | bytes_emitted_total | 4517699 | 1532384 | 66.08 | yes |
| target | holdout_bytes_emitted_total | 18904050 | 1430069 | 92.435 | yes |
