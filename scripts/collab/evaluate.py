#!/usr/bin/env python3
"""Independent evaluation of an improvement experiment, and the protected-path guard.

Usage:
  python scripts/collab/evaluate.py freeze IP-0001
      Hash experiments/IP-0001/spec.json and write the hash into the proposal.
      Do this BEFORE building the candidate; the spec cannot change afterwards.
  python scripts/collab/evaluate.py run IP-0001
      Compare experiments/IP-0001/baseline.json with candidate.json under the
      frozen spec and gate.json; write result.json and result.md; print the verdict.
      With a trusted ref (gate.json rules.trusted_ref) the verdict is at most
      Conditional unless the frozen spec reached that ref before the candidate
      file was committed (FD-0005).
  python scripts/collab/evaluate.py guard [--base main] [--head HEAD] [--approved D-0000|auto] [--decisions-ref REF]
      Fail when the diff base..head touches a protected path from gate.json
      without a recorded HUMAN_OWNER approval. `--approved auto` (used by CI)
      accepts only a decision row ADDED between base and the decisions ref.
  python scripts/collab/evaluate.py release-check IP-0001 --decision D-0000 [--source-ref REF]
      Check the human release route; REF defaults to the release source ref
      (gate.json rules.release_mode).

The evaluator only applies rules. It never edits the spec, the gate or the
data, and the IMPROVER may not edit this file (it is a protected path).

spec.json:
  {"proposal": "IP-0001", "hypothesis": "...", "data_kind": "measured|replay-measured|estimated|simulated",
   "min_samples": 30,
   "targets":    [{"metric": "m", "direction": "increase|decrease", "min_change": 50, "mode": "rel|abs"}],
   "guardrails": [{"metric": "g", "min": 1.0} | {"metric": "g", "max": 0} |
                  {"metric": "g", "no_worse_than_baseline": true, "tolerance": 0.0}]}
baseline.json / candidate.json: {"samples": N, "<metric>": number, ...}
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _collab as C  # noqa: E402


def improve_dir(root: Path) -> Path:
    return C.ledger_dir(root)


def proposal_path(root: Path, ip: str) -> Path:
    return improve_dir(root) / "proposals" / f"{ip}.md"


def frozen_hash(proposal_text: str):
    m = re.search(r"Spec-SHA256:\s*`?([0-9a-f]{64})`?", proposal_text)
    return m.group(1) if m else None


def freeze(root: Path, ip: str) -> int:
    spec = improve_dir(root) / "experiments" / ip / "spec.json"
    prop = proposal_path(root, ip)
    if not spec.exists() or not prop.exists():
        print(f"missing {spec} or {prop}", file=sys.stderr)
        return 2
    h = C.sha256_file(spec)
    text = C.read_text(prop)
    old = frozen_hash(text)
    if old and old != h:
        print(f"{ip}: spec already frozen with a different hash ({old[:12]}); a changed spec needs a new proposal revision approved by HUMAN_OWNER", file=sys.stderr)
        return 1
    if not old:
        if "Spec-SHA256:" in text:
            text = re.sub(r"Spec-SHA256:.*", f"Spec-SHA256: `{h}`", text, count=1)
        else:
            text = text.rstrip() + f"\n\nSpec-SHA256: `{h}`\n"
        prop.write_text(text, encoding="utf-8")
    print(f"{ip}: spec frozen {h[:12]}")
    return 0


ALWAYS_LOWER_IS_BETTER = {"safety_rule_violations"}
BUILTIN_PROTECTED = {".ai-collab/improve/gate.json", "scripts/collab/evaluate.py", "scripts/collab/improve.py"}


def judge(spec: dict, base: dict, cand: dict, gate: dict, spec_ok: bool,
          provenance_ok: bool = True, provenance_reason: str = "") -> dict:
    rules = gate.get("rules", {})
    reasons = []
    checks = []
    min_samples = spec.get("min_samples", rules.get("min_samples_default", 20))
    samples = min(base.get("samples", 0), cand.get("samples", 0))
    kind = spec.get("data_kind")
    accept_kinds = rules.get("data_kinds_that_can_accept", ["measured", "replay-measured"])
    capped_kinds = rules.get("data_kinds_capped_at_conditional", ["estimated", "simulated"])
    if not spec_ok:
        return {"verdict": "Rejected", "reasons": ["spec hash does not match the frozen hash (goalposts moved)"], "checks": [], "data_kind": kind}
    if kind not in accept_kinds and kind not in capped_kinds:
        return {"verdict": "Rejected", "reasons": [f"unknown data_kind {kind!r}"], "checks": [], "data_kind": kind}
    if samples < min_samples:
        return {"verdict": "Inconclusive", "reasons": [f"samples {samples} < min_samples {min_samples}"], "checks": [], "data_kind": kind}
    guardrails = list(spec.get("guardrails", []))
    declared = {g["metric"] for g in guardrails}
    # Gate-level guardrails apply whenever the measurement reports them, even if the spec left them out.
    for m in rules.get("guardrails_always_checked", []):
        if m not in declared and (m in cand or m in base):
            guardrails.append({"metric": m, "no_worse_than_baseline": True,
                               "higher_is_better": m not in ALWAYS_LOWER_IS_BETTER, "source": "gate"})
    guard_fail = False
    for g in guardrails:
        m = g["metric"]
        cv, bv = cand.get(m), base.get(m)
        ok = cv is not None
        if ok and "min" in g:
            ok = cv >= g["min"]
        if ok and "max" in g:
            ok = cv <= g["max"]
        if ok and g.get("no_worse_than_baseline"):
            tol = g.get("tolerance", 0.0)
            higher_better = g.get("higher_is_better", True)
            ok = bv is not None and (cv >= bv - tol if higher_better else cv <= bv + tol)
        checks.append({"kind": "guardrail", "metric": m, "baseline": bv, "candidate": cv, "rule": g, "pass": ok})
        if not ok:
            guard_fail = True
            reasons.append(f"guardrail {m} failed (candidate={cv}, baseline={bv})")
    met = 0
    targets = spec.get("targets", [])
    for t in targets:
        m = t["metric"]
        bv, cv = base.get(m), cand.get(m)
        if bv is None or cv is None:
            checks.append({"kind": "target", "metric": m, "pass": False, "note": "missing value"})
            reasons.append(f"target {m} has no value")
            continue
        delta = cv - bv
        if t.get("mode", "rel") == "rel":
            change = (delta / abs(bv) * 100) if bv else (0 if delta == 0 else float("inf"))
        else:
            change = delta
        if t["direction"] == "decrease":
            change = -change
        ok = change >= t["min_change"]
        met += ok
        checks.append({"kind": "target", "metric": m, "baseline": bv, "candidate": cv,
                       "change": round(change, 3), "min_change": t["min_change"], "mode": t.get("mode", "rel"), "pass": ok})
    if guard_fail:
        verdict = "Rejected"
    elif not targets:
        verdict = "Rejected"
        reasons.append("spec has no targets")
    elif met == 0:
        verdict = "Rejected"
        reasons.append("no target reached its minimum change")
    elif met < len(targets):
        verdict = rules.get("partial_target_success", "Conditional")
        reasons.append(f"{met}/{len(targets)} targets met")
    else:
        verdict = "Accepted"
    if verdict == "Accepted" and kind in capped_kinds:
        verdict = "Conditional"
        reasons.append(f"data_kind '{kind}' cannot accept; needs a measured pilot")
    if verdict == "Accepted" and not guardrails:
        verdict = "Conditional"
        reasons.append("no guardrail was declared or measured; cannot accept")
    if verdict == "Accepted" and not provenance_ok:
        verdict = "Conditional"
        reasons.append(provenance_reason or "frozen spec provenance not verified")
    return {"verdict": verdict, "reasons": reasons, "checks": checks, "samples": samples, "min_samples": min_samples, "data_kind": kind}


def git_blob_hash(root: Path, ref: str, rel: str):
    """Normalised sha256 of `rel` at `ref`, or None if absent. Raises on git failure other than 'missing'."""
    p = subprocess.run(["git", "-C", str(root), "show", f"{ref}:{rel}"], capture_output=True)
    if p.returncode != 0:
        return None
    data = p.stdout.replace(b"\r\n", b"\n")
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    import hashlib
    return hashlib.sha256(data).hexdigest()


def _git(root: Path, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")


def spec_approval_commit(root: Path, ref: str, rel: str, want: str):
    """First commit on the first-parent history of `ref` whose tree holds the frozen spec, or None.

    Committing to the trusted ref is the approval, so a spec committed on a side branch counts from
    the commit that brought it onto `ref` (the merge), not from the side-branch commit.
    """
    p = _git(root, "rev-list", "--first-parent", "--reverse", ref, "--", rel)
    if p.returncode != 0:
        return None
    for c in p.stdout.split():
        if git_blob_hash(root, c, rel) == want:
            return c
    return None


def check_provenance(root: Path, ref: str, spec_rel: str, cand_rel: str, want) -> tuple:
    """(ok, reason). The frozen spec must be committed on the trusted ref, and it must have reached the
    ref before the candidate was committed (FD-0005): every commit that adds the candidate file must
    strictly descend from the commit that brought the spec onto the ref. A candidate not yet committed
    is being built now, after the approval. Git errors fail closed.
    """
    at_ref = git_blob_hash(root, ref, spec_rel)
    if want is None or at_ref != want:
        return False, (f"frozen spec is not committed on trusted ref '{ref}' (found {'nothing' if at_ref is None else at_ref[:12]}); "
                       "the experiment must be approved by committing the spec there before the candidate is built")
    approved = spec_approval_commit(root, ref, spec_rel, want)
    if approved is None:
        return False, f"cannot find the commit that brought the frozen spec onto trusted ref '{ref}'"
    if _git(root, "cat-file", "-e", f"HEAD:{cand_rel}").returncode != 0:
        return True, ""
    adds = _git(root, "log", "--diff-filter=A", "--format=%H", "HEAD", "--", cand_rel)
    commits = adds.stdout.split() if adds.returncode == 0 else []
    if not commits:
        return False, f"cannot find the commit that added {cand_rel}"
    for c in commits:
        if c == approved or _git(root, "merge-base", "--is-ancestor", approved, c).returncode != 0:
            return False, (f"candidate {cand_rel} was committed in {c[:12]}, which does not come after {approved[:12]}, "
                           f"the commit that brought the frozen spec onto trusted ref '{ref}'; "
                           "the spec must be approved before the candidate is built")
    return True, ""


def compute(root: Path, ip: str, attempt=None, trusted_ref=None):
    """Recompute the verdict from files on disk. Returns (result, folder) or (None, message)."""
    top = improve_dir(root) / "experiments" / ip
    spec_p = top / "spec.json"
    d = top / f"attempt-{attempt}" if attempt else top
    prop = proposal_path(root, ip)
    spec = C.load_json(spec_p)
    base, cand = (C.load_json(d / n) for n in ("baseline.json", "candidate.json"))
    if spec is None or base is None or cand is None:
        return None, f"{ip}: need spec.json, baseline.json and candidate.json in {d}"
    gate = C.load_json(C.config_dir(root) / "gate.json", default={}) or {}
    want = frozen_hash(C.read_text(prop)) if prop.exists() else None
    spec_ok = want is not None and want == C.sha256_file(spec_p)
    ref = trusted_ref or gate.get("rules", {}).get("trusted_ref")
    provenance_ok, why = True, ""
    if ref:
        rel_of = lambda f: f.resolve().relative_to(root.resolve()).as_posix()  # noqa: E731
        provenance_ok, why = check_provenance(root, ref, rel_of(spec_p), rel_of(d / "candidate.json"), want)
    res = judge(spec, base, cand, gate, spec_ok, provenance_ok, why)
    if attempt and attempt > spec.get("max_attempts", 2):
        res = {"verdict": "Rejected", "reasons": [f"attempt {attempt} exceeds max_attempts {spec.get('max_attempts', 2)}"], "checks": []}
    res.update({"proposal": ip, "attempt": attempt, "evaluated_at": C.iso_now(), "evaluator": "scripts/collab/evaluate.py",
                "spec_sha256": C.sha256_file(spec_p), "spec_frozen": spec_ok, "trusted_ref": ref, "provenance_verified": provenance_ok})
    return res, d


def latest_attempt(root: Path, ip: str):
    top = improve_dir(root) / "experiments" / ip
    nums = [int(p.name.split("-")[1]) for p in top.glob("attempt-*") if p.name.split("-")[1].isdigit()]
    return max(nums) if nums else None


def run(root: Path, ip: str, attempt=None, trusted_ref=None) -> int:
    res, d = compute(root, ip, attempt, trusted_ref)
    if res is None:
        print(d, file=sys.stderr)
        return 2
    top = improve_dir(root) / "experiments" / ip
    C.write_json(d / "result.json", res)
    if d != top:
        C.write_json(top / "result.json", res)  # the latest attempt is the proposal's current result
    lines = [f"# {ip} evaluation", "", f"Verdict: **{res['verdict']}**", "",
             f"- Evaluated: {res['evaluated_at']} by `scripts/collab/evaluate.py` (rules only; no model)",
             f"- Data kind: {res.get('data_kind')}; samples {res.get('samples')} (min {res.get('min_samples')})",
             f"- Spec frozen: {res['spec_frozen']} (`{res['spec_sha256'][:12]}`); provenance on trusted ref "
             f"{res.get('trusted_ref') or 'not required'}: {res['provenance_verified']}", ""]
    if res["reasons"]:
        lines += ["Reasons:", ""] + [f"- {r}" for r in res["reasons"]] + [""]
    lines += ["| Kind | Metric | Baseline | Candidate | Change | Pass |", "| --- | --- | --- | --- | --- | --- |"]
    for c in res["checks"]:
        lines.append(f"| {c['kind']} | {c['metric']} | {c.get('baseline')} | {c.get('candidate')} | {c.get('change', '')} | {'yes' if c['pass'] else 'NO'} |")
    (d / "result.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{ip}: {res['verdict']}" + (f" ({'; '.join(res['reasons'])})" if res["reasons"] else ""))
    return 0


def protected_paths(root: Path, base: str) -> set:
    """Protected paths from the BASE ref's gate.json (the candidate cannot shrink the list), plus built-ins."""
    out = set(BUILTIN_PROTECTED)
    p = subprocess.run(["git", "-C", str(root), "show", f"{base}:.ai-collab/improve/gate.json"], capture_output=True)
    if p.returncode == 0:
        try:
            out |= set(json.loads(p.stdout.decode("utf-8-sig")).get("protected_paths", []))
        except json.JSONDecodeError:
            pass
    current = C.load_json(C.config_dir(root) / "gate.json", default={}) or {}
    out |= set(current.get("protected_paths", []))
    return out


