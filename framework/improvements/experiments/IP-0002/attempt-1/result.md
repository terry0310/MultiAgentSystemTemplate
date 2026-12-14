# IP-0002 evaluation

Verdict: **Accepted**

- Evaluated: 2026-12-14T17:01:18+08:00 by `scripts/collab/evaluate.py` (rules only; no model)
- Data kind: replay-measured; samples 79 (min 50)
- Spec frozen: True (`889fd32a9879`); provenance on trusted ref main: True

| Kind | Metric | Baseline | Candidate | Change | Pass |
| --- | --- | --- | --- | --- | --- |
| guardrail | median_listed_files_per_contract | 0 | 15 |  | yes |
| guardrail | p90_listed_files_per_contract | 0 | 15 |  | yes |
| guardrail | contracts_checked_rate | 1.0 | 1.0 |  | yes |
| guardrail | existing_tests_pass_rate | 1.0 | 1.0 |  | yes |
| target | outside_file_recall | 0.0 | 0.7105 | 0.711 | yes |
| target | contracts_with_outside_file_hit_rate | 0.0 | 0.6875 | 0.688 | yes |
