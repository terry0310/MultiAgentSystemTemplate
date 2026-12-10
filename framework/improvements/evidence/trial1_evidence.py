#!/usr/bin/env python3
"""Build release evidence for IP-0001, IP-0004 and IP-0006 from framework trial 1.

Run from the template worktree (paths and job IDs are local to the pilot project and not published):
  COLLAB_IMPROVE_DIR=framework/improvements python framework/improvements/evidence/trial1_evidence.py \
      --old-repo <project main checkout> --old-claude <its Claude Code transcript folder> \
      --trial-repo <project>.fw-pilot --trial-claude <its transcript folder> \
      --trial-job <JOB-ID> --trial-start <ISO time> --comparable <JOB-ID,JOB-ID,...>

Every number is computed here from local files (main checkout = old workflow, trial worktree = new framework).
Comparable old jobs: the project's earlier jobs with 2-7 tasks (same population as framework/TRIAL-1.md).
Writes framework/improvements/experiments/<IP>/release-evidence.json and evidence/trial1-measurements.json.
"""
import json
import os
import re
import statistics
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "collab"))
sys.path.insert(0, str(HERE))
import _collab as C  # noqa: E402
import attribution as A  # noqa: E402
import per_job  # noqa: E402



def med(rows, key):
    vals = [r[key] for r in rows if r.get(key) is not None]
    return round(statistics.median(vals), 3) if vals else None


def reconciled_by_job(repo):
    out = {}
    for _, ev in C.iter_jsonl(repo / ".ai-collab" / "events.ndjson"):
        if ev and ev.get("type") == "state.reconciled" and ev.get("job"):
            out[ev["job"]] = out.get(ev["job"], 0) + 1
    return out


def summarize_production(repo):
    """Bytes of full logs written by summarize.py vs bytes it printed to the executor."""
    full = printed = n = 0
    for f in sorted((repo / ".ai-collab" / "logs").glob("TASK-*-executor.jsonl")):
        task = f.name[:8]
        for _, ev in C.iter_jsonl(f):
            it = (ev or {}).get("item") or {}
            if ev.get("type") != "item.completed" or it.get("type") != "command_execution" or "summarize.py" not in it.get("command", ""):
                continue
            m = re.search(r"--log\s+[\"']?([^\"'\s]+)", it["command"])
            if not m:
                continue
            p = m.group(1).replace("\\", "/")
            base_name = os.path.basename(p)
            cands = [repo / p, repo / ".worktrees" / task / p, repo / ".ai-collab" / "logs" / base_name]
            cands += [Path(x) for x in sorted((repo / ".worktrees").glob(f"*/.ai-collab/logs/{base_name}"))]
            for cand in cands:
                if cand.is_file():
                    full += cand.stat().st_size
                    printed += len((it.get("aggregated_output") or "").encode("utf-8", "replace"))
                    n += 1
                    break
    return {"runs_matched": n, "full_log_bytes": full, "printed_bytes": printed}