def _token_re(token: str):
    """Exact token: IP-0001 must not match IP-00010, a path must not match a longer path."""
    return re.compile(r"(?<![\w./-])" + re.escape(token) + r"(?![\w./-])")


def approval_row(text: str, approved: str, hits, require_word=None) -> tuple:
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not cells or cells[0] != approved:
            continue
        # Decision log columns: | ID | Date | Decider | Status | Summary | Consequence |
        if len(cells) < 4 or cells[2] != "HUMAN_OWNER" or cells[3].lower() != "accepted":
            return False, f"{approved}: Decider must be exactly HUMAN_OWNER and Status accepted"
        missing = [h for h in hits if not _token_re(h).search(line)]
        if missing:
            return False, f"{approved}: the row does not name {missing}"
        if require_word and not re.search(r"\b" + re.escape(require_word) + r"\b", line, re.I):
            return False, f"{approved}: the row does not say '{require_word}'"
        return True, ""
    return False, f"{approved}: no such row in the decision log"


def decisions_path(root: Path) -> Path:
    """Where HUMAN_OWNER decisions about the improvement loop are recorded.

    The template keeps framework decisions in its ledger (framework/improvements/DECISIONS.md)
    so its shipped .ai-collab/DECISIONS.md stays an empty seed; projects use .ai-collab/DECISIONS.md.
    """
    ledger = C.ledger_dir(root) / "DECISIONS.md"
    return ledger if ledger.exists() else C.collab_dir(root) / "DECISIONS.md"


