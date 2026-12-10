# Independent review of 839d0b2 (Codex CLI 0.171.0, read-only sandbox)

Reviewer output, verbatim below. Arbitration by the orchestrator: all 8 findings accepted and fixed in the follow-up commit; regression tests in `scripts/collab/tests/test_collab.py` `HardeningTests` and the updated end-to-end evaluate test. After the fix, IP-0004 was re-evaluated and moved from Accepted to Conditional (its frozen spec was never committed on the trusted ref).

1. **P1 — `.ai-collab/improve/gate.json:14`, `scripts/collab/evaluate.py:173`**  
   The guard reads `protected_paths` from the candidate checkout itself. An improver can change `gate.json` to remove itself and `evaluate.py` from the list; `guard()` then sees no protected hits and returns success. Thus the protection policy can disable its own enforcement.

2. **P1 — `scripts/collab/evaluate.py:46`, `scripts/collab/evaluate.py:148`**  
   The frozen-spec proof is only a hash embedded in the editable proposal Markdown. An improver can generate the candidate first, tune `spec.json` to its results, then freeze it; alternatively, after freezing, they can change both the spec and the proposal’s `Spec-SHA256`. `run()` accepts either because it verifies only current hash equality, not freeze chronology or trusted provenance.

3. **P1 — `.ai-collab/improve/gate.json:8`, `scripts/collab/evaluate.py:84`**  
   `guardrails_always_checked` is never enforced. `judge()` evaluates only guardrails present in the spec. A frozen spec can omit `failure_signal_recall`, `test_pass_rate`, `acceptance_criteria_met`, and `safety_rule_violations`; a candidate with regressions in all four can still receive `Accepted`.

4. **P1 — `scripts/collab/improve.py:140`**  
   Transitioning a proposal to `ACCEPTED` trusts only the editable top-level `result.json` field `verdict`. There is no validation of evaluator provenance, frozen-spec hash, guard result, or approval. An improver can skip `evaluate.py guard`—or write `{"verdict":"Accepted"}` directly—and successfully run `improve.py set IP-… ACCEPTED`.

5. **P1 — `scripts/collab/evaluate.py:183`**  
   Protected-path approval is validated by checking that the selected decision row contains the substring `HUMAN_OWNER`. It does not require that the Decider column is `HUMAN_OWNER`, that the decision is approved, or that it covers the changed paths. An unrelated human decision—or an improver-added row mentioning “HUMAN_OWNER approval pending”—authorizes arbitrary protected changes.

6. **P1 — `.ai-collab/improve/gate.json:9`, `scripts/collab/evaluate.py:120`**  
   The evaluator ignores `data_kinds_that_can_accept` and checks only the conditional denylist. A spec using `data_kind: "fabricated"` or any typo not equal to `estimated`/`simulated` receives `Accepted` when its targets pass. This was reproduced directly with `judge()`.

7. **P1 — `scripts/collab/_collab.py:149`, `scripts/collab/evaluate.py:175`**  
   Git failures make the guard fail open. `C.git()` converts every error to an empty string, which `guard()` interprets as zero changed files. For example, `evaluate.py guard --base does-not-exist --head HEAD` prints `guard: OK` and exits 0 even though the underlying `git diff` exits 128. A missing default branch or shallow checkout therefore bypasses protected-file checks.

8. **P2 — `scripts/collab/metrics.py:394`, `scripts/collab/metrics.py:426`**  
   Claude questions are deduplicated globally by numeric label alone. If multiple transcript files each use `Q1`, only the first is counted and its recommendation status represents all sessions. For example, 30 sessions containing `Q1`, with only one recommendation, can be reported as one question with either a 0% or 100% recommendation rate, producing the wrong `DET-Q-01` verdict.

Recommended status: `NEEDS_ARBITRATION`. No files were modified.