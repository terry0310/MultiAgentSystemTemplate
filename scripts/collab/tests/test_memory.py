"""Unit tests for the shared memory (run: python -m unittest discover -s scripts/collab/tests -v).

All data here is synthetic and built inside temporary folders; the person's own memory is never read.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import threading

sys.dont_write_bytecode = True
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
COLLAB = HERE.parent
os.environ["COLLAB_USER_MEMORY"] = "off"  # tests must not see, or write to, the real user layer
os.environ["COLLAB_HOME"] = "off"  # nor anything else the person keeps outside repositories
os.environ["COLLAB_PROJECT_MEMORY"] = "repo"  # entries inside the temporary project, unless a test says otherwise
sys.path.insert(0, str(COLLAB))

import fwversion  # noqa: E402
import memory  # noqa: E402

FRAMEWORK = COLLAB.parents[1]


def run(root, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = memory.main(["--root", str(root), *argv])
    return rc, buf.getvalue()


def add(root, eid, **kw):
    args = {"type": "experience", "title": f"Title of {eid}", "summary": f"Summary line for {eid} that is long enough",
            "source": "TASK-001 report", "body": f"Body of {eid}."}
    args.update(kw)
    argv = ["add", "--id", eid]
    for k, v in args.items():
        if v is True:
            argv.append("--" + k.replace("_", "-"))
        elif v is not None:
            argv += ["--" + k.replace("_", "-"), v]
    return run(root, *argv)


class Project(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "proj"
        # Worker logging must not redirect the temporary project's usage records.
        inherited = os.environ.pop("COLLAB_MEMORY_LOG", None)
        if inherited is not None:
            self.addCleanup(os.environ.__setitem__, "COLLAB_MEMORY_LOG", inherited)
        (self.root / ".ai-collab" / "logs").mkdir(parents=True)
        (self.root / ".ai-collab" / "tasks").mkdir()
        self.addCleanup(self.tmp.cleanup)

    def entry(self, eid):
        return memory.read_entry(self.root / ".ai-collab" / "memory" / f"{eid}.md", "project")


class LogIsolationTests(unittest.TestCase):
    def test_project_ignores_and_restores_inherited_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp) / memory.USAGE_LOG
            for dest in ("stderr", str(parent)):
                with self.subTest(dest=dest), mock.patch.dict(os.environ, COLLAB_MEMORY_LOG=dest):
                    case = Project()
                    try:
                        case.setUp()
                        run(case.root, "recall", "fixture")
                        self.assertTrue((case.root / ".ai-collab/logs" / memory.USAGE_LOG).is_file())
                    finally:
                        case.doCleanups()
                    self.assertEqual(os.environ["COLLAB_MEMORY_LOG"], dest)
                    self.assertFalse(parent.exists())


class IntegrityTests(Project):
    def setUp(self):
        super().setUp()
        self.user = self.root.parent / "user"
        env = mock.patch.dict(os.environ, COLLAB_USER_MEMORY=str(self.user))
        env.start()
        self.addCleanup(env.stop)

    def test_update_checks(self):
        add(self.root, "first", layer="user", source="human")
        self.assertEqual(run(self.root, "update", "first", "--type", "project")[0], 1)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(run(self.root, "update", "first", "--roles", "typo")[0], 0)
        self.assertIn("unknown role", err.getvalue())
        add(self.root, "second", title="Another title", summary="Different")
        self.assertEqual(run(self.root, "update", "second", "--title", "Title of first")[0], 1)

    def test_collision(self):
        add(self.root, "shared")
        add(self.root, "shared", layer="user", source="human", allow_similar=True, body="personal")
        self.assertEqual(run(self.root, "archive", "shared", "--reason", "expired")[0], 1)
        self.assertIn("personal", run(self.root, "show", "shared", "--layer", "user")[1])
        self.assertEqual(run(self.root, "update", "shared", "--layer", "user", "--tags", "docs")[0], 0)
        self.assertEqual(self.entry("shared")["tags"], [])
        self.assertEqual(memory.read_entry(self.user / "shared.md", "user")["tags"], ["docs"])
        self.assertEqual(run(self.root, "archive", "shared", "--layer", "project", "--reason", "expired")[0], 0)
        self.assertIn("personal", run(self.root, "show", "shared")[1])

    def test_user_index_lock_covers_scan_and_replace(self):
        self.user.mkdir()
        lock = self.user / "INDEX.md.lock"
        replace = memory.write_replace

        def scan(folder, layer):
            self.assertTrue(lock.exists())
            return []

        def write(path, data):
            self.assertTrue(lock.exists())
            replace(path, data)

        with mock.patch.object(memory, "dir_entries", scan), mock.patch.object(memory, "write_replace", write):
            memory.write_user_index()
        self.assertFalse(lock.exists())

    def test_concurrent_user_adds(self):
        ids = [f"user-{i}" for i in range(5)]
        writers = [subprocess.Popen([sys.executable, memory.__file__, "--root", str(self.root), "add",
                                    "--id", eid, "--layer", "user", "--type", "experience", "--title", eid,
                                    "--summary", eid, "--source", "human", "--body", eid, "--allow-similar"],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE) for eid in ids]
        results = [proc.communicate() for proc in writers]
        self.assertTrue(all(p.returncode == 0 for p in writers), results)
        index = (self.user / "INDEX.md").read_text(encoding="utf8")
        for eid in ids:
            self.assertEqual(index.count(f"({eid}.md)"), 1)

    def test_duplicate_privacy(self):
        add(self.root, "private-id", layer="user", source="human", title="Same title")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            rc, out = add(self.root, "published", title="Same title")
            self.assertEqual(rc, 1)
            add(self.root, "published", title="Same title", allow_similar=True)
            out += run(self.root, "lint")[1]
        self.assertNotIn("private-id", out + err.getvalue())

    def test_multiline_metadata_cannot_preserve_validation(self):
        add(self.root, "check", status="validated", source="human", evidence="old", enforced_by="asset",
            triggers="ask", enforcement="required")
        original = self.entry("check")
        for flag, value in (("--evidence", "old\nnew detail"), ("--source", "human\rnew"),
                            ("--enforced-by", "asset\r\nextra"), ("--tags", "docs\nevidence: injected")):
            with self.subTest(flag=flag):
                rc, out = run(self.root, "update", "check", "--body", "changed", flag, value)
                self.assertEqual(rc, 1, out)
                self.assertEqual(self.entry("check"), original)

    def test_user_index_after_rollback(self):
        for eid in ("first", "second"):
            add(self.root, eid, layer="user", source="human", allow_similar=True)
        original = memory.write_replace

        def fail_second(path, data):
            if path.name == "second.md":
                memory.write_user_index()
                raise OSError("second write failed")
            original(path, data)

        with mock.patch.object(memory, "write_replace", fail_second):
            self.assertEqual(run(self.root, "supersede", "first", "--by", "second")[0], 1)
        self.assertIn("(first.md)", (self.user / "INDEX.md").read_text(encoding="utf8"))
        self.assertNotIn("out of date", run(self.root, "lint")[1])

    def test_supersede_failure(self):
        add(self.root, "first")
        add(self.root, "second", allow_similar=True)
        original = memory.write_replace
        calls = []

        def fail_second(path, data):
            calls.append(path)
            if len(calls) == 2:
                raise OSError("second write failed")
            original(path, data)

        with mock.patch.object(memory, "write_replace", fail_second):
            self.assertEqual(run(self.root, "supersede", "first", "--by", "second")[0], 1)
        self.assertTrue(memory.active(self.entry("first")))
        self.assertEqual(self.entry("second")["supersedes"], [])

    def test_supersede_cycles(self):
        add(self.root, "first")
        add(self.root, "second", allow_similar=True)
        self.assertEqual(run(self.root, "supersede", "first", "--by", "first")[0], 1)
        self.assertEqual(run(self.root, "supersede", "first", "--by", "second")[0], 0)
        self.assertEqual(run(self.root, "verify", "first", "--evidence", "new")[0], 1)
        self.assertEqual(run(self.root, "supersede", "second", "--by", "first")[0], 1)

    def test_validation_tracks_changes(self):
        add(self.root, "check", status="validated", evidence="old", triggers="ask", enforcement="required")
        self.assertEqual(run(self.root, "update", "check", "--tags", "docs")[0], 0)
        self.assertEqual(self.entry("check")["status"], "validated")
        self.assertEqual(run(self.root, "update", "check", "--body", "changed")[0], 0)
        e = self.entry("check")
        self.assertEqual((e["status"], e["verified"], e["evidence"], e["enforcement"]), ("unverified", "", "", "hint"))
        self.assertNotIn("required EXECUTOR", run(self.root, "recall", "--trigger", "ask")[1])
        self.assertEqual(run(self.root, "update", "check", "--body", "confirmed", "--evidence", "new",
                             "--status", "validated", "--enforcement", "required")[0], 0)
        self.assertEqual(self.entry("check")["status"], "validated")


class AssignmentTests(Project):
    def rule(self, eid="real-db", **kw):
        fields = dict(status="validated", source="human 2026-01-01", roles="EXECUTOR,VERIFIER",
                      triggers="persist-reopen", enforcement="required", allow_similar=True)
        fields.update(kw)
        self.assertEqual(add(self.root, eid, **fields)[0], 0)
        return self.entry(eid)

    def test_task_triggers_survive_focused_lookup(self):
        self.rule()
        add(self.root, "hint", tags="sqlite", allow_similar=True)
        add(self.root, "target", title="Inspect transactions", roles="EXECUTOR", allow_similar=True)
        task = self.root / ".ai-collab/tasks/TASK-020.md"
        task.write_text("## Memory Triggers\n- persist-reopen: AC2\n## Memory Tags\n- sqlite\n")
        args = ["recall", "--task", task.stem]
        first = run(self.root, *args)[1]
        self.assertIn("required EXECUTOR", first)
        self.assertIn("Classify roles manually: hint", first)
        self.assertNotIn("target", first)
        self.assertNotIn("Body of", first)
        focused = run(self.root, *args, "transactions")[1]
        self.assertIn("- target ", focused)
        self.assertIn("- real-db ", focused)
        review = run(self.root, *args, "transactions", "--role", "REVIEWER")[1]
        self.assertNotIn("target", review)
        self.assertNotIn("real-db", review)

    def test_trigger_union_preserves_mandatory_rules_outside_filters(self):
        self.rule(tags="conflicts-check")
        self.rule("check", triggers="write-test")
        self.rule("deploy", triggers="publish", roles="REVIEWER")
        self.rule("unscoped", roles="")
        self.rule("other", roles="", triggers="unrelated")
        task = self.root / ".ai-collab/tasks/TASK-020.md"
        task.write_text("## Memory Triggers\n- persist-reopen: AC2\n")
        merged = run(self.root, "recall", "--task", task.stem, "--role", "executor",
                     "--trigger", "write-test", "--trigger", "publish", "--trigger", "write-test",
                     "--type", "user", "--layer", "user", "--limit", "0")[1]
        self.assertEqual(merged.count("- real-db "), 1)
        self.assertIn("- check ", merged)
        self.assertIn("CONFLICT:", merged)
        self.assertNotIn("deploy", merged)
        self.assertIn("Classify roles manually: unscoped", merged)
        self.assertNotIn("other", merged)

    def test_task_tags_boost_only_and_no_implicit_triggers(self):
        self.rule(tags="sqlite")
        for name in ("bugfix", "tests", "omit"):
            add(self.root, name, tags=name, allow_similar=True)
        task = self.root / ".ai-collab/tasks/TASK-020.md"
        task.write_text("## Objective\npersist-reopen\n## Memory Triggers\n- None\n"
                        "<!--\n- persist-reopen\n-->\n~~~\n- persist-reopen\n~~~\n"
                        "## Memory Tags\n- BUGFIX\n- persist-reopen\n- sqlite\n")
        out = run(self.root, "recall", "--task", task.stem, "--tags", "tests")[1]
        self.assertIn("tag bugfix", out)
        self.assertIn("tag tests", out)
        self.assertNotIn("real-db", out)
        self.assertNotIn("omit", out)

    def test_task_punctuation_and_annotated_paths_match_enforcement(self):
        import contract_check as cc
        from types import SimpleNamespace

        self.rule(triggers="ci/deploy", paths="src/*.py")
        add(self.root, "runtime", tags="C#,.NET", allow_similar=True)
        task = self.root / ".ai-collab/tasks/TASK-020.md"
        task.write_text("## Allowed Files\n- src/main.py (edit only)\n"
                        "## Memory Triggers\n- ci/deploy: AC2\n## Memory Tags\n- C#\n- .NET\n")
        args = SimpleNamespace(task=task.stem, memory="EXECUTOR", reads=False)
        diff = cc.check_memory(self.root, task, args)
        self.assertEqual(diff["unassigned"], ["real-db"])
        self.assertTrue(diff["would_block"])
        for words in ([], ["runtime"]):
            out = run(self.root, "recall", "--task", task.stem, *words)[1]
            self.assertIn("required EXECUTOR", out)
            self.assertIn("trigger ci/deploy", out)
            self.assertIn("tag C#", out)
            self.assertIn("tag .NET", out)

    def test_standalone_task_recall_without_contract_checker(self):
        self.rule(triggers="ci/deploy", paths="src/main.py")
        task = self.root / ".ai-collab/tasks/TASK-020.md"
        task.write_text("## Allowed Files\n- src/main.py (edit only)\n## Memory Triggers\n- ci/deploy: AC2\n")
        for script in ("memory.py", "_collab.py"):
            shutil.copy(COLLAB / script, self.root)
        result = subprocess.run([sys.executable, "-B", "memory.py", "--root", ".", "recall", "--task", task.stem],
                                cwd=self.root, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("required EXECUTOR", result.stdout)

    def test_synthetic_109_110(self):
        rule = self.rule(tags="schema")
        for task, work, triggers in [("109", "Calculate ranges", []),
                                     ("110", "Persist and reopen", ["--trigger", "persist-reopen"])]:
            path = self.root / ".ai-collab/tasks" / f"TASK-{task}.md"
            path.write_text(f"## Objective\n{work}\n## Forbidden Files\nDo not touch schema\n")
            output = run(self.root, "recall", "--task", path.stem, *triggers)[1]
            self.assertEqual("real-db" in output, task == "110")
        self.assertIn(rule["sha"], output)
        self.assertNotIn("real-db", run(self.root, "recall", "--trigger", "persist-reopen",
                                        "--role", "REVIEWER", "schema")[1])
        for role in ("EXECUTOR", "VERIFIER"):
            self.assertIn("real-db", run(self.root, "recall", "--trigger", "persist-reopen",
                                         "--role", role)[1])
            self.assertEqual(run(self.root, "show", "real-db")[0], 0)


    def test_exclusions_conflict_and_classification(self):
        e = self.rule(tags="conflicts-other")
        entries = [e, self.rule("other"), self.rule("old", roles="")]
        for status in ("obsolete", "unverified", "superseded"):
            entries.append(dict(e, status=status, id=status))
        entries.append(dict(e, id="advice", enforcement=""))
        plan = memory.rule_plan(entries, ["persist-reopen"], ["EXECUTOR"])
        self.assertEqual(set(plan["required"]), {"real-db", "other"})
        self.assertEqual(plan["classify"], ["old"])
        self.assertEqual(plan["conflicts"], [["other", "real-db"]])
        self.assertIn("required needs validated", memory.check_entry(dict(e, status="unverified")))

    def test_required_outside_limit_and_deduplicated(self):
        for n in range(10):
            self.rule(f"rule-{n}", tags="schema")
        output = run(self.root, "recall", "schema", "--trigger", "persist-reopen")[1]
        for n in range(10):
            self.assertEqual(sum(line.startswith(f"- rule-{n} ") for line in output.splitlines()), 1)


    def test_synthetic_110_cli_dispatch(self):
        import contract_check
        task = self.root / ".ai-collab/tasks/TASK-110.md"
        task.write_text("## Memory Triggers\n- persist-reopen: AC2\n## Relevant Memory\n- Verifier: real-db\n")
        self.rule()
        with mock.patch.object(contract_check.C, "repo_root", return_value=self.root), \
                mock.patch.dict(os.environ, COLLAB_JOB="job", COLLAB_ROLE="VERIFIER", COLLAB_ROUND="1",
                                COLLAB_RUN="verify", COLLAB_TASK="TASK-110",
                                COLLAB_CONTRACT=hashlib.sha256(task.read_bytes()).hexdigest().upper(),
                                COLLAB_MEMORY_LOG=str(self.root / ".ai-collab/logs/memory-usage.ndjson")), \
                contextlib.redirect_stdout(io.StringIO()):
            args = ["TASK-110", "--memory", "VERIFIER", "--reads"]
            run(self.root, "recall", "--task", "TASK-110", "--trigger", "persist-reopen")
            self.assertEqual(contract_check.main(args), 0)
            self.assertEqual(contract_check.main(args + ["--enforce"]), 1)
            run(self.root, "dispatch", "real-db")
            self.assertEqual(run(self.root, "show", "real-db")[0], 0)
            self.assertEqual(contract_check.main(args + ["--enforce"]), 0)


    def test_round3_scope_in_recall_and_contract(self):
        import contract_check as cc
        from types import SimpleNamespace

        self.rule(paths="src/*.py")
        task = self.root / ".ai-collab/tasks/TASK-110.md"
        args = SimpleNamespace(task=task.stem, memory="EXECUTOR", reads=False)
        for path, expected in [("src/**", "required"), ("src/*", "required"),
                               ("src/**/*.py", "required"), ("src/module.py", "required"),
                               ("src/*.md", "excluded"), ("src/readme.md", "excluded"),
                               ("src/z*", "review")]:
            with self.subTest(path=path):
                task.write_text(f"## Allowed Files\n- {path}\n## Memory Triggers\n- persist-reopen: AC2\n")
                out = run(self.root, "recall", "--task", task.stem, "--trigger", "persist-reopen")[1]
                diff = cc.check_memory(self.root, task, args)
                self.assertEqual("required EXECUTOR" in out, expected == "required")
                self.assertEqual("real-db" in diff["required"], expected == "required")
                self.assertEqual(diff["reasons"], ["required_not_listed"] if expected == "required" else [])
                self.assertEqual(diff["would_block"], expected == "required")
                self.assertEqual("Review scope manually: real-db" in out, expected == "review")
                self.assertEqual("real-db" in diff["scope_review"], expected == "review")
                if expected == "review":
                    self.assertNotIn("No entry is specific", out)

    def test_round2_scope(self):
        rule = self.rule(paths="src/*.py")
        for path in ["src/readme.md", "src/*.md", "src/sub/file.py"]:
            self.assertFalse(memory.rule_plan([rule], rule["triggers"], rule["roles"], [path])["required"])
        for path in ["src/module.py", "src/*.py"]:
            self.assertIn("real-db", memory.rule_plan([rule], rule["triggers"], rule["roles"], [path])["required"])
        self.assertTrue(memory.path_hit("src/readme.md", "src/*.py"))


    def test_round2_unavailable_user(self):
        import contract_check as cc
        from types import SimpleNamespace

        task = self.root / ".ai-collab/tasks/TASK-112.md"
        task.write_text("## Memory Triggers\n- persist-reopen: AC2\n## Relevant Memory\n- None\n")
        args = SimpleNamespace(task=task.stem, memory="EXECUTOR", reads=False)
        self.rule()
        run(self.root, "recall", "--task", task.stem)
        with mock.patch.object(memory, "user_dir", side_effect=PermissionError):
            result = cc.check_memory(self.root, task, args)
            self.assertTrue(result["would_block"])
            self.assertEqual(result["unassigned"], ["real-db"])
            self.assertEqual(result["sources"]["user"], "permission")
            self.assertEqual(result["coverage"], "partial")
            args.memory = "REVIEWER"  # nothing required is known, but an unread layer could hold such a rule
            self.assertEqual(cc.check_memory(self.root, task, args)["reasons"], ["source_unavailable"])
        # A user layer nobody set up is no gap; one that is named and missing is.
        with mock.patch.dict(os.environ, COLLAB_HOME=str(self.root / "home")):
            del os.environ["COLLAB_USER_MEMORY"]
            result = cc.check_memory(self.root, task, args)
            self.assertEqual((result["sources"]["user"], result["reasons"]), ("missing", []))
            os.environ["COLLAB_USER_MEMORY"] = str(self.root / "typo")
            self.assertEqual(cc.check_memory(self.root, task, args)["reasons"], ["source_unavailable"])

    def test_task_recall_records_job_and_contract(self):
        import contract_check as cc

        tasks, log = self.root / ".ai-collab/tasks", self.root / ".ai-collab/logs/memory-usage.ndjson"
        task = tasks / "TASK-120.md"
        task.write_text("## Objective\n\nWork.\n")
        (tasks / "TASK-120-notes.md").write_text("not the contract\n")
        state = self.root / ".ai-collab/STATE.md"
        want = hashlib.sha256(task.read_bytes()).hexdigest().upper()
        for text, job in [("# STATE\n\n## Current Job\n\nJOB-7 - title\n\n## Current Phase\n\nX\n", "JOB-7"),
                          ("## Current Job\n\nNO ACTIVE JOB\n", ""), ("## Current Job\n\n## Next\n\nJOB-8\n", "")]:
            state.write_text(text, encoding="utf-8")
            run(self.root, "recall", "--task", "TASK-120")
            row = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual((row["job"], row["task"], row["contract"]), (job, "TASK-120", want))
        with mock.patch.dict(os.environ, COLLAB_JOB="mine", COLLAB_CONTRACT="ABC"):
            run(self.root, "recall", "--task", "TASK-120")
        row = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((row["job"], row["contract"]), ("mine", want))  # the text that was read, not a value left in the shell
        run(self.root, "recall", "words")
        self.assertEqual(json.loads(log.read_text(encoding="utf-8").splitlines()[-1])["contract"], "")

    def test_round2_matrix(self):
        import contract_check as cc
        from types import SimpleNamespace

        db = self.rule()
        self.rule("ask-first", roles="ORCHESTRATOR")
        folder = self.root / "user"
        folder.mkdir()
        shadow = folder / "real-db.md"
        shadow.write_text(memory.render_entry(dict(db, enforcement="hint", body="different")))
        self.assertNotEqual(db["sha"], memory.read_entry(shadow, "user")["sha"])
        passed = 0
        with mock.patch.dict(os.environ, COLLAB_JOB="job", COLLAB_ROUND="1", COLLAB_USER_MEMORY=str(folder),
                             COLLAB_MEMORY_LOG=str(self.root / ".ai-collab/logs/memory-usage.ndjson")):
            for number in ("109", "110", "112", "119"):
                task = self.root / f".ai-collab/tasks/TASK-{number}.md"
                applies = number != "109"
                for role in ("EXECUTOR", "VERIFIER"):
                    task.write_text("## Forbidden Files\n- schema\n## Memory Triggers\n" +
                                    ("- persist-reopen: AC2\n" if applies else "- None\n"))
                    args = SimpleNamespace(task=task.stem, memory=role, reads=False)
                    if number in ("112", "119"):
                        self.assertEqual(cc.check_memory(self.root, task, args)["unassigned"], ["real-db"])
                    if applies:
                        task.write_text("## Memory Triggers\n- persist-reopen: AC2\n## Relevant Memory\n"
                                        "- Executor: real-db\n- Verifier: real-db\n")
                    os.environ.update(COLLAB_ROLE=role, COLLAB_TASK=task.stem, COLLAB_RUN=number + role,
                                      COLLAB_CONTRACT=hashlib.sha256(task.read_bytes()).hexdigest().upper())
                    triggers = ["--trigger", "persist-reopen"] if applies else []
                    out = run(self.root, "recall", "--task", task.stem, *triggers)[1]
                    self.assertEqual(out.count("- real-db "), int(applies))
                    self.assertNotIn("ask-first", out)
                    check = cc.check_memory(self.root, task, args)
                    self.assertEqual(check["ids"], ["real-db"] if applies else [])
                    self.assertEqual(list(check["required"]), check["ids"])
                    if applies:
                        self.assertEqual(check["required"]["real-db"]["version"], db["sha"])
                        run(self.root, "dispatch", *check["ids"])
                        args.reads = True
                        self.assertTrue(cc.check_memory(self.root, task, args)["would_block"])
                        self.assertIn(db["sha"], run(self.root, "show", *check["ids"])[1])
                        self.assertFalse(cc.check_memory(self.root, task, args)["would_block"])
                        passed += 1
        self.assertEqual(passed, 6)


class ArchiveTests(Project):
    """Entries moved to `archive/` next to the active ones: history, found by ID, never advice."""

    def setUp(self):
        super().setUp()
        self.folder = self.root / ".ai-collab/memory"
        for eid, words in (("new-way", "Compile with the ninja generator"), ("old-way", "Launch the legacy batch script"),
                           ("gone-tip", "Restart the print spooler service")):
            self.assertEqual(add(self.root, eid, title=words, summary=words + " every single time", body=words + ".",
                                 tags="build")[0], 0)
        self.assertEqual(run(self.root, "supersede", "old-way", "--by", "new-way")[0], 0)
        self.assertEqual(run(self.root, "archive", "gone-tip", "--reason", "printer removed")[0], 0)
        for eid in ("old-way", "gone-tip"):
            self.move(eid)

    def move(self, eid, folder=None):
        folder = folder or self.folder
        (folder / "archive").mkdir(exist_ok=True)
        (folder / f"{eid}.md").replace(folder / "archive" / f"{eid}.md")

    def test_lookups_leave_archived_entries_out(self):
        for args in (["recall", "build", "legacy", "spooler"], ["recall", "--tags", "build"], ["index"], ["list"],
                     ["search", "legacy"], ["search", "spooler"]):
            with self.subTest(args=args):
                out = run(self.root, *args)[1]
                self.assertNotIn("old-way", out)
                self.assertNotIn("gone-tip", out)
        self.assertIn("new-way", run(self.root, "recall", "build")[1])
        for args in (["index", "--all"], ["search", "way", "--all"]):
            self.assertIn("old-way", run(self.root, *args)[1])
        self.assertRegex(run(self.root, "index", "--all")[1], r"gone-tip \[[^]]*ARCHIVED")
        out = run(self.root, "search", "way", "--all")[1]
        self.assertIn("### old-way Launch the legacy batch script (ARCHIVED: superseded; use new-way instead)\n", out)
        self.assertIn("### new-way Compile with the ninja generator\n", out)

    def test_show_gives_the_text_the_state_and_the_replacement(self):
        rc, out = run(self.root, "show", "old-way")
        self.assertEqual(rc, 0)
        self.assertIn("archive/old-way.md", out)
        self.assertIn("Launch the legacy batch script.", out)
        self.assertLess(out.index("ARCHIVED: old-way is superseded; use new-way instead"), out.index("Launch the legacy batch"))
        self.assertIn("ARCHIVED: gone-tip is obsolete", run(self.root, "show", "gone-tip")[1])

    def test_old_lesson_id_opens_the_archived_entry(self):
        p = self.folder / "archive/old-way.md"
        p.write_text(p.read_text(encoding="utf-8").replace("status: superseded", "status: superseded\nsupersedes: M-008"), encoding="utf-8")
        self.assertIn("### old-way", run(self.root, "show", "M-008")[1])

    def test_archived_entries_cannot_be_changed_or_shadowed(self):
        path = self.folder / "archive/old-way.md"
        before = path.read_bytes()
        for args in (["update", "old-way", "--title", "Changed"], ["verify", "old-way", "--evidence", "x"],
                     ["archive", "old-way", "--reason", "again"], ["supersede", "old-way", "--by", "new-way"],
                     ["supersede", "new-way", "--by", "gone-tip"]):
            with self.subTest(args=args):
                rc, out = run(self.root, *args)
                self.assertEqual(rc, 1)
                self.assertIn("archived", out)
        rc, out = add(self.root, "old-way", title="Another topic", summary="Something else entirely")
        self.assertEqual(rc, 1)
        self.assertIn("archived", out)
        self.assertFalse((self.folder / "old-way.md").exists())
        self.assertEqual(path.read_bytes(), before)

    def test_lint(self):
        rc, out = run(self.root, "lint")
        self.assertEqual(rc, 0, out)
        path = self.folder / "archive/gone-tip.md"
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("status: obsolete", "status: unverified"), encoding="utf-8")
        rc, out = run(self.root, "lint")
        self.assertEqual(rc, 1)
        self.assertIn("gone-tip (project): is in archive/ but its status is unverified", out)
        self.assertNotIn("gone-tip", run(self.root, "recall", "spooler")[1])  # the folder decides, not the status
        path.write_text(text, encoding="utf-8")
        (self.folder / "gone-tip.md").write_text(text, encoding="utf-8")
        rc, out = run(self.root, "lint")
        self.assertEqual(rc, 1)
        self.assertIn("gone-tip (project): 2 files have this id", out)

    def test_required_rule_in_the_archive_binds_nobody(self):
        import contract_check as cc
        from types import SimpleNamespace

        add(self.root, "disk-check", title="Look at free space", summary="Look at the free space before upgrading", status="validated",
            source="human", roles="EXECUTOR", triggers="upgrade", enforcement="required")
        task = self.root / ".ai-collab/tasks/TASK-130.md"
        args = SimpleNamespace(task=task.stem, memory="EXECUTOR", reads=False)
        head = "## Memory Triggers\n- upgrade: AC1\n## Relevant Memory\n- Executor: "
        task.write_text(head + "None\n")
        run(self.root, "recall", "--task", task.stem)
        self.assertEqual(cc.check_memory(self.root, task, args)["reasons"], ["required_not_listed"])
        self.move("disk-check")  # still marked validated
        self.assertEqual(cc.check_memory(self.root, task, args)["reasons"], [])
        task.write_text(head + "disk-check, old-way, new-way\n")
        self.assertNotIn("disk-check", run(self.root, "recall", "--task", task.stem)[1])
        diff = cc.check_memory(self.root, task, args)
        self.assertEqual((diff["reasons"], diff["unavailable"]), (["listed_not_active"], ["disk-check", "old-way"]))

    def test_user_layer_and_sources(self):
        user = self.root.parent / "user"
        with mock.patch.dict(os.environ, COLLAB_USER_MEMORY=str(user)):
            add(self.root, "my-habit", layer="user", type="user", title="Answer briefly", summary="Keep every answer short", source="human")
            run(self.root, "archive", "my-habit", "--reason", "changed")
            self.move("my-habit", user)
            self.assertEqual(memory.sources(self.root)["user"], "empty")  # nothing here can be recalled
            self.assertIn("ARCHIVED: my-habit", run(self.root, "show", "my-habit")[1])
            self.assertEqual(run(self.root, "index", "--write-user-index")[0], 0)
            self.assertNotIn("my-habit", (user / "INDEX.md").read_text(encoding="utf-8"))
            rc, out = run(self.root, "lint")
            self.assertEqual(rc, 0, out)

    def test_entry_files_left_behind_are_counted_with_the_archive(self):
        with mock.patch.dict(os.environ, COLLAB_PROJECT_MEMORY=str(self.root.parent / "elsewhere")):
            self.assertIn("3 entry file(s)", run(self.root, "lint")[1])


class SourceTests(Project):
    def test_reentry_and_legacy_instructions(self):
        for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", ".ai-collab/ORCHESTRATOR_PROMPT.md",
                     ".ai-collab/RUNBOOK.md"):
            text = (FRAMEWORK / name).read_text(encoding="utf-8").lower()
            for token in ("startup", "resume", "compaction", "background", "example", "outcome",
                          "benefit", "cost", "follow-up", "--help", "search", "list", "lint", "index.md"):
                self.assertTrue(token in text, name + " missing " + token)

    def test_source_diagnostics(self):
        with mock.patch.object(memory, "dir_entries", side_effect=PermissionError):
            self.assertIn("permission", run(self.root, "sources")[1])
        for shallow, expected in [("true", "shallow"), ("false", "missing-id"), ("", "uninitialized")]:
            with mock.patch.object(memory.C, "git", return_value=shallow):
                self.assertEqual(memory.git_problem(self.root), expected)


class AddTests(Project):
    def test_missing_tags_and_unknown_role_warn_but_write(self):
        with contextlib.redirect_stderr(io.StringIO()) as warnings:
            rc, out = add(self.root, "role-check", roles="executor,WRITER")
        self.assertEqual(rc, 0, out)
        self.assertIn("tags", warnings.getvalue())
        self.assertIn("unknown role 'WRITER'", warnings.getvalue())
        self.assertEqual(self.entry("role-check")["roles"], ["executor", "WRITER"])

    def test_known_roles_and_exact_tags_are_quiet(self):
        roles = "human_owner,Orchestrator,executor,REVIEWER,verifier,scribe"
        with contextlib.redirect_stderr(io.StringIO()) as warnings:
            self.assertEqual(add(self.root, "custom-tool", tags="Build,MyTool", roles=roles)[0], 0)
            self.assertEqual(add(self.root, "shared-hint", tags="MYTOOL")[0], 0)
        self.assertEqual(warnings.getvalue(), "")

    def test_unicode_tag_comparison_matches_index_and_preserves_spelling(self):
        original = "Hauptstra\u00dfe"
        with contextlib.redirect_stderr(io.StringIO()) as warnings:
            self.assertEqual(add(self.root, "custom-tool", tags=original)[0], 0)
            self.assertEqual(add(self.root, "shared-hint", tags="HAUPTSTRASSE")[0], 0)
        self.assertEqual(warnings.getvalue(), "")
        self.assertEqual(self.entry("custom-tool")["tags"], [original])
        self.assertEqual(self.entry("shared-hint")["tags"], ["HAUPTSTRASSE"])
        rc, out = run(self.root, "index", "--tags", "hauptstrasse")
        self.assertEqual(rc, 0, out)
        self.assertIn("custom-tool", out)
        self.assertIn("shared-hint", out)
        with contextlib.redirect_stderr(io.StringIO()) as warnings:
            self.assertEqual(add(self.root, "typo", tags="Hauptstrase", allow_similar=True)[0], 0)
        self.assertIn(original, warnings.getvalue())

    def test_tag_suggestions_use_common_framework_and_same_layer_only(self):
        lessons = self.root / ".ai-collab/improve/LESSONS.md"
        lessons.parent.mkdir()
        lessons.write_text("### F-001 Example\n- Tags: sandbox\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"COLLAB_USER_MEMORY": str(self.root.parent / "user")}):
            self.assertEqual(add(self.root, "personal-hint", layer="user", tags="privateword")[0], 0)
            self.assertEqual(add(self.root, "local-tool", allow_similar=True, tags="widget")[0], 0)
            tags = "bugifx,sandbx,WIDGT,privatewrd"
            with contextlib.redirect_stderr(io.StringIO()) as warnings:
                rc, out = add(self.root, "spelling", tags=tags, allow_similar=True)
            self.assertEqual(rc, 0, out)
            for suggestion in ("bugfix", "sandbox", "widget"):
                self.assertIn(suggestion, warnings.getvalue())
            self.assertNotIn("privateword", warnings.getvalue())
            self.assertEqual(self.entry("spelling")["tags"], tags.split(","))
            with contextlib.redirect_stderr(io.StringIO()) as warnings:
                rc, out = add(self.root, "personal-note", layer="user", tags="widgte", allow_similar=True)
            self.assertEqual(rc, 0, out)
            self.assertEqual(warnings.getvalue(), "")

    def test_add_writes_one_file_per_entry_and_starts_unverified(self):
        rc, out = add(self.root, "build-drive-case", tags="build, windows", paths="core/client/**")
        self.assertEqual(rc, 0, out)
        e = self.entry("build-drive-case")
        self.assertEqual((e["status"], e["tags"], e["paths"]), ("unverified", ["build", "windows"], ["core/client/**"]))
        self.assertEqual(e["created"], memory.today())

    def test_same_id_and_near_duplicate_are_refused(self):
        self.assertEqual(add(self.root, "first-entry", title="Tests need a real database file")[0], 0)
        rc, out = add(self.root, "first-entry", title="Something else entirely", summary="A different summary line, long enough")
        self.assertEqual(rc, 1)
        self.assertIn("already exists", out)
        rc, out = add(self.root, "second-entry", title="Tests need a real database file!", summary="Another summary line, long enough")
        self.assertEqual(rc, 1)
        self.assertIn("near-duplicate titles with first-entry", out)
        self.assertEqual(add(self.root, "second-entry", title="Tests need a real database file!",
                             summary="Another summary line, long enough", allow_similar=True)[0], 0)

    def test_decisions_and_job_state_are_not_memory(self):
        rc, out = add(self.root, "some-decision", type="decision")
        self.assertEqual(rc, 1)
        self.assertIn("DECISIONS.md", out)
        rc, out = add(self.root, "some-state", type="working")
        self.assertEqual(rc, 1)
        self.assertIn("STATE.md", out)

    def test_secret_is_refused(self):
        rc, out = add(self.root, "guest-login", body="The guest login is password = hunter2hunter2")
        self.assertEqual(rc, 1)
        self.assertIn("secret", out)
        self.assertFalse((self.root / ".ai-collab" / "memory" / "guest-login.md").exists())
        self.assertEqual(add(self.root, "guest-login", body="The guest password lives in the env var VM_GUEST_PASS.")[0], 0)

    def test_inference_cannot_become_a_validated_preference_or_rule(self):
        rc, out = add(self.root, "likes-tables", type="user", status="validated", source="session transcript")
        self.assertEqual(rc, 1)
        self.assertIn("human", out)
        rc, out = add(self.root, "a-lesson", status="validated")
        self.assertEqual(rc, 1)
        self.assertIn("validated needs evidence", out)
        self.assertEqual(add(self.root, "likes-tables", type="user", status="validated", source="human 2026-01-31: 'use tables'")[0], 0)
        self.assertEqual(add(self.root, "a-lesson", status="validated", evidence="verification/TASK-001-R1-VERIFY.md",
                             title="Rerun the flaky suite once", summary="A second run tells a flake from a real failure")[0], 0)


class RecallTests(Project):
    def setUp(self):
        super().setUp()
        add(self.root, "vm-screen-off", type="environment", tags="vm, 截圖", paths="scripts/vm/**",
            title="Screenshots fail when the host screen is off", summary="Run real-input checks in the guest VM, not on the host")
        add(self.root, "db-real-file-tests", type="workflow", tags="sqlite, 資料庫", paths="core/client/lib/data/**",
            roles="EXECUTOR, REVIEWER", status="validated", source="human 2026-01-02: 'always'",
            title="Database tasks need tests on a real file", summary="Write, read back, reopen, stable ids, write failure")
        add(self.root, "ui-tokens", type="project", tags="ui, tokens", paths="core/client/lib/ui/**",
            title="Sizes come from shared constants", summary="No hard-coded numbers in UI code")

    def test_index_filters_roles_and_all_exact_tags(self):
        add(self.root, "both", type="workflow", tags="BugFix,sqlite", allow_similar=True)
        add(self.root, "partial", type="workflow", tags="bugfix,sqlite3", allow_similar=True)
        out = run(self.root, "index", "--role", "executor", "--layer", "project",
                  "--type", "workflow", "--tags", "SQLITE")[1]
        self.assertIn("EXECUTOR,REVIEWER", out)
        self.assertIn("both", out)
        self.assertNotIn("partial", out)
        self.assertNotIn("db-real-file-tests", run(self.root, "index", "--role", "verifier")[1])
        out = run(self.root, "index", "--tags", "bugfix", "sqlite")[1]
        self.assertIn("both", out)
        self.assertIn("[1 of 5 entries]", out)

    def test_recall_by_tag_path_and_word(self):
        rc, out = run(self.root, "recall", "--tags", "vm")
        self.assertIn("vm-screen-off", out)
        self.assertNotIn("ui-tokens", out)
        rc, out = run(self.root, "recall", "--paths", "core/client/lib/ui/widgets/card.dart")
        self.assertIn("ui-tokens", out)
        self.assertNotIn("db-real-file-tests", out)
        rc, out = run(self.root, "recall", "screenshots")
        self.assertIn("vm-screen-off", out)
        self.assertIn("memory recall: 1 of 3", out)

    def test_recall_from_a_task_file_ignores_the_boilerplate(self):
        task = self.root / ".ai-collab" / "tasks" / "TASK-007.md"
        task.write_text("# TASK-007: 修正資料庫版本升級\n\n## Objective\n\n升級使用者資料庫 schema。\n\n"
                        "## Allowed Files\n\n- `core/client/lib/data/migrations.dart`\n\n"
                        "## Requirements\n\n- Do not touch the vm tools or ui tokens.\n\n## Checklist\n\n- [ ] ui\n", encoding="utf-8")
        rc, out = run(self.root, "recall", "--task", "TASK-007", "--role", "EXECUTOR")
        self.assertIn("db-real-file-tests", out)
        self.assertIn("path core/client/lib/data/**", out)
        self.assertNotIn("vm-screen-off", out)   # "vm" appears only under Requirements
        self.assertNotIn("ui-tokens", out)

    def test_a_contract_id_given_as_a_word_points_to_task(self):
        """A contract id is not in any entry's text: looked up as a word it returns nothing, so say what was meant."""
        (self.root / ".ai-collab" / "tasks" / "TASK-007.md").write_text("# TASK-007: database\n", encoding="utf-8")
        rc, out = run(self.root, "recall", "task-007")
        self.assertEqual(rc, 0)
        self.assertIn("recall --task TASK-007", out)
        rc, out = run(self.root, "recall", "TASK-008")          # no such contract: no pointer
        self.assertNotIn("--task", out)
        rc, out = run(self.root, "recall", "TASK-007", "--task", "TASK-007")
        self.assertNotIn("recall --task TASK-007", out)

    def contracts(self, count):
        """`count` contracts that all name sqlite and a UI file; only TASK-003 is about screenshots."""
        for n in range(1, count + 1):
            extra = "並修正截圖全黑的問題。" if n == 3 else ""
            (self.root / ".ai-collab" / "tasks" / f"TASK-{n:03d}.md").write_text(
                f"# TASK-{n:03d}: 第 {n} 個畫面\n\n## Objective\n\n畫面資料存進 sqlite。{extra}\n\n"
                f"## Allowed Files\n\n- `core/client/lib/ui/screen_{n}.dart`\n", encoding="utf-8")

    def test_a_term_that_most_contracts_carry_does_not_make_a_match(self):
        self.contracts(memory.MIN_CORPUS + 1)
        rc, out = run(self.root, "recall", "--task", "TASK-003")
        self.assertIn("vm-screen-off", out)            # 截圖 is in this contract only
        self.assertIn("mentions 截圖", out)
        self.assertNotIn("db-real-file-tests", out)    # every contract names sqlite
        self.assertNotIn("ui-tokens", out)             # the path pattern covers every contract
        self.assertIn("memory recall: 1 of 3", out)
        rc, out = run(self.root, "recall", "--task", "TASK-001")
        self.assertIn("memory recall: 0 of 3", out)
        self.assertIn("No entry is specific to this task", out)
        rc, out = run(self.root, "recall", "--tags", "sqlite")  # what the caller names always counts in full
        self.assertIn("db-real-file-tests", out)

    def test_with_few_contracts_nothing_is_discounted(self):
        self.contracts(memory.MIN_CORPUS - 1)
        rc, out = run(self.root, "recall", "--task", "TASK-001")
        self.assertIn("db-real-file-tests", out)
        self.assertIn("ui-tokens", out)
        self.assertNotIn("vm-screen-off", out)

    def test_a_contracts_list_leaves_out_entries_for_other_roles(self):
        self.contracts(memory.MIN_CORPUS + 1)
        add(self.root, "ask-before-capture", type="workflow", tags="截圖", roles="ORCHESTRATOR",
            title="Ask before a capture session", summary="The person wants a word before the screen is taken over")
        rc, out = run(self.root, "recall", "--task", "TASK-003")
        self.assertIn("- vm-screen-off [", out)
        self.assertNotIn("- ask-before-capture [", out)
        self.assertIn("Not for the contract, marked for other roles: ask-before-capture", out)
        rc, out = run(self.root, "recall", "--task", "TASK-003", "--role", "ORCHESTRATOR")
        self.assertIn("- ask-before-capture [", out)

    def test_a_match_on_the_text_alone_says_so(self):
        add(self.root, "warm-the-cache", title="Start-up is slow on a cold machine", summary="The first run after a reboot takes minutes",
            body="The frobnicator reads the whole lexicon before the gizmo answers.")
        rc, out = run(self.root, "recall", "frobnicator", "lexicon", "gizmo")
        self.assertIn("warm-the-cache", out)
        self.assertIn("why: text frobnicator", out)

    def test_recall_by_error_text_and_unverified_notice(self):
        rc, out = run(self.root, "recall", "--error", "capture failed: 截圖 is black")
        self.assertIn("vm-screen-off", out)
        self.assertIn("UNVERIFIED entries are hints", out)

    def test_whole_word_matching_for_ascii_tags(self):
        rc, out = run(self.root, "recall", "--error", "the build failed")  # "ui" is inside "build"
        self.assertNotIn("ui-tokens", out)

    def test_superseded_and_archived_entries_are_not_recalled(self):
        add(self.root, "vm-screen-off-v2", type="environment", tags="vm", title="Use the guest for every capture",
            summary="The guest keeps rendering with the host screen off; capture there")
        self.assertEqual(run(self.root, "supersede", "vm-screen-off", "--by", "vm-screen-off-v2", "--reason", "host capture removed")[0], 0)
        self.assertEqual(run(self.root, "archive", "ui-tokens", "--reason", "module deleted")[0], 0)
        rc, out = run(self.root, "recall", "--tags", "vm", "ui")
        self.assertIn("vm-screen-off-v2", out)
        self.assertNotIn("- vm-screen-off [", out)
        self.assertNotIn("ui-tokens", out)
        old = self.entry("vm-screen-off")
        self.assertEqual((old["status"], old["superseded_by"]), ("superseded", "vm-screen-off-v2"))
        self.assertEqual(self.entry("vm-screen-off-v2")["supersedes"], ["vm-screen-off"])
        rc, out = run(self.root, "show", "vm-screen-off")
        self.assertIn("use vm-screen-off-v2 instead", out)

    def test_several_words_in_one_argument_are_looked_up_one_by_one(self):
        # An agent quotes its words ("vm screenshots") and they arrive as one argument.
        rc, out = run(self.root, "recall", "nothing-like-this screenshots")
        self.assertIn("vm-screen-off", out)
        self.assertIn("word screenshots", out)
        rc, apart = run(self.root, "recall", "nothing-like-this", "screenshots")
        self.assertEqual(out, apart)
        self.assertEqual(memory.query_words(["a b", "B", " c "]), ["a", "b", "a b", "c"])

    def test_the_persons_preferences_can_be_listed_without_words(self):
        # What the person wants in every conversation is not found through the words of a task.
        add(self.root, "ask-with-the-consequences", type="user", status="validated",
            source="human 2026-01-31: say what each option leads to", title="Questions name what each option leads to",
            summary="A question to the person says what each option leads to, not only its letter")
        rc, out = run(self.root, "recall", "widget", "layout")
        self.assertNotIn("ask-with-the-consequences", out)
        rc, out = run(self.root, "index", "--type", "user")
        self.assertIn("ask-with-the-consequences [user, project] A question to the person says what each option leads to", out)
        self.assertNotIn("vm-screen-off", out)
        log = (self.root / ".ai-collab" / "logs" / memory.USAGE_LOG).read_text(encoding="utf-8")
        self.assertIn('"cmd": "index", "type": "user"', log)

    def test_usage_is_logged_without_content_and_stats_reads_it(self):
        run(self.root, "recall", "--tags", "vm")
        run(self.root, "feedback", "vm-screen-off", "helped")
        log = (self.root / ".ai-collab" / "logs" / memory.USAGE_LOG).read_text(encoding="utf-8")
        self.assertIn('"hits": ["vm-screen-off"]', log)
        self.assertNotIn("Screenshots fail", log)
        rc, out = run(self.root, "stats", "--json")
        data = json.loads(out)
        self.assertEqual((data["active"], data["usage"]["recalls"], data["usage"]["feedback"]["helped"]), (3, 1, 1))
        self.assertEqual(data["usage"]["entries_never_recalled"], 2)