def _gate(root: Path) -> dict:
    return C.load_json(C.config_dir(root) / "gate.json", default={}) or {}


def trusted_ref_of(root: Path):
    return _gate(root).get("rules", {}).get("trusted_ref")


def ref_text(root: Path, ref: str, path: Path):
    """Text of `path` as committed on `ref`, or None. The improver's branch cannot change what `ref` holds."""
    rel = path.resolve().relative_to(root.resolve()).as_posix() if path.is_absolute() else str(path).replace("\\", "/")
    p = subprocess.run(["git", "-C", str(root), "show", f"{ref}:{rel}"], capture_output=True)
    return p.stdout.decode("utf-8-sig", errors="replace") if p.returncode == 0 else None


def release_mode(root: Path) -> str:
    """gate.json rules.release_mode: 'two_step' (decision merged to the trusted ref first, then a release
    commit) or 'on_merge' (decision, evidence and release in one change that the HUMAN_OWNER merges;
    verified again on the trusted ref after the merge, FD-0006). Unknown or missing: 'two_step'."""
    mode = _gate(root).get("rules", {}).get("release_mode", "two_step")
    return mode if mode in ("two_step", "on_merge") else "two_step"


def release_source_ref(root: Path):
    """Where a release reads its decision row, evidence file and evidence sources.

    two_step: the trusted ref. on_merge: HEAD, i.e. what the HUMAN_OWNER's merge will bring onto the
    trusted ref; working-tree edits never count. The frozen spec's provenance and the monitoring
    detectors are always read from the trusted ref.
    """
    ref = trusted_ref_of(root)
    return "HEAD" if ref and release_mode(root) == "on_merge" else ref


