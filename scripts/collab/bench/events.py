#!/usr/bin/env python3
"""Replay benchmark: write a project's historical events through event.py.

Usage:
  python scripts/collab/bench/events.py --events PATH/events.ndjson --out DIR [--git-repo PATH]

baseline  = anomalies in the events as they were hand-written
candidate = anomalies after the same events are re-emitted with event.build_event
            (aliases canonicalised; unknown types kept with --allow-new so no
            event is lost, but still counted as anomalies)

Also records, from git, the share of collab commits that only correct earlier
bookkeeping (`collab_fix_commit_rate`). That metric is MEASURED for the
baseline; for the candidate it can only come from a pilot after adoption, so
the candidate file leaves it out unless --pilot-snapshot supplies it.
"""
from __future__ import annotations

import argparse
import sys

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import _collab as C  # noqa: E402
import event as EV  # noqa: E402
import metrics as M  # noqa: E402


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--events", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--git-repo")
    ap.add_argument("--pilot-snapshot", help="metrics snapshot taken after adoption, for collab_fix_commit_rate")
    args = ap.parse_args(argv)
    root = C.repo_root(str(HERE))  # vocabulary from this framework checkout
    src = Path(args.events)
    base = EV.check(root, src)
    lost = 0
    n = 0
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "events.ndjson"
        for _, ev in C.iter_jsonl(src):
            if ev is None:
                lost += 1
                continue
            n += 1
            extra = {k: v for k, v in ev.items() if k not in ("ts", "type", "actor", "summary", "job", "task", "round")}
            actor = ev.get("actor") if ev.get("actor") in EV.ACTORS else "ORCHESTRATOR"
            try:
                new = EV.build_event(root, str(ev.get("type") or "note"), str(ev.get("summary") or "(no summary)"), actor,
                                     ev.get("task"), ev.get("job"), ev.get("round"), extra, allow_new=True,
                                     ts=ev.get("ts") if C.parse_ts(ev.get("ts")) else C.iso_now(),
                                     stop_rule=False)  # 1.2.6: old stops carry no reason code; they are not lost events
            except ValueError:
                lost += 1
                continue
            EV.append(out, new)
        cand = EV.check(root, out)
    baseline = {"samples": base["lines"], "event_anomalies_per_100": round(100 * base["anomalies"] / max(1, base["lines"]), 3),
                "events_lost": 0}
    candidate = {"samples": cand["lines"], "event_anomalies_per_100": round(100 * cand["anomalies"] / max(1, cand["lines"]), 3),
                 "events_lost": lost}
    if args.git_repo:
        g = M.collect_git(Path(args.git_repo), None, None)
        k = g.get("kinds", {})
        if k.get("collab"):
            baseline["collab_fix_commit_rate"] = round(k.get("collab_bookkeeping_fix", 0) / k["collab"], 4)
            baseline["collab_to_code_ratio"] = g.get("collab_to_code_ratio")
    if args.pilot_snapshot:
        snap = C.load_json(Path(args.pilot_snapshot))
        k = snap.get("git", {}).get("kinds", {})
        if k.get("collab"):
            candidate["collab_fix_commit_rate"] = round(k.get("collab_bookkeeping_fix", 0) / k["collab"], 4)
            candidate["collab_to_code_ratio"] = snap["git"].get("collab_to_code_ratio")
    od = Path(args.out)
    C.write_json(od / "baseline.json", baseline)
    C.write_json(od / "candidate.json", candidate)
    C.write_json(od / "details.json", {"provenance": "replay-measured (events); git counts measured", "baseline_check": {k: v for k, v in base.items() if k not in ("bad_ts", "parse_errors", "missing_fields")},
                                       "candidate_check": {k: v for k, v in cand.items() if k not in ("bad_ts", "parse_errors", "missing_fields")}})
    print(f"baseline: {baseline}\ncandidate: {candidate}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