class EvidenceTests(Project):
    def setUp(self):
        super().setUp()
        self.log = self.root / ".ai-collab/logs/memory-usage.ndjson"
        self.worker = self.root.parent / "worker"
        (self.worker / ".ai-collab/logs").mkdir(parents=True)
        add(self.worker, "real-file", tags="sqlite", body="\u96fb\u8166")
        env = mock.patch.dict(os.environ, COLLAB_JOB="JOB-1", COLLAB_TASK="TASK-001",
                              COLLAB_ROUND="1", COLLAB_RUN="first", COLLAB_ROLE="EXECUTOR",
                              COLLAB_AGENT="codex", COLLAB_CONTRACT="v1", COLLAB_MEMORY_LOG=str(self.log))
        env.start()
        self.addCleanup(env.stop)

    def rows(self):
        return [json.loads(line) for line in self.log.read_text(encoding="utf8").splitlines()]

    def test_cross_worktree_partial_show_and_retry(self):
        rc, out = run(self.worker, "show", "real-file", "missing")
        self.assertEqual(rc, 1)
        self.assertIn(bytes.fromhex("e99bbbe885a6"), out.encode())
        os.environ.update(COLLAB_ROLE="REVIEWER", COLLAB_RUN="review")
        run(self.worker, "recall", "sqlite", "--error", "private text")
        os.environ["COLLAB_RUN"] = "review-a2"
        run(self.worker, "show", "real-file")
        a, b, c = self.rows()
        self.assertEqual([a["run"], b["run"], c["run"]], ["first", "review", "review-a2"])
        self.assertEqual((a["role"], b["role"], a["agent"]), ("EXECUTOR", "REVIEWER", "codex"))
        self.assertEqual([x["result"] for x in a["items"]], ["ok", "missing"])
        self.assertEqual(a["bytes"], len(out.encode()))
        self.assertEqual(b["items"][0]["version"], a["items"][0]["version"])
        self.assertEqual(b["action"], "error")
        self.assertEqual(len({x["event_id"] for x in (a, b, c)}), 3)
        for value in ("sqlite", "private text", "\u96fb\u8166", str(self.worker)):
            self.assertNotIn(value, self.log.read_text(encoding="utf8"))

    def stats(self):
        return json.loads(run(self.root, "stats", "--job", "JOB-1", "--json")[1])

    def events(self, *pairs):
        path = self.root / ".ai-collab/events.ndjson"
        with path.open("a", encoding="utf8") as f:
            for name, event in pairs:
                row = dict(job="JOB-1", task="TASK-001", round=1, role="EXECUTOR", run=name, type=event)
                f.write(json.dumps(row) + "\n")

    def test_dispatch_dedup_lifecycle_retention_and_legacy(self):
        self.events(("first", "agent.dispatched"), ("first", "agent.exited"),
                    ("retry", "agent.dispatched"), ("retry", "agent.denied"),
                    ("queued", "agent.dispatched"), ("live", "agent.dispatched"),
                    ("", "agent.dispatched"))
        run(self.worker, "dispatch", "real-file", "absent", "unseen")
        _, a = run(self.worker, "recall", "sqlite")
        _, b = run(self.worker, "show", "real-file", "absent")
        rows = self.rows()
        with self.log.open("a", encoding="utf8") as f:
            for row in (rows[-1], {"cmd": "show", "ids": ["unseen"]},
                        dict(rows[-1], job="another", event_id="other"),
                        dict(rows[-1], run="", event_id="orphan")):
                f.write(json.dumps(row) + "\n")
        os.environ["COLLAB_RUN"] = "live"
        run(self.worker, "show", "real-file")
        data = self.stats()
        self.assertEqual(data["dispatches"], dict(total=5, ended=1, denied=1, running=1,
                                                  not_started=1, unattributed=1))
        self.assertEqual((data["legacy_unscoped"], data["unattributed_operations"]), (1, 1))
        row = data["runs"][0]
        self.assertEqual(row["bytes"], len((a+b).encode()))
        self.assertEqual(row["recommended"], ["real-file"])
        self.assertEqual(row["assigned"], ["real-file", "absent", "unseen"])
        self.assertEqual(row["obtained"], ["real-file"])
        self.assertEqual(row["failed"], ["absent"])
        self.assertEqual(row["unknown"], ["unseen"])
        self.assertEqual(data["complete_runs"], "0/1")
        self.assertEqual(data["compliance"], "unknown")
        self.worker.rename(self.worker.with_name("offline"))
        self.assertEqual(data, self.stats())
        self.assertIn("unseen", run(self.root, "stats", "--job", "JOB-1")[1])

    def test_version_and_retry_isolation(self):
        self.assertEqual(self.stats()["complete_runs"], "n/a")
        for name in ("first", "retry"):
            os.environ["COLLAB_RUN"] = name
            self.events((name, "agent.dispatched"), (name, "agent.exited"))
            run(self.worker, "dispatch", "real-file")
            if name == "first":
                run(self.worker, "show", "real-file")
        os.environ["COLLAB_CONTRACT"] = "v2"
        run(self.worker, "show", "real-file")
        os.environ["COLLAB_CONTRACT"] = "v1"
        run(self.worker, "update", "real-file", "--body", "changed")
        run(self.worker, "show", "real-file")
        data = self.stats()
        self.assertEqual(data["complete_runs"], "1/2")
        self.assertEqual(data["runs"][1]["unknown"], ["real-file"])
        self.assertEqual(data["runs"][1]["obtained"], [])

    def test_readonly_sidecar_and_partial_evidence(self):
        self.events(("first", "agent.dispatched"), ("first", "agent.exited"))
        run(self.worker, "dispatch", "real-file")
        err = io.StringIO()
        os.environ["COLLAB_MEMORY_LOG"] = "stderr"
        with contextlib.redirect_stderr(err):
            _, text = run(self.worker, "show", "real-file")
        sidecar = self.log.with_name("memory-evidence-first.ndjson")
        sidecar.write_text(err.getvalue() * 2, encoding="utf8")
        row = self.stats()["runs"][0]
        self.assertEqual(row["obtained"], ["real-file"])
        self.assertEqual(row["bytes"], len(text.encode()))
        self.assertEqual(row["operations"][0]["items"][0]["result"], "ok")
        with self.log.open("a", encoding="utf8") as f:
            f.write('{"job":"JOB-1","event_id":"broken","cmd":"show","items":null}\n')
        self.assertEqual(self.stats()["invalid_records"], 1)

    def test_intake_and_unassigned_are_not_false_zeroes(self):
        self.events(("first", "agent.dispatched"), ("first", "agent.exited"))
        os.environ.update(COLLAB_RUN="", COLLAB_TASK="", COLLAB_PHASE="intake")
        run(self.worker, "recall", "sqlite")
        data = self.stats()
        self.assertEqual(data["queries"][0]["recommended"], ["real-file"])
        self.assertIsNone(data["runs"][0]["bytes"])
        self.assertIsNone(data["runs"][0]["assigned"])
        self.assertEqual(data["complete_runs"], "n/a")

    def test_ambiguous_runs_do_not_mix_agents(self):
        self.events(("first", "agent.dispatched"), ("first", "agent.exited"))
        run(self.worker, "show", "real-file")
        os.environ.update(COLLAB_AGENT="other", COLLAB_CONTRACT="v2")
        run(self.worker, "show", "real-file")
        for snapshots in (False, True):
            if snapshots:
                run(self.worker, "dispatch", "real-file")
                os.environ.update(COLLAB_AGENT="codex", COLLAB_CONTRACT="v1")
                run(self.worker, "dispatch", "real-file")
            data = self.stats()
            self.assertEqual(data["unattributed_operations"], 2)
            self.assertIsNone(data["runs"][0]["bytes"])
            self.assertEqual(data["runs"][0]["obtained"], [])

    def test_terminal_events_and_permission_denial_after_start(self):
        for name, kind in (("first", "agent.failed"), ("again", "agent.completed")):
            self.events((name, "agent.dispatched"), (name, "agent.denied"), (name, kind))
            os.environ["COLLAB_RUN"] = name
            run(self.worker, "dispatch", "real-file")
            run(self.worker, "show", "real-file")
        self.assertEqual(self.stats()["complete_runs"], "2/2")
        self.assertEqual(self.stats()["dispatches"]["ended"], 2)

    def test_query_versions_before_launch(self):
        task = self.worker / ".ai-collab/tasks/TASK-001.md"
        task.parent.mkdir()
        os.environ.update(COLLAB_RUN="", COLLAB_PHASE="planning", COLLAB_ROLE="ORCHESTRATOR")
        want = []
        for text in ("# sqlite", "# sqlite, second version"):
            task.write_text(text, encoding="utf8")
            want.append(hashlib.sha256(text.encode()).hexdigest().upper())
            run(self.worker, "recall", "--task", "TASK-001")
        self.assertEqual(len(set(want)), 2)
        self.assertEqual([x["contract"] for x in self.stats()["queries"]], want)

    def test_start_marker_and_incomplete_exit_are_not_queued(self):
        self.events(("first", "agent.dispatched"), ("other", "agent.dispatched"))
        with (self.root / ".ai-collab/events.ndjson").open("a", encoding="utf8") as f:
            for row in (dict(run="first", type="note", role="EXECUTOR", started=True),
                        dict(run="other", type="agent.exited")):
                f.write(json.dumps(dict(row, job="JOB-1", task="TASK-001", round=1)) + "\n")
        self.assertEqual([x["status"] for x in self.stats()["runs"]], ["running", "unattributed"])

    def test_log_bytes_for_index_and_no_query_or_path(self):
        _, out = run(self.worker, "index")
        self.assertEqual(self.rows()[0]["bytes"], len(out.encode()))
        run(self.worker, "show", "C:/private/input.txt")
        self.assertNotIn("private", self.log.read_text(encoding="utf8"))

    def test_repeated_and_conflicting_snapshots(self):
        for name in ("first", "retry"):
            os.environ["COLLAB_RUN"] = name
            self.events((name, "agent.dispatched"), (name, "agent.exited"))
            run(self.worker, "dispatch", "real-file", "missing")
            if name == "first":
                run(self.worker, "dispatch", "missing", "real-file")
        self.assertEqual(self.stats()["complete_runs"], "0/2")
        run(self.worker, "dispatch", "real-file")
        data = self.stats()
        self.assertEqual(data["complete_runs"], "unknown")
        self.assertEqual(data["assessed_runs"], "0/1")
        self.assertEqual(data["excluded_assignments"], {"missing": 0, "conflict": 1, "empty": 0})
        self.assertEqual(data["runs"][1]["assignment_status"], "conflict")
        self.assertIn("conflict", run(self.root, "stats", "--job", "JOB-1")[1])

    def test_two_versions_in_one_snapshot_are_not_an_empty_assignment(self):
        self.events(("first", "agent.dispatched"), ("first", "agent.exited"))
        memory.log_usage(self.worker, {"cmd": "dispatch", "items": [
            {"id": "real-file", "version": "v1"}, {"id": "real-file", "version": "v2"}]})
        data = self.stats()
        self.assertEqual(data["complete_runs"], "unknown")
        self.assertEqual(data["excluded_assignments"]["conflict"], 1)

    def test_missing_and_empty_assignments_are_distinct(self):
        for name in ("first", "empty", "legacy"):
            os.environ["COLLAB_RUN"] = name
            self.events((name, "agent.dispatched"), (name, "agent.exited"))
        os.environ["COLLAB_RUN"] = "first"
        run(self.worker, "dispatch", "real-file")
        run(self.worker, "show", "real-file")
        os.environ["COLLAB_RUN"] = "empty"
        run(self.worker, "dispatch")
        data = self.stats()
        self.assertEqual(data["complete_runs"], "unknown")
        self.assertEqual(data["assessed_runs"], "1/1")
        self.assertEqual(data["excluded_assignments"], {"missing": 1, "empty": 1, "conflict": 0})

    def test_extra_and_recovered_reads(self):
        self.events(("first", "agent.dispatched"), ("first", "agent.exited"))
        run(self.worker, "dispatch", "real-file")
        memory.log_usage(self.worker, {"cmd": "show", "items": [
            {"id": "real-file", "version": "", "result": "missing"}]})
        run(self.worker, "show", "real-file", "real-file", "other")
        row = self.stats()["runs"][0]
        self.assertEqual((row["obtained"], row["failed"], row["unknown"]), (["real-file"], [], []))
        self.assertEqual(row["extra_reads"], ["other"])
        self.assertEqual(row["operations"][0]["items"][0]["result"], "missing")
        self.assertEqual(self.stats()["complete_runs"], "1/1")
        os.environ["COLLAB_RUN"] = "retry"
        self.events(("retry", "agent.dispatched"), ("retry", "agent.exited"))
        run(self.worker, "dispatch", "other")
        run(self.worker, "show", "real-file")
        row = self.stats()["runs"][1]
        self.assertEqual((row["obtained"], row["extra_reads"]), ([], ["real-file"]))

    def test_invalid_sizes_do_not_erase_reads_or_create_totals(self):
        self.events(("first", "agent.dispatched"), ("first", "agent.exited"))
        run(self.worker, "dispatch", "real-file")
        run(self.worker, "show", "real-file")
        for size in (-5, True, False, 1.5, "20"):
            memory.log_usage(self.worker, {"cmd": "recall", "bytes": size})
        data = self.stats()
        self.assertEqual(data["invalid_records"], 5)
        self.assertIsNone(data["runs"][0]["bytes"])
        self.assertEqual(data["complete_runs"], "1/1")
        self.assertEqual(json.loads(run(self.root, "stats", "--json")[1])["usage"]["mean_bytes"], 0)

    def test_duplicate_lifecycle_and_unscoped_events(self):
        self.events(("first", "agent.dispatched"), ("first", "agent.dispatched"),
                    ("first", "agent.exited"), ("retry", "agent.dispatched"))
        with (self.root / ".ai-collab/events.ndjson").open("a", encoding="utf8") as f:
            f.write('{"type":"agent.exited","run":"retry"}\n')
        data = self.stats()
        self.assertEqual(data["dispatches"]["total"], 2)
        self.assertEqual(data["dispatches"]["unattributed"], 0)
        self.assertEqual(data["duplicate_dispatches"], 1)
        self.assertEqual(data["unscoped_events"], 1)
        self.assertEqual(data["runs"][1]["status"], "not_started")

    def test_invalid_identity_is_not_a_planning_query(self):
        with self.log.open("a", encoding="utf8") as f:
            for n, bad in enumerate(({"run": "bad run"}, {"event_id": "bad id"}, {"phase": "/private"})):
                row = dict(job="JOB-1", cmd="recall", phase="planning", event_id=f"q{n}", hits=[])
                f.write(json.dumps({**row, **bad}) + "\n")
        data = self.stats()
        self.assertEqual(data["queries"], [])
        self.assertEqual(data["unattributed_operations"], 3)

    def test_lifecycle_id_cannot_hide_a_memory_operation(self):
        self.events(("first", "agent.dispatched"), ("first", "agent.exited"))
        run(self.worker, "dispatch", "real-file")
        run(self.worker, "show", "real-file")
        events = self.root / ".ai-collab/events.ndjson"
        rows = [json.loads(x) for x in events.read_text().splitlines()]
        rows[0]["event_id"] = self.rows()[-1]["event_id"]
        events.write_text("".join(json.dumps(x) + "\n" for x in rows), encoding="utf8")
        self.assertEqual(self.stats()["complete_runs"], "1/1")

    def test_exact_duplicate_incomplete_events_are_not_distinct_runs(self):
        self.events(("", "agent.dispatched"), ("", "agent.dispatched"))
        with (self.root / ".ai-collab/events.ndjson").open("a", encoding="utf8") as f:
            f.write('{"job":"JOB-1","type":"agent.dispatched","round":2,"task":"TASK-001"}\n')
        data = self.stats()
        self.assertEqual(data["dispatches"]["unattributed"], 2)
        self.assertEqual(data["duplicate_dispatches"], 1)

    def test_read_only_emits_recoverable_evidence(self):
        err = io.StringIO()
        with mock.patch("builtins.open", side_effect=PermissionError), contextlib.redirect_stderr(err):
            memory.log_usage(self.worker, {"cmd": "show", "items": []})
        self.assertIn("PermissionError", err.getvalue())
        self.assertEqual(json.loads(err.getvalue().splitlines()[-1])["run"], "first")


