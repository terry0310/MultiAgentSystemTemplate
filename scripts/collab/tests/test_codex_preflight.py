"""Exercise the real wrapper with a recording checker and no agent."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from test_worktree_location import FRAMEWORK, add_wt, git_bash, make_main


@unittest.skipUnless(git_bash(), "Git Bash not available")
class CodexPreflight(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = make_main(base)
        self.target = add_wt(self.root, base / "proj.worktrees/TASK-001", "agent/TASK-001")
        self.folder = self.root / ".ai-collab"
        (self.folder / "tasks").mkdir(parents=True)
        (self.folder / "tasks/TASK-001.md").write_text("## Status\n\nASSIGNED\n")
        (self.folder / "logs").mkdir()
        self.out = self.folder / "logs/TASK-001-R1-executor.last.md"
        self.log = self.folder / "logs/TASK-001-R1-executor.jsonl"
        self.registry = self.folder / "WORKTREES.md"
        self.registry.write_text(f"| TASK-001 | Test | agent/TASK-001 | {self.target.as_posix()} |\n",
                                 encoding="utf-8")
        (self.root / "scripts/collab").mkdir(parents=True)
        for rel in ("scripts/codex-preflight.sh", "scripts/collab/worktree_location.py"):
            shutil.copy(FRAMEWORK / rel, self.root / rel)
        self.calls = self.root / "calls"
        (self.root / "scripts/collab/dispatch_check.py").write_text(
            "import json, sys\n"
            "with open('calls', 'a') as f:\n"
            "    print(json.dumps(sys.argv[1:]), file=f)\n"
            "with open('exit-code') as f:\n"
            "    sys.exit(int(f.read()))\n")

    def wrapper(self, returncode=0, failure=None):
        (self.root / "exit-code").write_text(str(returncode))
        p = subprocess.run([git_bash(), "scripts/codex-preflight.sh", "TASK-001", "executor",
                            str(self.target), str(self.out)], cwd=self.root, capture_output=True,
                           encoding="utf-8", errors="replace")
        output = p.stdout + p.stderr
        self.assertEqual(p.returncode, 1 if failure else 0, output)
        if failure:
            self.assertIn("FAIL: " + failure, output)
            self.assertEqual(output.count("FAIL:"), 1, output)
            self.assertNotIn("codex-preflight: OK", output)
        else:
            self.assertIn("codex-preflight: OK (technical checks only; review authorization scope)", output)
        if failure and not returncode:
            self.assertFalse(self.calls.exists(), output)
            return
        calls = self.calls.read_text().splitlines()
        self.assertEqual(len(calls), 1, output)
        args = json.loads(calls[0])
        self.assertEqual(Path(args[2]), self.root)
        self.assertEqual(Path(args[4]), self.target)
        self.assertEqual(args, ["TASK-001", "--source", args[2], "--target", args[4],
                                "--role", "executor", "--preflight"])

    def test_success(self):
        self.wrapper()

    def test_active_run(self):
        (self.folder / "STATE.md").write_text(
            f"## Active Runs\n| run | {self.target.as_posix()} |\n", encoding="utf-8")
        self.wrapper()

    def test_dirty(self):
        (self.target / "a.txt").write_text("changed")
        self.wrapper(failure="worktree has uncommitted changes")

    def test_used_output(self):
        self.out.touch()
        self.wrapper(failure=f"output '{self.out}' already exists")

    def test_used_log(self):
        self.log.touch()
        self.wrapper(failure=f"log .ai-collab/logs/{self.log.name} already exists")

    def test_wrong_branch(self):
        self.registry.write_text(f"| TASK-001 | Test | wrong | {self.target.as_posix()} |\n",
                                 encoding="utf-8")
        self.wrapper(failure="WORKTREES.md branch 'wrong' differs from the worktree's branch")

    def test_missing_row(self):
        self.registry.write_text("")
        self.wrapper(failure="no row for TASK-001 in WORKTREES.md")

    def test_checker_failure(self):
        for code in (1, 2):
            with self.subTest(code=code):
                self.wrapper(code, "resolve dispatch evidence before launch.")
                self.calls.unlink()