def decision_text(root: Path, ref=None) -> tuple:
    """(text, where). With a trusted ref, only decisions committed there count (review finding 1 on 14b354a).
    `ref` reads another commit instead (the release source ref in on_merge mode)."""
    dp = decisions_path(root)
    ref = ref or trusted_ref_of(root)
    if ref:
        return ref_text(root, ref, dp) or "", f"{ref}:{dp.relative_to(root).as_posix()}"
    return (C.read_text(dp) if dp.exists() else ""), dp.relative_to(root).as_posix()


def check_release_evidence(root: Path, ip: str, decision: str, source_ref=None) -> tuple:
    """Human release route for a Conditional proposal (gate.json release_routes.human_on_evidence).

    Everything that justifies the release must be committed: the decision row, the evidence file and its
    sources on `source_ref` (default: the trusted ref; in on_merge mode HEAD, which only the HUMAN_OWNER's
    merge brings onto the trusted ref), the monitoring detectors on the trusted ref. Guardrail directions
    and tolerances come from gate.json, not from the evidence. Returns (ok, [reasons]).
    """
    reasons = []
    gate = _gate(root)
    ref = source_ref or trusted_ref_of(root)
    trusted = trusted_ref_of(root)
    text, where = decision_text(root, ref)
    ok, why = approval_row(text, decision or "", [ip], require_word="release")
    if not ok:
        reasons.append(f"{why} ({where})")
    res, _ = compute(root, ip, latest_attempt(root, ip))
    if res is None or res.get("verdict") != "Conditional":
        reasons.append(f"the evaluator's current verdict must be Conditional (got {res.get('verdict') if res else 'none'})")
    ev_path = improve_dir(root) / "experiments" / ip / "release-evidence.json"
    raw = ref_text(root, ref, ev_path) if ref else (C.read_text(ev_path) if ev_path.exists() else None)
    if raw is None:
        reasons.append(f"evidence {ev_path.relative_to(root).as_posix()} is not committed on {ref or 'disk'}")
        return False, reasons
    try:
        ev = json.loads(raw)
    except json.JSONDecodeError:
        return False, reasons + ["evidence is not valid JSON"]
    if ev.get("proposal") != ip:
        reasons.append(f"evidence is for {ev.get('proposal')}, not {ip}")
    if ev.get("data_kind") != "measured":
        reasons.append("evidence data_kind must be 'measured' (real development work)")
    sources = ev.get("sources") or []
    if not sources:
        reasons.append("evidence names no source files")
    for src in sources:
        s = str(src).replace("\\", "/")
        if s.startswith("/") or re.match(r"^[A-Za-z]:", s) or ".." in s.split("/"):
            reasons.append(f"evidence source {src} must be a relative path inside the repository")
        elif ref and ref_text(root, ref, Path(s)) is None:
            reasons.append(f"evidence source {src} is not a file committed on {ref}")
        elif not ref and not (root / s).is_file():
            reasons.append(f"evidence source {src} is not a file")
    directions = gate.get("rules", {}).get("metric_directions", {})
    tolerances = gate.get("rules", {}).get("metric_tolerances", {})
    guardrails = ev.get("guardrails") or []
    if not guardrails:
        reasons.append("evidence has no guardrails")
    named = {g.get("metric") for g in guardrails}
    spec = C.load_json(improve_dir(root) / "experiments" / ip / "spec.json", default={}) or {}
    for g in spec.get("guardrails", []):
        if g["metric"] not in named:
            reasons.append(f"evidence omits the frozen spec's guardrail {g['metric']}")
    for g in guardrails:
        m, b, c = g.get("metric"), g.get("baseline"), g.get("candidate")
        if m not in directions:
            reasons.append(f"guardrail {m} has no direction in gate.json rules.metric_directions")
            continue
        if not isinstance(b, (int, float)) or not isinstance(c, (int, float)):
            reasons.append(f"guardrail {m}: baseline and candidate must be numbers")
            continue
        tol = float(tolerances.get(m, 0.0))  # evidence-supplied direction/tolerance/pass fields are ignored
        good = c >= b - tol if directions[m] == "higher" else c <= b + tol
        if not good:
            reasons.append(f"guardrail {m} regressed (baseline {b}, candidate {c}, {directions[m]} is better)")
    det_raw = ref_text(root, trusted, C.config_dir(root) / "detectors.json") if trusted else None
    det_cfg = json.loads(det_raw) if det_raw else (C.load_json(C.config_dir(root) / "detectors.json", default={}) or {})
    known = {d["id"] for d in det_cfg.get("detectors", [])}
    mons = ev.get("monitoring_detectors") or []
    if not mons:
        reasons.append("evidence names no monitoring detector")
    for m in mons:
        if m not in known:
            reasons.append(f"monitoring detector {m} is not in detectors.json on {trusted or 'disk'}")
    return not reasons, reasons


