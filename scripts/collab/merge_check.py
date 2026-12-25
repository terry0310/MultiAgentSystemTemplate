#!/usr/bin/env python3
"""Check a task branch before its merge, and the checkout that is tested after it. Read-only.

Usage:
  python scripts/collab/merge_check.py before TASK-001 --into BRANCH [--job JOB]
  python scripts/collab/merge_check.py after TASK-001 [TASK-002 ...] --at DIR

Run it in the checkout that holds the job's task contracts. The task branch is
the `## Branch` of the contract.

  before  Compares the task branch with the commit it started from. Stops on
          - job state the coordinator owns (STATE.md, CONTEXT.md, BOARD.md, JOB.md, ASSIGNMENT.md,
            DECISIONS.md, UI-DECISIONS.md, WORKTREES.md) and files of another task. A file the contract
            names under Allowed Files is accepted; a folder or a pattern there does not name it;
          - events of another job, unreadable new events, and events that were removed or changed;
          - uncommitted files in the worktree of the task branch.
          Only for a task branch: a job branch carries its state files on purpose.
  after   Stops when DIR has uncommitted files, or when its commit does not contain the last commit of
          every task. Prints directory, branch and commit for the verification report. A squash or
          rebase merge cannot be recognized and stops. For a deleted branch give the commit:
          TASK-001=<commit>.

The other points of "Merge Policy" in WORKTREES.md stay with the coordinator.

Exit code: 0 passed, 1 stop, 2 could not check.
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import subprocess
import sys

sys.dont_write_bytecode = True
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _collab as C  # noqa: E402
import contract_check  # noqa: E402
import memory  # noqa: E402

STATE_FILES = {"STATE.md", "CONTEXT.md", "BOARD.md", "JOB.md", "ASSIGNMENT.md", "DECISIONS.md", "UI-DECISIONS.md", "WORKTREES.md"}
TASK_FOLDERS = {"tasks", "reports", "reviews", "verification"}
EVENTS = f"{C.COLLAB}/events.ndjson"


class CannotCheck(Exception):
    pass


def git(root, *args: str, ok=(0,)) -> subprocess.CompletedProcess:
    p = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode not in ok:
        raise CannotCheck(f"git {args[0]} failed: {p.stderr.strip()[:300]}")
    return p


def commit_of(root, rev: str) -> str:
    p = git(root, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{rev}^{{commit}}", ok=(0, 1, 128))
    if p.returncode:
        raise CannotCheck(f"no commit {rev!r} in {root}")
    return p.stdout.split()[-1]


def contract_text(root: Path, task: str) -> str:
    try:
        return C.read_text(C.collab_dir(root) / "tasks" / f"{task}.md")
    except OSError:
        raise CannotCheck(f"no contract {C.COLLAB}/tasks/{task}.md in {root}")


def task_branch(root: Path, task: str) -> str:
    text = re.sub(r"<!--.*?-->", "", contract_text(root, task), flags=re.S)
    m = re.search(r"(?m)^## Branch[ \t]*\n\s*([^\n#]+)$", text)
    branch = m[1].strip().strip("`") if m else ""
    if not branch or branch.startswith("[") or git(root, "check-ref-format", "--branch", branch, ok=(0, 1, 128)).returncode:
        raise CannotCheck(f"the contract of {task} names no branch")
    if git(root, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}", ok=(0, 1)).returncode:
        raise CannotCheck(f"branch {branch} of {task} does not exist here")
    return branch


def uncommitted(folder) -> list:
    out = git(folder, "status", "--porcelain", "--untracked-files=all").stdout
    return [line[3:] for line in out.splitlines()]


def worktree_of(root: Path, branch: str):
    """The folder where `branch` is checked out, or None."""
    folder = None
    for line in git(root, "worktree", "list", "--porcelain").stdout.splitlines():
        if line.startswith("worktree "):
            folder = Path(line[len("worktree "):])
        elif line == f"branch refs/heads/{branch}":
            return folder if folder.is_dir() else None
    return None


def branch_leftovers(root: Path, branch: str) -> list:
    """Work the branch does not contain yet: a merge would leave it behind."""
    folder = worktree_of(root, branch)
    files = uncommitted(folder) if folder else []
    return [f"uncommitted in the worktree of {branch}: {short(files)}"] if files else []


def short(names, limit=5) -> str:
    return ", ".join(names[:limit]) + (f" and {len(names) - limit} more" if len(names) > limit else "")


def event_lines(root, rev: str) -> collections.Counter:
    p = git(root, "show", f"{rev}:{EVENTS}", ok=(0, 128))
    return collections.Counter(line.strip() for line in p.stdout.lstrip("\ufeff").splitlines() if line.strip())


def event_problems(root, base: str, tip: str, job: str) -> list:
    old, new = event_lines(root, base), event_lines(root, tip)
    out = []
    gone = sum((old - new).values())
    if gone:
        out.append(f"{EVENTS}: {gone} earlier event(s) removed or changed")
    jobs, bad = set(), 0
    for line in new - old:
        try:
            jobs.add(str(json.loads(line).get("job") or ""))
        except (ValueError, AttributeError):
            bad += 1
    jobs.discard("")  # an executor may leave the job out
    if bad:
        out.append(f"{EVENTS}: {bad} new line(s) cannot be read")
    if jobs and not job:
        raise CannotCheck("the current job is unknown (STATE.md); give --job")
    if jobs - {job}:
        out.append(f"{EVENTS}: new events of another job: {short(sorted(jobs - {job}))}")
    return out


def owned_elsewhere(path: str, task: str) -> str:
    """Why a changed path does not belong to the task, or an empty string."""
    parts = path.split("/")
    if parts[0] != C.COLLAB:
        return ""
    if len(parts) == 2 and parts[1] in STATE_FILES:
        return "job state"
    if len(parts) > 2 and parts[1] in TASK_FOLDERS and not re.match(re.escape(task) + r"(?![0-9])", parts[2]):
        return "not a file of this task"
    return ""


def before(root: Path, task: str, into: str, job: str) -> list:
    branch = task_branch(root, task)
    target, tip = commit_of(root, into), commit_of(root, branch)
    base = git(root, "merge-base", target, tip, ok=(0, 1)).stdout.strip()
    if not base:
        raise CannotCheck(f"{branch} and {into} have no common commit")
    problems = branch_leftovers(root, branch)
    if base == tip and not problems:
        raise CannotCheck(f"{into} already contains {branch}: nothing to merge, or nothing was committed")
    changed = [p for p in git(root, "diff", "--name-only", "--no-renames", "-z", base, tip).stdout.split("\0") if p]
    named = contract_check.allowed_entries(contract_text(root, task))
    for path in changed:
        why = owned_elsewhere(path, task)
        if why and not any(e.rstrip("/").split("/")[-1] == path.split("/")[-1] and path in contract_check.Allowed([e]) for e in named):
            problems.append(f"{path}: {why}")
    if EVENTS in changed:
        problems += event_problems(root, base, tip, job)
    print(f"{task}: {branch} {tip} into {into} {target}, {len(changed)} changed file(s)")
    return problems


def after(root: Path, tasks, at: str) -> list:
    folder = Path(at)
    if not folder.is_dir():
        raise CannotCheck(f"no directory {at}")
    head = commit_of(folder, "HEAD")
    top = Path(git(folder, "rev-parse", "--show-toplevel").stdout.strip())
    branch = git(folder, "branch", "--show-current").stdout.strip() or "(detached)"
    print(f"tested directory: {top.as_posix()}\ntested branch: {branch}\ntested commit: {head}")
    files = uncommitted(folder)
    problems = [f"uncommitted in the tested directory: {short(files)}"] if files else []
    for spec in tasks:
        task, _, given = spec.partition("=")
        name = given or task_branch(root, task)
        tip = commit_of(root, name)
        inside = not git(folder, "merge-base", "--is-ancestor", tip, head, ok=(0, 1)).returncode
        print(f"{task}: {tip} {'contained' if inside else 'NOT contained'}")
        if not inside:
            problems.append(f"{task}: {name} is not in the tested commit (a squash or rebase merge is not recognized)")
        if not given:
            problems += branch_leftovers(root, name)
    return problems


def main(argv=None) -> int:
    C.force_utf8_stdout()
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", help="checkout with the task contracts (default: the current one)")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("before", parents=[common], help="check a task branch before it is merged")
    b.add_argument("task")
    b.add_argument("--into", required=True, metavar="BRANCH")
    b.add_argument("--job", help="default: COLLAB_JOB, else the current job of STATE.md")
    a = sub.add_parser("after", parents=[common], help="check the checkout that is tested after the merge")
    a.add_argument("tasks", nargs="+", metavar="TASK[=COMMIT]")
    a.add_argument("--at", required=True, metavar="DIR")
    args = ap.parse_args(argv)
    root = C.repo_root(args.root)
    try:
        problems = (before(root, args.task, args.into, args.job or memory.current_job(root)) if args.cmd == "before"
                    else after(root, args.tasks, args.at))
    except (CannotCheck, OSError) as e:
        print(f"merge_check: cannot check: {e}")
        return 2
    for p in dict.fromkeys(problems):  # tasks may share a branch
        print(f"- {p}")
    print("merge_check: STOP" if problems else "merge_check: passed")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