def main():
    import argparse
    ap = argparse.ArgumentParser()
    for a in ("--old-repo", "--old-claude", "--trial-repo", "--trial-claude", "--trial-job", "--trial-start", "--comparable"):
        ap.add_argument(a, required=True)
    args = ap.parse_args()
    OLD_REPO, OLD_CLAUDE = Path(args.old_repo), Path(args.old_claude)
    PILOT, TRIAL_CLAUDE = Path(args.trial_repo), Path(args.trial_claude)
    TRIAL_JOB, COMPARABLE = args.trial_job, set(args.comparable.split(","))
    base = per_job.job_table(OLD_REPO, OLD_CLAUDE)
    comp = [r for r in base if r["job"] in COMPARABLE]
    trial = per_job.job_table(PILOT, TRIAL_CLAUDE, only_jobs={TRIAL_JOB})[0]
    rec_base = reconciled_by_job(OLD_REPO)
    rec_trial = reconciled_by_job(PILOT).get(TRIAL_JOB, 0)
    att = A.collect(PILOT, [TRIAL_CLAUDE], PILOT / ".ai-collab" / "logs", since=C.parse_ts(args.trial_start))
    cm, cs = att["claude_main"], att["claude_subagents"]
    conservation = abs(cm["tokens_total"] - sum(cm["job_buckets"].values())) + abs(cs["tokens_total"] - sum(v.get("subagent_tokens", 0) for v in att["per_task"].values()) - cs["unattributed_tokens"])
    summ = summarize_production(PILOT)
    replay = C.load_json(ROOT / "framework" / "improvements" / "experiments" / "IP-0004" / "attempt-2" / "candidate.json")
    # IP-0006 spec guardrails measured on the trial with the same bench (second-source agreement, tests).
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        subprocess.run([sys.executable, str(ROOT / "scripts" / "collab" / "bench" / "attribution_bench.py"), "--repo", str(PILOT),
                        "--claude-dir", str(TRIAL_CLAUDE), "--out", td], check=True, capture_output=True)
        attr_bench = C.load_json(Path(td) / "candidate.json")

    measurements = {
        "comparable_jobs": sorted(COMPARABLE), "trial_job": TRIAL_JOB,  # replaced by labels before publication
        "baseline_median": {k: med(comp, k) for k in ("rounds_per_task", "questions_per_task", "orch_mean_ctx_k", "orch_max_ctx_k", "orch_tokens_per_task_m")},
        "trial": {k: trial[k] for k in ("tasks", "rounds_per_task", "questions_per_task", "orch_sessions", "orch_mean_ctx_k", "orch_max_ctx_k", "orch_tokens_per_task_m")},
        "state_reconciled_per_session": {"baseline_median": med([{"v": rec_base.get(r["job"], 0) / max(1, r["orch_sessions"])} for r in comp], "v"),
                                         "trial": round(rec_trial / max(1, trial["orch_sessions"]), 3)},
        "summarize_production": summ,
        "attribution_trial_rates": att["rates"], "token_conservation_error": conservation,
        "attribution_bench_on_trial": attr_bench,
    }
    (HERE / "trial1-measurements.json").write_text(json.dumps(measurements, ensure_ascii=False, indent=1), encoding="utf-8")

    sources = ["framework/TRIAL-1.md", "framework/improvements/evidence/trial1_evidence.py", "framework/improvements/evidence/trial1-measurements.json"]
    bm, tr = measurements["baseline_median"], measurements["trial"]
    evidence = {
        "IP-0001": {
            "summary": "Context guard fired once in each of 3 orchestrator sessions; sessions ended and recovered from files.",
            "measured_effect": {"orch_mean_ctx_k": [bm["orch_mean_ctx_k"], tr["orch_mean_ctx_k"]], "orch_max_ctx_k": [bm["orch_max_ctx_k"], tr["orch_max_ctx_k"]],
                                "orch_tokens_per_task_m": [bm["orch_tokens_per_task_m"], tr["orch_tokens_per_task_m"]]},
            "guardrails": [
                {"metric": "state_reconciled_per_session", "baseline": measurements["state_reconciled_per_session"]["baseline_median"],
                 "candidate": measurements["state_reconciled_per_session"]["trial"]},
                {"metric": "rounds_per_task", "baseline": bm["rounds_per_task"], "candidate": tr["rounds_per_task"]},
                {"metric": "questions_per_task", "baseline": bm["questions_per_task"], "candidate": tr["questions_per_task"]}],
            "monitoring_detectors": ["DET-CTX-01"]},
        "IP-0004": {
            "summary": "summarize.py used by all three executors in real work.",
            "measured_effect": {"full_log_bytes": summ["full_log_bytes"], "printed_bytes": summ["printed_bytes"], "runs": summ["runs_matched"]},
            "guardrails": [
                {"metric": "failure_signal_recall", "baseline": 1.0, "candidate": replay["failure_signal_recall"], "note": "replay, attempt 2"},
                {"metric": "failing_samples_full_recall_rate", "baseline": 1.0, "candidate": replay["failing_samples_full_recall_rate"], "note": "replay, attempt 2"},
                {"metric": "holdout_failure_signal_recall", "baseline": 1.0, "candidate": replay["holdout_failure_signal_recall"], "note": "replay, attempt 2"},
                {"metric": "rounds_per_task", "baseline": bm["rounds_per_task"], "candidate": tr["rounds_per_task"], "note": "trial vs comparable jobs"}],
            "monitoring_detectors": ["DET-OUT-01"]},
        "IP-0006": {
            "summary": "Attribution computed on the trial job in production.",
            "measured_effect": att["rates"],
            "guardrails": [
                {"metric": "token_conservation_error", "baseline": 0, "candidate": conservation},
                {"metric": "subagent_attribution_agreement", "baseline": 0.95, "candidate": attr_bench["subagent_attribution_agreement"], "note": "baseline = frozen spec minimum"},
                {"metric": "main_task_attribution_agreement", "baseline": 0.8, "candidate": attr_bench["main_task_attribution_agreement"], "note": "baseline = frozen spec minimum"},
                {"metric": "existing_tests_pass_rate", "baseline": 1.0, "candidate": attr_bench["existing_tests_pass_rate"]},
                {"metric": "subagent_tokens_attributed_task_or_job_rate", "baseline": 0.9, "candidate": att["rates"]["subagent_tokens_attributed_task_or_job_rate"], "note": "baseline = DET-ATTR-01 threshold"}],
            "monitoring_detectors": ["DET-ATTR-01", "DET-ATTR-02"]},
    }
    for ip, body in evidence.items():
        body.update({"proposal": ip, "data_kind": "measured", "sources": sources,
                     "generated_by": "framework/improvements/evidence/trial1_evidence.py", "generated_at": C.iso_now()})
        C.write_json(ROOT / "framework" / "improvements" / "experiments" / ip / "release-evidence.json", body)
    print(json.dumps(measurements, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
