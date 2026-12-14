#!/usr/bin/env python3
"""Replay the scope pre-check on a project's past contracts (IP-0002 option E).

Usage:
  python scripts/collab/bench/contract_replay.py --repo PROJECT [--out DIR] [--limit N] [--truth-only]

For every task with an executor dispatch in the project's events.ndjson:

  replay commit   the last commit of the task file at or before the task's first executor dispatch
                  (commit time); the file's first commit when the dispatch is older
  contract        the task file at the replay commit; replayed when it has at least one allowed entry
  outside files   files changed by the non-merge commits, on any ref, whose subject starts with the
                  task ID followed by ':' or a space; minus .ai-collab/; minus files that match an
                  allowed entry of that contract; kept only when they exist at the replay commit
  candidate       contract_check.check(contract text, tree of the replay commit): nothing later
  listed files    what contract_check prints by default (files it only counts are not listed)

With --out it writes baseline.json (no pre-check: nothing listed), candidate.json and details.json
in the form evaluate.py reads. Metrics:

  samples                                replayed contracts
  outside_file_recall                    outside files in their own contract's list / outside files
  contracts_with_outside_file_hit_rate   contracts with an outside file where the list holds one
  median_listed_files_per_contract, p90_listed_files_per_contract
  contracts_checked_rate                 replayed contracts parsed and checked without an error
  existing_tests_pass_rate               scripts/collab unit tests (run here unless --no-tests)

Everything is MEASURED from git and events.ndjson; no model runs. details.json holds task IDs, counts,
kinds and ranks; a file of the project appears as a short hash of its path, never by name.
"""
from __future__ import annotations

import argparse
import collections
import json
import subprocess
import sys

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import _collab as C  # noqa: E402
import contract_check as K  # noqa: E402
import metrics as M  # noqa: E402