def check_release(root: Path, ip: str, decision: str, route: str, source_ref=None) -> tuple:
    """Both release routes. route: 'human_on_evidence' (Conditional) or 'evaluated' (Accepted). (ok, [reasons])."""
    if route == "human_on_evidence":
        return check_release_evidence(root, ip, decision, source_ref)
    if route != "evaluated":
        return False, [f"unknown release route {route!r}"]
    reasons = []
    # The verdict must still be Accepted now, not only when it was set (review finding 6 on 839d0b2).
    res, msg = compute(root, ip, latest_attempt(root, ip))
    if res is None or res.get("verdict") != "Accepted":
        reasons.append(f"release needs a recomputed verdict of Accepted (got {res.get('verdict') if res else msg})")
    text, where = decision_text(root, source_ref)
    ok, why = approval_row(text, decision or "", [ip], require_word="release")
    if not ok:
        reasons.append(f"{why} ({where})")
    return not reasons, reasons


def decision_rows(text: str) -> dict:
    """{ID: line} for the data rows of a decision-log table."""
    rows = {}
    for line in (text or "").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.strip().startswith("|") and len(cells) >= 4 and cells[0] and cells[0] != "ID" and not set(cells[0]) <= set("-: "):
            rows.setdefault(cells[0], line)
    return rows


