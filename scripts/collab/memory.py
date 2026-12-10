#!/usr/bin/env python3
"""Search and lint lessons without loading whole files into context.

Searches the project's .ai-collab/MEMORY.md (M-###, project-owned) and the
framework's .ai-collab/improve/LESSONS.md (F-###, replaced by upgrades).

Usage:
  python scripts/collab/memory.py search WORD [WORD ...] [--all] [--file PATH]
      Print only the entries whose title or body contains every word
      (case-insensitive). Obsolete entries are hidden unless --all.
  python scripts/collab/memory.py list [--file PATH]
      One line per entry: id, status, scope, title.
  python scripts/collab/memory.py lint [--file PATH] [--stale-days 60]
      Missing fields, unknown status, near-duplicate titles, unverified entries
      older than --stale-days, validated entries without an enforcing asset.

Entry format (see MEMORY.md "Entry Template"):
  ### M-012 Title
  - Status: unverified | validated-project | validated-framework | obsolete
  - Scope: framework | project
  - Symptom / Root cause / Solution / Source
  - Applies when / Not when (optional)
  - Evidence: experiment, task or event pointers
  - Enforced by: script, hook, lint or protocol clause that makes the lesson executable
  - Last validated: YYYY-MM-DD
Older entries without Status are treated as `unverified`.
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import re
import sys

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _collab as C  # noqa: E402

STATUSES = {"unverified", "validated-project", "validated-framework", "obsolete"}
REQUIRED = ("Symptom", "Root cause", "Solution", "Source")


def parse(text: str):
    entries = []
    parts = re.split(r"(?m)^### ", text)
    for part in parts[1:]:
        head, _, body = part.partition("\n")
        m = re.match(r"([MF]-\d+)\s+(.*)", head.strip())
        if not m or "[Short Title]" in head:
            continue
        fields = {}
        for fm in re.finditer(r"(?m)^- ([A-Za-z ]+):\s*(.*)$", body):
            fields[fm.group(1).strip()] = fm.group(2).strip()
        body = body.split("\n## ", 1)[0]
        entries.append({"id": m.group(1), "title": m.group(2).strip(), "body": body.strip(), "fields": fields,
                        "status": fields.get("Status", "unverified").strip("`"), "scope": fields.get("Scope", "?")})
    return entries


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument("words", nargs="+")
    s.add_argument("--all", action="store_true")
    l = sub.add_parser("list")
    t = sub.add_parser("lint")
    t.add_argument("--stale-days", type=int, default=60)
    for p in (s, l, t):
        p.add_argument("--file")
    args = ap.parse_args(argv)
    root = C.repo_root()
    paths = [Path(args.file)] if args.file else [C.collab_dir(root) / "MEMORY.md", C.config_dir(root) / "LESSONS.md"]
    entries = [e for p in paths if p.exists() for e in parse(C.read_text(p))]
    if args.cmd == "list":
        for e in entries:
            print(f"{e['id']} [{e['status']}] ({e['scope']}) {e['title']}")
        return 0
    if args.cmd == "search":
        words = [w.lower() for w in args.words]
        hits = [e for e in entries if (args.all or e["status"] != "obsolete")
                and all(w in (e["title"] + "\n" + e["body"]).lower() for w in words)]
        for e in hits:
            print(f"### {e['id']} {e['title']}\n{e['body']}\n")
        print(f"[{len(hits)} of {len(entries)} entries matched]")
        return 0
    problems = []
    today = C.now_local().date()
    for e in entries:
        missing = [f for f in REQUIRED if f not in e["fields"]]
        if missing:
            problems.append(f"{e['id']}: missing {missing}")
        if e["status"] not in STATUSES:
            problems.append(f"{e['id']}: unknown status '{e['status']}'")
        if e["status"].startswith("validated") and not e["fields"].get("Enforced by"):
            problems.append(f"{e['id']}: validated but no 'Enforced by' asset (a prose-only lesson does not prevent recurrence)")
        lv = e["fields"].get("Last validated")
        if e["status"] == "unverified" and lv:
            try:
                if (today - dt.date.fromisoformat(lv[:10])).days > args.stale_days:
                    problems.append(f"{e['id']}: unverified for more than {args.stale_days} days; validate or mark obsolete")
            except ValueError:
                problems.append(f"{e['id']}: bad 'Last validated' date {lv!r}")
    for i, a in enumerate(entries):
        for b in entries[i + 1:]:
            if difflib.SequenceMatcher(None, a["title"].lower(), b["title"].lower()).ratio() > 0.85:
                problems.append(f"{a['id']} and {b['id']}: near-duplicate titles")
    for p in problems:
        print(p)
    print(f"memory lint: {len(entries)} entries, {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
