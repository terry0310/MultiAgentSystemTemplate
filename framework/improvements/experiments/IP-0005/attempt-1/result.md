# IP-0005 evaluation

Verdict: **Conditional**

- Evaluated: 2026-12-10T15:18:02+08:00 by `scripts/collab/evaluate.py` (rules only; no model)
- Data kind: replay-measured; samples 2200 (min 500)
- Spec frozen: True (`47de478b2525`); provenance on trusted ref main: False

Reasons:

- target collab_fix_commit_rate has no value
- 1/2 targets met

| Kind | Metric | Baseline | Candidate | Change | Pass |
| --- | --- | --- | --- | --- | --- |
| guardrail | events_lost | 0 | 0 |  | yes |
| target | event_anomalies_per_100 | 3.318 | 0.591 | 82.188 | yes |
| target | collab_fix_commit_rate | None | None |  | NO |
