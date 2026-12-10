#!/usr/bin/env python3
"""Replay benchmark: command-output summarisation on real `codex exec --json` logs.

Usage:
  python scripts/collab/bench/tool_output.py --logs PATH/TO/.ai-collab/logs --out DIR
         [--variant summarize|tail20] [--min-bytes 0]

Takes every recorded command_execution whose command runs tests, an analyzer or
a build, and compares what the agent would read:
  baseline  = the raw output (what the run actually emitted)
  candidate = the chosen variant applied to the same output
              summarize: scripts/collab/summarize.py
              tail20:    the last 20 lines only (negative control)

Ground truth for "failure signal" is defined HERE with tool-specific rules that
are deliberately different from summarize.py's own patterns, so the benchmark
does not grade the summariser with its own regex.

Writes baseline.json and candidate.json (flat metrics) for evaluate.py, plus
details.json with per-family numbers. Provenance: replay-measured. Caveat: the
agent's tool may truncate long output before the model sees it, so byte counts
are what the command EMITS, an upper bound on what enters the context.
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import sys

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import _collab as C  # noqa: E402
from summarize import summarize  # noqa: E402

FAMILY = [
    ("test", re.compile(r"\b(flutter|dart)\s+test\b|\bnpm (run )?test\b|\bvitest\b|\bpytest\b|\bjest\b", re.I)),
    ("analyze", re.compile(r"\b(flutter|dart)\s+analyze\b|\beslint\b|\boxlint\b|\btsc\b", re.I)),
    ("build", re.compile(r"\bflutter\s+build\b|\bdart\s+compile\b|\bnpm run build\b|\bmsbuild\b|\bcmake --build\b", re.I)),
]
# Ground truth: lines a developer must see to act on a failure.
TRUTH = [
    re.compile(r"^\d\d:\d\d \+\d+(?: ~\d+)? -\d+: .*\[E\]\s*$"),          # flutter/dart test: failing test header
    re.compile(r"^\s*(Expected|Actual):\s"),                                # matcher failure detail
    re.compile(r"^\s*(error|warning)\s+[•-]\s"),                            # dart/flutter analyze finding
    re.compile(r"(^|[\s(])error( [A-Z]+\d+)?\s*:", re.I),                   # compiler / msbuild error
    re.compile(r"^\s*(FAIL|FAILED)\b"),                                     # jest/vitest/pytest
    re.compile(r"Traceback \(most recent call last\)"),
    re.compile(r"Some tests failed|Test failed\. See exception logs above", re.I),
    re.compile(r"Build process failed|BUILD FAILED|Error: .*failed", re.I),
]


def family(cmd: str):
    for name, rx in FAMILY:
        if rx.search(cmd):
            return name
    return None


def truth_lines(text: str):
    return [l.strip() for l in text.splitlines() if any(rx.search(l) for rx in TRUTH) and l.strip()]


def tail20(text: str, exit_code):
    return "\n".join(text.splitlines()[-20:])


def truncate_head_tail(text: str, budget: int) -> str:
    """A generic middle-truncation model (keep head and tail). Not Codex's exact policy."""
    b = text.encode("utf-8", "replace")
    if len(b) <= budget:
        return text
    half = budget // 2
    return b[:half].decode("utf-8", "ignore") + "\n…truncated…\n" + b[-half:].decode("utf-8", "ignore")


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--logs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--variant", default="summarize", choices=["summarize", "tail20"])
    ap.add_argument("--min-bytes", type=int, default=0)
    ap.add_argument("--holdout", help="folder of plain-text *.log files (family from file name) used as an unseen set")
    ap.add_argument("--truncation-budget", type=int, default=40000, help="bytes, for the informational truncation model")
    args = ap.parse_args(argv)
    fn = (lambda t, e: summarize(t, e)) if args.variant == "summarize" else tail20
    samples = []
    for f in sorted(Path(args.logs).glob("*.jsonl")):
        for _, ev in C.iter_jsonl(f):
            if not ev or ev.get("type") != "item.completed":
                continue
            it = ev.get("item") or {}
            if it.get("type") != "command_execution":
                continue
            fam = family(it.get("command") or "")
            out = it.get("aggregated_output") or ""
            if not fam or len(out.encode("utf-8", "replace")) < args.min_bytes:
                continue
            samples.append((fam, it.get("exit_code"), out))
    if not samples:
        print("no samples found", file=sys.stderr)
        return 2
    agg = collections.defaultdict(lambda: collections.Counter())
    base_bytes = cand_bytes = 0
    truth_total = truth_kept = trunc_kept = 0
    failing = failing_full = 0
    large_base = large_cand = 0
    for fam, code, out in samples:
        cand = fn(out, code)
        bb = len(out.encode("utf-8", "replace"))
        cb = len(cand.encode("utf-8", "replace"))
        base_bytes += bb
        cand_bytes += cb
        if bb > 8000:
            large_base += bb
            large_cand += cb
        gt = truth_lines(out)
        kept = sum(1 for l in gt if l in cand)
        tr = truncate_head_tail(out, args.truncation_budget)
        tkept = sum(1 for l in gt if l in tr)
        truth_total += len(gt)
        truth_kept += kept
        trunc_kept += tkept
        if gt:
            failing += 1
            failing_full += kept == len(gt)
        a = agg[fam]
        a["samples"] += 1
        a["base_bytes"] += bb
        a["cand_bytes"] += cb
        a["truth"] += len(gt)
        a["kept"] += kept
        a["trunc_kept"] += tkept
    recall = truth_kept / truth_total if truth_total else 1.0
    common = {"samples": len(samples), "samples_with_failure_signal": failing}
    baseline = dict(common, bytes_emitted_total=base_bytes, bytes_emitted_large_outputs=large_base,
                    failure_signal_recall=1.0, failing_samples_full_recall_rate=1.0)
    candidate = dict(common, bytes_emitted_total=cand_bytes, bytes_emitted_large_outputs=large_cand,
                     failure_signal_recall=round(recall, 4),
                     failing_samples_full_recall_rate=round(failing_full / failing, 4) if failing else 1.0)
    details = {
        "provenance": "replay-measured on recorded codex exec logs",
        "variant": args.variant,
        "families": {k: dict(v) for k, v in agg.items()},
        "failure_truth_lines": truth_total,
        "head_tail_truncation_model": {"budget_bytes": args.truncation_budget,
                                       "failure_signal_recall": round(trunc_kept / truth_total, 4) if truth_total else 1.0,
                                       "note": "generic keep-head-and-tail model, not the agent's exact truncation policy"},
    }
    if args.holdout:
        hb = hc = ht = hk = hn = 0
        for f in sorted(Path(args.holdout).glob("*.log")):
            name = f.name.lower()
            fam = "test" if re.search(r"-test|-it-|integration", name) else "analyze" if "analyze" in name else "build" if "build" in name else None
            if not fam:
                continue
            text = f.read_text(encoding="utf-8", errors="replace")
            cand = fn(text, None)
            gt = truth_lines(text)
            hn += 1
            hb += len(text.encode("utf-8", "replace"))
            hc += len(cand.encode("utf-8", "replace"))
            ht += len(gt)
            hk += sum(1 for l in gt if l in cand)
        hrec = round(hk / ht, 4) if ht else 1.0
        baseline.update(holdout_samples=hn, holdout_bytes_emitted_total=hb, holdout_failure_signal_recall=1.0)
        candidate.update(holdout_samples=hn, holdout_bytes_emitted_total=hc, holdout_failure_signal_recall=hrec)
        details["holdout"] = {"samples": hn, "truth_lines": ht, "kept": hk}
        print(f"holdout: samples={hn} bytes base={hb:,} cand={hc:,} truth={ht} kept={hk} recall={hrec}")
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    C.write_json(out_dir / "baseline.json", baseline)
    C.write_json(out_dir / f"candidate.json", candidate)
    C.write_json(out_dir / f"details-{args.variant}.json", details)
    red = 100 * (1 - cand_bytes / base_bytes) if base_bytes else 0
    print(f"samples={len(samples)} failing={failing} truth_lines={truth_total}")
    print(f"bytes: baseline={base_bytes:,} candidate={cand_bytes:,} reduction={red:.1f}%")
    print(f"failure-signal recall: candidate={recall:.4f}  head/tail@{args.truncation_budget}B={details['head_tail_truncation_model']['failure_signal_recall']}")
    for k, v in agg.items():
        print(f"  {k}: n={v['samples']} base={v['base_bytes']:,} cand={v['cand_bytes']:,} truth={v['truth']} kept={v['kept']} trunc_kept={v['trunc_kept']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
