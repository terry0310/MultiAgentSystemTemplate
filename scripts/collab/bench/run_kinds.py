#!/usr/bin/env python3
"""Measure a window of a project's executor runs by kind (IP-0002 option D).

Usage:
  python scripts/collab/bench/run_kinds.py --repo PROJECT [--since D] [--until D]
         [--codex-logs DIR] [--out FILE] [--runs]

Prints, and with --out writes, one flat metrics file in the form evaluate.py
reads as baseline.json or candidate.json ({"samples": N, "<metric>": number}),
plus a "details" block with the counts behind every rate:

  samples                        tasks with at least one executor run dispatched in the window
  clarification_stops_per_task   executor runs that ended NEEDS_CLARIFICATION, per task (a stop counts once)
  scope_stops_per_task, spec_stops_per_task, other_stops_per_task
                                 the same by the stop's reason code; null unless every stop carries one
  rework_runs_per_task           runs that ended REPORT_READY after the task's first such run, per task
  executor_runs_per_task         every executor dispatch, per task
  tasks_with_stop_rate           share of tasks with at least one stop
  single_run_task_rate           share of tasks whose only run is their first implementation
  stop_reason_recorded_rate      share of stops with a valid reason code
  stop_input_token_share         share of the executor input tokens spent in runs that stopped
  rework_input_token_share       the same for rework runs

Everything is MEASURED from events.ndjson and the `codex exec --json` logs; the
rule is metrics.executor_runs. Nothing but IDs and counts is written. It claims
no improvement: a comparison needs a frozen spec (evaluate.py).
"""
from __future__ import annotations

import argparse
import json
import sys

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import _collab as C  # noqa: E402
import metrics as M  # noqa: E402


def measure(root: Path, since=None, until=None, logdir=None) -> dict:
    er = M.collect_executor_runs(root, since, until, logdir)
    if not er.get("present"):
        return {"samples": 0, "details": {"executor_runs": er}}
    by_reason = er["stops_per_task_by_reason"] or {}
    tok = er["tokens"]["by_kind"]
    share = lambda kind: (tok.get(kind) or {}).get("input_share") if er["tokens"]["input_tokens"] else None  # noqa: E731
    out = {
        "samples": er["tasks"],
        "clarification_stops_per_task": er["stops_per_task"],
        "scope_stops_per_task": by_reason.get("scope"),
        "spec_stops_per_task": by_reason.get("spec"),
        "other_stops_per_task": by_reason.get("other"),
        "rework_runs_per_task": er["rework_runs_per_task"],
        "executor_runs_per_task": er["runs_per_task"],
        "tasks_with_stop_rate": er["tasks_with_stop_rate"],
        "single_run_task_rate": er["single_run_task_rate"],
        "stop_reason_recorded_rate": er["stop_reason_recorded_rate"],
        "stop_input_token_share": share("stop") if "stop" in tok else (0.0 if er["tokens"]["input_tokens"] else None),
        "rework_input_token_share": share("rework") if "rework" in tok else (0.0 if er["tokens"]["input_tokens"] else None),
    }
    out["details"] = {"provenance": "measured from events.ndjson and codex exec --json logs", "rule": er["rule"],
                      "executor_runs": {k: v for k, v in er.items() if k not in ("rule", "per_run", "present")},
                      "per_run": er["per_run"]}
    return out


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--since", help="YYYY-MM-DD or ISO timestamp (inclusive); a run counts by its dispatch time")
    ap.add_argument("--until", help="YYYY-MM-DD or ISO timestamp (exclusive)")
    ap.add_argument("--codex-logs", help="folder of codex exec --json logs (default <repo>/.ai-collab/logs)")
    ap.add_argument("--out", help="write the metrics file here")
    ap.add_argument("--runs", action="store_true", help="also print one line per run")
    args = ap.parse_args(argv)
    root = Path(args.repo).resolve()
    res = measure(root, C.parse_day(args.since), C.parse_day(args.until), args.codex_logs)
    res["details"]["window"] = {"since": args.since, "until": args.until}
    print(json.dumps({k: v for k, v in res.items() if k != "details"}, indent=1))
    er = res["details"]["executor_runs"]
    if er.get("runs"):
        print(json.dumps({k: er[k] for k in ("runs", "tasks", "by_kind", "stops", "status_sources")}, indent=1))
        print(json.dumps({k: {x: v[x] for x in ("runs", "runs_with_log", "input_tokens", "input_share", "median_input_per_run")}
                          for k, v in er["tokens"]["by_kind"].items()}, indent=1))
    if args.runs:
        for r in res["details"].get("per_run", []):
            print(f"{r['run']:34} {r['kind']:21} {r['stop_phase'] or '':27} {r['reason'] or '':6} {r['input_tokens']}")
    if args.out:
        C.write_json(Path(args.out), res)
        print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
