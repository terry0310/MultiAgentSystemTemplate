"""Tests for scripts/collab/merge_check.py. All repositories are built inside temporary folders."""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import merge_check as M  # noqa: E402

JOB = "JOB-2030-01-01-001"
CONTRACT = "# {task}\n\n## Branch\n\n{branch}\n\n## Allowed Files\n\n- `src/{task}.txt`\n{more}"


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t", "-c", "core.autocrlf=false", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def event(**fields):
    return json.dumps({"ts": "2030-01-01T00:00:00Z", "type": "task.started", "actor": "EXECUTOR", "summary": "x", **fields}) + "\n"


class Base(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory(ignore_cleanup_errors=True) if sys.version_info >= (3, 10) else tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.td = Path(td.name).resolve()
        self.main = self.td / "proj"
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.main)], check=True)
        self.write(self.main, ".ai-collab/STATE.md", f"# STATE\n\n## Current Job\n\n{JOB}\n")
        self.write(self.main, ".ai-collab/events.ndjson", event(job=JOB))
        for n in (1, 2):
            self.contract(f"TASK-00{n}")
        self.commit(self.main, "base")
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("COLLAB_JOB", None)

    def contract(self, task, more="", branch=None):
        self.write(self.main, f".ai-collab/tasks/{task}.md",
                   CONTRACT.format(task=task, branch=branch or f"`agent/{task}`", more=more))

    def write(self, root, rel, text, mode="w"):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, mode, encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    def commit(self, root, message="work"):
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", message)

    def task(self, task="TASK-001"):
        wt = self.td / task
        git(self.main, "worktree", "add", "-q", "-b", f"agent/{task}", str(wt))
        self.write(wt, f"src/{task}.txt", "work\n")
        self.commit(wt)
        return wt

    def check(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = M.main([*argv, "--root", str(self.main)])
        return rc, out.getvalue()

    def before(self, task="TASK-001"):
        return self.check("before", task, "--into", "main")


class BeforeTests(Base):
    def test_own_work_passes_and_nothing_is_written(self):
        wt = self.task()
        for rel in ("reports/TASK-001-R1-EXECUTOR-REPORT.md", "reviews/TASK-001-R1-REVIEW.md",
                    "verification/TASK-001-R1-VERIFY.md", "tasks/TASK-001.md"):
            self.write(wt, f".ai-collab/{rel}", "x\n")
        self.write(wt, ".ai-collab/events.ndjson", event(job=JOB, task="TASK-001") + event(task="TASK-001"), "a")
        self.commit(wt)
        heads = git(self.main, "for-each-ref")
        rc, out = self.before()
        self.assertEqual(rc, 0, out)
        self.assertEqual((git(self.main, "for-each-ref"), git(self.main, "status", "--short")), (heads, ""))

    def test_coordination_files_stop_the_merge(self):
        wt = self.task()
        for name in ("STATE", "CONTEXT", "BOARD", "JOB", "ASSIGNMENT", "DECISIONS", "UI-DECISIONS", "WORKTREES"):
            self.write(wt, f".ai-collab/{name}.md", "changed\n")
        self.write(wt, ".ai-collab/tasks/TASK-002.md", "changed\n")
        self.write(wt, ".ai-collab/reports/TASK-0011-R1-EXECUTOR-REPORT.md", "longer number\n")
        self.commit(wt)
        rc, out = self.before()
        self.assertEqual(rc, 1, out)
        for rel in ("STATE.md", "CONTEXT.md", "BOARD.md", "JOB.md", "ASSIGNMENT.md", "UI-DECISIONS.md", "WORKTREES.md",
                    "tasks/TASK-002.md", "reports/TASK-0011-R1-EXECUTOR-REPORT.md"):
            self.assertIn(f".ai-collab/{rel}", out)
        self.assertNotIn("src/TASK-001.txt", out)

    def test_deleted_coordination_file_stops(self):
        wt = self.task()
        (wt / ".ai-collab/STATE.md").unlink()
        self.commit(wt)
        rc, out = self.before()
        self.assertEqual(rc, 1, out)
        self.assertIn(".ai-collab/STATE.md", out)

    def test_contract_must_name_the_file(self):
        wt = self.task()
        self.write(wt, ".ai-collab/DECISIONS.md", "changed\n")
        self.commit(wt)
        for more, want in (("- `.ai-collab/`\n", 1), ("- `**/*.md`\n", 1), ("- `.ai-collab/DECISIONS.md`\n", 0)):
            with self.subTest(more=more):
                self.contract("TASK-001", more)
                rc, out = self.before()
                self.assertEqual(rc, want, out)

    def test_changes_of_the_target_are_not_the_tasks(self):
        self.task()
        self.write(self.main, ".ai-collab/STATE.md", "\nmore\n", "a")
        self.commit(self.main)
        rc, out = self.before()
        self.assertEqual(rc, 0, out)

    def test_events_of_another_job(self):
        for name, line in (("job", event(job="JOB-SIMULATED", task="TASK-001")), ("broken", "{oops\n")):
            with self.subTest(name):
                wt = self.td / "TASK-001"
                if not wt.exists():
                    self.task()
                git(wt, "checkout", "-q", "main", "--", ".ai-collab/events.ndjson")
                self.write(wt, ".ai-collab/events.ndjson", line, "a")
                self.commit(wt)
                rc, out = self.before()
                self.assertEqual(rc, 1, out)
                self.assertIn("events.ndjson", out)

    def test_removed_event_stops(self):
        wt = self.task()
        self.write(wt, ".ai-collab/events.ndjson", event(job=JOB, task="TASK-001"))
        self.commit(wt)
        rc, out = self.before()
        self.assertEqual(rc, 1, out)
        self.assertIn("removed or changed", out)

    def test_uncommitted_work_in_the_task_worktree_stops(self):
        wt = self.task()
        self.write(wt, ".ai-collab/reports/TASK-001-R1-EXECUTOR-REPORT.md", "not committed\n")
        rc, out = self.before()
        self.assertEqual(rc, 1, out)
        self.assertIn("uncommitted", out)

    def test_cannot_check(self):
        self.assertEqual(self.check("before", "TASK-009", "--into", "main")[0], 2)  # no contract
        self.assertEqual(self.before("TASK-002")[0], 2)  # branch does not exist
        wt = self.task()
        self.assertEqual(self.check("before", "TASK-001", "--into", "gone")[0], 2)
        git(self.main, "merge", "-q", "--no-ff", "-m", "merge", "agent/TASK-001")
        rc, out = self.before()  # merged before: an empty diff must not look like a pass
        self.assertEqual(rc, 2, out)
        self.contract("TASK-001", branch="[branch name]")
        self.assertEqual(self.before()[0], 2)
        self.assertTrue(wt.exists())

    def test_events_need_a_known_job(self):
        self.write(self.main, ".ai-collab/STATE.md", "# STATE\n\n## Current Job\n\nNO ACTIVE JOB\n")
        self.commit(self.main)
        wt = self.task()
        self.write(wt, ".ai-collab/events.ndjson", event(job=JOB, task="TASK-001"), "a")
        self.commit(wt)
        self.assertEqual(self.before()[0], 2)
        self.assertEqual(self.check("before", "TASK-001", "--into", "main", "--job", JOB)[0], 0)


class AfterTests(Base):
    def after(self, *tasks, at=None):
        return self.check("after", *tasks, "--at", str(at or self.main))

    def merge(self, task, *how):
        git(self.main, "merge", "-q", *(how or ("--no-ff", "-m", f"merge {task}")), f"agent/{task}")

    def test_reports_the_tested_commit(self):
        self.task("TASK-001"), self.task("TASK-002")
        self.merge("TASK-001")
        rc, out = self.after("TASK-001", "TASK-002")
        self.assertEqual(rc, 1, out)
        self.assertIn("TASK-002", out)
        self.merge("TASK-002")
        rc, out = self.after("TASK-001", "TASK-002")
        self.assertEqual(rc, 0, out)
        for part in (self.main.as_posix(), "main", git(self.main, "rev-parse", "HEAD"), git(self.main, "rev-parse", "agent/TASK-001")):
            self.assertIn(part, out)

    def test_task_worktree_without_the_other_task_fails(self):
        a, _ = self.task("TASK-001"), self.task("TASK-002")
        self.merge("TASK-001"), self.merge("TASK-002")
        rc, out = self.after("TASK-001", "TASK-002", at=a)
        self.assertEqual(rc, 1, out)

    def test_dirty_directory_stops(self):
        self.task()
        self.merge("TASK-001")
        self.write(self.main, "stray.txt", "x\n")
        rc, out = self.after("TASK-001")
        self.assertEqual(rc, 1, out)
        self.assertIn("uncommitted", out)

    def test_work_that_was_never_committed_stops(self):
        wt = self.task()
        self.merge("TASK-001")
        self.write(wt, "src/TASK-001.txt", "later fix\n")
        rc, out = self.after("TASK-001")
        self.assertEqual(rc, 1, out)
        self.assertIn("agent/TASK-001", out)

    def test_squash_merge_is_not_recognized(self):
        self.task()
        self.merge("TASK-001", "--squash")
        self.commit(self.main, "squashed")
        rc, out = self.after("TASK-001")
        self.assertEqual(rc, 1, out)
        self.assertIn("squash", out)

    def test_deleted_branch_needs_the_commit(self):
        wt = self.task()
        tip = git(wt, "rev-parse", "HEAD")
        self.merge("TASK-001")
        git(self.main, "worktree", "remove", str(wt))
        git(self.main, "branch", "-d", "agent/TASK-001")
        self.assertEqual(self.after("TASK-001")[0], 2)
        rc, out = self.after(f"TASK-001={tip}")
        self.assertEqual(rc, 0, out)

    def test_directory_that_is_no_checkout(self):
        self.task()
        self.assertEqual(self.after("TASK-001", at=self.td)[0], 2)


if __name__ == "__main__":
    unittest.main()
