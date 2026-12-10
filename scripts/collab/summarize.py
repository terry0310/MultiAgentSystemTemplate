#!/usr/bin/env python3
"""Run a noisy command (tests, build, analyzer) with the full output kept in a file
and only a faithful summary printed for the agent.

Usage:
  python scripts/collab/summarize.py run --log .ai-collab/logs/TASK-001-R1-test.log -- flutter test
  python scripts/collab/summarize.py file .ai-collab/logs/TASK-001-R1-test.log [--exit-code N]

What the summary always contains:
  - the command, exit code, duration, line and byte count, and the full-log path;
  - every line that looks like an error, failure, exception or warning, with
    two lines of context, up to --max-signal lines (the count of the rest is
    printed, never silently dropped);
  - the test/analyzer tally lines it recognises;
  - the last --tail lines;
  - when the command failed and no signal line matched, the last 60 lines.

The exit code is passed through, so `&&` chains and CI still see failures.
Read the full log only when the summary is not enough to act on.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _collab as C  # noqa: E402

SIGNAL_RE = re.compile(
    r"(\berror\b|\bErrors?:|\bfail(ed|ure|ing)?\b|\bFAIL(ED)?\b|exception|traceback|\bpanic\b|"
    r"\[E\]|✗|✖|\bwarning\b|\bwarn\b|Expected:|Actual:|Which:|assert(ion)?\b|"
    r"unhandled|segmentation fault|cannot find|not found|undefined|denied|timed? ?out)",
    re.I,
)
# Primary lines name a failure; they are never dropped for space (hard cap only
# as a runaway guard, with the omitted count printed). Formats: dart/flutter test
# `[E]` headers and matcher output, analyzer findings, compiler errors,
# `<Name>Exception:`/`<Name>Error:` lines, test-runner FAIL lines, Python tracebacks.
PRIMARY_RE = re.compile(
    r"(\[E\]\s*$|^\s*(Expected|Actual|Which):|^\s*(error|warning)\s+[•-]\s|"
    r"\b\w*(Exception|Error)\b[^:\n]{0,40}:|^\s*(FAIL|FAILED|ERROR)\b|Traceback \(most recent call last\)|"
    r"EXCEPTION CAUGHT|Some tests failed|Test failed\.|tests? failed|Build process failed|BUILD FAILED|^\s*[✗✖×]\s)",
    re.I,
)
PRIMARY_HARD_CAP = 1000
PASSTHROUGH_LINES = 60
PASSTHROUGH_BYTES = 6000
# Lines that match SIGNAL_RE but carry no information on their own.
NOISE_RE = re.compile(r"^\s*(0 errors?|no issues found|0 failed|All tests passed|errors?: 0)\b", re.I)
TALLY_RE = re.compile(
    r"(^\d\d:\d\d \+\d+(?: ~\d+)?(?: -\d+)?: (?:All tests passed|Some tests failed)|"
    r"^Tests?:\s+.*(passed|failed)|^=+ .*(passed|failed|error).* =+$|"
    r"\d+ issues? found|No issues found|Built .*\.(exe|apk|app|dll)|BUILD (SUCCESSFUL|FAILED)|"
    r"^\s*\d+ (passing|failing|pending)\b)",
    re.I,
)


def summarize(text: str, exit_code=None, max_signal: int = 80, tail: int = 15, context: int = 2) -> str:
    lines = text.splitlines()
    nbytes = len(text.encode("utf-8", "replace"))
    header = f"lines={len(lines)} bytes={nbytes} exit={exit_code if exit_code is not None else 'n/a'}"
    if len(lines) <= PASSTHROUGH_LINES and nbytes <= PASSTHROUGH_BYTES:
        return header + " (short output, shown in full)\n" + text
    out = []
    primary = [i for i, l in enumerate(lines) if PRIMARY_RE.search(l) and not NOISE_RE.search(l)]
    primary_set = set(primary)
    signal_idx = [i for i, l in enumerate(lines) if i not in primary_set and SIGNAL_RE.search(l) and not NOISE_RE.search(l)]
    # Primary lines plus one line of context each, never cut for space.
    picked = set()
    for i in primary[:PRIMARY_HARD_CAP]:
        picked.update(range(max(0, i - 1), min(len(lines), i + 2)))
    # Secondary lines (warnings, generic "error" mentions) share a fixed budget.
    budget = max_signal
    for i in signal_idx:
        if budget <= 0:
            break
        span = [j for j in range(max(0, i - context), min(len(lines), i + context + 1)) if j not in picked]
        picked.update(span)
        budget -= len(span)
    shown = sorted(picked)
    shown_set = set(shown)
    hidden_signals = sum(1 for i in primary + signal_idx if i not in shown_set)
    tallies = [l for l in lines if TALLY_RE.search(l)]
    out.append(f"{header} primary_lines={len(primary)} other_signal_lines={len(signal_idx)}")
    if tallies:
        out.append("-- tally --")
        # Progress tallies repeat; keep the distinct ones, last first.
        seen = []
        for l in reversed(tallies):
            key = re.sub(r"^\d\d:\d\d ", "", l.strip())[:120]
            if key not in seen:
                seen.append(key)
            if len(seen) >= 5:
                break
        out.extend(f"  {s}" for s in reversed(seen))
    if shown:
        out.append("-- signal lines (with context) --")
        prev = None
        for i in shown:
            if prev is not None and i != prev + 1:
                out.append("  ...")
            out.append(f"{i + 1:>6}: {lines[i]}")
            prev = i
        if hidden_signals:
            out.append(f"  [{hidden_signals} more signal lines not shown; see full log]")
    if exit_code not in (None, 0) and not primary and not signal_idx:
        out.append("-- command failed with no recognised signal line: last 60 lines --")
        start = max(0, len(lines) - 60)
        out.extend(f"{i + 1:>6}: {lines[i]}" for i in range(start, len(lines)))
    else:
        start = max(0, len(lines) - tail)
        tail_idx = [i for i in range(start, len(lines)) if i not in shown_set]
        if tail_idx:
            out.append("-- tail --")
            out.extend(f"{i + 1:>6}: {lines[i]}" for i in tail_idx)
    return "\n".join(out)


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--log", required=True)
    r.add_argument("--max-signal", type=int, default=80)
    r.add_argument("--tail", type=int, default=15)
    r.add_argument("command", nargs=argparse.REMAINDER)
    f = sub.add_parser("file")
    f.add_argument("path")
    f.add_argument("--exit-code", type=int)
    f.add_argument("--max-signal", type=int, default=80)
    f.add_argument("--tail", type=int, default=15)
    args = ap.parse_args(argv)
    if args.cmd == "file":
        text = Path(args.path).read_text(encoding="utf-8", errors="replace")
        print(f"log: {args.path}")
        print(summarize(text, args.exit_code, args.max_signal, args.tail))
        return 0
    cmd = args.command[1:] if args.command and args.command[0] == "--" else args.command
    if not cmd:
        ap.error("run needs a command after --")
    log = Path(args.log)
    log.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()
    # shell=True on Windows so .bat/.cmd launchers (flutter, npm) resolve as they do interactively.
    shell = sys.platform.startswith("win")
    proc = subprocess.run(subprocess.list2cmdline(cmd) if shell else cmd, shell=shell,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    text = proc.stdout.decode("utf-8", errors="replace")
    log.write_text(text, encoding="utf-8")
    print(f"$ {' '.join(cmd)}  ({time.time() - started:.1f}s)")
    print(f"full log: {log}")
    print(summarize(text, proc.returncode, args.max_signal, args.tail))
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
