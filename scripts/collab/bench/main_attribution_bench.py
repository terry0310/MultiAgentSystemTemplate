#!/usr/bin/env python3
"""Bench for IP-0007: main-session task attribution by content, for every agent with an adapter.

Usage:
  python scripts/collab/bench/main_attribution_bench.py --repo <project> --claude-dir <transcripts> [--claude-dir ...]
         [--codex-logs <dir>] --trial-job <JOB id> --baseline-ref <git ref of the IP-0006 attribution.py> --out <attempt dir>

baseline  = attribution.py as it stands at --baseline-ref (IP-0006: task by time window only), loaded from git
candidate = attribution.py in this checkout (IP-0007)

Validation (frozen spec): a validation call names exactly one TASK id in its own tool inputs. Its own
mention is hidden and its task recomputed from everything else; the hidden task is the ground truth.
The baseline never reads mentions, so it needs no masking. Only counts leave this bench.
"""
from __future__ import annotations

import argparse
import collections
import importlib.util
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import _collab as C  # noqa: E402
import attribution as A  # noqa: E402
import attribution_bench as AB  # noqa: E402  (unit_tests)

IP6_RATES = ("main_tokens_attributed_to_job_rate", "subagent_tokens_attributed_task_or_job_rate",
             "tasks_with_run_duration_rate", "codex_runs_with_model_rate")


def load_baseline_module(ref: str):
    repo = HERE.parents[2]
    src = subprocess.run(["git", "-C", str(repo), "show", f"{ref}:scripts/collab/attribution.py"],
                         capture_output=True, text=True, encoding="utf-8", check=True).stdout
    td = tempfile.mkdtemp(prefix="ip7-baseline-")
    path = Path(td) / "attribution_baseline.py"
    path.write_text(src, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("attribution_baseline", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def ratio(a, b):
    return round(a / b, 4) if b else None


def score(rows):
    """rows: (truth, predicted or None). -> recall, precision, counts."""
    n = len(rows)
    pred = sum(1 for _, p in rows if p)
    ok = sum(1 for t, p in rows if p and p == t)
    return {"n": n, "predicted": pred, "correct": ok, "recall": ratio(ok, n), "precision": ratio(ok, pred)}


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--claude-dir", action="append", required=True)
    ap.add_argument("--codex-logs")
    ap.add_argument("--trial-job", required=True)
    ap.add_argument("--baseline-ref", required=True)
    ap.add_argument("--since", help="YYYY-MM-DD or ISO timestamp (inclusive)")
    ap.add_argument("--until", help="YYYY-MM-DD or ISO timestamp (exclusive)")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    root = Path(args.repo).resolve()
    logs = Path(args.codex_logs) if args.codex_logs else C.collab_dir(root) / "logs"

    B = load_baseline_module(args.baseline_ref)
    since, until = C.parse_day(args.since), C.parse_day(args.until)
    base = B.collect(root, args.claude_dir, logs, since, until, detail=True)
    cand = A.collect(root, args.claude_dir, logs, since, until, detail=True)

    base_windows = {(c["file"], c["id"]): c["tasks"] for c in base["_calls"]}
    sessions = collections.OrderedDict()
    for c in cand["_calls"]:
        sessions.setdefault(c["session"], []).append(c)

    rows = {"all": ([], []), "parallel": ([], []), "trial": ([], [])}  # (baseline rows, candidate rows)
    masked_methods = collections.Counter()
    missing_in_baseline = 0
    for calls in sessions.values():
        anchors = [j for j, c in enumerate(calls) if len(c["named"]) == 1]
        for i in anchors:
            c = calls[i]
            truth = next(iter(c["named"]))
            task, method = A.decide_task(calls, i, anchors, hide_self=True)
            masked_methods[method] += 1
            if (c["file"], c["id"]) in base_windows:
                bw = base_windows[(c["file"], c["id"])]
            else:  # e.g. a Codex main call: IP-0006 did not read it, so it had no attribution
                bw, missing_in_baseline = [], missing_in_baseline + 1
            b_pred = bw[0] if len(bw) == 1 else None
            subsets = ["all"]
            if len(c["tasks"]) >= 2:
                subsets.append("parallel")
            if c["jobs"] == [args.trial_job]:
                subsets.append("trial")
            for s in subsets:
                rows[s][0].append((truth, b_pred))
                rows[s][1].append((truth, task))
    sc = {s: (score(b), score(k)) for s, (b, k) in rows.items()}

    # Tokens of calls inside two or more task windows that end up attributed to one task.
    par_tot = par_cand = 0
    for calls in sessions.values():
        for c in calls:
            if len(c["tasks"]) >= 2:
                par_tot += c["tokens"]
                par_cand += c["tokens"] if c["task_method"] in A.SINGLE_TASK_METHODS else 0
    # IP-0006 assigns a task only when exactly one window contains the call, so it resolves none of these.
    par_base = 0

    def conservation(section):
        tot = section["tokens_total"]
        return abs(tot - sum(section["job_buckets"].values())) + abs(tot - sum(section["task_buckets"].values()))

    samples = sc["all"][1]["n"]
    tests = AB.unit_tests()
    baseline = {"samples": samples,
                "masked_task_recall": sc["all"][0]["recall"], "masked_task_precision": sc["all"][0]["precision"],
                "parallel_masked_task_recall": sc["parallel"][0]["recall"],
                "parallel_tokens_resolved_rate": ratio(par_base, par_tot),
                "trial_masked_task_precision": sc["trial"][0]["precision"],
                "token_conservation_error": conservation(base["claude_main"]),
                **{k: base["rates"].get(k) for k in IP6_RATES}}
    candidate = {"samples": samples,
                 "masked_task_recall": sc["all"][1]["recall"], "masked_task_precision": sc["all"][1]["precision"],
                 "parallel_masked_task_recall": sc["parallel"][1]["recall"],
                 "parallel_tokens_resolved_rate": ratio(par_cand, par_tot),
                 "trial_masked_task_precision": sc["trial"][1]["precision"],
                 "token_conservation_error": conservation(cand["main_sessions"]),
                 "existing_tests_pass_rate": tests,
                 **{k: cand["rates"].get(k) for k in IP6_RATES}}
    details = {"provenance": "measured on the pilot's local files; counts only",
               "baseline_ref": args.baseline_ref, "window": {"since": args.since, "until": args.until},
               "validation": {s: {"baseline": b, "candidate": k} for s, (b, k) in sc.items()},
               "masked_methods": dict(masked_methods),
               "validation_calls_unknown_to_baseline": missing_in_baseline,
               "parallel_tokens": {"total": par_tot, "baseline_resolved": par_base, "candidate_resolved": par_cand},
               "main_sessions": {k: v for k, v in cand["main_sessions"].items() if k != "by_job"},
               "claude_main_baseline": {k: v for k, v in base["claude_main"].items() if k != "by_job"},
               "rates_baseline": base["rates"], "rates_candidate": cand["rates"]}
    out = Path(args.out)
    C.write_json(out / "baseline.json", baseline)
    C.write_json(out / "candidate.json", candidate)
    C.write_json(out / "details.json", details)
    print(f"baseline:  {baseline}\ncandidate: {candidate}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
