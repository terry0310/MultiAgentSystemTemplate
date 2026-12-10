#!/usr/bin/env python3
"""Rule-based problem detection on a metrics snapshot (no model calls).

Usage:
  python scripts/collab/detect.py [SNAPSHOT] [--no-draft] [--dry-run]

For each detector in .ai-collab/improve/detectors.json that fires:
  1. append a signal to .ai-collab/improve/signals.ndjson;
  2. if no open proposal carries the same signature and the budget in
     budgets.json allows it, draft .ai-collab/improve/proposals/IP-####.md
     with the evidence filled in and the analysis sections left for the IMPROVER.

Signatures are `<detector>@<repo>`, so a problem that keeps firing updates
its recurrence count instead of producing duplicate proposals. Proposals that
were rejected stay closed for `cooldown_days_after_rejection`.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _collab as C  # noqa: E402

OPEN = {"DRAFT", "PROPOSED", "APPROVED_FOR_EXPERIMENT", "EXPERIMENTING", "EVALUATED", "CONDITIONAL"}
SEV_RANK = {"high": 3, "medium": 2, "low": 1}


def dig(snap: dict, path: str):
    cur = snap
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def value_of(snap: dict, expr: str):
    if expr.startswith("len:"):
        v = dig(snap, expr[4:])
        return len(v) if isinstance(v, (list, dict)) else None
    if expr.startswith("max:"):
        v = dig(snap, expr[4:])
        return max(v.values()) if isinstance(v, dict) and v else None
    if expr.startswith("ratio:"):
        a, b = expr[6:].split("/")
        va, vb = dig(snap, a), dig(snap, b)
        return round(va / vb, 4) if isinstance(va, (int, float)) and vb else None
    v = dig(snap, expr)
    return v if isinstance(v, (int, float)) else None


def fires(value, op: str, threshold) -> bool:
    if value is None:
        return False
    return {">": value > threshold, ">=": value >= threshold, "<": value < threshold, "<=": value <= threshold}[op]


def read_proposals(pdir: Path) -> dict:
    out = {}
    for p in sorted(pdir.glob("IP-*.md")):
        text = C.read_text(p)
        sig = re.search(r"^- Signature:\s*`?([^`\n]+)`?", text, re.M)
        st = re.search(r"^- Status:\s*`?([A-Z_]+)`?", text, re.M)
        upd = re.search(r"^- Updated:\s*(\S+)", text, re.M)
        out[p.stem] = {"path": p, "signature": sig.group(1).strip() if sig else None,
                       "status": st.group(1) if st else "DRAFT", "updated": upd.group(1) if upd else None, "text": text}
    return out


def recurrence(signals_path: Path, signature: str) -> int:
    if not signals_path.exists():
        return 0
    return sum(1 for _, s in C.iter_jsonl(signals_path) if s and s.get("signature") == signature)


def render(template: str, fields: dict) -> str:
    for k, v in fields.items():
        template = template.replace("{{" + k + "}}", str(v))
    return template


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("snapshot", nargs="?")
    ap.add_argument("--no-draft", action="store_true", help="record signals only")
    ap.add_argument("--dry-run", action="store_true", help="print what would happen; write nothing")
    ap.add_argument("--only", help="run a single detector id")
    ap.add_argument("--manual", action="store_true", help="manual trigger: ignore the per-run cap (max_open still applies)")
    args = ap.parse_args(argv)
    root = C.repo_root()
    idir = C.config_dir(root)
    ldir = C.ledger_dir(root)
    mdir = ldir / "metrics"
    snap_path = Path(args.snapshot) if args.snapshot else max(mdir.glob("snapshot-*.json"), key=lambda p: p.stat().st_mtime)
    snap = C.load_json(snap_path)
    cfg = C.load_json(idir / "detectors.json", default={"detectors": []})
    budgets = (C.load_json(idir / "budgets.json", default={}) or {}).get("improvement_loop", {})
    max_open = budgets.get("max_open_proposals", 5)
    max_new = budgets.get("max_new_proposals_per_detect_run", 3)
    cooldown = dt.timedelta(days=budgets.get("cooldown_days_after_rejection", 14))
    pdir = ldir / "proposals"
    pdir.mkdir(parents=True, exist_ok=True)
    proposals = read_proposals(pdir)
    open_count = sum(1 for p in proposals.values() if p["status"] in OPEN)
    signals_path = ldir / "signals.ndjson"
    template_path = idir / "templates" / "PROPOSAL_TEMPLATE.md"
    template = C.read_text(template_path) if template_path.exists() else "# {{id}} {{title}}\n"
    fired = []
    for d in cfg.get("detectors", []):
        if args.only and d["id"] != args.only:
            continue
        val = value_of(snap, d["metric"])
        if not fires(val, d["op"], d["threshold"]):
            continue
        sig = f"{d['id']}@{snap.get('repo')}"
        fired.append((d, val, sig))
    fired.sort(key=lambda x: (-SEV_RANK.get(x[0]["severity"], 0), -abs((x[1] or 0) / (x[0]["threshold"] or 1))))
    new = 0
    report = []
    for d, val, sig in fired:
        sigrec = {"ts": C.iso_now(), "detector": d["id"], "signature": sig, "category": d["category"],
                  "severity": d["severity"], "metric": d["metric"], "value": val, "threshold": d["threshold"],
                  "snapshot": snap_path.name, "framework": snap.get("framework", {}).get("version")}
        rec_n = recurrence(signals_path, sig) + 1
        existing = next((k for k, p in proposals.items() if p["signature"] == sig), None)
        action = "signal"
        if existing and proposals[existing]["status"] in OPEN:
            action = f"recurs -> {existing} (seen {rec_n}x)"
        elif existing and proposals[existing]["status"] in ("REJECTED", "DEFERRED", "INCONCLUSIVE"):
            upd = C.parse_ts((proposals[existing]["updated"] or "") + ("" if "T" in (proposals[existing]["updated"] or "") else "T00:00:00+00:00"))
            if upd and C.now_local() - upd < cooldown:
                action = f"cooldown ({existing} {proposals[existing]['status']})"
            existing = None if action == "signal" else existing
        if action == "signal" and not args.no_draft:
            if open_count >= max_open or (new >= max_new and not args.manual):
                action = "budget: not drafted"
            else:
                ip = C.next_id(list(proposals) + [f"IP-{0:04d}"], "IP-")
                evidence = {e: value_of(snap, e) if value_of(snap, e) is not None else dig(snap, e) for e in d.get("evidence", [])}
                body = render(template, {
                    "id": ip, "title": d["title"], "signature": sig, "detector": d["id"], "category": d["category"],
                    "severity": d["severity"], "scope": d.get("scope", "framework"), "created": C.now_local().date().isoformat(),
                    "metric": d["metric"], "value": val, "op": d["op"], "threshold": d["threshold"],
                    "snapshot": snap_path.name, "framework": snap.get("framework", {}).get("version"),
                    "head": snap.get("head"), "repo": snap.get("repo"), "recurrence": rec_n, "hint": d.get("hint", ""),
                    "evidence_json": json.dumps(evidence, ensure_ascii=False, indent=2),
                })
                if not args.dry_run:
                    (pdir / f"{ip}.md").write_text(body, encoding="utf-8")
                proposals[ip] = {"signature": sig, "status": "DRAFT", "updated": None, "text": body, "path": pdir / f"{ip}.md"}
                open_count += 1
                new += 1
                action = f"drafted {ip}"
        sigrec["action"] = action
        if not args.dry_run:
            with open(signals_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(sigrec, ensure_ascii=False) + "\n")
        report.append(f"[{d['severity']:6}] {d['id']} {d['title']}: {d['metric']}={val} {d['op']} {d['threshold']} -> {action}")
    print(f"snapshot {snap_path.name}: {len(fired)} detector(s) fired, {new} proposal(s) drafted")
    for r in report:
        print("  " + r)
    return 0


if __name__ == "__main__":
    sys.exit(main())
