"""Per-job comparison: old-workflow jobs (a project's main checkout) vs a framework trial job (its trial worktree).

Usage: per_job.py OUT.json --old-repo P --old-claude D --trial-repo P --trial-claude D --trial-job JOB-ID

Same definitions for every job; all values measured from local files.
"""
import collections
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts" / "collab"))
import _collab as C  # noqa: E402
import attribution as A  # noqa: E402

Q_RE = re.compile(r"(?m)^\W{0,4}Q(\d{1,4})\s*[\.．:：)）]")
REC_RE = re.compile(r"建議|推薦|recommended", re.I)


def job_table(repo: Path, claude_dir: Path, only_jobs=None):
    jobs, tasks, runs, by_tr, with_rounds = A.event_windows(repo / ".ai-collab" / "events.ndjson")
    # tasks and rounds per job
    task_job = {}
    rounds = collections.defaultdict(set)
    dispatch = collections.Counter()
    for _, ev in C.iter_jsonl(repo / ".ai-collab" / "events.ndjson"):
        if not ev:
            continue
        t, j = ev.get("task"), ev.get("job")
        if t and j and str(t).startswith(("TASK", "TRIAL")):
            task_job.setdefault(str(t), j)
            if ev.get("round") is not None:
                rounds[str(t)].add(str(ev["round"]))
            if ev.get("type") in A.START_TYPES:
                dispatch[str(t)] += 1
    jw = A.Windows(jobs)
    # main-session calls: context per call and questions, by job window
    calls = collections.defaultdict(list)
    q_first = {}
    for f in sorted(claude_dir.glob("*.jsonl")):
        seen = set()
        for _, ev in C.iter_jsonl(f):
            if not ev or ev.get("type") != "assistant":
                continue
            msg = ev.get("message") or {}
            ts = C.parse_ts(ev.get("timestamp"))
            if ts is None:
                continue
            for c in msg.get("content") or []:
                if isinstance(c, dict) and c.get("type") == "text":
                    text = c.get("text") or ""
                    for m in Q_RE.finditer(text):
                        q = int(m.group(1))
                        if q not in q_first:
                            q_first[q] = (ts, bool(REC_RE.search(text[m.start(): m.start() + 900])))
            u = msg.get("usage")
            if not isinstance(u, dict) or msg.get("id") in seen or msg.get("model") == "<synthetic>":
                continue
            seen.add(msg.get("id"))
            js = jw.containing(ts)
            if len(js) == 1:
                ctx = (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
                calls[js[0]].append((f.stem, ctx, ctx + (u.get("output_tokens") or 0)))
    qs = collections.defaultdict(list)
    for q, (ts, rec) in q_first.items():
        js = jw.containing(ts)
        if len(js) == 1:
            qs[js[0]].append(rec)
    att = A.collect(repo, [claude_dir], repo / ".ai-collab" / "logs")
    sub_by_job = att["claude_subagents"]["by_job"]
    rows = []
    for j, (lo, hi) in sorted(jobs.items(), key=lambda kv: kv[1][0]):
        if only_jobs and j not in only_jobs:
            continue
        ts_ = [t for t, jj in task_job.items() if jj == j and t in rounds]
        if not ts_:
            continue
        cx = sum(att["per_task"].get(t, {}).get("codex_input", 0) for t in ts_)
        cl = calls.get(j, [])
        n = len(ts_)
        rows.append({
            "job": j, "tasks": n,
            "rounds_per_task": round(sum(len(rounds[t]) for t in ts_) / n, 2),
            "multi_round_tasks": sum(1 for t in ts_ if len(rounds[t]) > 1),
            "dispatch_per_task": round(sum(dispatch[t] for t in ts_) / n, 2),
            "questions": len(qs.get(j, [])),
            "questions_per_task": round(len(qs.get(j, [])) / n, 2),
            "question_rec_rate": round(sum(qs[j]) / len(qs[j]), 2) if qs.get(j) else None,
            "orch_sessions": len({s for s, _, _ in cl}),
            "orch_calls": len(cl),
            "orch_mean_ctx_k": round(sum(c for _, c, _ in cl) / len(cl) / 1000) if cl else None,
            "orch_max_ctx_k": round(max(c for _, c, _ in cl) / 1000) if cl else None,
            "orch_tokens_per_task_m": round(sum(t for _, _, t in cl) / n / 1e6, 1),
            "subagent_tokens_per_task_m": round(sub_by_job.get(j, 0) / n / 1e6, 1),
            "codex_input_per_task_m": round(cx / n / 1e6, 1),
            "calendar_hours": round((hi - lo).total_seconds() / 3600, 1),
        })
    return rows


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    for a in ("--old-repo", "--old-claude", "--trial-repo", "--trial-claude", "--trial-job"):
        ap.add_argument(a, required=True)
    args = ap.parse_args()
    base = job_table(Path(args.old_repo), Path(args.old_claude))
    trial = job_table(Path(args.trial_repo), Path(args.trial_claude), only_jobs={args.trial_job})
    out = {"baseline_jobs": base, "trial_job": trial}
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    keys = ["tasks", "rounds_per_task", "dispatch_per_task", "questions_per_task", "question_rec_rate", "orch_sessions",
            "orch_calls", "orch_mean_ctx_k", "orch_max_ctx_k", "orch_tokens_per_task_m", "subagent_tokens_per_task_m",
            "codex_input_per_task_m", "calendar_hours"]
    print("job".ljust(20), *[k[:14].rjust(14) for k in keys])
    for r in base + [dict(t, job="TRIAL " + t["job"][-10:]) for t in trial]:
        print(r["job"][-20:].ljust(20), *[str(r[k]).rjust(14) for k in keys])
