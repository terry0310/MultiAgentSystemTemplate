#!/usr/bin/env python3
"""List git-ignored local files that exist in one checkout and are missing in another.

A new worktree (a task worktree, a framework trial checkout) gets only tracked
files. Local data the app or the tools need, such as a generated data pack, a
machine-specific config or a `.env`, is git-ignored and does not follow. This
script lists what the source checkout has and the target lacks, so the
orchestrator decides what to copy before dispatch instead of finding out from a
failed run (framework trial 1, finding 3).

Usage:
  python scripts/collab/ignored_diff.py [--source PATH] [--target PATH] [--all] [--sizes] [--json]

  --source  checkout that holds the local data (default: the main worktree of
            the repository that contains --target)
  --target  checkout to check (default: the current directory)
  --all     also list regenerable output (dependencies, build output, caches,
            run logs), which is skipped by default
  --sizes   add the size of each missing entry (walks directories; slow on large data)
  --json    machine-readable output

Exit code: 0 when nothing is missing, 1 when something is missing, 2 on error.
The script only lists; it never copies. Copy what the task needs by hand, never
commit it, and treat secrets (`.env`, keys) as the human owner's call.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import subprocess
import sys

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _collab as C  # noqa: E402

# Regenerable output: rebuilt by a package manager, a build or a test run. Matched
# against every path component (directories) or the file name (files).
REGENERABLE_DIRS = (
    "node_modules", ".dart_tool", "build", "dist", "coverage", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".gradle", ".venv", "venv", "target", ".next", ".nuxt",
    ".turbo", ".cache", ".idea", ".vs", ".vscode", "Pods", ".symlinks", "ephemeral",
)
REGENERABLE_FILES = ("*.pyc", "*.log", "*.tsbuildinfo", ".DS_Store", "Thumbs.db", "*.iml")
# Collaboration run output that stays with its own checkout by design.
LOCAL_RUN_PATHS = (".ai-collab/logs/", ".ai-collab/tmp/", ".ai-collab/verification/screenshots/", ".worktrees/")


def git_lines(root: Path, *args: str) -> list:
    out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    if out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed in {root}: {out.stderr.strip()}")
    return [x for x in out.stdout.split("\0" if "-z" in args else "\n") if x]


def main_worktree(target: Path) -> Path:
    for line in git_lines(target, "worktree", "list", "--porcelain"):
        if line.startswith("worktree "):
            return Path(line[len("worktree "):])
    raise RuntimeError(f"no worktree list for {target}")


def worktree_paths(root: Path) -> list:
    return [Path(l[len("worktree "):]).resolve() for l in git_lines(root, "worktree", "list", "--porcelain")
            if l.startswith("worktree ")]


def is_regenerable(rel: str) -> bool:
    if any(rel == p.rstrip("/") or rel.startswith(p) for p in LOCAL_RUN_PATHS):
        return True
    parts = rel.rstrip("/").split("/")
    if any(part in REGENERABLE_DIRS for part in parts[:-1]) or (rel.endswith("/") and parts[-1] in REGENERABLE_DIRS):
        return True
    return not rel.endswith("/") and any(fnmatch.fnmatch(parts[-1], pat) for pat in REGENERABLE_FILES)


def size_of(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += (Path(dirpath) / name).stat().st_size
            except OSError:
                pass
    return total


def compare(source: Path, target: Path, include_all: bool = False, sizes: bool = False) -> dict:
    source, target = source.resolve(), target.resolve()
    # Other checkouts nested inside the source (for example .worktrees/TASK-001) are not local data.
    def key(p: Path) -> str:
        return os.path.normcase(str(p)).rstrip("\\/") + os.sep

    nested = [key(w) for w in worktree_paths(source) + [target] if w != source]
    missing, present, skipped = [], [], 0
    for rel in git_lines(source, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z"):
        rel = rel.replace("\\", "/")
        if not include_all and is_regenerable(rel):
            skipped += 1
            continue
        src = source / rel
        k = key(src)
        if any(k.startswith(w) or w.startswith(k) for w in nested):
            continue  # another checkout of this repository, or a folder that holds one
        if (src / ".git").exists():
            continue  # a separate repository or checkout
        entry = {"path": rel, "kind": "dir" if rel.endswith("/") else "file"}
        if (target / rel).exists():
            present.append(entry)
        else:
            if sizes:
                entry["bytes"] = size_of(src)
            missing.append(entry)
    return {"source": str(source), "target": str(target), "missing": missing, "present": present,
            "skipped_regenerable": skipped}


def human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--source")
    ap.add_argument("--target", default=".")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--sizes", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        target = Path(args.target).resolve()
        source = Path(args.source).resolve() if args.source else main_worktree(target)
        if source == target:
            print("source and target are the same checkout; pass --source or run from the other worktree", file=sys.stderr)
            return 2
        res = compare(source, target, args.all, args.sizes)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(f"source: {res['source']}\ntarget: {res['target']}")
        if res["missing"]:
            print(f"git-ignored in the source, missing in the target ({len(res['missing'])}):")
            for e in res["missing"]:
                print(f"  {e['path']}  ({e['kind']}" + (f", {human(e['bytes'])})" if "bytes" in e else ")"))
        else:
            print("nothing missing")
        print(f"present in both: {len(res['present'])}; regenerable entries skipped: {res['skipped_regenerable']}"
              + ("" if args.all else " (--all lists them)"))
    return 1 if res["missing"] else 0


if __name__ == "__main__":
    sys.exit(main())
