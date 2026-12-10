# IP-0001 evaluation

Verdict: **Conditional**

- Evaluated: 2026-12-10T15:18:02+08:00 by `scripts/collab/evaluate.py` (rules only; no model)
- Data kind: estimated; samples 7225 (min 1000)
- Spec frozen: True (`4599090bdd18`); provenance on trusted ref main: False

Reasons:

- data_kind 'estimated' cannot accept; needs a measured pilot

| Kind | Metric | Baseline | Candidate | Change | Pass |
| --- | --- | --- | --- | --- | --- |
| target | context_tokens_total | 2336528254 | 999025483 | 57.243 | yes |
| target | reference_cost_usd | 467.31 | 267.17 | 42.828 | yes |