def _git(root: Path, *args: str) -> str:
    p = subprocess.run(["git", "-C", str(root), "-c", "core.quotepath=false", *args], capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:3])} failed: {p.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return p.stdout.decode("utf-8", "replace")


def first_dispatches(root: Path) -> dict:
    """{task: time of its first executor dispatch}, in dispatch order."""
    out = {}
    for r in M.executor_runs(root):
        out.setdefault(r["task"], r["ts"])
    return out


def replay_commit(root: Path, task: str, dispatched):
    """(commit, dispatch_predates_contract) for the task file, or (None, False) when it was never committed."""
    rel = f"{C.COLLAB}/tasks/{task}.md"
    log = _git(root, "log", "--format=%H %cI", "--", rel).split("\n")
    commits = [(c, C.parse_ts(t)) for c, t in (line.split(" ", 1) for line in log if line.strip())]
    if not commits:
        return None, False
    commits.reverse()  # oldest first
    if dispatched is not None:
        before = [c for c, t in commits if t is not None and t <= dispatched]
        if before:
            return before[-1], False
    return commits[0][0], True


def task_commit_files(root: Path, tasks) -> dict:
    """{task: set of files changed by its own commits} (non-merge commits on any ref, by subject)."""
    out = {t: set() for t in tasks}
    ordered = sorted(tasks, key=len, reverse=True)
    for block in _git(root, "log", "--all", "--no-merges", "--no-renames", "--name-only", "--format=%x01%s").split("\x01")[1:]:
        lines = block.split("\n")
        subject = lines[0]
        task = next((t for t in ordered if subject.startswith(t + ":") or subject.startswith(t + " ")), None)
        if task:
            out[task].update(l for l in lines[1:] if l.strip())
    return out


def ground_truth(root: Path) -> list:
    """One row per task of the dataset: replay commit, contract text, allowed entries and outside files."""
    dispatches = first_dispatches(root)
    changed = task_commit_files(root, list(dispatches))
    rows = []
    for task, ts in dispatches.items():
        commit, predates = replay_commit(root, task, ts)
        row = {"task": task, "replay_commit": commit, "dispatch_predates_contract": predates, "entries": [], "entries_written": 0,
               "changed": 0, "outside_all": [], "outside": [], "text": None}
        rows.append(row)
        if commit is None:
            continue
        row["text"] = _git(root, "show", f"{commit}:{C.COLLAB}/tasks/{task}.md")
        row["entries"] = K.allowed_entries(row["text"])
        row["entries_written"] = sum(len(K.bullet_entries(b)) for b in K.section_bullets(row["text"]))
        if not row["entries"]:
            continue
        allowed = K.Allowed(row["entries"])
        tree = set(K.tracked_files(root, commit))
        files = sorted(f for f in changed[task] if not f.startswith(C.COLLAB + "/"))
        row["changed"] = len(files)
        row["outside_all"] = [f for f in files if f not in allowed]
        row["outside"] = [f for f in row["outside_all"] if f in tree]
    return rows


def truth_summary(rows: list) -> dict:
    replayed = [r for r in rows if r["entries"]]
    outside = [f for r in replayed for f in r["outside"]]
    tests = sum(1 for f in outside if K.kind_of(f) == "test")
    return {"tasks_with_executor_dispatch": len(rows), "replayed_contracts": len(replayed),
            "allowed_entries": sum(r["entries_written"] for r in replayed),  # as written, repeats included
            "distinct_allowed_entries": sum(len(r["entries"]) for r in replayed),
            "files_changed_outside_collab": sum(r["changed"] for r in replayed),
            "outside_allowed_entries": sum(len(r["outside_all"]) for r in replayed),
            "outside_existing_at_replay_commit": len(outside),
            "contracts_with_outside_file": sum(1 for r in replayed if r["outside"]),
            "outside_test_files": tests, "outside_other_files": len(outside) - tests,
            "dispatches_before_first_contract_commit": sum(1 for r in replayed if r["dispatch_predates_contract"])}


def replay(root: Path, rows: list, limit: int) -> list:
    """Run the candidate on every replayed contract; adds listed files, counts and errors to the rows."""
    for r in rows:
        if not r["entries"]:
            continue
        try:
            res = K.check(root, r["text"], r["replay_commit"], limit)
            r.update({"checked": bool(res["parsed"]), "error": None, "targets": len(res["targets"]),
                      "referrers": len(res["referrers"]), "listed": [x["path"] for x in res["listed"]],
                      "listed_kinds": dict(collections.Counter(x["kind"] for x in res["listed"])),
                      "rank": {x["path"]: i + 1 for i, x in enumerate(res["referrers"])}})
        except Exception as exc:  # a contract the candidate cannot check counts against contracts_checked_rate
            r.update({"checked": False, "error": f"{type(exc).__name__}: {exc}"[:300], "targets": 0, "referrers": 0,
                      "listed": [], "listed_kinds": {}, "rank": {}})
    return rows


def unit_tests_pass_rate() -> float:
    """Share of scripts/collab unit tests passing, run in a fresh process."""
    code = ("import sys, unittest; sys.dont_write_bytecode = True; "
            "s = unittest.defaultTestLoader.discover(sys.argv[1], pattern='test_*.py'); "
            "r = unittest.TextTestRunner(stream=open(__import__('os').devnull, 'w')).run(s); "
            "bad = len(r.failures) + len(r.errors); print(r.testsRun, bad)")
    p = subprocess.run([sys.executable, "-c", code, str(HERE.parent / "tests")], capture_output=True, text=True)
    try:
        ran, bad = (int(x) for x in p.stdout.split()[-2:])
    except ValueError:
        return 0.0
    return round((ran - bad) / ran, 4) if ran else 0.0


def metrics_of(rows: list, tests_rate) -> dict:
    replayed = [r for r in rows if r["entries"]]
    with_outside = [r for r in replayed if r["outside"]]
    outside = sum(len(r["outside"]) for r in with_outside)
    found = sum(1 for r in with_outside for f in r["outside"] if f in set(r["listed"]))
    hit = sum(1 for r in with_outside if set(r["outside"]) & set(r["listed"]))
    lengths = [len(r["listed"]) for r in replayed]
    return {"samples": len(replayed),
            "outside_file_recall": round(found / outside, 4) if outside else None,
            "contracts_with_outside_file_hit_rate": round(hit / len(with_outside), 4) if with_outside else None,
            "median_listed_files_per_contract": C.median(lengths),
            "p90_listed_files_per_contract": C.percentile(lengths, 90),
            "contracts_checked_rate": round(sum(1 for r in replayed if r["checked"]) / len(replayed), 4) if replayed else None,
            "existing_tests_pass_rate": tests_rate}


def baseline_of(rows: list, tests_rate) -> dict:
    """No pre-check, as the protocol was: nothing is listed (the spec's baseline rule)."""
    return {"samples": sum(1 for r in rows if r["entries"]), "outside_file_recall": 0.0,
            "contracts_with_outside_file_hit_rate": 0.0, "median_listed_files_per_contract": 0,
            "p90_listed_files_per_contract": 0, "contracts_checked_rate": 1.0, "existing_tests_pass_rate": tests_rate}


def details_of(root: Path, rows: list, limit: int) -> dict:
    per = []
    for r in rows:
        if not r["entries"]:
            per.append({"task": r["task"], "replayed": False, "replay_commit": r["replay_commit"]})
            continue
        listed = set(r["listed"])
        per.append({"task": r["task"], "replayed": True, "replay_commit": r["replay_commit"][:12],
                    "dispatch_predates_contract": r["dispatch_predates_contract"], "allowed_entries": len(r["entries"]),
                    "files_changed": r["changed"], "allowed_files_at_replay": r["targets"], "referrers": r["referrers"],
                    "listed": len(r["listed"]), "listed_kinds": r["listed_kinds"], "error": r["error"],
                    "outside": [{"file": C.sha256_text(f)[:12], "kind": K.kind_of(f), "listed": f in listed,
                                 "rank": r["rank"].get(f)} for f in r["outside"]],
                    "outside_not_existing_at_replay": len(r["outside_all"]) - len(r["outside"])})
    missed = [o for p in per if p.get("replayed") for o in p["outside"] if not o["listed"]]
    return {"provenance": "measured from git history and events.ndjson of the project; deterministic, no model",
            "project_head": _git(root, "rev-parse", "--short=12", "HEAD").strip(), "limit": limit,
            "file_ids": "first 12 hex digits of the sha256 of the file's path in the project", "truth": truth_summary(rows),
            "missed": {"not_a_referrer": sum(1 for o in missed if o["rank"] is None),
                       "referrer_below_the_limit": sum(1 for o in missed if o["rank"] is not None),
                       "by_kind": dict(collections.Counter(o["kind"] for o in missed))},
            "per_contract": per}


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", required=True, help="project whose past contracts are replayed")
    ap.add_argument("--out", help="folder for baseline.json, candidate.json and details.json")
    ap.add_argument("--limit", type=int, default=K.DEFAULT_LIMIT, help="contract_check --limit (default: its default)")
    ap.add_argument("--truth-only", action="store_true", help="print the ground-truth counts and stop (no candidate run)")
    ap.add_argument("--no-tests", action="store_true", help="skip the unit tests (existing_tests_pass_rate is then null)")
    args = ap.parse_args(argv)
    root = Path(args.repo).resolve()
    rows = ground_truth(root)
    print(json.dumps(truth_summary(rows), indent=1))
    if args.truth_only:
        return 0
    replay(root, rows, args.limit)
    tests_rate = None if args.no_tests else unit_tests_pass_rate()
    cand = metrics_of(rows, tests_rate)
    print(json.dumps(cand, indent=1))
    if args.out:
        out = Path(args.out)
        C.write_json(out / "baseline.json", baseline_of(rows, tests_rate))
        C.write_json(out / "candidate.json", cand)
        C.write_json(out / "details.json", details_of(root, rows, args.limit))
        print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
