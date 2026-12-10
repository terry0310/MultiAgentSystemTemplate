# Independent review of 14b354a (Codex CLI 0.171.0, read-only sandbox)

Arbitration by the orchestrator: all 6 findings accepted. Finding 1 is inherent to file-based approval; mitigated by counting only what is committed on the trusted ref (merging there is the HUMAN_OWNER act). Findings 2, 4, 5, 6 fixed in code; finding 3 mitigated (evidence and sources must be repository files committed on the trusted ref; fabricated numbers remain a residual risk that the HUMAN_OWNER review of the merge covers). The hardening stays within the scope of FD-0001 (same files, same route). Regression tests: ReleaseRouteTests (13 refusal cases).

With the hardened checks, the trial-1 evidence passes the guardrails for IP-0001 and IP-0004 and fails for IP-0006 (main_task_attribution_agreement 0.667 < 0.8 on the trial, where three tasks ran in parallel).

Reviewer output, verbatim:

Reviewed only `HEAD` commit `14b354a`. Recommended status: **NEEDS_ARBITRATION**.

1. **P1 — A writable decision file cannot authenticate a HUMAN_OWNER**

   [evaluate.py:284](<scripts/collab/evaluate.py:284>), [gate.json:47](<.ai-collab/improve/gate.json:47>)

   `check_release_evidence()` trusts a Markdown row from the working tree. The decision ledger is not protected, and protection would not prove authorship anyway. An IMPROVER can append a syntactically valid `HUMAN_OWNER | accepted` row and run `improve.py set ... RELEASED --decision ...`.

   This is **inherent to file-based approval when the IMPROVER can write the approval file**. Preventing it requires a trust boundary outside that workspace, such as a human-controlled trusted ref, signed approval, or privileged release step.

2. **P1 — Proposal authorization uses substring matching**

   [evaluate.py:259](<scripts/collab/evaluate.py:259>)

   `h not in line` does not match proposal IDs as fields or tokens. A genuine decision releasing `IP-00010` also authorizes `IP-0001`. A row accepting a decision *not* to release `IP-0001` would likewise pass if it contains the text.

   This is fixable by parsing an explicit release/proposal field and matching the exact ID.

3. **P1 — “Measured evidence” is only a self-declared label**

   [evaluate.py:296](<scripts/collab/evaluate.py:296>)

   The checker requires `data_kind == "measured"` and only tests whether each source path exists. The IMPROVER can write fabricated values, set `sources` to an unrelated existing path such as `README.md`, and satisfy this condition. Absolute paths and directories also pass `.exists()`.

   The inability to trust manually entered measurements is inherent without provenance; the implementation is fixable by requiring a trusted generator/artifact, hashes, schema validation, and recomputation from the named sources.

4. **P1 — The evidence controls guardrail identity and direction**

   [evaluate.py:303](<scripts/collab/evaluate.py:303>), [evaluate.py:311](<scripts/collab/evaluate.py:311>)

   Any single guardrail is sufficient, and its `higher_is_better` and `tolerance` are supplied by the IMPROVER. For example, `safety_rule_violations` with baseline `0`, candidate `100`, and omitted `higher_is_better` passes because the default treats higher as better. Required gate/spec guardrails can also simply be omitted.

   This is fixable by deriving required metrics, direction, and allowed tolerance from trusted gate/spec definitions.

5. **P1 — Any detector ID counts as monitoring, including an unrelated or newly added one**

   [evaluate.py:315](<scripts/collab/evaluate.py:315>)

   The checker only verifies membership in `detectors.json`. An unrelated detector such as `DET-BOOK-01` can “monitor” any proposal. Moreover, detector configuration is explicitly IMPROVER-editable and is not protected, so a dummy detector can be added and named.

   This is fixable by binding the detector to the proposal and relevant regression metric, and validating it against trusted configuration.

6. **P1 — The evaluated release route enforces neither recomputation nor the guard**

   [improve.py:155](<scripts/collab/improve.py:155>), [gate.json:32](<.ai-collab/improve/gate.json:32>)

   For an `ACCEPTED -> RELEASED` transition, `cmd_set()` checks only the decision row. It does not recompute the current `Accepted` verdict or invoke `guard`, although `gate.json` explicitly requires both. After a proposal becomes `ACCEPTED`, its measurements can regress or its branch can modify protected paths, yet release still succeeds with the earlier decision row.

   This is fixable by recomputing `Accepted` and requiring a successful guard result at the release transition.

The first finding—and the truth of purely self-authored evidence—cannot be solved solely by more parsing inside the same writable checkout. Findings 2, 4, 5, and 6 are direct implementation defects; finding 3 can be substantially fixed with trusted, reproducible evidence provenance. No files were modified.