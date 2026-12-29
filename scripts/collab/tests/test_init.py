"""Unit tests for scripts/collab/init.py (run: python -m unittest discover -s scripts/collab/tests -v).

Every project here is a temporary repository; the person's own home folder is never read or written.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys

sys.dont_write_bytecode = True
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
COLLAB = HERE.parent
sys.path.insert(0, str(COLLAB))

import init  # noqa: E402

FRAMEWORK = COLLAB.parents[1]
GIT_ID = ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]
LEAKS = ("COLLAB_PROJECT_MEMORY", "COLLAB_USER_MEMORY", "COLLAB_IMPROVE_DIR", "CODEX_HOME", "CLAUDE_CONFIG_DIR")


def git(root: Path, *args):
    return subprocess.run(["git", *GIT_ID, "-C", str(root), *args], check=True, capture_output=True, text=True)


def snapshot(root: Path) -> dict:
    """Hash of every file of the project, run logs and git's own folder left out."""
    out = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_file() and not rel.startswith((".git/", ".ai-collab/logs/")):
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


class InitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.td = Path(self.tmp.name).resolve()
        self.home = self.td / "home"
        self.home.mkdir()
        self.proj = self.td / "proj"
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.proj)], check=True)
        (self.proj / "README.md").write_text("# demo\n", encoding="utf-8")

    def commit(self, root=None):
        git(root or self.proj, "add", "-A")
        git(root or self.proj, "commit", "-q", "-m", "base")

    def run_init(self, *argv, project=None, user_memory="off", answers=None):
        env = {k: v for k, v in os.environ.items() if k not in LEAKS}
        env["COLLAB_HOME"] = str(self.home / ".ai-collab")
        if user_memory:
            env["COLLAB_USER_MEMORY"] = user_memory
        buf = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(init, "user_home", return_value=self.home), \
                mock.patch.object(init, "interactive", return_value=answers is not None), \
                mock.patch("builtins.input", side_effect=list(answers or [])), contextlib.redirect_stdout(buf):
            rc = init.main([str(project or self.proj), *argv])
        return rc, buf.getvalue()

    def test_project_memory_plan_apply_and_dispatch(self):
        self.commit()
        home = self.home / ".ai-collab"
        rc, out = self.run_init(user_memory=None)
        self.assertEqual(rc, 0, out)
        self.assertIn(f"would  {home.as_posix()}/projects/", out)
        self.assertFalse((home / "projects").exists())
        rc, out = self.run_init("--yes", user_memory=None)
        self.assertEqual(rc, 0, out)
        folder, = home.glob("projects/*/memory")
        self.assertEqual(list(folder.iterdir()), [])
        self.assertFalse((home / "memory").exists())
        rc, out = self.run_init("--yes", user_memory=None)
        self.assertEqual(rc, 0, out)
        self.assertIn("nothing to change", out)
        task = self.proj / ".ai-collab/tasks/TASK-001.md"
        task.parent.mkdir(exist_ok=True)
        task.write_text("## Relevant Memory\n\n- Shared: None\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("COLLAB_")}
        env["COLLAB_HOME"] = str(home)

        def run(*argv):
            return subprocess.run([sys.executable, "-B", *argv], cwd=self.proj, env=env, capture_output=True, text=True)

        check = ("scripts/collab/dispatch_check.py", "TASK-001", "--role", "EXECUTOR", "--preflight", "--json")
        p = run(*check)  # an empty memory still needs the lookup; the answer names the command
        self.assertEqual(p.returncode, 1, p.stderr + p.stdout)
        found = json.loads(p.stdout)
        self.assertEqual((found["next"], found["reasons"]), ("recall_task", ["missing_query"]))
        p = run(*found["command"].split()[1:])
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        p = run(*check)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        self.assertEqual(json.loads(p.stdout)["user_layer"], "not_set_up")

    def test_no_project_memory_before_first_commit(self):
        rc, out = self.run_init("--yes", user_memory=None)
        self.assertEqual(rc, 1, out)  # memory lint still reports the missing project id
        self.assertIn("no commit yet", out)
        self.assertIn("no project id", out)
        self.assertIn("FAIL   memory lint", out)
        self.assertFalse((self.home / ".ai-collab/projects").exists())

    def test_dry_run_writes_nothing_and_apply_can_be_repeated(self):
        self.commit()
        before = snapshot(self.proj)
        rc, out = self.run_init()
        self.assertEqual(rc, 0, out)
        self.assertIn("nothing was changed. Run this in a terminal to be asked, or add --yes.", out)
        self.assertEqual(snapshot(self.proj), before)
        rc, out = self.run_init("--yes")
        self.assertEqual(rc, 0, out)
        for rel in (".ai-collab/STATE.md", ".ai-collab/framework-manifest.json", "scripts/collab/init.py", "CLAUDE.md",
                    "AGENTS.md", "GEMINI.md", ".claude/settings.json", ".codex/hooks.json", ".gemini/settings.json", ".gitattributes",
                    ".ai-collab/logs/.gitkeep"):  # the logs folder exists, so the memory usage log is written
            self.assertTrue((self.proj / rel).is_file(), rel)
        self.assertIn(".ai-collab/logs/*", (self.proj / ".gitignore").read_text(encoding="utf-8").splitlines())
        self.assertFalse((self.proj / "framework").exists())
        if init.git_bash():
            self.assertIn("collab-lint: clean", out)
        after = snapshot(self.proj)
        rc, out = self.run_init("--yes")
        self.assertEqual(rc, 0, out)
        self.assertIn("nothing to change", out)
        self.assertEqual(snapshot(self.proj), after)  # FRAMEWORK.json included: no new install time

    def test_worktrees_folder_is_added_to_gitignore_once(self):
        (self.proj / ".gitignore").write_text("build/\n", encoding="utf-8")
        self.commit()
        rc, out = self.run_init("--yes")
        self.assertEqual(rc, 0, out)
        lines = (self.proj / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines.count(".worktrees/"), 1)
        self.assertIn("build/", lines)
        rc, out = self.run_init("--yes")
        self.assertEqual(rc, 0, out)
        lines = (self.proj / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines.count(".worktrees/"), 1)

    def test_gitignore_upgrade_inserts_into_the_existing_block(self):
        old = [".claude/settings.local.json", ".ai-collab/logs/*", "!.ai-collab/logs/.gitkeep",
               "scripts/vm/vm-ui.config.json", "__pycache__/", "*.pyc"]
        for nl in ("\n", "\r\n"):
            with self.subTest(newline="CRLF" if nl == "\r\n" else "LF"):
                src = nl.join(["mine/", init.IGNORE_HEAD, *old, "other/"]) + nl
                (self.proj / ".gitignore").write_bytes(src.encode("utf-8"))
                self.commit()
                rc, out = self.run_init("--yes")
                self.assertEqual(rc, 0, out)
                data = (self.proj / ".gitignore").read_bytes()
                want = nl.join(["mine/", init.IGNORE_HEAD, *old, ".worktrees/", "other/"]) + nl
                self.assertEqual(data, want.encode("utf-8"))
                self.assertEqual(data.decode("utf-8").count(init.IGNORE_HEAD), 1)
                rc, out = self.run_init("--yes")
                self.assertEqual(rc, 0, out)
                self.assertEqual((self.proj / ".gitignore").read_bytes(), data)

    def test_hooks_are_added_to_a_settings_file_the_project_already_has(self):
        mine = {"permissions": {"allow": ["Bash(ls:*)"]},
                "hooks": {"PostToolUse": [{"matcher": "Edit", "hooks": [{"type": "command", "command": "my-format.sh"}]}]}}
        (self.proj / ".claude").mkdir()
        (self.proj / ".claude" / "settings.json").write_text(json.dumps(mine), encoding="utf-8")
        (self.proj / ".codex").mkdir()  # not committed: git does not track it, so a copy is kept
        (self.proj / ".codex" / "hooks.json").write_text(json.dumps({"hooks": {"PreToolUse": [
            {"matcher": "^Bash$", "hooks": [{"type": "command", "command": "guard.cmd"}]}]}}), encoding="utf-8")
        git(self.proj, "add", "README.md", ".claude")
        git(self.proj, "commit", "-q", "-m", "base")
        rc, out = self.run_init("--yes")
        self.assertEqual(rc, 0, out)
        got = json.loads((self.proj / ".claude" / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(got["permissions"], mine["permissions"])
        post = [h["command"] for g in got["hooks"]["PostToolUse"] for h in g["hooks"]]
        self.assertEqual(post[0], "my-format.sh")
        self.assertEqual(sum("context_guard.py" in c for c in post), 1)
        self.assertIn("PermissionDenied", got["hooks"])
        self.assertFalse((self.proj / ".claude" / ("settings.json" + init.BACKUP_SUFFIX)).exists())  # tracked: git is the copy
        codex = json.loads((self.proj / ".codex" / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(codex["hooks"]["PreToolUse"][0]["hooks"][0]["command"], "guard.cmd")
        self.assertIn("context_guard.py", codex["hooks"]["PostToolUse"][0]["hooks"][0]["command"])
        self.assertTrue((self.proj / ".codex" / ("hooks.json" + init.BACKUP_SUFFIX)).is_file())
        again = snapshot(self.proj)
        self.run_init("--yes")
        self.assertEqual(snapshot(self.proj), again)

    def test_merge_adds_only_what_is_missing(self):
        want = {"hooks": {"PostToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "python a/context_guard.py"}]}]}}
        have = {"model": "x", "hooks": {"PostToolUse": [{"matcher": "Bash|PowerShell", "hooks": [
            {"type": "command", "command": "python \"$DIR/scripts/collab/context_guard.py\" --flag"}]}]}}
        merged, added = init.merge_hooks(have, want)
        self.assertEqual((merged, added), (have, []))  # the same script under another matcher or path is the same hook
        merged, added = init.merge_hooks({"model": "x"}, want)
        self.assertEqual(merged, dict(want, model="x"))
        self.assertEqual(added, ["PostToolUse -> context_guard.py"])
        with self.assertRaises(ValueError):
            init.merge_hooks({"hooks": []}, want)

    def test_a_settings_file_that_is_not_json_is_left_alone(self):
        (self.proj / ".gemini").mkdir()
        (self.proj / ".gemini" / "settings.json").write_text("{ not json", encoding="utf-8")
        self.commit()
        rc, out = self.run_init("--yes")
        self.assertEqual((self.proj / ".gemini" / "settings.json").read_text(encoding="utf-8"), "{ not json")
        self.assertIn(".gemini/settings.json could not be read as JSON", out)

    def test_an_entry_file_the_project_has_keeps_its_text(self):
        (self.proj / "CLAUDE.md").write_bytes(b"# My project\r\n\r\nAlways use tabs.\r\n")
        self.commit()
        rc, out = self.run_init("--yes")
        self.assertEqual(rc, 0, out)
        text = (self.proj / "CLAUDE.md").read_bytes()
        self.assertTrue(text.startswith(b"# My project\r\n\r\nAlways use tabs.\r\n\r\n# Multi-Agent Collaboration Repo\r\n"))
        self.assertNotIn(b"\n", text.replace(b"\r\n", b""))  # the file keeps its own line endings
        self.assertIn(init.PROTOCOL_MARK.encode(), text)
        self.assertEqual((self.proj / "AGENTS.md").read_bytes(), text)
        self.assertEqual((self.proj / "GEMINI.md").read_bytes(), text)

    def test_entry_files_that_differ_are_reported_not_overwritten(self):
        (self.proj / "CLAUDE.md").write_text("Rules for one tool.\n", encoding="utf-8")
        (self.proj / "AGENTS.md").write_text("Other rules.\n", encoding="utf-8")
        self.commit()
        rc, out = self.run_init("--yes")
        self.assertTrue((self.proj / "CLAUDE.md").read_text(encoding="utf-8").startswith("Rules for one tool.\n\n# Multi-Agent"))
        self.assertTrue((self.proj / "AGENTS.md").read_text(encoding="utf-8").startswith("Other rules.\n\n# Multi-Agent"))
        self.assertIn("hold different text", out)  # named for the person; neither file is made a copy of the other

    def test_a_linked_worktree_gets_the_root_checkouts_codex_hook_only_with_the_flag(self):
        self.commit()
        wt = self.td / "proj.wt"
        git(self.proj, "worktree", "add", "-q", "-b", "trial", str(wt))
        rc, out = self.run_init("--yes", project=wt)
        self.assertEqual(rc, 0, out)
        self.assertTrue((wt / ".codex" / "hooks.json").is_file())
        self.assertFalse((self.proj / ".codex").exists())
        self.assertIn("--root-hooks", out)
        rc, out = self.run_init("--yes", "--root-hooks", project=wt)
        self.assertEqual(rc, 0, out)
        root = json.loads((self.proj / ".codex" / "hooks.json").read_text(encoding="utf-8"))
        command = root["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
        self.assertIn("os.path.isfile", command)  # does nothing in a checkout without the script
        self.assertEqual(list(snapshot(self.proj)), [".codex/hooks.json", "README.md"])  # nothing else in the root checkout
        rc, out = self.run_init("--yes", project=wt)
        self.assertNotIn("--root-hooks", out)

    @unittest.skipUnless(init.HAS_MEMORY, "this framework version has no shared memory")
    def test_the_persons_own_files_are_touched_only_with_the_flag(self):
        self.commit()
        (self.home / ".claude").mkdir()
        (self.home / ".claude" / "CLAUDE.md").write_text("mine\n", encoding="utf-8")
        (self.home / ".codex").mkdir()
        layer = self.home / ".ai-collab" / "memory"
        rc, out = self.run_init("--yes", user_memory=None)
        self.assertEqual(rc, 0, out)
        self.assertEqual((self.home / ".claude" / "CLAUDE.md").read_text(encoding="utf-8"), "mine\n")
        self.assertFalse(layer.exists())
        self.assertIn("not touched unless you say yes", out)
        rc, out = self.run_init("--yes", "--user-layer", user_memory=None)
        self.assertEqual(rc, 0, out)
        self.assertTrue((layer / "INDEX.md").is_file())
        text = (self.home / ".claude" / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("mine\n\n" + init.POINTER_MARK))
        self.assertIn(layer.as_posix(), text)
        self.assertTrue((self.home / ".codex" / "AGENTS.md").read_text(encoding="utf-8").startswith(init.POINTER_MARK))
        self.assertFalse((self.home / ".gemini").exists())  # a tool the person does not have gets no file
        copies = list((self.home / ".ai-collab" / "backups").glob("*/claude-CLAUDE.md"))
        self.assertEqual([c.read_text(encoding="utf-8") for c in copies], ["mine\n"])
        rc, out = self.run_init("--yes", "--user-layer", user_memory=None)
        self.assertEqual((self.home / ".claude" / "CLAUDE.md").read_text(encoding="utf-8"), text)
        self.assertEqual(len(list((self.home / ".ai-collab" / "backups").glob("*"))), 1)

    @unittest.skipUnless(init.HAS_MEMORY, "this framework version has no shared memory")
    def test_it_says_where_the_projects_memory_lives(self):
        self.commit()
        rc, out = self.run_init("--yes")
        self.assertFalse((self.proj / ".ai-collab" / "memory" / "location.json").exists())
        self.assertIn("outside the repository", out)
        self.assertIn("memory.py location repo", out)

    def test_in_a_terminal_it_asks_before_it_changes_anything(self):
        self.commit()
        (self.home / ".claude").mkdir()
        (self.home / ".claude" / "CLAUDE.md").write_text("mine\n", encoding="utf-8")
        before = snapshot(self.proj)
        rc, out = self.run_init(user_memory=None, answers=["n"])
        self.assertEqual((rc, snapshot(self.proj)), (0, before))
        self.assertIn("nothing was changed", out)
        rc, out = self.run_init(user_memory=None, answers=["y", "n"])  # the changes: yes; your own files, if asked: no
        self.assertEqual(rc, 0, out)
        self.assertTrue((self.proj / ".ai-collab" / "STATE.md").is_file())
        self.assertEqual((self.home / ".claude" / "CLAUDE.md").read_text(encoding="utf-8"), "mine\n")

    @unittest.skipUnless(init.HAS_MEMORY, "this framework version has no shared memory")
    def test_in_a_terminal_it_asks_again_for_files_outside_the_project(self):
        self.commit()
        (self.home / ".claude").mkdir()
        (self.home / ".claude" / "CLAUDE.md").write_text("mine\n", encoding="utf-8")
        self.run_init(user_memory=None, answers=["y", "n"])
        rc, out = self.run_init(user_memory=None, answers=["y"])  # nothing left in the project: only the second question
        self.assertEqual(rc, 0, out)
        self.assertIn(init.POINTER_MARK, (self.home / ".claude" / "CLAUDE.md").read_text(encoding="utf-8"))
        rc, out = self.run_init(user_memory=None, answers=[])  # all done: no question at all
        self.assertIn("nothing to change", out)

    def extension(self, name, folder, program, listed=True):
        root = self.home / ".vscode" / "extensions"
        path = root / folder / program
        path.parent.mkdir(parents=True)
        path.write_text("", encoding="utf-8")
        if listed:
            index = root / "extensions.json"
            rows = json.loads(index.read_text(encoding="utf-8")) if index.exists() else []
            rows.append({"identifier": {"id": name}, "relativeLocation": folder})
            index.write_text(json.dumps(rows), encoding="utf-8")
        return path.as_posix()

    def test_it_finds_agent_tools_inside_vs_code_extensions(self):
        self.commit()
        exe = ".exe" if os.name == "nt" else ""
        self.extension("anthropic.claude-code", "anthropic.claude-code-1", "resources/native-binary/claude" + exe, listed=False)
        claude = self.extension("anthropic.claude-code", "anthropic.claude-code-2", "resources/native-binary/claude" + exe)
        codex = self.extension("openai.chatgpt", "openai.chatgpt-1", "bin/some-platform/codex" + exe)
        which = init.shutil.which
        with mock.patch.object(init.shutil, "which", side_effect=lambda n, *a: None if n in init.AGENT_TOOLS else which(n, *a)):
            rc, out = self.run_init()
        self.assertEqual(rc, 0, out)
        self.assertIn("agent tools on PATH: none", out)
        self.assertIn(claude, out)
        self.assertIn(codex, out)
        self.assertNotIn("claude-code-1/", out)
        self.assertNotIn("no agent tool was found", out)
        self.assertRegex(out, "role presets .*: solo, standard")

    def test_a_broken_extension_list_is_ignored(self):
        self.commit()
        index = self.home / ".vscode" / "extensions" / "extensions.json"
        index.parent.mkdir(parents=True)
        for text in ("{", "[]", "{}", '[5, {"identifier": 5}, {"identifier": {"id": "openai.chatgpt"}}]'):
            with self.subTest(text=text):
                index.write_text(text, encoding="utf-8")
                rc, out = self.run_init()
                self.assertEqual(rc, 0, out)

    def test_it_says_when_git_has_no_identity(self):
        self.commit()
        config = self.td / "gitconfig"
        env = {k: "" for k in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "EMAIL")}
        env.update(GIT_CONFIG_GLOBAL=str(config), GIT_CONFIG_NOSYSTEM="1")
        config.write_text("[user]\n\tuseConfigOnly = true\n", encoding="utf-8")
        with mock.patch.dict(os.environ, env):
            for key in env:
                if not env[key]:
                    del os.environ[key]
            rc, out = self.run_init()
            self.assertEqual(rc, 0, out)
            self.assertIn("user.email", out.split("Left for you")[1])
            config.write_text("[user]\n\tname = A\n\temail = a@example.invalid\n", encoding="utf-8")
            rc, out = self.run_init()
            self.assertEqual(rc, 0, out)
            self.assertNotIn("user.email", out)

    def test_it_says_when_the_readme_is_still_the_templates(self):
        self.commit()
        rc, out = self.run_init()
        self.assertNotIn("README.md describes the template", out)
        for name in ("README.md", "README.zh-TW.md"):
            (self.proj / name).write_bytes((FRAMEWORK / name).read_bytes())
        rc, out = self.run_init()
        self.assertEqual(rc, 0, out)
        self.assertIn("README.md, README.zh-TW.md", out.split("Left for you")[1])

    def test_the_empty_job_file_has_every_section_of_its_template(self):
        folder = FRAMEWORK / ".ai-collab"
        heads = [[line for line in (folder / name).read_text(encoding="utf-8").splitlines() if line.startswith("## ")]
                 for name in ("JOB.md", "templates/JOB_TEMPLATE.md")]
        self.assertEqual(*heads)

    def test_refuses_what_is_not_a_project(self):
        rc, out = self.run_init(project=FRAMEWORK)
        self.assertEqual(rc, 1)
        self.assertIn("belongs to the project itself", out)
        plain = self.td / "plain"
        plain.mkdir()
        with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.td)}):
            rc, out = self.run_init("--yes", project=plain)
        self.assertEqual(rc, 1)
        self.assertIn("is not a git repository", out)
        self.assertEqual(list(plain.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
