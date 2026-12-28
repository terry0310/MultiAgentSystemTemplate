"""Tests for scripts/collab/worktree_location.py, codex-preflight.sh and collab-lint.sh location checks.

All repositories are built inside temporary folders.
"""
from __future__ import annotations

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
COLLAB = HERE.parent
FRAMEWORK = COLLAB.parents[1]
sys.path.insert(0, str(COLLAB))

import worktree_location as W  # noqa: E402

WINDOWS = sys.platform.startswith("win")


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t", *args],
                   check=True, capture_output=True, text=True)


def git_bash():
    if WINDOWS:
        try:
            exec_path = subprocess.run(["git", "--exec-path"], capture_output=True, text=True, check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None
        cand = Path(exec_path).parents[2] / "bin" / "bash.exe"
        return str(cand) if cand.exists() else None
    return shutil.which("bash")


def run(*argv: str) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = W.main(list(argv))
    return rc, buf.getvalue()


def make_main(td: Path, name: str = "proj") -> Path:
    main = td / name
    subprocess.run(["git", "init", "-q", "-b", "main", str(main)], check=True)
    (main / ".gitignore").write_text(".worktrees/\n", encoding="utf-8")
    (main / "a.txt").write_text("a\n", encoding="utf-8")
    git(main, "add", "-A")
    git(main, "commit", "-q", "-m", "base")
    return main


def add_wt(main: Path, where: Path, branch: str) -> Path:
    git(main, "worktree", "add", "-q", "-b", branch, str(where))
    return where


class LocationTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.td = Path(self._td.name).resolve()
        self.main = make_main(self.td)
        self.coll = add_wt(self.main, self.td / "proj.worktrees" / "TASK-001", "b1")
        self.legacy = add_wt(self.main, self.td / "proj.TASK-001", "b2")
        self.pilot = add_wt(self.main, self.td / "proj.fw-pilot", "b3")
        self.ign = add_wt(self.main, self.main / ".worktrees" / "TASK-001", "b4")

    def check(self, p) -> tuple[int, str]:
        return run("check", str(p), "--repo", str(self.main))

    def test_allowed(self):
        for p in (self.main, self.coll, self.legacy, self.pilot, self.ign):
            self.assertEqual(self.check(p)[0], 0, p)

    def test_not_allowed_with_reason_and_suggestion(self):
        outside = add_wt(self.main, self.td / "elsewhere" / "id1" / "proj", "c1")
        other = add_wt(self.main, self.td / "other-wt", "c2")
        diffname = add_wt(self.main, self.td / "projX.TASK-1", "c3")
        old = add_wt(self.main, self.td / "proj.worktrees-old" / "x", "c4")
        inrepo = add_wt(self.main, self.main / ".claude" / "worktrees" / "x", "c5")
        for p in (outside, other, diffname, old, inrepo):
            rc, out = self.check(p)
            self.assertEqual(rc, 1, p)
            self.assertIn(str(p).replace("\\", "/"), out.replace("\\", "/"))
            self.assertIn("suggested location:", out)
            self.assertIn("proj.worktrees/", out)
        self.assertIn("not ignored", self.check(inrepo)[1])

    @unittest.skipUnless(WINDOWS, "Windows path forms")
    def test_windows_path_forms(self):
        good, bad = self.coll, self.td / "other-wt"
        add_wt(self.main, bad, "d1")
        for p, want in ((good, 0), (bad, 1)):
            s = str(p)
            forms = [s.replace(s[0], s[0].swapcase(), 1), s.replace("\\", "/"), s + "\\", s.replace("\\", "/") + "/",
                     s.upper(), s.lower()]
            for f in forms:
                self.assertEqual(self.check(f)[0], want, f)

    @unittest.skipUnless(WINDOWS and shutil.which("cygpath"), "needs Git Bash cygpath")
    def test_git_bash_path_form(self):
        for p, want in ((self.coll, 0), (self.td / "nowhere", 1)):
            s = str(p).replace("\\", "/")  # /c/Users/... form (cygpath -u would map the temp folder to /tmp)
            u = "/" + s[0].lower() + s[2:]
            self.assertEqual(self.check(u)[0], want, u)

    def test_collection_folder_itself_and_deep_path(self):
        q = make_main(self.td, "q")
        at_coll = add_wt(q, self.td / "q.worktrees", "h1")  # a worktree AT the collection folder
        for p in (str(at_coll), str(at_coll) + "/", str(at_coll) + os.sep):
            rc, out = run("check", p, "--repo", str(q))
            self.assertEqual(rc, 1, p)
            self.assertIn("suggested location:", out)
        # lexical (non-existing) path at the collection folder name
        self.assertFalse(W.judge(str(self.td / "ghost" / "x"), str(q))[0])
        self.assertFalse(W.judge(str(self.td / "q.worktrees") + "/", str(q))[0])
        deep = add_wt(self.main, self.td / "proj.worktrees" / "a" / "b", "g1")
        self.assertEqual(self.check(deep)[0], 0)

    def test_check_ignore_other_exit_fails_closed(self):
        inrepo = self.main / ".claude" / "worktrees" / "x"
        inrepo.mkdir(parents=True)
        real_git = W.git

        def fake(repo, *args):
            if args[:1] == ("check-ignore",):
                return subprocess.CompletedProcess(args, 128, "", "fatal: bad config\nsecond line")
            return real_git(repo, *args)

        orig = W.git
        W.git = fake
        try:
            ok, why, _s = W.judge(str(inrepo), str(self.main))
        finally:
            W.git = orig
        self.assertFalse(ok)
        self.assertIn("could not decide", why)
        self.assertIn("128", why)
        self.assertIn("fatal: bad config", why)
        self.assertNotIn("second line", why)

    @unittest.skipUnless(WINDOWS, "8.3 short names are Windows only")
    def test_short_name_is_resolved(self):
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(self.coll), buf, 1024)
        short = buf.value if n else str(self.coll)
        if short.lower() == str(self.coll).lower():
            self.skipTest("8.3 short names are disabled for this folder")
        self.assertEqual(self.check(short)[0], 0, short)

    def test_link_is_judged_by_target(self):
        outside = self.td / "elsewhere"
        outside.mkdir()
        link = outside / "link"
        try:
            if WINDOWS:
                r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(self.coll)],
                                   capture_output=True, text=True)
                if r.returncode != 0:
                    self.skipTest("cannot create a junction: " + r.stdout + r.stderr)
            else:
                os.symlink(self.coll, link, target_is_directory=True)
        except OSError as e:
            self.skipTest("cannot create a link: %s" % e)
        self.assertEqual(self.check(link)[0], 0, link)

    @unittest.skipUnless(WINDOWS, "Windows path forms")
    def test_cygdrive_and_unc_forms(self):
        s = str(self.coll).replace("\\", "/")
        self.assertEqual(self.check("/cygdrive/" + s[0].lower() + s[2:])[0], 0)
        self.assertEqual(self.check("/cygdrive/" + s[0].lower() + "/nowhere")[0], 1)
        self.assertNotEqual(W.to_parts("//srv/share/x"), W.to_parts("/srv/share/x"))
        self.assertEqual(W.to_parts("//srv/share/x")[0], "//")

    @unittest.skipUnless(WINDOWS and shutil.which("cygpath"), "needs Git Bash cygpath")
    def test_other_posix_path_uses_cygpath(self):
        want = subprocess.run(["cygpath", "-w", "/tmp/x"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(W.to_parts("/tmp/x"), W.to_parts(want))
        self.assertEqual(self.check("/tmp/x")[0], 1)

    def test_check_all(self):
        self.assertEqual(run("check-all", "--repo", str(self.main))[0], 0)
        bad = add_wt(self.main, self.td / "other-wt", "e1")
        rc, out = run("check-all", "--repo", str(self.main))
        self.assertEqual(rc, 1)
        self.assertEqual(len(out.strip().splitlines()), 1)
        self.assertIn("other-wt", out)
        self.assertIn("proj.worktrees/other-wt", out.replace("\\", "/"))
        # run from a linked worktree: the main checkout is still the first entry
        self.assertEqual(run("check", str(self.coll), "--repo", str(self.coll))[0], 0)
        self.assertEqual(bad.is_dir(), True)

    def test_prunable_skipped(self):
        gone = add_wt(self.main, self.td / "other-wt", "f1")
        # make the folder vanish without git knowing; no deletion command is used: move it away
        moved = self.td / "moved-away"
        os.rename(gone, moved)
        self.assertEqual(run("check-all", "--repo", str(self.main))[0], 0)

    def test_no_linked_worktrees_and_not_a_repo(self):
        solo = make_main(self.td, "solo")
        self.assertEqual(run("check-all", "--repo", str(solo))[0], 0)
        plain = self.td / "plain"
        plain.mkdir()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(run("check-all", "--repo", str(plain))[0], 2)
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            run("bogus")
        self.assertEqual(cm.exception.code, 2)


@unittest.skipUnless(git_bash(), "Git Bash not available")
class ShellIntegrationTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.td = Path(self._td.name).resolve()
        main = self.main = self.td / "proj"
        subprocess.run(["git", "init", "-q", "-b", "main", str(main)], check=True)
        (main / "scripts" / "collab").mkdir(parents=True)
        for rel in ("scripts/codex-preflight.sh", "scripts/collab-lint.sh", ".gitattributes"):
            shutil.copy(FRAMEWORK / rel, main / rel)
        for name in ("worktree_location.py", "dispatch_check.py", "_collab.py", "contract_check.py", "memory.py"):
            shutil.copy(COLLAB / name, main / "scripts" / "collab" / name)
        ac = main / ".ai-collab"
        (ac / "memory").mkdir(parents=True)
        (ac / "memory" / "location.json").write_text('{"location":"repo"}', encoding="utf-8")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("COLLAB_")}
        self.env.update(COLLAB_HOME="off", COLLAB_USER_MEMORY="off")
        (ac / "tasks").mkdir(parents=True)
        (ac / "logs").mkdir()
        (ac / "STATE.md").write_text("# STATE\n\n## Current Phase\n\nEXECUTION\n\n## Overall Status\n\nRUNNING\n", encoding="utf-8")
        (ac / "events.ndjson").write_text(
            '{"ts":"2026-01-01T00:00:00Z","actor":"ORCHESTRATOR","summary":"start",'
            '"type":"agent.dispatched","job":"j","run":"r","worktree":"."}\n'
            '{"ts":"2026-01-01T00:01:00Z","actor":"ORCHESTRATOR","summary":"exit",'
            '"type":"agent.exited","job":"j","run":"r"}\n', encoding="utf-8")
        (ac / "tasks" / "TASK-001.md").write_text("# T\n\n## Status\n\nASSIGNED\n", encoding="utf-8")
        git(main, "add", "-A")
        git(main, "commit", "-q", "-m", "base")

    def bash(self, cwd: Path, *args: str) -> tuple[int, str]:
        p = subprocess.run([git_bash(), *args], cwd=cwd, env=self.env, capture_output=True, text=True, encoding="utf-8", errors="replace")
        return p.returncode, p.stdout + p.stderr

    def preflight(self, wt: Path, role="executor", attempt="") -> tuple[int, str]:
        row = f"| TASK-001 | t | agent/TASK-001 | {wt.as_posix()} |\n"
        (self.main / ".ai-collab" / "WORKTREES.md").write_text("| Task | Title | Branch | Path |\n|---|---|---|---|\n" + row, encoding="utf-8")
        out = self.main / ".ai-collab" / "logs" / f"TASK-001-R1-{role}{attempt}.last.md"
        lookup = subprocess.run([sys.executable, "-B", "scripts/collab/memory.py", "recall", "--task", "TASK-001"],
                                cwd=self.main, env=self.env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(lookup.returncode, 0, lookup.stderr)
        return self.bash(self.main, "scripts/codex-preflight.sh", "TASK-001", role, str(wt), str(out))

    def test_preflight_rechecks_coordinator_evidence_before_retry_and_resume(self):
        wt = add_wt(self.main, self.td / "proj.worktrees" / "work tree", "agent/TASK-001")
        ac = self.main / ".ai-collab"
        rule = ac / "memory" / "dispatch-rule.md"
        text = ("---\nid: dispatch-rule\ntype: workflow\ntitle: Rule\nsummary: Example\n"
                "roles: ORCHESTRATOR\ntriggers: agent-dispatch\nenforcement: required\n"
                "status: validated\nsource: human fixture\n---\nPRIVATE-CONTENT\n")
        rule.write_text(text, encoding="utf-8")
        rc, output = self.preflight(wt)
        self.assertEqual(rc, 0, output)
        self.assertIn("review_source_only", output)
        self.assertEqual(output.count("approval_template:"), 1)
        self.assertIn("TASK-001 [round/attempt] EXECUTOR", output)
        self.assertNotIn("PRIVATE-CONTENT", output)
        self.assertFalse((wt / ".ai-collab/memory/dispatch-rule.md").exists())
        rule.write_text(text.replace("validated", "obsolete"), encoding="utf-8")
        (ac / "tasks/TASK-001.md").write_text("## Status\n\nRESUMING\n", encoding="utf-8")
        for role in ("executor", "reviewer"):
            rc, output = self.preflight(wt, role, "-a2")
            self.assertEqual(rc, 1, output)
            self.assertIn("source_obsolete", output)
            self.assertNotIn("approval_template:", output)
            self.assertNotIn("codex-preflight: OK", output)
        self.assertEqual([p.name for p in (ac / "logs").iterdir()], ["memory-usage.ndjson"])

    def test_preflight_fails_when_checker_is_missing(self):
        wt = add_wt(self.main, self.td / "proj.worktrees" / "TASK-001", "agent/TASK-001")
        (self.main / "scripts/collab/dispatch_check.py").rename(self.td / "offline.py")
        rc, output = self.preflight(wt)
        self.assertEqual(rc, 1, output)
        self.assertIn("dispatch_check.py", output)

    def test_preflight(self):
        good = add_wt(self.main, self.td / "proj.worktrees" / "TASK-001", "agent/TASK-001")
        rc, out = self.preflight(good)
        self.assertEqual(rc, 0, out)
        self.assertIn("codex-preflight: OK", out)
        self.assertIn("check_other_evidence", out)
        git(self.main, "worktree", "remove", "--force", str(good))
        git(self.main, "branch", "-D", "agent/TASK-001")
        bad = add_wt(self.main, self.td / "elsewhere" / "TASK-001", "agent/TASK-001")
        rc, out = self.preflight(bad)
        self.assertEqual(rc, 1, out)
        fails = [l for l in out.splitlines() if l.startswith("FAIL:") and "location" in l]
        self.assertEqual(len(fails), 1, out)
        self.assertIn("elsewhere", fails[0])

    def test_lint(self):
        add_wt(self.main, self.td / "proj.worktrees" / "TASK-001", "agent/TASK-001")
        rc, out = self.bash(self.main, "scripts/collab-lint.sh")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("ERROR:", out)
        add_wt(self.main, self.td / "elsewhere", "x1")
        rc, out = self.bash(self.main, "scripts/collab-lint.sh")
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR: worktree location:", out)
        self.assertIn("elsewhere", out)
        # not a git repository: the check is skipped
        plain = self.td / "plain"
        (plain / ".ai-collab").mkdir(parents=True)
        shutil.copy(self.main / ".ai-collab" / "STATE.md", plain / ".ai-collab" / "STATE.md")
        rc, out = self.bash(self.main, "scripts/collab-lint.sh", str(plain))
        self.assertEqual(rc, 0, out)

    def test_lint_reads_the_event_log_without_node(self):
        stub = self.td / "stub"
        stub.mkdir()
        (stub / "node").write_text("#!/bin/sh\nexit 127\n", encoding="utf-8", newline="\n")
        (stub / "node").chmod(0o755)
        self.env["PATH"] = str(stub) + os.pathsep + self.env["PATH"]
        events = self.main / ".ai-collab" / "events.ndjson"
        good = events.read_text(encoding="utf-8")
        # A line separator inside a text is not the end of a line of the log.
        extra = '{"ts":"t","type":"note","actor":"A","summary":"one\u2028two"}\r\n\r\n'
        events.write_text("\ufeff" + good + extra, encoding="utf-8", newline="")
        rc, out = self.bash(self.main, "scripts/collab-lint.sh")
        self.assertEqual(rc, 0, out)
        self.assertIn("collab-lint: clean.", out)
        events.write_text(good + '{"ts":"t","type":"note","actor":"A"}\nnot json\n5\n{"value":NaN}\n', encoding="utf-8")
        rc, out = self.bash(self.main, "scripts/collab-lint.sh")
        self.assertEqual(rc, 1, out)
        self.assertIn('ERROR: events.ndjson line 3: missing field "summary"', out)
        for line in (4, 5, 6):
            self.assertIn(f"ERROR: events.ndjson line {line}: not a JSON object", out)
        self.assertIn("collab-lint: 4 error(s).", out)


if __name__ == "__main__":
    unittest.main()
