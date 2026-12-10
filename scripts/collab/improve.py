#!/usr/bin/env python3
"""Driver and persistent state for the self-improvement loop.

Usage:
  python scripts/collab/improve.py status
  python scripts/collab/improve.py cycle [--claude-dir ...] [--since DATE]
      Deterministic part of a cycle: collect metrics, run detectors, checkpoint.
  python scripts/collab/improve.py propose DETECTOR_ID [--snapshot FILE]
      Manual trigger: draft a proposal for one detector even when the per-run
      cap was reached (max_open_proposals still applies).
  python scripts/collab/improve.py set IP-0001 STATUS [--note TEXT]
      Move a proposal through its lifecycle (transitions are checked).
  python scripts/collab/improve.py next
      Print the next action for every open proposal (for a new session).
  python scripts/collab/improve.py pause|resume [--note TEXT]

State lives in <ledger>/loop-state.json and in the proposal files, so any
session can resume. Each step is idempotent: re-running `cycle` adds one
signal per firing detector and never duplicates an open proposal.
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
sys.path.insert(0, str(HERE))
import _collab as C  # noqa: E402

TRANSITIONS = {
    "DRAFT": {"PROPOSED", "DEFERRED", "REJECTED"},
    "PROPOSED": {"APPROVED_FOR_EXPERIMENT", "DEFERRED", "REJECTED"},
    "APPROVED_FOR_EXPERIMENT": {"EXPERIMENTING", "DEFERRED"},
    "EXPERIMENTING": {"EVALUATED", "INCONCLUSIVE", "DEFERRED"},
    "EVALUATED": {"ACCEPTED", "CONDITIONAL", "REJECTED", "INCONCLUSIVE", "EXPERIMENTING"},
    # RELEASED from CONDITIONAL is the human release route (gate.json release_routes.human_on_evidence).
    "CONDITIONAL": {"EXPERIMENTING", "ACCEPTED", "REJECTED", "DEFERRED", "RELEASED"},
    "ACCEPTED": {"RELEASED", "CONDITIONAL"},  # CONDITIONAL: re-evaluated under stricter rules
    "RELEASED": {"ROLLED_BACK"},
    "DEFERRED": {"PROPOSED"},
    "INCONCLUSIVE": {"PROPOSED", "DEFERRED"},
    "REJECTED": set(),
    "ROLLED_BACK": {"PROPOSED"},
}
NEXT = {
    "DRAFT": "IMPROVER: fill Root cause, Hypothesis, Candidates, Recommendation, Impact (IMPROVER_PROMPT.md); then set PROPOSED.",
    "PROPOSED": "ORCHESTRATOR/HUMAN_OWNER: approve per SAFETY.md (low-risk: orchestrator; protected or policy: human); write spec.json, run evaluate.py freeze; set APPROVED_FOR_EXPERIMENT.",
    "APPROVED_FOR_EXPERIMENT": "IMPROVER: build the candidate on branch improve/<IP> in its own worktree; set EXPERIMENTING.",
    "EXPERIMENTING": "Produce baseline.json/candidate.json (bench or pilot); run evaluate.py run and guard; set EVALUATED.",
    "EVALUATED": "Apply the verdict from result.json: ACCEPTED / CONDITIONAL / REJECTED / INCONCLUSIVE.",
    "CONDITIONAL": "Run the missing pilot measurement named in result.md, then re-evaluate; or, with measured evidence from real work in experiments/<IP>/release-evidence.json, ask the HUMAN_OWNER for a release decision (human release route).",
    "ACCEPTED": "HUMAN_OWNER: approve the release (DECISIONS.md), merge, bump FRAMEWORK.json, CHANGELOG; consolidate knowledge; set RELEASED.",
    "RELEASED": "Monitor: compare the next cycles' snapshots with the frozen baseline; roll back on regression.",
}


def state_path(root: Path) -> Path:
    return C.ledger_dir(root) / "loop-state.json"


def load_state(root: Path) -> dict:
    return C.load_json(state_path(root), default=None) or {
        "schema": "collab-improve-loop/1", "paused": False, "cycles": [], "history": []}


def save_state(root: Path, st: dict) -> None:
    C.write_json(state_path(root), st)


def proposals(root: Path) -> dict:
    out = {}
    for p in sorted((C.ledger_dir(root) / "proposals").glob("IP-*.md")):
        text = C.read_text(p)
        st = re.search(r"^- Status:\s*`?([A-Z_]+)`?", text, re.M)
        title = text.splitlines()[0].lstrip("# ").strip() if text else p.stem
        out[p.stem] = {"path": p, "status": st.group(1) if st else "DRAFT", "title": title}
    return out


def py(script: str, *args: str) -> int:
    return subprocess.call([sys.executable, str(HERE / script), *args])


def cmd_status(root: Path) -> int:
    st = load_state(root)
    print(f"loop: {'PAUSED' if st.get('paused') else 'active'}; cycles run: {len(st.get('cycles', []))}; ledger: {C.ledger_dir(root)}")
    if st.get("cycles"):
        last = st["cycles"][-1]
        print(f"last cycle: {last.get('ts')} snapshot={last.get('snapshot')} step={last.get('step')}")
    for ip, p in proposals(root).items():
        print(f"  {ip} [{p['status']}] {p['title']}")
    return 0


def latest_snapshot(root: Path):
    snaps = sorted((C.ledger_dir(root) / "metrics").glob("snapshot-*.json"), key=lambda p: p.stat().st_mtime)
    return snaps[-1] if snaps else None


def cmd_cycle(root: Path, args) -> int:
    st = load_state(root)
    if st.get("paused"):
        print("loop is paused; run `improve.py resume` first")
        return 1
    entry = {"ts": C.iso_now(), "step": "observe"}
    st.setdefault("cycles", []).append(entry)
    save_state(root, st)  # checkpoint before work: a crash leaves step=observe
    extra = []
    for d in args.claude_dir or []:
        extra += ["--claude-dir", d]
    if args.since:
        extra += ["--since", args.since]
    if args.codex_logs:
        extra += ["--codex-logs", args.codex_logs]
    rc = py("metrics.py", "collect", "--quiet", "--label", "cycle", *extra)
    if rc:
        return rc
    snap = latest_snapshot(root)
    entry.update({"step": "detect", "snapshot": snap.name if snap else None})
    save_state(root, st)
    rc = py("detect.py", str(snap))
    entry["step"] = "done" if rc == 0 else "detect-failed"
    save_state(root, st)
    cmd_status(root)
    return rc


def cmd_set(root: Path, ip: str, status: str, note, decision=None) -> int:
    props = proposals(root)
    if ip not in props:
        print(f"unknown proposal {ip}", file=sys.stderr)
        return 2
    cur = props[ip]["status"]
    if status not in TRANSITIONS.get(cur, set()):
        print(f"{ip}: {cur} -> {status} is not allowed (allowed: {sorted(TRANSITIONS.get(cur, set()))})", file=sys.stderr)
        return 1
    route = None
    if status == "RELEASED":
        import evaluate as E  # noqa: E402
        if not decision:
            print(f"{ip}: RELEASED needs --decision <HUMAN_OWNER decision ID that names {ip}>", file=sys.stderr)
            return 1
        if cur == "CONDITIONAL":
            ok, reasons = E.check_release_evidence(root, ip, decision)
            if not ok:
                print(f"{ip}: human release route refused:\n  - " + "\n  - ".join(reasons), file=sys.stderr)
                return 1
            route = "human_on_evidence"
        else:
            # Evaluated route: the verdict must still be Accepted now, not only when it was set (review finding 6).
            res, msg = E.compute(root, ip, E.latest_attempt(root, ip))
            if res is None or res.get("verdict") != "Accepted":
                print(f"{ip}: release needs a recomputed verdict of Accepted (got {res.get('verdict') if res else msg})", file=sys.stderr)
                return 1
            text, where = E.decision_text(root)
            ok, why = E.approval_row(text, decision, [ip], require_word="release")
            if not ok:
                print(f"{ip}: {why} ({where})", file=sys.stderr)
                return 1
            route = "evaluated"
        ok, out = E.release_guard(root, decision)
        if not ok:
            print(f"{ip}: release refused by the protected-path guard: {out}", file=sys.stderr)
            return 1
    if status == "ACCEPTED":
        # Never trust a stored verdict: recompute it from the frozen spec and the measurement files.
        import evaluate as E  # noqa: E402
        res, msg = E.compute(root, ip, E.latest_attempt(root, ip))
        if res is None or res.get("verdict") != "Accepted":
            print(f"{ip}: ACCEPTED needs a recomputed verdict of Accepted (got {res.get('verdict') if res else msg}; "
                  f"{'; '.join(res.get('reasons', [])) if res else ''})", file=sys.stderr)
            return 1
    p = props[ip]["path"]
    text = C.read_text(p)
    text = re.sub(r"^- Status:.*$", f"- Status: `{status}`", text, count=1, flags=re.M)
    text = re.sub(r"^- Updated:.*$", f"- Updated: {C.now_local().date().isoformat()}", text, count=1, flags=re.M)
    p.write_text(text, encoding="utf-8")
    st = load_state(root)
    entry = {"ts": C.iso_now(), "proposal": ip, "from": cur, "to": status, "note": note}
    if route:
        entry.update({"release_route": route, "decision": decision})
    st.setdefault("history", []).append(entry)
    save_state(root, st)
    print(f"{ip}: {cur} -> {status}")
    return 0


def cmd_next(root: Path) -> int:
    st = load_state(root)
    if st.get("paused"):
        print("loop is paused: " + str(st.get("pause_note") or ""))
    any_open = False
    for ip, p in proposals(root).items():
        if p["status"] in NEXT:
            any_open = True
            print(f"{ip} [{p['status']}] {p['title']}\n    next: {NEXT[p['status']]}")
    if not any_open:
        print("no open proposals; next: run `improve.py cycle` when new task data exists (see README triggers)")
    return 0


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("next")
    c = sub.add_parser("cycle")
    c.add_argument("--claude-dir", action="append")
    c.add_argument("--since")
    c.add_argument("--codex-logs")
    p = sub.add_parser("propose")
    p.add_argument("detector")
    p.add_argument("--snapshot")
    s = sub.add_parser("set")
    s.add_argument("proposal")
    s.add_argument("status")
    s.add_argument("--note")
    s.add_argument("--decision", help="HUMAN_OWNER decision ID; required for RELEASED")
    for name in ("pause", "resume"):
        q = sub.add_parser(name)
        q.add_argument("--note")
    args = ap.parse_args(argv)
    root = C.repo_root()
    if args.cmd == "status":
        return cmd_status(root)
    if args.cmd == "next":
        return cmd_next(root)
    if args.cmd == "cycle":
        return cmd_cycle(root, args)
    if args.cmd == "set":
        return cmd_set(root, args.proposal, args.status, args.note, args.decision)
    if args.cmd == "propose":
        snap = Path(args.snapshot) if args.snapshot else latest_snapshot(root)
        cfg = C.load_json(C.config_dir(root) / "detectors.json", default={"detectors": []})
        det = [d for d in cfg["detectors"] if d["id"] == args.detector]
        if not det:
            print(f"unknown detector {args.detector}", file=sys.stderr)
            return 2
        import detect as D  # noqa: E402
        val = D.value_of(C.load_json(snap), det[0]["metric"])
        if not D.fires(val, det[0]["op"], det[0]["threshold"]):
            print(f"{args.detector} does not fire on {snap.name} (value {val}); a manual proposal still needs evidence. "
                  "Write one by hand from templates/PROPOSAL_TEMPLATE.md and cite it.")
            return 1
        return D.main([str(snap), "--only", args.detector, "--manual"])
    st = load_state(root)
    st["paused"] = args.cmd == "pause"
    st["pause_note"] = args.note
    st.setdefault("history", []).append({"ts": C.iso_now(), "loop": args.cmd, "note": args.note})
    save_state(root, st)
    print(f"loop {args.cmd}d")
    return 0


if __name__ == "__main__":
    sys.exit(main())
