#!/usr/bin/env python3
"""Decide whether a git worktree sits in an allowed location (see .ai-collab/WORKTREES.md, "Worktree Location Check").

Usage:
  python scripts/collab/worktree_location.py check <worktree-path> [--repo <checkout>]
  python scripts/collab/worktree_location.py check-all [--repo <checkout>]

A worktree is ALLOWED when it is
  1. the main checkout (first entry of `git worktree list --porcelain`),
  2. inside <parent>/<repo>.worktrees/ (collection folder),
  3. a direct child of <parent> whose name starts with "<repo>." (legacy
     sibling, control or trial checkout), or
  4. inside the main checkout AND ignored by the main checkout's git rules.
`<repo>` is the main checkout's folder name, `<parent>` its parent folder.

Exit: 0 allowed, 1 not allowed (one line per offending worktree), 2 usage
error or not a git repository. Standard library only.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys

WINDOWS = sys.platform.startswith(("win", "cygwin", "msys"))


def _windows_posix_to_drive(p: str) -> str:
    """Windows only: turn Git Bash / Cygwin style paths into drive paths.
    `//srv/share` (UNC) is kept; `/c/x`, `/c` and `/cygdrive/c/x` become
    `C:/x`; any other POSIX-style absolute path goes through `cygpath -w`
    when it is on PATH, otherwise it is left as is (and is then not allowed)."""
    if not p.startswith("/") or p.startswith("//"):
        return p
    m = re.match(r"^/cygdrive/([A-Za-z])(/|$)", p) or re.match(r"^/([A-Za-z])(/|$)", p)
    if m:
        return m.group(1) + ":/" + p[m.end():]
    exe = shutil.which("cygpath")
    if exe:
        r = subprocess.run([exe, "-w", p], capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip().replace("\\", "/")
    return p


def to_parts(path: str, fold: bool = True) -> list[str]:
    """Path as a list of whole components: forward slashes, no trailing slash,
    Git Bash `/h/x` turned into `H:/x`, case-folded on Windows only. Paths that
    exist are resolved (symlinks, junctions, 8.3 short names); others keep the
    lexical normalisation."""
    p = path.strip().replace("\\", "/")
    if WINDOWS:
        p = _windows_posix_to_drive(p)
    if not re.match(r"^([A-Za-z]:)?/", p):
        p = os.path.abspath(p).replace("\\", "/")
    leftover_posix = WINDOWS and p.startswith("/") and not p.startswith("//")
    if not leftover_posix and os.path.exists(p):
        p = os.path.realpath(p).replace("\\", "/")
        if p.startswith("//?/UNC/"):
            p = "//" + p[len("//?/UNC/"):]
        elif p.startswith("//?/"):
            p = p[len("//?/"):]
    parts = [c for c in p.split("/") if c not in ("", ".")]
    out: list[str] = []
    for c in parts:
        if c == "..":
            if out:
                out.pop()
        else:
            out.append(c)
    if p.startswith("/"):
        out.insert(0, "//" if WINDOWS and p.startswith("//") else "/")
    if WINDOWS and fold:
        out = [c.lower() for c in out]
    return out


def git(repo: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def list_worktrees(repo: str) -> list[dict]:
    p = git(repo, "worktree", "list", "--porcelain")
    if p.returncode != 0:
        raise SystemExit("worktree_location: not a git repository: " + repo)
    entries: list[dict] = []
    for line in p.stdout.splitlines():
        if line.startswith("worktree "):
            entries.append({"path": line[len("worktree "):], "prunable": False})
        elif line.startswith("prunable") and entries:
            entries[-1]["prunable"] = True
    return entries


def judge(wt: str, main_path: str) -> tuple[bool, str, str]:
    """(allowed, reason, suggested location)."""
    main_parts = to_parts(main_path)
    raw_main = to_parts(main_path, fold=False)
    parent, repo = main_parts[:-1], main_parts[-1]
    wt_parts = to_parts(wt)
    raw_wt = to_parts(wt, fold=False)
    parent_txt, repo_txt = "/".join(raw_main[:-1]), raw_main[-1]
    if parent_txt.startswith("//"):
        parent_txt = parent_txt[1:]
    name = raw_wt[-1] if wt_parts[-1] != repo or len(raw_wt) < 2 else raw_wt[-2]
    suggest = f"{parent_txt}/{repo_txt}.worktrees/{name}"
    if wt_parts == main_parts:
        return True, "main checkout", suggest
    if (
        len(wt_parts) > len(parent) + 1
        and wt_parts[:len(parent)] == parent
        and wt_parts[len(parent)] == repo + ".worktrees"
    ):
        return True, "collection folder", suggest
    if (
        len(wt_parts) == len(parent) + 1
        and wt_parts[:len(parent)] == parent
        and wt_parts[-1].startswith(repo + ".")
        and wt_parts[-1] != repo + ".worktrees"
    ):
        return True, "legacy sibling", suggest
    if len(wt_parts) > len(main_parts) and wt_parts[:len(main_parts)] == main_parts:
        rel = "/".join(raw_wt[len(main_parts):])
        r = git(main_path, "check-ignore", "-q", rel)
        if r.returncode == 0:
            return True, "ignored in-repo folder", suggest
        if r.returncode == 1:
            return False, "inside the main checkout and not ignored by git (git add . would pick it up)", suggest
        first = (r.stderr or "").strip().splitlines()[:1]
        detail = first[0] if first else "no error text"
        return False, (f"inside the main checkout and git could not decide whether it is ignored "
                       f"(git check-ignore exit {r.returncode}: {detail})"), suggest
    return False, f"not inside {parent_txt}/{repo_txt}.worktrees/ and not a sibling named {repo_txt}.*", suggest


def main_checkout(repo: str) -> str:
    entries = list_worktrees(repo)
    if not entries:
        raise SystemExit("worktree_location: not a git repository: " + repo)
    return entries[0]["path"]


def cmd_check(args) -> int:
    main_path = main_checkout(args.repo)
    ok, why, suggest = judge(args.path, main_path)
    if ok:
        return 0
    print(f"{args.path}: {why}; suggested location: {suggest}")
    return 1


def cmd_check_all(args) -> int:
    entries = list_worktrees(args.repo)
    main_path = entries[0]["path"]
    bad = 0
    for e in entries:
        if e["prunable"] or not os.path.isdir(e["path"]):
            continue
        ok, why, suggest = judge(e["path"], main_path)
        if not ok:
            bad += 1
            print(f"{e['path']}: {why}; suggested location: {suggest}")
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Whitelist check for git worktree locations")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("path")
    c.add_argument("--repo", default=".")
    a = sub.add_parser("check-all")
    a.add_argument("--repo", default=".")
    args = ap.parse_args(argv)
    try:
        return cmd_check(args) if args.cmd == "check" else cmd_check_all(args)
    except SystemExit as e:
        if isinstance(e.code, str):
            print(e.code, file=sys.stderr)
            return 2
        raise


if __name__ == "__main__":
    sys.exit(main())
