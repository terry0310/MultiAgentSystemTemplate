#!/usr/bin/env python3
"""Counterfactual estimate: what if orchestrator sessions ended at a phase boundary
once their context passed a limit?

Usage:
  python scripts/collab/bench/sessions.py --claude-dir DIR [--claude-dir DIR] --out DIR
         [--soft 150000] [--recovery-calls 6]

Model (ESTIMATED, not measured):
  - A phase boundary is an assistant tool call that runs `git commit` with a
    `collab` message (the protocol commits state at every phase transition).
  - Under the policy, at the first boundary after context > --soft the
    session ends; a fresh session starts at the recovery context R and then
    grows by the same per-call increments the real session had.
  - Each restart costs --recovery-calls extra calls at context R (reading
    STATE/CONTEXT/events and reconciling), plus R tokens of cache writes.
  - R is MEASURED: the median context of real sessions at their 6th call.
  - Compactions in the real session are kept (a drop in context is copied).
Outputs total context tokens processed (cache reads + writes + uncached input)
for actual vs policy. It cannot model quality effects of restarting
(re-orientation mistakes), which is why the verdict is capped at Conditional.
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


def session_series(path: Path):
    """Return [(ctx_tokens, is_boundary_after_this_call)] for one main transcript."""
    seen = set()
    calls = []
    pending_boundary = False
    for _, ev in C.iter_jsonl(path):
        if ev is None:
            continue
        msg = ev.get("message")
        if ev.get("type") != "assistant" or not isinstance(msg, dict):
            continue
        content = msg.get("content") if isinstance(msg.get("content"), list) else []
        for c in content:
            if isinstance(c, dict) and c.get("type") == "tool_use" and c.get("name") in ("Bash", "PowerShell"):
                cmd = str((c.get("input") or {}).get("command", ""))
                if "git commit" in cmd and "collab" in cmd:
                    pending_boundary = True
        usage = msg.get("usage")
        mid = msg.get("id")
        if not isinstance(usage, dict) or mid in seen or msg.get("model") == "<synthetic>":
            if pending_boundary and calls:
                calls[-1] = (calls[-1][0], True)
                pending_boundary = False
            continue
        seen.add(mid)
        ctx = (usage.get("input_tokens") or 0) + (usage.get("cache_read_input_tokens") or 0) + (usage.get("cache_creation_input_tokens") or 0)
        calls.append((ctx, pending_boundary))
        pending_boundary = False
    return calls


def simulate(calls, soft, R, k):
    total = 0
    restarts = 0
    offset = 0  # policy ctx = actual ctx - offset (+ R after a restart)
    base = 0
    prev_actual = None
    cur = 0
    for ctx, boundary in calls:
        if prev_actual is not None and ctx < prev_actual * 0.6:
            # real compaction: follow it
            base, offset = 0, 0
            cur = ctx
        else:
            cur = ctx - offset + base
        total += cur
        prev_actual = ctx
        if boundary and cur > soft:
            restarts += 1
            total += k * R + R  # recovery calls + cache write of the new prefix
            offset = ctx
            base = R
    return total, restarts


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--claude-dir", action="append", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--soft", type=int, default=150000)
    ap.add_argument("--recovery-calls", type=int, default=6)
    ap.add_argument("--price-model", default="claude-opus-5-5")
    args = ap.parse_args(argv)
    series = []
    for d in args.claude_dir:
        for f in Path(d).glob("*.jsonl"):  # main sessions only; subagents live in subfolders
            s = session_series(f)
            if len(s) >= 5:
                series.append((f.stem[:8], s))
    if not series:
        print("no sessions", file=sys.stderr)
        return 2
    R = int(C.median(s[min(5, len(s) - 1)][0] for _, s in series))
    actual = sum(sum(c for c, _ in s) for _, s in series)
    policy = 0
    restarts = 0
    boundaries = 0
    per = []
    for sid, s in series:
        t, r = simulate(s, args.soft, R, args.recovery_calls)
        policy += t
        restarts += r
        boundaries += sum(1 for _, b in s if b)
        per.append({"session": sid, "calls": len(s), "actual": sum(c for c, _ in s), "policy": t, "restarts": r})
    calls = sum(len(s) for _, s in series)
    baseline = {"samples": calls, "context_tokens_total": actual, "mean_context_per_call": int(actual / calls), "sessions": len(series)}
    candidate = {"samples": calls + restarts * args.recovery_calls, "context_tokens_total": policy,
                 "mean_context_per_call": int(policy / (calls + restarts * args.recovery_calls)), "sessions": len(series) + restarts}
    pricing = C.load_json(C.config_file(C.FRAMEWORK_ROOT, "pricing.json"), default=None)
    if pricing:
        p = pricing["models"][args.price_model]
        write = p["input"] * pricing["cache_write_multiplier"][pricing.get("cache_write_ttl_assumed", "1h")]
        # Treat processed context as cache reads (they dominate); restarts add R tokens of cache writes each.
        baseline["reference_cost_usd"] = round(actual * p["cache_read"] / 1e6, 2)
        candidate["reference_cost_usd"] = round(((policy - restarts * R) * p["cache_read"] + restarts * R * write) / 1e6, 2)
    od = Path(args.out)
    C.write_json(od / "baseline.json", baseline)
    C.write_json(od / "candidate.json", candidate)
    C.write_json(od / "details.json", {"provenance": "estimated (counterfactual on measured transcripts)",
                                       "recovery_context_R": R, "recovery_calls": args.recovery_calls, "soft_limit": args.soft,
                                       "phase_boundaries_seen": boundaries, "restarts": restarts,
                                       "per_session": sorted(per, key=lambda r: -r["actual"])[:15]})
    print(f"sessions={len(series)} calls={calls} boundaries={boundaries} R={R:,} restarts={restarts}")
    print(f"reference cost (input side only, NOT actual spend): {baseline.get('reference_cost_usd')} -> {candidate.get('reference_cost_usd')}")
    print(f"context tokens: actual={actual:,} policy={policy:,} change={100 * (policy - actual) / actual:.1f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