def altered_decisions(root: Path, base: str, head: str) -> list:
    """IDs of decision rows on `base` that `head` changed or removed (the decision log is append-only)."""
    dp = decisions_path(root)
    before, after = decision_rows(ref_text(root, base, dp)), decision_rows(ref_text(root, head, dp))
    return sorted(k for k, v in before.items() if after.get(k, "").strip() != v.strip())


def new_decisions(root: Path, base: str, head: str) -> dict:
    """Decision rows present on `head` and absent on `base`: what a merge of head would add."""
    dp = decisions_path(root)
    return {k: v for k, v in decision_rows(ref_text(root, head, dp)).items()
            if k not in decision_rows(ref_text(root, base, dp))}


def release_guard(root: Path, decision: str, decisions_ref=None) -> tuple:
    """Protected paths changed on this branch (vs the trusted ref) must be approved by the release decision."""
    ref = trusted_ref_of(root)
    if not ref:
        return True, ""
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = guard(root, ref, "HEAD", decision, decisions_ref)
    return rc == 0, buf.getvalue().strip()


def guard(root: Path, base: str, head: str, approved, decisions_ref=None) -> int:
    diff = subprocess.run(["git", "-C", str(root), "diff", "--name-only", f"{base}...{head}"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if diff.returncode != 0:
        print(f"guard: FAIL git diff {base}...{head} failed: {diff.stderr.strip()}", file=sys.stderr)
        return 2
    changed = [l.strip() for l in diff.stdout.splitlines() if l.strip()]
    protected = protected_paths(root, base)
    hits = sorted(p for p in changed if p in protected)
    if not hits:
        print(f"guard: OK ({len(changed)} changed files, none protected)")
        return 0
    if approved == "auto":
        # CI: only a decision added by this change can approve it; an old row naming the same file cannot.
        dref = decisions_ref or head
        added = new_decisions(root, base, dref)
        text = "\n".join(added.values())
        for did in added:
            if approval_row(text, did, hits)[0]:
                print(f"guard: protected paths {hits} changed with HUMAN_OWNER approval {did} (added on {dref})")
                return 0
        print(f"guard: no HUMAN_OWNER decision added between {base} and {dref} names all of {hits} "
              f"(added: {sorted(added) or 'none'})", file=sys.stderr)
    elif approved:
        text, where = decision_text(root, decisions_ref)
        ok, why = approval_row(text, approved, hits)
        if ok:
            print(f"guard: protected paths {hits} changed with HUMAN_OWNER approval {approved}")
            return 0
        print(f"guard: {why}", file=sys.stderr)
    print(f"guard: FAIL protected paths changed without approval: {hits}", file=sys.stderr)
    return 1


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("freeze", "run"):
        p = sub.add_parser(name)
        p.add_argument("proposal")
        if name == "run":
            p.add_argument("--attempt", type=int, help="read experiments/<IP>/attempt-N/")
            p.add_argument("--trusted-ref", help="git ref that must contain the frozen spec (default: gate.json rules.trusted_ref)")
    g = sub.add_parser("guard")
    g.add_argument("--base", default="main")
    g.add_argument("--head", default="HEAD")
    g.add_argument("--approved", help="decision ID, or 'auto': a HUMAN_OWNER row added between --base and --decisions-ref")
    g.add_argument("--decisions-ref", help="read the decision log from this ref (default: the trusted ref; for auto: --head)")
    rc = sub.add_parser("release-check", help="check the human release route for a Conditional proposal")
    rc.add_argument("proposal")
    rc.add_argument("--decision", required=True, help="HUMAN_OWNER decision ID that names the proposal")
    rc.add_argument("--source-ref", help="ref holding the decision and evidence (default: gate.json rules.release_mode)")
    args = ap.parse_args(argv)
    root = C.repo_root()
    if args.cmd == "freeze":
        return freeze(root, args.proposal)
    if args.cmd == "run":
        return run(root, args.proposal, args.attempt, args.trusted_ref)
    if args.cmd == "release-check":
        ok, reasons = check_release_evidence(root, args.proposal, args.decision, args.source_ref or release_source_ref(root))
        print(f"{args.proposal}: human release route {'OK' if ok else 'REFUSED'}")
        for r in reasons:
            print(f"  - {r}")
        return 0 if ok else 1
    return guard(root, args.base, args.head, args.approved, args.decisions_ref)


if __name__ == "__main__":
    sys.exit(main())
