#!/usr/bin/env python3
"""Bench for IP-0006: attribution of tokens and time to jobs, tasks, stages and Codex models.

Usage:
  python scripts/collab/bench/attribution_bench.py --repo <project> --claude-dir <transcripts> [--claude-dir ...]
         [--codex-logs <dir>] --out <experiment attempt dir>

baseline  = the metrics.py snapshot before IP-0006, which has no attribution (all rates 0)
candidate = attribution.collect() on the same data

Validation uses a SECOND source for each attribution, parsed here independently:
  subagents   task named in the subagent's .meta.json description vs the task taken from its first prompt
  main calls  TASK ids named in the call's own tool inputs (re-parsed from the transcript here)
              vs the single task whose event window contains the call
Also checks token conservation across buckets and runs the unit tests.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import _collab as C  # noqa: E402
import attribution as A  # noqa: E402

TASK_RE = re.compile(r"\b((?:TASK|TRIAL)-\d{3,})\b")


def meta_task(sub_jsonl: Path):
    meta = sub_jsonl.with_name(sub_jsonl.name[:-len(".jsonl")] + ".meta.json")
    if not meta.exists():
        return None
    try:
        desc = json.loads(meta.read_text(encoding="utf-8")).get("description", "")
    except (OSError, json.JSONDecodeError):
        return None
    m = TASK_RE.search(desc or "")
    return m.group(1) if m else None


def tool_mentions(transcript: Path) -> dict:
    """message id -> set of TASK ids named in that message's tool_use inputs."""
    out = {}
    for _, ev in C.iter_jsonl(transcript):
        msg = (ev or {}).get("message")
        if not isinstance(msg, dict) or ev.get("type") != "assistant" or not isinstance(msg.get("content"), list):
            continue
        ids = set()
        for c in msg["content"]:
            if isinstance(c, dict) and c.get("type") == "tool_use":
                ids.update(TASK_RE.findall(json.dumps(c.get("input", {}), ensure_ascii=False)))
        if ids:
            out.setdefault(msg.get("id"), set()).update(ids)
    return out


def unit_tests() -> float:
    p = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(HERE.parent / "tests")],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    ran = re.search(r"Ran (\d+) test", p.stderr)
    bad = re.search(r"FAILED \((?:failures=(\d+))?(?:, )?(?:errors=(\d+))?\)", p.stderr)
    n = int(ran.group(1)) if ran else 0
    failed = (int(bad.group(1) or 0) + int(bad.group(2) or 0)) if bad else 0
    return round((n - failed) / n, 4) if n else 0.0


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--claude-dir", action="append", required=True)
    ap.add_argument("--codex-logs")
    ap.add_argument("--since", help="YYYY-MM-DD or ISO timestamp (inclusive)")
    ap.add_argument("--until", help="YYYY-MM-DD or ISO timestamp (exclusive)")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    root = Path(args.repo).resolve()
    logs = Path(args.codex_logs) if args.codex_logs else C.collab_dir(root) / "logs"
    since, until = C.parse_day(args.since), C.parse_day(args.until)
    res = A.collect(root, args.claude_dir, logs, since, until, detail=True)

    # Subagent agreement: first prompt vs meta.json description.
    mains, subs = A.transcript_files(args.claude_dir)
    by_name = {s.name: s for s in subs}
    both = agree = 0
    disagreements = []
    for r in res["_subagents"]:
        mt = meta_task(by_name[r["file"]])
        if r["task"] and mt:
            both += 1
            if r["task"] == mt:
                agree += 1
            else:
                disagreements.append({"file": r["file"], "prompt": r["task"], "meta": mt})

    # Main-call agreement: time-window task vs TASK ids named in the call's tool inputs.
    mentions = {}
    for f in mains:
        mentions[f.name] = tool_mentions(f)
    m_both = m_agree = 0
    for c in res["_calls"]:
        if len(c["tasks"]) != 1:
            continue
        named = mentions.get(c["file"], {}).get(c["id"])
        if not named:
            continue
        m_both += 1
        m_agree += c["tasks"][0] in named

    # Conservation across buckets.
    cm, cs = res["claude_main"], res["claude_subagents"]
    err = abs(cm["tokens_total"] - sum(cm["job_buckets"].values())) + abs(cm["tokens_total"] - sum(cm["task_buckets"].values()))
    attributed_sub = sum(v.get("subagent_tokens", 0) for v in res["per_task"].values())
    err += abs(cs["tokens_total"] - attributed_sub - cs["unattributed_tokens"])

    rates = res["rates"]
    samples = cs["transcripts"]
    baseline = {"samples": samples, "subagent_tokens_attributed_rate": 0.0, "main_tokens_attributed_to_job_rate": 0.0,
                "tasks_with_run_duration_rate": 0.0, "codex_runs_with_model_rate": 0.0}
    candidate = {"samples": samples,
                 "subagent_tokens_attributed_rate": rates["subagent_tokens_attributed_rate"],
                 "main_tokens_attributed_to_job_rate": rates["main_tokens_attributed_to_job_rate"],
                 "tasks_with_run_duration_rate": rates["tasks_with_run_duration_rate"],
                 "codex_runs_with_model_rate": rates["codex_runs_with_model_rate"],
                 "subagent_attribution_agreement": round(agree / both, 4) if both else None,
                 "main_task_attribution_agreement": round(m_agree / m_both, 4) if m_both else None,
                 "token_conservation_error": err,
                 "existing_tests_pass_rate": unit_tests()}
    details = {"provenance": "measured on the pilot's local files", "window": {"since": args.since, "until": args.until},
               "subagent_validation": {"both_sources": both, "agree": agree, "disagreements": disagreements[:20]},
               "main_validation": {"calls_single_task_and_named": m_both, "agree": m_agree},
               "rates": rates, "codex_models": res["codex_models"], "codex_model_sources": res["codex_model_sources"],
               "claude_main": {k: v for k, v in cm.items() if k != "by_job"}, "claude_subagents": cs,
               "tasks": res["tasks"], "tasks_with_run_duration": res["tasks_with_run_duration"], "runs_timed": res["runs_timed"]}
    out = Path(args.out)
    C.write_json(out / "baseline.json", baseline)
    C.write_json(out / "candidate.json", candidate)
    C.write_json(out / "details.json", details)
    print(json.dumps(candidate, indent=1))
    print(json.dumps({k: details[k] for k in ("subagent_validation", "main_validation", "codex_model_sources", "tasks", "tasks_with_run_duration")}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
