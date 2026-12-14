#!/usr/bin/env python3
"""Measure a Conditional proposal on real work after a date and draft its release evidence.

Usage:
  python scripts/collab/release_evidence.py IP-0005|IP-0006|IP-0007 --repo <project> --since DATE [--until DATE]
         [--claude-dir D ...] [--codex-logs DIR] [--parallel-job JOB] [--baseline-ref REF] [--write]

The human release route (SAFETY.md "Release routes") needs `experiments/<IP>/release-evidence.json` with
measured values for every guardrail of the frozen spec, named source files and monitoring detectors. This
script measures the window with the proposal's own bench (or, for IP-0005, `event.py check` and the
metrics git rule), checks every guardrail with gate.json's directions, and prints the draft. With
--write it writes the evidence file and a measurements file next to it (both relative paths inside
this repository, so they can be committed as the evidence's sources). It never writes a decision.

Guardrail baselines: a spec guardrail with `min`/`max` uses that bound; `no_worse_than_baseline` uses
the bench's baseline value. Anything that cannot be measured is reported, never filled in.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _collab as C  # noqa: E402

MONITORS = {"IP-0005": ["DET-EVT-01", "DET-EVT-02", "DET-EVT-03"], "IP-0006": ["DET-ATTR-01", "DET-ATTR-02"],
            "IP-0007": ["DET-ATTR-03", "DET-ATTR-04"]}
BENCH = {"IP-0006": "attribution_bench.py", "IP-0007": "main_attribution_bench.py"}
# IP-0006 release condition chosen by the HUMAN_OWNER on 2026-12-11.
IP6_MIN_COMPARABLE_CALLS = 100
IP5_MIN_EVENTS = 300


def guardrails_from(spec: dict, base: dict, cand: dict) -> list:
    out = []
    for g in spec.get("guardrails", []):
        m = g["metric"]
        if "min" in g:
            b, note = g["min"], "baseline = frozen spec minimum"
        elif "max" in g:
            b, note = g["max"], "baseline = frozen spec maximum"
        else:
            b, note = base.get(m), "baseline = IP-0006 method on the same window"
        out.append({"metric": m, "baseline": b, "candidate": cand.get(m), "note": note})
    return out


def check_guardrails(gate: dict, guardrails: list) -> list:
    """Same rule as evaluate.check_release_evidence (directions and tolerances from gate.json)."""
    rules = gate.get("rules", {})
    directions, tolerances = rules.get("metric_directions", {}), rules.get("metric_tolerances", {})
    problems = []
    for g in guardrails:
        m, b, c = g["metric"], g["baseline"], g["candidate"]
        if m not in directions:
            problems.append(f"{m}: gate.json rules.metric_directions has no direction (protected file; needs a HUMAN_OWNER decision)")
            continue
        if not isinstance(b, (int, float)) or not isinstance(c, (int, float)):
            problems.append(f"{m}: not measured (baseline {b}, candidate {c})")
            continue
        tol = float(tolerances.get(m, 0.0))
        if not (c >= b - tol if directions[m] == "higher" else c <= b + tol):
            problems.append(f"{m}: regressed (baseline {b}, candidate {c}, {directions[m]} is better)")
    return problems


def run_bench(ip: str, args, out: Path) -> tuple:
    cmd = [sys.executable, "-B", str(HERE / "bench" / BENCH[ip]), "--repo", args.repo, "--out", str(out), "--since", args.since]
    if args.until:
        cmd += ["--until", args.until]
    for d in args.claude_dir or []:
        cmd += ["--claude-dir", d]
    if args.codex_logs:
        cmd += ["--codex-logs", args.codex_logs]
    if ip == "IP-0007":
        if not args.parallel_job or not args.baseline_ref:
            raise SystemExit("IP-0007 needs --parallel-job (a job with parallel tasks in the window) and --baseline-ref")
        cmd += ["--trial-job", args.parallel_job, "--baseline-ref", args.baseline_ref]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode:
        raise SystemExit(f"bench failed:\n{p.stdout}\n{p.stderr}")
    return (C.load_json(out / "baseline.json"), C.load_json(out / "candidate.json"), C.load_json(out / "details.json"))


def measure_ip5(args) -> tuple:
    import event
    import metrics
    proj = Path(args.repo).resolve()
    since, until = C.parse_day(args.since), C.parse_day(args.until)
    chk = event.check(proj, C.collab_dir(proj) / "events.ndjson", since=since, until=until)
    git = metrics.collect_git(proj, since, until)
    kinds = git.get("kinds", {})
    collab = kinds.get("collab", 0)
    cand = {"events": chk["lines"], "events_written_by_tool": chk["tool_written"],
            "events_hand_written": len(chk["hand_written"]), "event_anomalies_per_100": round(100 * chk["anomalies"] / chk["lines"], 3) if chk["lines"] else None,
            # A line that cannot be parsed is an event lost to every reader.
            "events_lost": len(chk["parse_errors"]),
            "collab_commits": collab,
            "collab_fix_commit_rate": round(kinds.get("collab_bookkeeping_fix", 0) / collab, 4) if collab else None}
    details = {"anomalies": {k: (len(v) if isinstance(v, list) else v) for k, v in chk.items()}, "git_kinds": kinds}
    return {}, cand, details


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("proposal", choices=sorted(MONITORS))
    ap.add_argument("--repo", required=True, help="the project whose real work is measured")
    ap.add_argument("--since", required=True, help="start of the window: after the trial / release (YYYY-MM-DD or ISO)")
    ap.add_argument("--until")
    ap.add_argument("--claude-dir", action="append")
    ap.add_argument("--codex-logs")
    ap.add_argument("--parallel-job")
    ap.add_argument("--baseline-ref")
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    ip = args.proposal
    root = C.repo_root()
    ledger = C.ledger_dir(root)
    spec = C.load_json(ledger / "experiments" / ip / "spec.json", default=None)
    if not spec:
        raise SystemExit(f"no frozen spec for {ip} in {ledger}")
    gate = C.load_json(C.config_file(root, "gate.json"), default={}) or {}
    if ip == "IP-0005":
        base, cand, details = measure_ip5(args)
    else:
        if not args.claude_dir:
            raise SystemExit("--claude-dir is required for attribution proposals")
        with tempfile.TemporaryDirectory() as td:
            base, cand, details = run_bench(ip, args, Path(td))
    guardrails = guardrails_from(spec, base, cand)
    notes = []
    if ip == "IP-0006":
        # Monitoring threshold approved with the revised metric (HUMAN_OWNER 2026-12-10).
        guardrails.append({"metric": "subagent_tokens_attributed_task_or_job_rate", "baseline": 0.9,
                           "candidate": (details.get("rates") or {}).get("subagent_tokens_attributed_task_or_job_rate"),
                           "note": "baseline = DET-ATTR-01 threshold"})
        n = (details.get("main_validation") or {}).get("calls_single_task_and_named", 0)
        if n < IP6_MIN_COMPARABLE_CALLS:
            notes.append(f"only {n} comparable main-session calls in the window; the HUMAN_OWNER asked for >= {IP6_MIN_COMPARABLE_CALLS} (2026-12-11)")
    if ip == "IP-0005" and (cand.get("events_written_by_tool") or 0) < IP5_MIN_EVENTS:
        # Counted from the mark event.py puts on its lines (1.2.5). Before, every line in the window counted,
        # although most of the pilot's first 514 post-trial events had been appended by hand.
        notes.append(f"only {cand.get('events_written_by_tool')} of {cand.get('events')} events in the window carry event.py's mark; "
                     f"the HUMAN_OWNER asked for about {IP5_MIN_EVENTS} events written with event.py over several jobs "
                     "before a release (2026-12-11)")
    effect_keys = [t["metric"] for t in spec.get("targets", [])] + (
        ["events", "events_written_by_tool", "events_hand_written", "collab_commits"] if ip == "IP-0005" else [])
    measured_effect = {k: {"baseline": base.get(k), "candidate": cand.get(k)} if base else cand.get(k) for k in effect_keys}
    problems = check_guardrails(gate, guardrails)
    stamp = C.now_local().strftime("%Y%m%d")
    meas_rel = (ledger / "evidence" / f"{ip}-{stamp}-measurements.json").relative_to(root).as_posix()
    evidence = {
        "proposal": ip, "data_kind": "measured",
        "summary": f"Measured on real work from {args.since} to {args.until or 'now'} with {Path(__file__).name}.",
        "window": {"since": args.since, "until": args.until},
        "measured_effect": measured_effect,
        "guardrails": guardrails,
        "monitoring_detectors": MONITORS[ip],
        "sources": [meas_rel, (HERE / Path(__file__).name).relative_to(root).as_posix()],
        "generated_by": f"scripts/collab/{Path(__file__).name}", "generated_at": C.iso_now(),
    }
    report = {"ready_for_release_check": not problems and not notes, "problems": problems, "notes": notes, "evidence": evidence}
    print(json.dumps(report, ensure_ascii=False, indent=1))
    if args.write:
        C.write_json(root / meas_rel, {"proposal": ip, "window": evidence["window"], "baseline": base, "candidate": cand, "details": details})
        C.write_json(ledger / "experiments" / ip / "release-evidence.json", evidence)
        print(f"wrote {meas_rel} and {(ledger / 'experiments' / ip / 'release-evidence.json').relative_to(root).as_posix()}")
    return 0 if report["ready_for_release_check"] else 1


if __name__ == "__main__":
    sys.exit(main())
