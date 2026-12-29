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
            names under Allowed Files with its full path is accepted; a folder or a pattern does not name it;
          - events of another job, new events the lint would refuse, and earlier events that were removed,
            changed or put in another order;
          - uncommitted files in the worktree of the task branch, also when that worktree left the branch.
          Only for a task branch: a job branch carries its state files on purpose.
  after   Stops when DIR has uncommitted files, or when its commit does not contain the last commit of
          every task. Prints directory, branch and commit for the verification report. A squash or
          rebase merge cannot be recognized and stops. For a deleted branch give the hash of its last
          commit: TASK-001=<hash>. While the branch exists, the branch counts.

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
    p = subprocess.run(["git", "--no-optional-locks", "-C", str(root), *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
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


def contract_field(root: Path, task: str, name: str) -> str:
    text = re.sub(r"<!--.*?-->", "", contract_text(root, task), flags=re.S)
    m = re.search(rf"(?m)^## {name}[ \t]*\n\s*([^\n#]+)$", text)
    value = m[1].strip().strip("`") if m else ""
    return "" if value.startswith("[") else value


def ref_exists(root: Path, ref: str) -> bool:
    return not git(root, "show-ref", "--verify", "--quiet", ref, ok=(0, 1)).returncode


def task_branch(root: Path, task: str, deleted_ok=False) -> str:
    """The branch the contract names. An empty string for a deleted one, when the caller can go on without it."""
    branch = contract_field(root, task, "Branch")
    if not branch or git(root, "check-ref-format", "--branch", branch, ok=(0, 1, 128)).returncode:
        raise CannotCheck(f"the contract of {task} names no branch")
    if not ref_exists(root, f"refs/heads/{branch}"):
        if deleted_ok:
            return ""
        raise CannotCheck(f"branch {branch} of {task} does not exist here")
    if ref_exists(root, f"refs/tags/{branch}"):
        raise CannotCheck(f"a tag is also named {branch}, and git would take the tag; rename or delete it first")
    return branch


def branch_commit(root: Path, name: str) -> str:
    """The commit of a branch, also when a tag has the same name; else of any other revision."""
    return commit_of(root, f"refs/heads/{name}" if ref_exists(root, f"refs/heads/{name}") else name)


def uncommitted(folder) -> list:
    out = git(folder, "status", "--porcelain", "--untracked-files=all").stdout
    return [line[3:] for line in out.splitlines()]


def worktrees(root: Path) -> list:
    """(folder, branch) of every worktree; the branch is empty when it is detached."""
    out = []
    for line in git(root, "worktree", "list", "--porcelain").stdout.splitlines():
        if line.startswith("worktree "):
            out.append((Path(line[len("worktree "):]), ""))
        elif line.startswith("branch refs/heads/"):
            out[-1] = (out[-1][0], line[len("branch refs/heads/"):])
    return out


def branch_leftovers(root: Path, task: str, branch: str) -> list:
    """Work the branch does not contain yet: a merge would leave it behind."""
    # A detached worktree has no branch to tell whose it is: the folder name in the contract does, else the task ID.
    named = re.split(r"[\\/]", contract_field(root, task, "Worktree").rstrip("\\/"))[-1]
    names = {n.lower() for n in (named, task) if n}
    out = []
    for folder, current in worktrees(root):
        if current != branch and (current or folder.name.lower() not in names):
            continue
        if not folder.is_dir():
            raise CannotCheck(f"the worktree of {task} is gone from {folder.as_posix()}: work in it cannot be seen. If the folder "
                              "was moved run `git worktree repair <new folder>`, if it was deleted `git worktree prune`")
        files = uncommitted(folder)
        if files:
            out.append(f"uncommitted in the worktree of {branch}: {short(files)}")
        if not current:
            head = commit_of(folder, "HEAD")
            if git(root, "merge-base", "--is-ancestor", head, f"refs/heads/{branch}", ok=(0, 1)).returncode:
                out.append(f"the worktree of {task} is detached at {head}, which {branch} does not contain")
    return out


def short(names, limit=5) -> str:
    return ", ".join(names[:limit]) + (f" and {len(names) - limit} more" if len(names) > limit else "")


def event_lines(root, rev: str) -> list:
    if not git(root, "ls-tree", "--full-tree", "--name-only", rev, "--", EVENTS).stdout.strip():
        return []  # no log yet
    text = git(root, "show", f"{rev}:{EVENTS}").stdout.lstrip("\ufeff")
    # Not splitlines(): a line separator inside a text does not end a line of the log.
    return [line.strip() for line in text.split("\n") if line.strip()]


def read_event(line: str) -> dict:
    """A line of the log under the rules of collab-lint.sh; ValueError when it breaks one."""
    def refuse(name):
        raise ValueError(name)
    row = json.loads(line, parse_constant=refuse)
    if not isinstance(row, dict) or not all(k in row for k in ("ts", "type", "actor", "summary")):
        raise ValueError("no event")
    return row


def event_problems(root, base: str, tip: str, job: str) -> list:
    before_, now = event_lines(root, base), event_lines(root, tip)
    old, new = collections.Counter(before_), collections.Counter(now)
    out = []
    gone = sum((old - new).values())
    rest = iter(now)
    if gone:
        out.append(f"{EVENTS}: {gone} earlier event(s) removed or changed")
    elif not all(line in rest for line in before_):  # new lines may stand between old ones after a union merge
        out.append(f"{EVENTS}: earlier events are in another order")
    jobs, bad = set(), 0
    for line in new - old:
        try:
            jobs.add(str(read_event(line).get("job") or ""))
        except ValueError:
            bad += 1
    jobs.discard("")  # an executor may leave the job out
    if bad:
        out.append(f"{EVENTS}: {bad} new line(s) are no valid event (collab-lint.sh names the fault)")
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
    target, tip = branch_commit(root, into), branch_commit(root, branch)
    base = git(root, "merge-base", target, tip, ok=(0, 1)).stdout.strip()
    if not base:
        raise CannotCheck(f"{branch} and {into} have no common commit")
    problems = branch_leftovers(root, task, branch)
    if base == tip and not problems:
        raise CannotCheck(f"{into} already contains {branch}: nothing to merge, or nothing was committed")
    changed = [p for p in git(root, "diff", "--name-only", "--no-renames", "-z", base, tip).stdout.split("\0") if p]
    named = {re.sub(r"^(\./)+", "", e.replace("\\", "/")) for e in contract_check.allowed_entries(contract_text(root, task))}
    for path in changed:
        why = owned_elsewhere(path, task)
        if why and path not in named:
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
        branch = task_branch(root, task, deleted_ok=bool(given))
        name = branch or given
        tip = branch_commit(root, branch) if branch else commit_of(root, given)
        if given and not (re.fullmatch(r"[0-9a-fA-F]{7,64}", given) and tip.startswith(given.lower())):
            raise CannotCheck(f"{given} is not the hash of the last commit of {task}"
                              + (f"; {branch} still exists, so leave out ={given}" if branch else ""))
        inside = not git(folder, "merge-base", "--is-ancestor", tip, head, ok=(0, 1)).returncode
        print(f"{task}: {tip} {'contained' if inside else 'NOT contained'}")
        if not inside:
            problems.append(f"{task}: {name} is not in the tested commit (a squash or rebase merge is not recognized)")
        if branch:
            problems += branch_leftovers(root, task, branch)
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