class UpdateTests(Project):
    def test_update_refuses_a_stale_sha_and_verify_needs_evidence(self):
        add(self.root, "flaky-test", title="One test fails once in twenty runs", summary="Rerun once before reporting a failure")
        sha = self.entry("flaky-test")["sha"]
        self.assertEqual(run(self.root, "update", "flaky-test", "--if-sha", sha, "--tags", "tests")[0], 0)
        rc, out = run(self.root, "update", "flaky-test", "--if-sha", sha, "--tags", "other")
        self.assertEqual(rc, 1)
        self.assertIn("changed since you read it", out)
        self.assertEqual(self.entry("flaky-test")["tags"], ["tests"])
        rc, out = run(self.root, "verify", "flaky-test")
        self.assertEqual(rc, 1)
        self.assertEqual(run(self.root, "verify", "flaky-test", "--evidence", "verification/TASK-002-R1-VERIFY.md")[0], 0)
        e = self.entry("flaky-test")
        self.assertEqual((e["status"], e["verified"]), ("validated", memory.today()))

    def test_parallel_adds_and_updates_lose_nothing(self):
        results = []

        def create(i):
            try:
                memory.write_new(self.root / ".ai-collab" / "memory" / "same-id.md", f"---\nid: same-id\n---\nwriter {i}\n")
                results.append(i)
            except FileExistsError:
                pass
        threads = [threading.Thread(target=create, args=(i,)) for i in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(results), 1)  # exactly one creator wins, the others are told

        add(self.root, "shared-entry", title="An entry two agents touch", summary="Both changes must survive the race")
        entries = memory.load(self.root)

        def touch(i):
            def change(cur):
                cur["tags"] = sorted(set(cur["tags"]) | {f"t{i}"})
                return cur
            with contextlib.redirect_stdout(io.StringIO()):
                memory.mutate(self.root, entries, "shared-entry", change)
        threads = [threading.Thread(target=touch, args=(i,)) for i in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(self.entry("shared-entry")["tags"], [f"t{i}" for i in range(8)])
        self.assertEqual(list((self.root / ".ai-collab" / "memory").glob("*.lock")), [])


class UserLayerTests(Project):
    def test_user_layer_is_outside_the_project_and_keeps_an_index(self):
        user = Path(self.tmp.name) / "user-memory"
        with mock.patch.dict(os.environ, {"COLLAB_USER_MEMORY": str(user)}):
            rc, out = add(self.root, "reply-language", type="user", layer="user", status="validated",
                          source="human 2026-01-05: 'always reply in my language'", title="Reply in the person's language",
                          summary="Every reply, progress note and question in the person's language")
            self.assertEqual(rc, 0, out)
            self.assertTrue((user / "reply-language.md").exists())
            self.assertFalse((self.root / ".ai-collab" / "memory").exists())
            self.assertIn("reply-language.md", (user / "INDEX.md").read_text(encoding="utf-8"))
            rc, out = add(self.root, "module-layout", type="project", layer="user")
            self.assertEqual(rc, 1)
            self.assertIn("project layer", out)
            rc, out = run(self.root, "recall", "reply")
            self.assertIn("reply-language [user, user]", out)
            self.assertEqual(run(self.root, "lint")[0], 0)
            (user / "INDEX.md").write_text("# stale\n", encoding="utf-8")
            rc, out = run(self.root, "lint")
            self.assertEqual(rc, 1)
            self.assertIn("INDEX.md is out of date", out)
        rc, out = run(self.root, "recall", "reply")  # layer disabled again: nothing leaks
        self.assertNotIn("reply-language", out)


class ImportTests(Project):
    def setUp(self):
        super().setUp()
        self.src = Path(self.tmp.name) / "projects" / "X--proj" / "memory"
        self.src.mkdir(parents=True)
        (self.src / "MEMORY.md").write_text("- [Ask in detail](ask-detail.md) — hook\n- [Old trial](old-trial.md) — hook\n", encoding="utf-8")
        for name, typ, body in (("ask-detail", "feedback", "Write the background of every question.\n\n**Why:** asked twice."),
                                ("old-trial", "project", "The trial branch is finished."),
                                ("leaky", "reference", "token = abcdefghijklmnop1234")):
            (self.src / f"{name}.md").write_text(
                f"---\nname: {name}\ndescription: about {name}, long enough to read\nmetadata:\n  node_type: memory\n"
                f"  type: {typ}\n  modified: 2026-01-09T10:00:00.000Z\n---\n\n{body}\n", encoding="utf-8")
        self.plan = Path(self.tmp.name) / "plan.json"

    def test_draft_then_apply_is_idempotent_and_never_touches_sources(self):
        self.assertEqual(run(self.root, "import-claude", "--source", str(self.src), "--draft", str(self.plan))[0], 0)
        plan = json.loads(self.plan.read_text(encoding="utf-8"))
        by = {i["id"]: i for i in plan["items"]}
        self.assertEqual((by["ask-detail"]["type"], by["ask-detail"]["title"], by["ask-detail"]["status"]),
                         ("workflow", "Ask in detail", "unverified"))
        by["ask-detail"].update(status="validated", origin="human 2026-01-09", tags=["asking-human"], confirm="Still wanted?")
        by["old-trial"].update(action="exclude", reason="finished, no lasting value")
        self.plan.write_text(json.dumps(plan), encoding="utf-8")
        before = {p.name: p.read_bytes() for p in self.src.iterdir()}
        report = Path(self.tmp.name) / "report.md"
        rc, out = run(self.root, "import-claude", "--plan", str(self.plan), "--apply", "--report", str(report))
        self.assertEqual(rc, 1)  # the entry with a token is refused, the rest is imported
        self.assertIn("migrated 1", out)
        self.assertIn("refused 1", out)
        e = self.entry("ask-detail")
        self.assertEqual((e["status"], e["created"], e["verified"]), ("validated", "2026-01-09", "2026-01-09"))
        self.assertTrue(e["source"].startswith("human 2026-01-09; claude-memory:X--proj/ask-detail.md"))
        self.assertIn("**Why:** asked twice.", e["body"])
        self.assertFalse((self.root / ".ai-collab" / "memory" / "leaky.md").exists())
        text = report.read_text(encoding="utf-8")
        for needle in ("finished, no lasting value", "Still wanted?", "claude-memory:X--proj/leaky.md"):
            self.assertIn(needle, text)
        self.assertNotIn("abcdefghijklmnop1234", text)
        rc, out = run(self.root, "import-claude", "--plan", str(self.plan), "--apply")
        self.assertIn("migrated 0", out)
        self.assertIn("unchanged 1", out)
        (self.src / "ask-detail.md").write_text((self.src / "ask-detail.md").read_text(encoding="utf-8") + "\nNew line.\n", encoding="utf-8")
        rc, out = run(self.root, "import-claude", "--plan", str(self.plan), "--apply")
        self.assertIn("changed 1", out)
        self.assertNotIn("New line.", self.entry("ask-detail")["body"])  # reported, not overwritten
        (self.src / "ask-detail.md").write_bytes(before["ask-detail.md"])
        self.assertEqual({p.name: p.read_bytes() for p in self.src.iterdir()}, before)
        folder = self.root / ".ai-collab" / "memory"
        self.assertEqual(run(self.root, "archive", "ask-detail", "--reason", "no longer wanted")[0], 0)
        (folder / "archive").mkdir()
        (folder / "ask-detail.md").replace(folder / "archive" / "ask-detail.md")
        self.assertIn("migrated 0", run(self.root, "import-claude", "--plan", str(self.plan), "--apply")[1])
        self.assertFalse((folder / "ask-detail.md").exists())


class LedgerAndFrameworkTests(Project):
    def test_decisions_search_reads_the_ledger_rows(self):
        (self.root / ".ai-collab" / "DECISIONS.md").write_text(
            "| ID | Date | Decider | Status | Summary | Consequence |\n| --- | --- | --- | --- | --- | --- |\n"
            "| D-0001 | 2026-01-01 | HUMAN_OWNER | accepted | Keep the old language pack backup. | Do not clean it. |\n"
            "| D-0002 | 2026-01-02 | HUMAN_OWNER | accepted | Use merge commits. | No squash. |\n", encoding="utf-8")
        rc, out = run(self.root, "decisions", "backup")
        self.assertIn("D-0001 (2026-01-01 HUMAN_OWNER accepted; DECISIONS.md): Keep the old language pack backup.", out)
        self.assertNotIn("D-0002", out)

    def test_framework_lesson_roles_and_tags(self):
        lessons = Path(".ai-collab/improve/LESSONS.md")
        (self.root / lessons.parent).mkdir()
        shutil.copyfile(FRAMEWORK / lessons, self.root / lessons)
        entries = {e["id"]: e for e in memory.legacy_entries(self.root / lessons)}
        for n in range(1, 15):
            e = entries[f"F-{n:03}"]
            self.assertTrue(e["tags"] and all(t.isascii() for t in e["tags"]), e["id"])
            self.assertTrue(e["roles"], e["id"])
            self.assertLessEqual(set(e["roles"]), {"ORCHESTRATOR", "EXECUTOR", "REVIEWER", "VERIFIER", "SCRIBE"})

        out = run(self.root, "index", "--layer", "framework", "--tags", "sandbox", "--role", "executor")[1]
        self.assertIn("F-005", out)
        self.assertNotIn("F-004", out)
        task = self.root / ".ai-collab/tasks/TASK-001.md"
        task.write_text("# TASK-001\n\n## Memory Tags\n\n- sandbox\n", encoding="utf-8")
        out = run(self.root, "recall", "--task", task.stem, "--role", "EXECUTOR")[1]
        self.assertIn("F-005 [experience, framework UNVERIFIED]", out)
        self.assertIn("tag sandbox", out)
        self.assertNotIn("F-004", out)
        self.assertIn("F-004", run(self.root, "recall", "--task", task.stem, "--role", "ORCHESTRATOR")[1])

    def test_legacy_lesson_optional_lists(self):
        path = self.root / ".ai-collab/MEMORY.md"
        path.write_text("### M-001 Original\n- Scope: project\n### M-002 Empty\n- Tags:\n- Roles:\n"
                        "- Source: test\n### M-003 Tagged\n- Tags: git, build\n- Roles: VERIFIER\n", encoding="utf-8")
        original, empty, tagged = memory.legacy_entries(path)
        for e in (original, empty):
            self.assertEqual((e["tags"], e["roles"]), ([], []))
        self.assertEqual((tagged["tags"], tagged["roles"]), (["git", "build"], ["VERIFIER"]))

    def test_legacy_lesson_ignores_lists_in_the_next_section(self):
        path = self.root / ".ai-collab/MEMORY.md"
        for fields, expected in [("", ([], [])), ("- Tags: git\n- Roles: EXECUTOR\n", (["git"], ["EXECUTOR"]))]:
            with self.subTest(fields=fields):
                path.write_text("### M-001 Lesson\n- Scope: project\n" + fields +
                                "\n## Appendix\n- Tags: ui\n- Roles: VERIFIER\n", encoding="utf-8")
                entry, = memory.legacy_entries(path)
                self.assertEqual((entry["tags"], entry["roles"]), expected)

    def test_legacy_lessons_are_found_by_the_same_tool(self):
        (self.root / ".ai-collab" / "MEMORY.md").write_text(
            "## Lessons\n\n### M-001 Sandbox cannot commit in a linked worktree\n\n- Symptom: index.lock denied\n"
            "- Root cause: metadata outside the sandbox\n- Solution: the orchestrator commits\n- Source: test\n", encoding="utf-8")
        rc, out = run(self.root, "recall", "sandbox")
        self.assertIn("M-001 [experience, project UNVERIFIED]", out)
        rc, out = run(self.root, "show", "M-001")
        self.assertIn("index.lock denied", out)
        rc, out = run(self.root, "verify", "M-001", "--evidence", "x")
        self.assertEqual(rc, 1)
        self.assertIn("edit that file by hand", out)

    def test_candidates_list_only_marked_entries_and_say_they_change_nothing(self):
        add(self.root, "report-needs-paths", type="workflow", promote="framework", evidence="reports/TASK-003-R1-EXECUTOR-REPORT.md",
            title="Reports should give full paths", summary="A report that names a file gives its complete path")
        add(self.root, "local-only", title="A project-only lesson", summary="Nothing another project would need here")
        rc, out = run(self.root, "candidates")
        self.assertIn("report-needs-paths", out)
        self.assertNotIn("local-only", out)
        self.assertIn("not an approved change", out)

    def test_framework_ships_the_rules_but_never_the_entries(self):
        self.assertTrue(fwversion.matches(".ai-collab/memory/README.md", fwversion.FRAMEWORK_GLOBS))
        self.assertFalse(fwversion.matches(".ai-collab/memory/some-entry.md", fwversion.FRAMEWORK_GLOBS + fwversion.SEED_GLOBS))
        if (FRAMEWORK / "framework" / "CHANGELOG.md").exists():  # the template; a project may keep entries or the older file here
            shipped = [p.name for p in (FRAMEWORK / ".ai-collab" / "memory").glob("*.md")]
            self.assertEqual(shipped, ["README.md"])  # the template carries no project or personal memory
            self.assertFalse((FRAMEWORK / ".ai-collab" / "MEMORY.md").exists())  # the older lessons file is gone
        self.assertFalse(fwversion.matches(".ai-collab/MEMORY.md", fwversion.FRAMEWORK_GLOBS + fwversion.SEED_GLOBS))

    def test_the_templates_own_memory_is_clean(self):
        rc, out = run(FRAMEWORK, "lint")
        self.assertEqual(rc, 0, out)

    def test_every_entry_file_holds_the_rules_itself(self):
        # Each agent tool loads only its own entry file: a file that points to another one
        # serves one tool and leaves the others without the rules (HUMAN_OWNER, 2026-12-15).
        texts = {name: (FRAMEWORK / name).read_text(encoding="utf-8").replace("\r\n", "\n")
                 for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md")}
        for name, text in texts.items():
            self.assertIn("scripts/collab/memory.py recall", text, name)
            self.assertIn("private cache", text, name)
            self.assertNotIn("@AGENTS.md", text, name)
            self.assertEqual(text, texts["AGENTS.md"], f"{name} differs from AGENTS.md")

    def test_lint_fails_when_the_entry_files_differ(self):
        lint = FRAMEWORK / "scripts" / "collab-lint.sh"
        bash = shutil.which("bash")
        if not bash:
            self.skipTest("bash not found")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".ai-collab").mkdir()
            shutil.copy(FRAMEWORK / ".ai-collab" / "STATE.md", root / ".ai-collab" / "STATE.md")
            for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
                shutil.copy(FRAMEWORK / name, root / name)
            same = subprocess.run([bash, str(lint), str(root)], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(same.returncode, 0, same.stdout + same.stderr)
            with open(root / "GEMINI.md", "a", encoding="utf-8", newline="\n") as fh:
                fh.write("- A rule only one agent would see.\n")
            drift = subprocess.run([bash, str(lint), str(root)], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(drift.returncode, 1, drift.stdout + drift.stderr)
            self.assertIn("GEMINI.md differs from AGENTS.md", drift.stdout)


class LegacyConversionTests(Project):
    LESSONS = ("# MEMORY\n\n## Lessons\n\n"
               "### M-001 Cache key ignores the locale\n\n- Symptom: wrong language after a switch.\n"
               "- Root cause: the key has no locale.\n- Solution: add the locale to the key.\n"
               "- Status: validated-project\n- Enforced by: tests/test_cache.py\n- Source: TASK-004 report\n\n"
               "### M-002 Flaky clock test\n\n- Symptom: fails near midnight.\n- Root cause: uses the wall clock.\n"
               "- Solution: inject the clock.\n- Status: unverified\n- Source: TASK-009 review\n")

    def test_older_lessons_become_entries_and_the_old_id_still_opens_them(self):
        old = self.root / ".ai-collab" / "MEMORY.md"
        old.write_text(self.LESSONS, encoding="utf-8")
        plan = Path(self.tmp.name) / "plan.json"
        self.assertEqual(run(self.root, "import-legacy", "--draft", str(plan))[0], 0)
        data = json.loads(plan.read_text(encoding="utf-8"))
        self.assertEqual([i["id"] for i in data["items"]], ["cache-key-ignores-the-locale", "flaky-clock-test"])
        self.assertEqual([i["status"] for i in data["items"]], ["validated", "unverified"])
        data["items"][0]["tags"] = ["cache", "locale"]
        plan.write_text(json.dumps(data), encoding="utf-8")
        rc, out = run(self.root, "import-legacy", "--plan", str(plan))  # dry run writes nothing
        self.assertIn("migrated 2", out)
        self.assertFalse((self.root / ".ai-collab" / "memory").exists())
        rc, out = run(self.root, "import-legacy", "--plan", str(plan), "--apply")
        self.assertEqual(rc, 0, out)
        rc, out = run(self.root, "recall", "--tags", "locale")
        self.assertIn("cache-key-ignores-the-locale [experience, project]", out)
        self.assertNotIn("M-001", out)  # the old copy is not read a second time
        self.assertEqual(run(self.root, "lint")[0], 0)
        text = (self.root / ".ai-collab" / "memory" / "cache-key-ignores-the-locale.md").read_text(encoding="utf-8")
        self.assertIn("- Root cause: the key has no locale.", text)
        self.assertIn("enforced_by: tests/test_cache.py", text)
        rc, out = run(self.root, "import-legacy", "--plan", str(plan), "--apply", "--retire")
        self.assertEqual(rc, 0, out)
        self.assertIn("migrated 0, unchanged 2", out)
        stub = old.read_text(encoding="utf-8")
        self.assertIn("| M-002 | `flaky-clock-test` |", stub)
        self.assertNotIn("### M-001", stub)
        self.assertIn("cache-key-ignores-the-locale", run(self.root, "show", "M-001")[1])
        rc, out = run(self.root, "lint")
        self.assertEqual(rc, 0, out)
        self.assertIn("unchanged 2", run(self.root, "import-legacy", "--plan", str(plan), "--apply", "--retire")[1])

    def test_an_archived_entry_is_not_imported_again(self):
        (self.root / ".ai-collab" / "MEMORY.md").write_text(self.LESSONS, encoding="utf-8")
        plan = str(Path(self.tmp.name) / "plan.json")
        self.assertEqual(run(self.root, "import-legacy", "--draft", plan)[0], 0)
        self.assertEqual(run(self.root, "import-legacy", "--plan", plan, "--apply")[0], 0)
        self.assertEqual(run(self.root, "archive", "flaky-clock-test", "--reason", "fixed")[0], 0)
        folder = self.root / ".ai-collab" / "memory"
        (folder / "archive").mkdir()
        (folder / "flaky-clock-test.md").replace(folder / "archive" / "flaky-clock-test.md")
        out = run(self.root, "import-legacy", "--plan", plan, "--apply")[1]
        self.assertIn("migrated 0, unchanged 2", out)
        self.assertFalse((folder / "flaky-clock-test.md").exists())
        self.assertEqual(run(self.root, "lint")[0], 0)


def git(root, *argv):
    subprocess.run(["git", "-C", str(root), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                    "-c", "commit.gpgsign=false", *argv], check=True, capture_output=True)


class LocationTests(Project):
    """Where the project's entries live: outside the repository unless the project chooses the repository."""

    def setUp(self):
        super().setUp()
        self.home = Path(self.tmp.name) / "home"
        env = mock.patch.dict(os.environ, {"COLLAB_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("COLLAB_PROJECT_MEMORY", None)  # restored by the patch above

    def commit(self):
        git(self.root, "init", "-q")
        (self.root / "a.txt").write_text("a\n", encoding="utf-8")
        git(self.root, "add", "a.txt")
        git(self.root, "commit", "-q", "-m", "first")

    def test_create_project_folder(self):
        self.commit()
        repo = self.root / ".ai-collab/memory"
        rc, out = run(self.root, "location")
        self.assertEqual(rc, 0, out)
        self.assertFalse(self.home.exists())
        self.assertFalse(repo.exists())
        rc, out = run(self.root, "location", "--create")
        self.assertEqual(rc, 0, out)
        self.assertIn("created project memory folder", out)
        self.assertFalse(repo.exists())
        outside, = self.home.glob("projects/*/memory")
        self.assertEqual(list(outside.iterdir()), [])
        for choice, folder in ((None, outside), ("repo", repo), ("outside", outside)):
            if choice:
                if choice == "outside":
                    outside.rmdir()
                rc, out = run(self.root, "location", choice, "--create")
                self.assertEqual(rc, 0, out)
                self.assertTrue(folder.is_dir())
                config = repo / "location.json"
                self.assertEqual(json.loads(config.read_bytes()), {"location": choice})
                before = config.read_bytes()
            note = folder / "note.md"
            note.write_bytes(b"keep")
            rc, out = run(self.root, "location", "--create")
            self.assertEqual(rc, 0, out)
            self.assertIn("found project memory folder", out)
            self.assertEqual(note.read_bytes(), b"keep")
            if choice:
                self.assertEqual(config.read_bytes(), before)
            else:
                self.assertFalse(repo.exists())
            note.unlink()

    def test_create_with_a_file_in_the_place(self):
        self.commit()
        rc, out = run(self.root, "location", "--create")
        self.assertEqual(rc, 0, out)
        folder, = self.home.glob("projects/*/memory")
        folder.rmdir()
        folder.write_bytes(b"keep")
        rc, out = run(self.root, "location", "--create")
        self.assertEqual(rc, 1, out)
        self.assertIn("PROBLEM: the project memory folder cannot be created", out)
        self.assertNotIn("created project memory folder", out)
        self.assertEqual(folder.read_bytes(), b"keep")

    def test_create_without_location(self):
        for home, problem in ((str(self.home), "no project id"), ("off", "COLLAB_HOME is off")):
            with mock.patch.dict(os.environ, COLLAB_HOME=home):
                rc, out = run(self.root, "location", "--create")
                self.assertEqual(rc, 1, out)
                self.assertIn(problem, out)
                self.assertFalse(self.home.exists())
                self.assertFalse((self.root / ".ai-collab/memory").exists())

    def test_default_is_outside_the_repository_and_every_worktree_sees_it(self):
        self.commit()
        rc, out = add(self.root, "cache-key-needs-locale", tags="cache")
        self.assertEqual(rc, 0, out)
        self.assertFalse((self.root / ".ai-collab" / "memory").exists())  # nothing to commit, nothing to publish
        files = list(self.home.glob("projects/*/memory/cache-key-needs-locale.md"))
        self.assertEqual(len(files), 1)
        self.assertRegex(files[0].parents[1].name, r"^proj-[0-9a-f]{8}$")  # readable name, commit tells projects apart
        info = json.loads((files[0].parents[1] / "project.json").read_text(encoding="utf-8"))
        self.assertEqual(info["name"], "proj")
        other = Path(self.tmp.name) / "proj.task"
        git(self.root, "worktree", "add", "-q", "-b", "task", str(other))
        self.assertIn("cache-key-needs-locale", run(other, "recall", "--tags", "cache")[1])
        rc, out = run(other, "location")
        self.assertEqual(rc, 0, out)
        self.assertIn("outside the repository", out)
        self.assertIn("default", out)
        git(self.root, "worktree", "remove", "--force", str(other))

    def test_a_clone_under_another_name_keeps_the_same_folder_and_another_project_does_not(self):
        self.commit()
        self.assertEqual(add(self.root, "cache-key-needs-locale", tags="cache")[0], 0)
        clone = Path(self.tmp.name) / "renamed"
        subprocess.run(["git", "clone", "-q", str(self.root), str(clone)], check=True, capture_output=True)
        self.assertIn("cache-key-needs-locale", run(clone, "recall", "--tags", "cache")[1])
        self.assertEqual(len(list(self.home.glob("projects/*"))), 1)  # one project, one folder, whatever the checkout is called
        twin = Path(self.tmp.name) / "elsewhere" / "proj"            # a different project with the same folder name
        twin.mkdir(parents=True)
        git(twin, "init", "-q")
        (twin / "b.txt").write_text("b\n", encoding="utf-8")
        git(twin, "add", "b.txt")
        git(twin, "commit", "-q", "-m", "another first commit")
        self.assertNotIn("cache-key-needs-locale", run(twin, "recall", "--tags", "cache")[1])

    def test_without_a_project_id_nothing_is_written_and_the_reason_is_said(self):
        with self.assertRaises(SystemExit) as stop:  # not a git repository: no id can be derived
            add(self.root, "some-lesson")
        self.assertIn("no project id", str(stop.exception))
        rc, out = run(self.root, "recall", "lesson")
        self.assertIn("were not read", out)
        self.assertEqual(run(self.root, "lint")[0], 1)
        rc, out = run(self.root, "location", "outside", "--id", "demo-project")
        self.assertEqual(rc, 0, out)
        self.assertEqual(add(self.root, "some-lesson")[0], 0)
        self.assertTrue((self.home / "projects" / "demo-project" / "memory" / "some-lesson.md").exists())
        self.assertEqual(run(self.root, "location", "outside", "--id", "../escape")[0], 1)

    def test_a_project_can_keep_its_entries_in_the_repository(self):
        self.commit()
        rc, out = run(self.root, "location", "repo")
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads((self.root / ".ai-collab" / "memory" / "location.json").read_text(encoding="utf-8")),
                         {"location": "repo"})
        self.assertEqual(add(self.root, "in-repo-lesson")[0], 0)
        self.assertTrue((self.root / ".ai-collab" / "memory" / "in-repo-lesson.md").exists())
        self.assertEqual(list(self.home.glob("projects/*/memory/*.md")), [])
        run(self.root, "location", "outside")  # the entry left in the repository is reported, never read silently
        rc, out = run(self.root, "lint")
        self.assertEqual(rc, 1)
        self.assertIn("1 entry file(s) in .ai-collab/memory/", out)
        self.assertNotIn("in-repo-lesson", run(self.root, "recall", "lesson")[1])
        self.assertIn("1 entry file(s) are still in", run(self.root, "location")[1])

    def test_the_user_layer_refuses_what_belongs_to_one_project(self):
        self.commit()
        human = dict(type="user", layer="user", status="validated", source="human 2026-01-05: 'ask before pushing'")
        with mock.patch.dict(os.environ, {"COLLAB_USER_MEMORY": str(self.home / "memory")}):
            rc, out = add(self.root, "ask-before-push", body="Decided in TASK-012 and D-0031: ask before pushing.", **human)
            self.assertEqual(rc, 1)
            self.assertIn("ledger ids", out)
            rc, out = add(self.root, "ask-before-push", body="In proj, ask before pushing.", **human)
            self.assertEqual(rc, 1)
            self.assertIn("names the project proj", out)
            rc, out = add(self.root, "ask-before-push", body="Ask before pushing.", **human)
            self.assertEqual(rc, 0, out)
            rc, out = run(self.root, "update", "ask-before-push", "--body", "Ask before pushing (TASK-012).")
            self.assertEqual(rc, 1)
            rc, out = run(self.root, "update", "ask-before-push", "--body", "Ask before pushing (TASK-012).",
                          "--allow-project-refs")
            self.assertEqual(rc, 0, out)
            rc, out = run(self.root, "lint")  # an accepted reference stays visible, and does not fail the check
            self.assertEqual(rc, 0, out)
            self.assertIn("warning: ask-before-push (user): cites ledger ids", out)

    def test_a_personal_path_in_a_committed_entry_is_pointed_out(self):
        self.commit()
        run(self.root, "location", "repo")
        rc, out = add(self.root, "tool-lives-in-home", body="The tool is at C:\\Users\\somebody\\tools\\x.exe.")
        self.assertEqual(rc, 0, out)
        self.assertIn("personal path", out)
        rc, out = run(self.root, "lint")
        self.assertEqual(rc, 0, out)
        self.assertIn("warning: tool-lives-in-home (project): personal path", out)
        run(self.root, "location", "outside")
        (self.root / ".ai-collab" / "memory" / "tool-lives-in-home.md").unlink()
        rc, out = add(self.root, "tool-lives-in-home", body="The tool is at /home/somebody/tools/x.")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("personal path", out)  # outside the repository the entry is private


if __name__ == "__main__":
    unittest.main()
