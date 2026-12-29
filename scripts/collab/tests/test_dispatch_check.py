"""Black-box dispatch checks with synthetic memory and disposable Git worktrees."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

CHECK = Path(__file__).resolve().parents[1] / "dispatch_check.py"


def git(root, *args):
    subprocess.run(["git", "-C", root, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)


def entry(folder, eid="scope-rule", body="PRIVATE-CONTENT", **fields):
    meta = dict(id=eid, type="workflow", title="Example", summary="Example", source="human test",
                roles="ORCHESTRATOR", triggers="agent-dispatch", enforcement="required", status="validated")
    meta.update(fields)
    text = "\n".join(f"{key}: {value}" for key, value in meta.items())
    (folder / (eid + ".md")).write_text(f"---\n{text}\n---\n{body}\n", encoding="utf-8")


class DispatchCheck(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "control"
        self.target = self.base / "worker tree"
        self.src = self.root / ".ai-collab/memory"
        self.dst = self.target / ".ai-collab/memory"
        self.src.mkdir(parents=True)
        self.user = self.base / "home/memory"
        self.user.mkdir(parents=True)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("COLLAB_")}
        self.env["COLLAB_HOME"] = str(self.user.parent)
        (self.src / "location.json").write_text('{"location":"repo"}')
        task = self.root / ".ai-collab/tasks/TASK-001.md"
        task.parent.mkdir()
        task.write_text("## Allowed Files\n\n- src/main.py\n")
        git(self.root, "init", "-q")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "fixture")
        git(self.root, "worktree", "add", "-q", "-b", "agent/TASK-001", self.target)
        self.registry = self.src.parent / "WORKTREES.md"
        self.state = self.src.parent / "STATE.md"
        self.events = self.src.parent / "events.ndjson"
        self.end = {"type": "agent.exited", "job": "j", "run": "r"}
        self.start = dict(self.end, type="agent.dispatched", worktree=str(self.target))
        self.write_events(self.start, self.end)
        self.register(self.target)

    def register(self, path, task="TASK-001", branch="agent/TASK-001"):
        self.registry.write_text(f"| {task} | Title | {branch} | {path} |\n", encoding="utf-8")

    def write_events(self, *events):
        self.events.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")

    def record(self, path):
        self.write_events(dict(self.start, worktree=str(path)))

    def refused(self, result, action, role="EXECUTOR", code=1):
        data = self.check("--preflight", role=role, code=code)
        self.assertEqual((data["result"], data["next"]), (result, action))
        for private in ("agent/TASK-001", "worker tree", "private.txt"):
            self.assertNotIn(private, json.dumps(data))

    def test_active_run_every_role(self):
        for role in ("EXECUTOR", "REVIEWER", "VERIFIER", "SCRIBE"):
            with self.subTest(role=role):
                self.record(self.target)
                self.refused("active_run", "apply_run_recovery", role)
                self.write_events(self.start, self.end)
                self.check("--preflight", role=role)

    def test_worktree_path_forms(self):
        path = self.target.as_posix()
        forms = [path, path.replace("/", "\\"), f"`{path}`", "../worker tree", path + "/"]
        if os.name == "nt":
            forms.append(path.swapcase())
        for form in forms:
            with self.subTest(form=form):
                self.register(form)
                self.check("--preflight")
                self.record(form)
                self.refused("active_run", "apply_run_recovery")
                self.write_events(self.start, self.end)

    def test_end_events(self):
        for kind in ("agent.exited", "agent.completed", "agent.failed", "agent.not_started"):
            with self.subTest(kind=kind):
                self.record(self.target)
                self.refused("active_run", "apply_run_recovery")
                self.write_events(self.start, dict(self.end, type=kind))
                self.check("--preflight")

    def test_unmatched_end(self):
        for events in ((self.end, self.start),
                       (self.start, dict(self.end, run="other")),
                       (self.start, dict(self.end, job="other")),
                       (self.start, {"type": "agent.exited", "run": "r"}),
                       (self.start, {"type": "agent.exited", "job": "j"}),
                       (self.start, self.end, self.start),
                       (self.start, dict(self.start, run="other"), self.end)):
            with self.subTest(events=events):
                self.write_events(self.start, self.end)
                self.check("--preflight")
                self.write_events(*events)
                self.refused("active_run", "apply_run_recovery")

    def test_other_worktrees(self):
        for path in (self.root, str(self.target) + "0"):
            with self.subTest(path=path):
                self.record(self.target)
                self.refused("active_run", "apply_run_recovery")
                self.record(path)
                self.check("--preflight")

    def test_unusable_worktree(self):
        for fields in ({}, {"worktree": ""}, {"worktree": 42}, {"worktree": "other\ufffd"}):
            with self.subTest(fields=fields):
                start = dict(self.end, type="agent.dispatched", **fields)
                self.write_events(start, self.end)
                self.check("--preflight")
                self.write_events(start)
                self.refused("active_run", "apply_run_recovery")

    def test_nul_worktree(self):
        start = dict(self.start, worktree="other\x00tree")
        self.write_events(start, self.end)
        self.check("--preflight")
        self.write_events(start)
        self.refused("active_run", "apply_run_recovery")

    def test_nul_worktree_when_resolve_accepts_it(self):
        # Python 3.13 on Windows returns a path for a NUL instead of raising.
        wrapper = self.base / "resolve_nul.py"
        wrapper.write_text(f"""from pathlib import Path
import runpy
resolve = Path.resolve
def accept(path, *args, **kwargs):
    return path if chr(0) in str(path) else resolve(path, *args, **kwargs)
Path.resolve = accept
runpy.run_path({str(CHECK)!r}, run_name="__main__")
""", encoding="utf-8")
        with patch(__name__ + ".CHECK", wrapper):
            self.test_nul_worktree()

    def test_worktree_resolution_errors(self):
        start = dict(self.start, worktree="unresolvable")
        wrapper = self.base / "resolve_error.py"
        for error in (OSError, RuntimeError, ValueError):
            with self.subTest(error=error):
                wrapper.write_text(f"""from pathlib import Path
import runpy
resolve = Path.resolve
def fail_one(path, *args, **kwargs):
    if path.name == "unresolvable":
        raise {error.__name__}
    return resolve(path, *args, **kwargs)
Path.resolve = fail_one
runpy.run_path({str(CHECK)!r}, run_name="__main__")
""", encoding="utf-8")
                with patch(__name__ + ".CHECK", wrapper):
                    self.write_events(start, self.end)
                    self.check("--preflight")
                    self.write_events(start)
                    self.refused("active_run", "apply_run_recovery")

    def test_unreadable_event_log(self):
        for text in ("{", "[]", '{"value":NaN}', json.dumps(self.start) + "\n{"):
            with self.subTest(text=text):
                self.write_events(self.start, self.end)
                self.check("--preflight")
                self.events.write_text(text, encoding="utf-8")
                data = self.check("--preflight", code=2)
                self.assertEqual((data["result"], data["next"]),
                                 ("event_log_unreadable", "repair_event_log"))
                self.assertNotIn("approval_template", data)

    def test_missing_and_bom_log(self):
        self.check("--preflight")
        self.events.unlink()
        self.assertFalse(self.events.exists())
        self.refused("event_log_unreadable", "repair_event_log", code=2)
        first = "\ufeff" + json.dumps(self.start) + "\n"
        self.events.write_text(first + "  \n\n", encoding="utf-8")
        self.refused("active_run", "apply_run_recovery")
        self.events.write_text(first + json.dumps(self.end) + "\n  \n\n", encoding="utf-8")
        self.check("--preflight")

    def missing_log(self):
        self.events.unlink()
        self.state.write_text("## Active Runs\n", encoding="utf-8")
        self.check_path = CHECK
        self.wrapper = self.base / "inspection.py"
        self.processes([])
        patched = patch(__name__ + ".CHECK", self.wrapper)
        patched.start()
        self.addCleanup(patched.stop)

    def processes(self, records, error=None):
        records = [(*row, 10) if isinstance(row, tuple) and len(row) == 4 else row
                   for row in records]
        self.wrapper.write_text(f"""import os, sys
sys.path.insert(0, {str(self.check_path.parent)!r})
import dispatch_check as check
def snapshot():
    {error or 'pass'}
    return [(os.getpid(), -1, 'python', '', 10)] + {records!r}
check.process_list = snapshot
sys.exit(check.main())
""", encoding="utf-8")

    def clear_missing(self):
        data = self.check("--preflight")
        self.assertEqual(data["event_log"], "missing_no_run_found")

    def blocked_missing(self, code=1):
        data = self.check("--preflight", code=code)
        expected = ("active_run", "apply_run_recovery") if code == 1 else (
            "event_log_unreadable", "repair_event_log")
        self.assertEqual((data["result"], data["next"]), expected)
        self.assertNotIn("event_log", data)

    def unavailable(self):
        data = self.check("--preflight", code=2)
        self.assertEqual((data["result"], data["next"]),
                         ("process_list_unavailable", "provide_process_list"))
        self.assertNotIn("event_log", data)

    def test_missing_state_rows(self):
        self.missing_log()
        header = "## Active Runs\n| Run | Worktree |\n| --- | --- |\n"
        for row in (f"| r | `{self.target}` |", f"| {self.target} | other |", "| r | bad\0path |",
                    "| bad\0path | other |"):
            with self.subTest(row=row):
                for inactive in ("<!--\n" + row + "\n-->", "## History\n" + row):
                    self.state.write_text(header + inactive, encoding="utf-8")
                    self.clear_missing()
                self.state.write_text(header + row, encoding="utf-8")
                self.blocked_missing()
        self.write_events(self.start, self.end)
        self.assertNotIn("event_log", self.check("--preflight"))

    def test_no_start_other_worktree(self):
        self.missing_log()
        header = "## Active Runs\n| Run | Worktree |\n| --- | --- |\n"
        row = f"| b | {self.base / 'other'} |\n"
        for text in (None, "", " \n\t\n", '{"type":"note"}\n', json.dumps(self.end)):
            with self.subTest(text=text):
                if text is not None:
                    self.events.write_text(text, encoding="utf-8")
                self.state.write_text(header + row, encoding="utf-8")
                self.blocked_missing()
                self.state.write_text(header, encoding="utf-8")
                expected = "missing_no_run_found" if text is None else "no_start_no_run_found"
                self.assertEqual(self.check("--preflight")["event_log"], expected)
        self.state.write_text(header + row, encoding="utf-8")
        self.write_events(self.start, self.end)
        self.assertNotIn("event_log", self.check("--preflight"))

    def test_no_start_placeholders(self):
        self.missing_log()
        header = "## Active Runs\n| Run | Worktree |\n| --- | --- |\n"
        for row in ("", "| None | - |", "| - | - |", "|   |   |"):
            with self.subTest(row=row):
                self.state.write_text(header + row, encoding="utf-8")
                self.clear_missing()
                self.state.write_text(header + "| b |   |", encoding="utf-8")
                self.blocked_missing()

    def test_no_start_other_task_log(self):
        self.missing_log()
        self.write_events()
        logs = self.src.parent / "logs"
        logs.mkdir()
        path = logs / "TASK-002-R1.jsonl"
        path.write_text('{"type":"turn.started"}\n', encoding="utf-8")
        self.blocked_missing()
        invalid = path.rename(logs / "TASK-002x-R1.jsonl")
        self.assertEqual(self.check("--preflight")["event_log"], "no_start_no_run_found")
        invalid.rename(path)
        with path.open("a", encoding="utf-8") as stream:
            stream.write('{"type":"turn.completed"}\n')
        self.assertEqual(self.check("--preflight")["event_log"], "no_start_no_run_found")

    def test_missing_other_process(self):
        self.missing_log()
        other = self.base / "other"
        correct = self.registry.read_text(encoding="utf-8")
        self.processes([(42, 0, "node", str(other))])
        self.clear_missing()
        for path in (other, "../other"):
            with self.subTest(path=path):
                self.registry.write_text(correct + f"| TASK-002 | B | branch | {path} |\n", encoding="utf-8")
                self.blocked_missing()
        for path in (self.root, "bad\0path"):
            self.registry.write_text(correct + f"| TASK-002 | B | branch | {path} |\n", encoding="utf-8")
            self.processes([(42, 0, "node", str(self.root))])
            self.clear_missing()
        self.processes([(42, 0, "codex", "TASK-002")])
        self.clear_missing()
        self.processes([(42, 0, "codex", "TASK-001")])
        self.blocked_missing()

    def test_missing_inspection_errors(self):
        self.missing_log()
        logs = self.src.parent / "logs"
        self.assertFalse(logs.exists())  # an absent run log folder counts as empty
        self.assertEqual(self.contract_memory(["missing_query"], "recall_task")["event_log"], "missing_no_run_found")
        self.clear_missing()
        self.state.unlink()
        self.blocked_missing(2)
        self.state.write_text("<!-- ## Active Runs -->\n## History\n")
        self.blocked_missing(2)
        self.state.unlink()
        self.state.mkdir()
        self.blocked_missing(2)
        self.state.rmdir()
        self.state.write_text("## Active Runs\n")
        self.clear_missing()
        (logs / "memory-usage.ndjson").unlink()
        logs.rmdir()
        logs.touch()
        self.blocked_missing(2)
        logs.unlink()
        logs.mkdir()
        self.clear_missing()
        for error in ("raise PermissionError", "raise check.subprocess.TimeoutExpired('ps', 10)"):
            self.processes([], error)
            self.unavailable()
        self.processes([(42, 0, "node", "other")])
        self.clear_missing()
        self.processes([(42, 0, "node", None)])
        self.unavailable()

    def test_missing_process_names_and_boundaries(self):
        self.missing_log()
        for name in ("node", "claude.exe", "codex", "node.exe", "claude", "codex.exe"):
            with self.subTest(name=name):
                self.processes([(-2, 0, name, "TASK-0012-R4")])
                self.clear_missing()
                self.processes([(-2, 0, name, "TASK-001-R4")])
                self.blocked_missing()
        path = self.target.as_posix()
        for spelling in [path, path.replace("/", "\\")] + ([path.swapcase()] if os.name == "nt" else []):
            with self.subTest(path=spelling):
                for suffix in ("-other", "2"):
                    self.processes([(-2, 0, "node", f'--cwd "{spelling}{suffix}"')])
                    self.clear_missing()
                self.processes([(-2, 0, "node", f'--cwd "{spelling}"')])
                self.blocked_missing()

    def test_missing_ancestors(self):
        self.missing_log()
        for parent in (-2, 0):
            self.processes([(-1, parent, "node", "TASK-001"), (-2, 0, "claude", "TASK-001")])
            if parent:
                self.clear_missing()
            else:
                self.blocked_missing()

    def test_missing_program_and_arguments(self):
        self.missing_log()
        for args, refused in (("TASK-001", self.blocked_missing), (None, self.unavailable)):
            self.processes([(-2, 0, "bash", args)])
            self.clear_missing()
            self.processes([(-2, 0, "node", args)])
            refused()

    def test_missing_drive_path(self):
        sys.path.insert(0, str(CHECK.parent))
        try:
            import dispatch_check as check
        finally:
            sys.path.pop(0)
        for prefix in ("\\\\?\\", "file:///"):
            self.assertTrue(check.names_path(prefix + "C:/tree", ["C:/tree"]))
            self.assertFalse(check.names_path(prefix + "xC:/tree", ["C:/tree"]))

    def test_missing_registered_spelling(self):
        self.missing_log()
        alias = self.root.as_posix() + "/../" + self.target.name
        self.processes([(-2, 0, "node", f"in {alias}. Skip")])
        self.clear_missing()
        self.register(alias)
        self.blocked_missing()
        for path in (alias, self.target.as_posix()):
            for suffix in (".old", ". Skip"):
                self.processes([(-2, 0, "node", f"in {path}{suffix}")])
                (self.clear_missing if suffix == ".old" else self.blocked_missing)()
        self.processes([])
        self.state.write_text(f"## Active Runs\n| r | in {alias}. Skip |\n", encoding="utf-8")
        self.blocked_missing()
        self.register(self.target)
        self.blocked_missing()
        self.state.write_text("## Active Runs\n", encoding="utf-8")
        self.clear_missing()

    def test_missing_section_boundaries(self):
        self.missing_log()
        header = "## Active Runs\n"
        row = f"| r | {self.target} |\n"
        for prefix, body in (("### Group\n", row), ("# Note\n", row),
                             ("text <!--\n", row + "-->\n"), ("<!--\n", row),
                             ("", row[1:]), ("", f"| r | in {self.target}. Skip |\n"),
                             ("~~~text\n## History\n~~~\n", row)):
            with self.subTest(prefix=prefix, body=body):
                self.state.write_text(header + prefix + "## History\n" + body, encoding="utf-8")
                self.clear_missing()
                self.state.write_text(header + prefix + body, encoding="utf-8")
                self.blocked_missing()
        for other in ("  <!--\n" + row + "-->\n", f"| r | {self.root} |\n"):
            self.state.write_text(header + other, encoding="utf-8")
            if other.startswith("|"):
                self.blocked_missing()
            else:
                self.clear_missing()
            self.state.write_text(header + row, encoding="utf-8")
            self.blocked_missing()

    def test_missing_parent_creation(self):
        self.missing_log()
        self.processes([(-1, 0, "node", "TASK-001", 9)])
        self.clear_missing()
        for created in (11, None):
            self.processes([(-1, 0, "node", "TASK-001", created)])
            self.blocked_missing()

    def test_missing_ps_output(self):
        self.missing_log()

        def snapshot(name, args):
            names = ["1 0 init"] + (["2 1 " + name] if name else [])
            commands = ["1 init"] + (["2 " + args] if args is not None else [])
            self.processes([], f"""check.ps_output = lambda fields: (
        {commands!r} if fields == 'pid=,args=' else {names!r})
    return check.unix_processes(check.Path(__file__).parent / "absent")""")

        for name, args in (("other node", "TASK-001"), (None, "TASK-001"), ("node", None)):
            snapshot(name, args)
            self.clear_missing()
            snapshot("node", "TASK-001")
            self.blocked_missing()
        snapshot("MainThread", "/bin/other TASK-001")
        self.clear_missing()
        snapshot("MainThread", "/bin/node TASK-001")
        self.blocked_missing()
        for args in ("[node]", "(node)", ""):
            snapshot("node", "other")
            self.clear_missing()
            snapshot("node", args)
            self.unavailable()

    def test_proc_processes(self):
        self.missing_log()
        proc = self.base / "proc"
        for pid in ("self", "1", "2"):
            (proc / pid).mkdir(parents=True)
            (proc / pid / "stat").write_bytes(b"1 (init) S 0")
        (proc / "1/cmdline").write_bytes(b"init\0")
        stat = proc / "2/stat"
        cmd = proc / "2/cmdline"
        self.processes([], f"""check.ps_output = lambda fields: sys.exit(99)
    sys.platform = "linux"
    return check.unix_processes(check.Path({str(proc)!r}))""")
        for name, first in (("claude", "other"), ("MainThread", "/bin/node"),
                            ("a ) (b) c", "/some dir/codex")):
            with self.subTest(name=name):
                stat.write_bytes(f"2 ({name}) S 1".encode())
                cmd.write_bytes(f"{first}\0other\0".encode())
                self.clear_missing()
                cmd.write_bytes(f"{first}\0{self.target}\0".encode())
                self.blocked_missing()
        cmd.write_bytes(f"other\0{self.target}\0".encode())
        self.clear_missing()
        stat.write_bytes(b"2 (node) S 1")
        self.blocked_missing()
        for state in ("Z", "X"):
            stat.write_bytes(f"2 (node) {state} 1".encode())
            self.clear_missing()
        stat.write_bytes(b"2 (node) S 1")
        self.blocked_missing()
        cmd.unlink()
        self.clear_missing()
        cmd.write_bytes(b"node\0")
        self.clear_missing()
        cmd.write_bytes(b"")
        self.unavailable()
        cmd.unlink()
        cmd.mkdir()
        self.unavailable()

    def test_no_process_source(self):
        self.missing_log()
        self.processes([], """def missing(fields):
        raise FileNotFoundError
    check.ps_output = missing
    return check.unix_processes(check.Path(__file__).parent / "absent")""")
        self.unavailable()
        self.state.write_text("## Active Runs\n| b | other |\n")
        self.blocked_missing()

    def test_proc_only_on_linux(self):
        self.missing_log()
        proc = self.base / "proc"
        for pid in ("self", "1"):
            (proc / pid).mkdir(parents=True)
            (proc / pid / "stat").write_bytes(b"1 (init) S 0")
        (proc / "1/cmdline").write_bytes(b"init\0")
        for platform, expect in (("linux", self.clear_missing), ("cygwin", self.unavailable),
                                 ("msys", self.unavailable)):
            with self.subTest(platform=platform):
                self.processes([], f"""def missing(fields):
        raise FileNotFoundError
    check.ps_output = missing
    sys.platform = {platform!r}
    return check.unix_processes(check.Path({str(proc)!r}))""")
                expect()

    @unittest.skipUnless(sys.platform == "linux" and Path("/proc/self/stat").is_file(), "requires procfs")
    def test_real_proc(self):
        self.missing_log()
        self.processes([], """check.ps_output = lambda fields: sys.exit(99)
    rows = list(check.unix_processes())
    assert any(row[:2] == (os.getpid(), os.getppid()) for row in rows)
    return [row for row in rows if row[0] == os.getpid()]""")
        self.clear_missing()

    def test_missing_invalid_process_row(self):
        self.missing_log()
        self.processes([(-2, 0, "node", "other", 1)])
        self.clear_missing()
        for row in (None, [-2, 0, "node", "other"], (-2, 0, None, "other", 1),
                    (-2, 0, "node", [], 1)):
            self.processes([row])
            self.unavailable()

    def test_readable_log_skips_process_list(self):
        self.missing_log()
        self.processes([], "raise AssertionError")
        self.write_events(self.start, self.end)
        self.assertNotIn("event_log", self.check("--preflight"))

    def test_missing_last_turn(self):
        self.missing_log()
        logs = self.src.parent / "logs"
        logs.mkdir()
        path = logs / "TASK-001-R2-executor.jsonl"
        other = logs / "TASK-0012-R2-executor.jsonl"
        other.touch()
        self.blocked_missing()
        other.write_text('{"type":"result"}\n', encoding="utf-8")
        self.clear_missing()
        for end in ("turn.completed", "turn.failed", "result"):
            finished = json.dumps({"type": end}) + "\n"
            for tail in ("", "\n", "{", '{"type":"turn.started"}\n', "[]",
                         '{"type":"result","value":NaN}'):
                with self.subTest(end=end, tail=tail):
                    path.write_text(finished + tail if tail else "", encoding="utf-8")
                    self.blocked_missing()
                    path.write_text(finished, encoding="utf-8")
                    self.clear_missing()

    def test_count_incomplete_starts(self):
        for fields in ({"job": "j"}, {}):
            start = dict(fields, type="agent.dispatched", worktree=str(self.target))
            other = dict(start, worktree=str(self.root))
            end = dict(fields, type="agent.exited")
            for pair in ((start, other), (other, start)):
                with self.subTest(pair=pair):
                    self.write_events(*pair, end)
                    self.refused("active_run", "apply_run_recovery")
                    self.write_events(*pair, end, end)
                    self.check("--preflight")
            for events in ((end, start), (start, dict(end, job="other"))):
                with self.subTest(events=events):
                    self.write_events(*events)
                    self.refused("active_run", "apply_run_recovery")
                    self.write_events(*events, end)
                    self.check("--preflight")

    def test_runless_starts_by_job(self):
        start_j = dict(type="agent.dispatched", job="j", worktree=str(self.root))
        end_j = dict(type="agent.exited", job="j")
        start_k = dict(start_j, job="k", worktree=str(self.target))
        other_k = dict(start_j, job="k")
        end_k = dict(end_j, job="k")
        events = (start_j, start_j, end_j, start_k, other_k, end_k)
        self.write_events(*events)
        self.refused("active_run", "apply_run_recovery")
        self.write_events(*events, end_k)
        self.check("--preflight")

    def test_runless_starts_after_closed_pair(self):
        start = dict(type="agent.dispatched", job="j", worktree=str(self.target))
        end = dict(type="agent.exited", job="j")
        events = (start, end, start, start, end)
        self.write_events(*events)
        self.refused("active_run", "apply_run_recovery")
        self.write_events(*events, end)
        self.check("--preflight")

    def test_registration_resolution_errors(self):
        correct = self.registry.read_text(encoding="utf-8")
        bad = self.base / "unresolvable"
        wrapper = self.base / "registration_error.py"
        for error in (OSError, RuntimeError, ValueError):
            with self.subTest(error=error):
                wrapper.write_text(f"""from pathlib import Path
import runpy
resolve = Path.resolve
def fail_one(path, *args, **kwargs):
    if path == Path({str(bad)!r}):
        raise {error.__name__}
    return resolve(path, *args, **kwargs)
Path.resolve = fail_one
runpy.run_path({str(CHECK)!r}, run_name="__main__")
""", encoding="utf-8")
                with patch(__name__ + ".CHECK", wrapper):
                    self.register(bad)
                    self.refused("worktree_mismatch", "check_worktree_registration")
                    with self.registry.open("a", encoding="utf-8") as rows:
                        rows.write(correct)
                    self.check("--preflight")

    def test_null_and_blank_fields(self):
        for field in ("job", "run"):
            start, end = self.start.copy(), self.end.copy()
            del start[field], end[field]
            for value in (None, "  "):
                with self.subTest(field=field, value=value):
                    self.write_events(dict(start, **{field: value}), self.end)
                    self.refused("active_run", "apply_run_recovery")
                    self.write_events(dict(start, **{field: value}), end)
                    self.check("--preflight")
                    self.write_events(start, dict(end, **{field: value}))
                    self.check("--preflight")

    def test_damaged_registration(self):
        correct = self.registry.read_text(encoding="utf-8")
        for path in ("bad\0path", "x" * 40000):
            with self.subTest(length=len(path)):
                self.register(path)
                self.refused("worktree_mismatch", "check_worktree_registration")
                with self.registry.open("a", encoding="utf-8") as rows:
                    rows.write(correct)
                self.check("--preflight")

    def test_state_row_only(self):
        self.check("--preflight")
        self.state.write_text(f"## Active Runs\n| run | {self.target} | log |\n", encoding="utf-8")
        self.check("--preflight")

    def test_nonterminal_events(self):
        for kind in ("agent.denied", "note", "report.ready"):
            with self.subTest(kind=kind):
                self.write_events(self.start, self.end)
                self.check("--preflight")
                self.write_events(self.start, dict(self.end, type=kind))
                self.refused("active_run", "apply_run_recovery")

    def test_registration(self):
        self.check("--preflight")
        for change in (dict(path=self.root), dict(branch="other"), dict(task="TASK-0010")):
            with self.subTest(change=change):
                self.register(**{"path": self.target, **change})
                self.refused("worktree_mismatch", "check_worktree_registration")
        self.registry.write_text("")
        self.refused("worktree_mismatch", "check_worktree_registration")
        self.registry.unlink()
        self.refused("worktree_mismatch", "check_worktree_registration")
        self.register(self.target)
        git(self.target, "switch", "--detach")
        self.refused("worktree_mismatch", "check_worktree_registration")

    def test_dirty_and_ignored(self):
        self.check("--preflight")
        private = self.target / "private.txt"
        private.touch()
        self.refused("uncommitted_changes", "commit_or_arbitrate")
        (self.root / ".git/info/exclude").write_text("private.txt\n")
        self.check("--preflight")
        (self.dst.parent / "tasks/TASK-001.md").write_text("changed")
        self.refused("uncommitted_changes", "commit_or_arbitrate")

    def test_resuming_roles(self):
        (self.src.parent / "tasks/TASK-001.md").write_text("## Status\n\nRESUMING\n")
        for role in ("EXECUTOR", "REVIEWER", "VERIFIER", "SCRIBE"):
            with self.subTest(role=role):
                self.check("--preflight", role=role)
                private = self.target / "private.txt"
                private.touch()
                if role == "EXECUTOR":
                    self.check("--preflight", role=role)
                else:
                    self.refused("uncommitted_changes", "commit_or_arbitrate", role)
                private.unlink()

    def test_status_failure(self):
        self.check("--preflight")
        directory = subprocess.check_output(["git", "-C", self.target, "rev-parse",
                                             "--absolute-git-dir"], text=True).strip()
        (Path(directory) / "index").write_bytes(b"broken")
        self.refused("inspection_failed", "check_environment", code=2)

    def test_preflight_order_and_exemptions(self):
        self.check("--preflight")
        (self.target / "private.txt").touch()
        self.registry.unlink()
        self.record(self.target)
        self.refused("active_run", "apply_run_recovery")
        self.assertEqual(self.check()["result"], "no_matching_entry")
        self.write_events(self.start, self.end)
        self.refused("worktree_mismatch", "check_worktree_registration")
        self.record(self.root)
        self.assertEqual(self.check("--preflight", target=self.root)["result"], "no_matching_entry")
        p = subprocess.run([sys.executable, CHECK, "TASK-001", "--role", "executor", "--preflight"],
                           cwd=self.root, env=self.env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        self.assertIn("no_matching_entry", p.stdout)

    def query(self, **fields):
        """What `memory.py recall --task` records for the current contract, once per contract text."""
        contract = self.src.parent / "tasks/TASK-001.md"
        row = dict(cmd="recall", action="task", job="", task="TASK-001",
                   contract=hashlib.sha256(contract.read_bytes()).hexdigest().upper(), items=[])
        row.update(fields)
        log = self.src.parent / "logs/memory-usage.ndjson"
        log.parent.mkdir(exist_ok=True)
        line = json.dumps(row) + "\n"
        if not log.exists() or line not in log.read_text(encoding="utf-8"):
            with log.open("a", encoding="utf-8") as stream:
                stream.write(line)

    def check(self, *args, code=0, target=None, role="EXECUTOR"):
        if "--preflight" in args and not code:
            self.query()
        p = subprocess.run([sys.executable, CHECK, "TASK-001", "--role", role,
                            "--target", target or self.target, "--json", *args],
                           cwd=self.root, env=self.env, capture_output=True, encoding="utf-8")
        self.assertEqual(p.returncode, code, p.stderr + p.stdout)
        self.assertNotIn("PRIVATE-CONTENT", p.stdout + p.stderr)
        self.assertNotIn(self.base.name, p.stdout + p.stderr)
        result = json.loads(p.stdout)
        self.assertNotIn("authorized", result)
        if code or "--preflight" not in args:
            self.assertNotIn("approval_template", result)
        return result

    def snapshot(self):
        return {p: p.read_bytes() for p in self.base.rglob("*") if p.is_file()}

    def test_trigger_scope_and_no_writes(self):
        for folder in (self.src, self.dst):
            entry(folder, paths="src/*.py")
            entry(folder, "other", roles="EXECUTOR")
            entry(folder, "ask-rule", triggers="ask")
            entry(folder, "unrelated", paths="docs/**")
            entry(folder, "hint", status="unverified", enforcement="hint")
        before = self.snapshot()
        data = self.check()
        self.assertEqual(data["result"], "consistent")
        self.assertEqual(data["next"], "review_authorization_scope")
        self.assertEqual([r["id"] for r in data["entries"]], ["scope-rule"])
        row = data["entries"][0]
        self.assertEqual(row["comparison"], "same")
        self.assertEqual(len(row["source_version"]), 12)
        self.assertEqual(row["source_version"], row["target_version"])
        self.assertEqual(before, self.snapshot())

    def test_target_gap_retains_control_evidence_without_copying(self):
        entry(self.src)
        before = self.snapshot()
        data = self.check(code=1)
        self.assertEqual(data["entries"][0]["comparison"], "target_missing")
        self.assertEqual(data["next"], "review_source_only")
        self.assertEqual(before, self.snapshot())

    def test_target_cannot_supply_missing_or_changed_control_evidence(self):
        entry(self.dst)
        self.assertEqual(self.check(code=1)["entries"][0]["comparison"], "source_missing")
        entry(self.src, body="narrowed")
        self.assertEqual(self.check(code=1)["entries"][0]["comparison"], "different")
        entry(self.src, status="obsolete")
        self.assertEqual(self.check(code=1)["entries"][0]["comparison"], "source_obsolete")

    def test_missing_default_and_explicit_user(self):
        self.assertNotIn("user_layer", self.check())
        self.user.rmdir()
        for args in ((), ("--preflight",)):
            self.assertEqual(self.check(*args)["user_layer"], "not_set_up")
            self.env["COLLAB_USER_MEMORY"] = str(self.user)
            data = self.check(*args, code=1)
            self.assertNotIn("user_layer", data)
            self.assertEqual((data["result"], data["next"]), ("source_unavailable", "resolve_evidence"))
            del self.env["COLLAB_USER_MEMORY"]

    def test_missing_user_contract_entries(self):
        self.user.rmdir()
        for folder in (self.src, self.dst):
            entry(folder, "held", triggers="other")
        git(self.target, "add", ".")
        git(self.target, "commit", "-qm", "entry")
        task = self.src.parent / "tasks/TASK-001.md"
        for group in ("Executor", "Shared", "Reviewer"):
            for eid in ("held", "private-absent"):
                task.write_text(f"## Relevant Memory\n\n- {group}: {eid}\n")
                refused = group != "Reviewer" and eid != "held"
                for args in ((), ("--preflight",)):
                    data = self.check(*args, code=int(refused))
                    self.assertEqual(data["user_layer"], "not_set_up")
                    if refused:
                        self.assertEqual((data["result"], data["next"]), ("source_unavailable", "resolve_evidence"))
                        self.assertNotIn(eid, json.dumps(data))

    def test_project_folder_and_text_recovery(self):
        self.user.rmdir()
        (self.src / "location.json").unlink()
        (self.dst / "location.json").unlink()
        git(self.target, "commit", "-qam", "use outside memory")
        self.env["COLLAB_PROJECT_MEMORY"] = str(self.base / "typo")
        for args in ((), ("--preflight",)):
            data = self.check(*args, code=1)
            self.assertEqual((data["result"], data["next"]), ("source_unavailable", "resolve_evidence"))
        del self.env["COLLAB_PROJECT_MEMORY"]
        first = subprocess.run(["git", "rev-list", "--max-parents=0", "HEAD"], cwd=self.root,
                               capture_output=True, text=True, check=True).stdout[:8]
        folder = self.user.parent / f"projects/control-{first}/memory"
        for args in ((), ("--preflight",)):
            data = self.check(*args, code=1)
            self.assertEqual((data["result"], data["next"]), ("source_unavailable", "create_project_memory"))
            p = subprocess.run([sys.executable, CHECK, "TASK-001", "--role", "EXECUTOR", *args],
                               cwd=self.root, env=self.env, capture_output=True, text=True)
            self.assertEqual(p.returncode, 1)
            self.assertIn("user_layer: not_set_up", p.stdout)
            self.assertIn("python scripts/collab/memory.py location --create", p.stdout)
        self.env["COLLAB_USER_MEMORY"] = str(self.user)
        self.assertEqual(self.check(code=1)["next"], "resolve_evidence")
        del self.env["COLLAB_USER_MEMORY"]
        folder.mkdir(parents=True)
        self.assertEqual(self.check()["sources"]["project"], "empty")
        folder.rmdir()
        folder.touch()
        data = self.check(code=1)
        self.assertEqual(data["sources"]["project"], "unreadable")
        self.assertEqual((data["result"], data["next"]), ("source_unavailable", "resolve_evidence"))

    def test_only_target_project_missing(self):
        (self.dst / "location.json").unlink()
        self.dst.rmdir()
        git(self.target, "commit", "-qam", "use outside memory")
        for args in ((), ("--preflight",)):
            data = self.check(*args, code=1)
            self.assertEqual((data["result"], data["next"]), ("target_unavailable", "create_project_memory"))

    def test_repo_setting_with_missing_folder(self):
        (self.src / "location.json").unlink()
        self.src.rmdir()
        self.env["COLLAB_PROJECT_MEMORY"] = "repo"
        self.assertEqual(self.check(code=1)["next"], "create_project_memory")

    def test_listed_entry_missing_in_target(self):
        task = self.src.parent / "tasks/TASK-001.md"
        entry(self.src, "held", triggers="other")
        for user in (True, False):
            if not user:
                self.user.rmdir()
            for group in ("Executor", "Shared", "Reviewer"):
                task.write_text(f"## Relevant Memory\n\n- {group}: held\n")
                for args in ((), ("--preflight",)):
                    with self.subTest(user=user, group=group, args=args):
                        if group == "Reviewer":
                            self.check(*args)
                            continue
                        data = self.check(*args, code=1)
                        self.assertEqual((data["result"], data["next"]), ("target_gap", "resolve_evidence"))
                        self.assertNotIn("held", json.dumps(data))
        task.write_text("## Relevant Memory\n\n- Executor: held\n")
        entry(self.dst, "held", triggers="other")
        git(self.target, "add", ".")
        git(self.target, "commit", "-qm", "bring the entry")
        for args in ((), ("--preflight",)):
            self.check(*args)

    def test_no_match_missing_id_and_source_outage(self):
        self.assertEqual(self.check()["result"], "no_matching_entry")
        self.assertEqual(self.check("--id", "absent", code=1)["entries"][0]["comparison"], "source_missing")
        self.env["COLLAB_HOME"] = "off"
        for folder in (self.src, self.dst):
            (folder / "location.json").write_text('{"location":"outside"}')
        self.assertEqual(self.check(code=1)["result"], "source_unavailable")

    def test_shared_external_store_and_explicit_id(self):
        outside = self.user.parent / "projects/example/memory"
        outside.mkdir(parents=True)
        for folder in (self.src, self.dst):
            (folder / "location.json").write_text('{"location":"outside","project_id":"example"}')
        entry(outside, enforcement="hint")
        self.assertEqual(self.check("--id", "scope-rule")["entries"][0]["comparison"], "same")
        (self.dst / "location.json").write_text('{"location":"outside","project_id":"other"}')
        self.assertFalse(self.check(code=1)["project_match"])

    def test_foreign_clone_with_identical_history(self):
        clone = self.base / "clone"
        git(self.base, "clone", "-q", self.root, clone)
        data = self.check(target=clone, code=1)
        self.assertFalse(data["project_match"])
        self.assertEqual(data["entries"], [])

    def test_multiple_replacements_report_only_current_version(self):
        for folder in (self.src, self.dst):
            entry(folder, "old", status="superseded", superseded_by="middle")
            entry(folder, "middle", status="superseded", supersedes="old", superseded_by="current")
            entry(folder, "current", supersedes="middle")
        data = self.check("--id", "old")
        row = next(r for r in data["entries"] if r["id"] == "old")
        self.assertEqual(row["effective_id"], "current")
        self.assertEqual(row["comparison"], "same")
        entry(self.dst, "old")
        self.assertNotEqual(self.check("--id", "old", code=1)["result"], "consistent")

    def test_archived_predecessor_keeps_the_chain(self):
        for folder in (self.src, self.dst):
            entry(folder, "old", status="superseded", superseded_by="new")
            entry(folder, "new", supersedes="old")
            entry(folder, "retired", status="obsolete")
        self.assertIn("source_obsolete", [r["comparison"] for r in self.check(code=1)["entries"]])
        for folder in (self.src, self.dst):
            (folder / "archive").mkdir()
            for eid in ("old", "retired"):
                (folder / f"{eid}.md").replace(folder / "archive" / f"{eid}.md")
        data = self.check()
        self.assertEqual((data["result"], [r["id"] for r in data["entries"]]), ("consistent", ["new"]))
        row = next(r for r in self.check("--id", "old")["entries"] if r["id"] == "old")
        self.assertEqual((row["effective_id"], row["comparison"]), ("new", "same"))
        self.assertIn("source_archived", [r["comparison"] for r in self.check("--id", "retired", code=1)["entries"]])
        # Moved in the control checkout only: both sides still end at the same entry.
        (self.dst / "archive/old.md").replace(self.dst / "old.md")
        self.assertEqual(self.check()["result"], "consistent")
        # The folder decides: a rule that was moved without a status change is not in force.
        (self.src / "new.md").replace(self.src / "archive/new.md")
        self.assertNotEqual(self.check(code=1)["result"], "consistent")

    def test_incomplete_and_circular_links(self):
        entry(self.src, "old", status="superseded", superseded_by="new")
        for case in ("missing", "one-way", "cycle"):
            with self.subTest(case=case):
                if case == "one-way":
                    entry(self.src, "new")
                if case == "cycle":
                    entry(self.src, "new", status="superseded", superseded_by="old", supersedes="old")
                    entry(self.src, "old", status="superseded", superseded_by="new", supersedes="new")
                data = self.check("--id", "old", code=1)
                self.assertEqual(data["entries"][-1]["comparison"], "source_broken_chain")

    def test_conflicting_and_duplicate_ids(self):
        entry(self.src, tags="conflicts-other")
        entry(self.src, "other")
        self.assertTrue(self.check(code=1)["conflicts"])
        entry(self.user)
        data = self.check("--id", "scope-rule", code=1)
        self.assertIn("source_ambiguous", [r["comparison"] for r in data["entries"]])

    def test_invalid_location_does_not_leak_paths(self):
        (self.src / "location.json").write_text('{"location":"PRIVATE-CONTENT"}')
        self.assertEqual(self.check(code=1)["result"], "source_unavailable")
        (self.src / "location.json").write_text("{")
        self.assertEqual(self.check(code=2)["result"], "invalid_location")

    def test_legacy_target_is_diagnosed_without_running_its_cli(self):
        cli = self.target / "scripts/collab/memory.py"
        cli.parent.mkdir(parents=True)
        cli.write_text('raise RuntimeError("PRIVATE-CONTENT")\nsub.add_parser("search")\n'
                       'sub.add_parser("list")\nsub.add_parser("lint")\n')
        before = self.snapshot()
        data = self.check(code=1)
        self.assertEqual(data["target_sources"]["cli"], "unsupported")
        self.assertEqual(before, self.snapshot())

    def test_unreadable_store_and_disabled_layer(self):
        self.env["COLLAB_PROJECT_MEMORY"] = str(self.src / "location.json")
        data = self.check(code=1)
        self.assertEqual(data["sources"]["project"], "unreadable")
        self.env.pop("COLLAB_PROJECT_MEMORY")
        self.env["COLLAB_USER_MEMORY"] = "off"
        self.assertEqual(self.check()["sources"]["user"], "disabled")

    def test_untrusted_entry_metadata_does_not_expose_paths(self):
        entry(self.src, id=str(self.base / "private"), roles="")
        data = self.check(code=1)
        self.assertEqual(data["sources"]["project"], "invalid")

    def test_shallow_history_without_explicit_project_id(self):
        # A linked worktree shares Git's shallow boundary.
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.root)
        (self.root / ".git/shallow").write_bytes(head)
        data = self.check(code=1)
        self.assertEqual(data["sources"]["project"], "shallow")
        self.assertIsNone(data["project_match"])

    def test_unavailable_checkout_names_side_without_printing_path(self):
        for side in ("source", "target"):
            data = self.check("--" + side, str(self.base / "PRIVATE-CONTENT"), code=2)
            self.assertIsNone(data["project_match"])
            self.assertEqual(data[side + "_git"], "missing")

    def test_external_directory_override_preserves_git_identity(self):
        folder = self.base / "shared store"
        folder.mkdir()
        entry(folder)
        self.env["COLLAB_PROJECT_MEMORY"] = str(folder)
        data = self.check()
        self.assertTrue(data["project_match"])
        self.assertEqual(data["entries"][0]["comparison"], "same")

    def test_replaced_id_after_target_rename_is_not_a_current_grant(self):
        entry(self.src, "old", status="superseded", superseded_by="new")
        entry(self.src, "new", supersedes="old")
        entry(self.dst, "old")
        data = self.check(code=1)
        row = next(r for r in data["entries"] if r["id"] == "old")
        self.assertEqual(row["effective_id"], "new")
        self.assertEqual(row["target_effective_id"], "old")
        self.assertEqual(row["comparison"], "different")

    def test_disabled_outside_store_is_not_an_empty_search(self):
        self.env["COLLAB_HOME"] = "off"
        (self.src / "location.json").write_text('{"location":"outside"}')
        self.assertEqual(self.check(code=1)["sources"]["project"], "disabled")

    def test_legacy_reference_follows_migrated_entry(self):
        for folder in (self.src, self.dst):
            entry(folder, "new", supersedes="M-001")
        row = next(r for r in self.check("--id", "M-001")["entries"] if r["id"] == "M-001")
        self.assertEqual(row["effective_id"], "new")

    def test_same_checkout_no_target_or_vendor_argument(self):
        entry(self.src)
        p = subprocess.run([sys.executable, CHECK, "TASK-001", "--source", self.root,
                            "--role", "reviewer"], cwd=self.base, env=self.env,
                           capture_output=True, encoding="utf-8")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("scope-rule same", p.stdout)
        self.assertNotIn("PRIVATE-CONTENT", p.stdout)

    def test_preflight_template_does_not_infer_a_grant(self):
        empty = self.check("--preflight")
        self.assertEqual(empty["next"], "check_other_evidence")
        draft = empty["approval_template"]
        for field in ("[project]", "[job]", "[round/attempt]", "[tool]", "[recipient]",
                      "[purpose]", "[data]", "[exclusions]", "[existing/new]", "[basis]", "[limits]"):
            self.assertIn(field, draft)
        entry(self.src)
        gap = self.check("--preflight")
        self.assertEqual(gap["next"], "review_source_only")
        self.assertEqual(gap["approval_template"], draft)
        self.assertNotIn("scope-rule", draft)
        self.assertNotIn(gap["entries"][0]["source_version"], draft)

    def contract_memory(self, reasons, next_step="review_contract_memory", role="EXECUTOR"):
        data = self.check("--preflight", role=role, code=1)
        self.assertEqual((data["result"], data["next"], data["reasons"]), ("contract_memory", next_step, reasons))
        return data

    def test_preflight_needs_the_contract_lookup(self):
        for role in ("EXECUTOR", "REVIEWER", "VERIFIER"):
            data = self.contract_memory(["missing_query"], "recall_task", role)
            self.assertEqual(data["command"], "python scripts/collab/memory.py recall --task TASK-001")
        self.assertEqual(self.check()["result"], "no_matching_entry")  # the comparison alone needs no lookup
        p = subprocess.run([sys.executable, CHECK, "TASK-001", "--role", "SCRIBE", "--target", self.target, "--preflight"],
                           cwd=self.root, env=self.env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)  # a scribe has no list of its own in a contract
        for wrong in (dict(contract="OLD"), dict(task="TASK-002"), dict(job="other"), dict(action="general")):
            self.query(**wrong)
            self.contract_memory(["missing_query"], "recall_task")
        self.query()
        self.check("--preflight")
        self.query(job="J-1")
        (self.src.parent / "STATE.md").write_text("## Current Job\n\nJ-2\n", encoding="utf-8")
        self.contract_memory(["missing_query"], "recall_task")
        (self.src.parent / "STATE.md").write_text("## Current Job\n\n`J-1`\n", encoding="utf-8")
        self.check("--preflight")

    def test_printed_lookup_makes_the_preflight_pass(self):
        (self.src.parent / "STATE.md").write_text("## Current Job\n\nJ-1\n", encoding="utf-8")
        (self.src.parent / "tasks/TASK-001-notes.md").write_text("another file of the task\n")
        cmd = [sys.executable, CHECK, "TASK-001", "--role", "EXECUTOR", "--target", self.target, "--preflight"]
        p = subprocess.run(cmd, cwd=self.root, env=self.env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("reasons: missing_query", p.stdout)
        line = next(x for x in p.stdout.splitlines() if x.startswith("python scripts/collab/memory.py recall"))
        self.assertFalse((self.src.parent / "logs").exists())
        r = subprocess.run([sys.executable, "-B", CHECK.with_name("memory.py"), *line.split()[2:]],
                           cwd=self.root, env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        p = subprocess.run(cmd, cwd=self.root, env=self.env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_preflight_refuses_a_bad_worker_list(self):
        contract = self.src.parent / "tasks/TASK-001.md"
        for folder in (self.src, self.dst):
            entry(folder, "disk-check", roles="EXECUTOR", triggers="upgrade")
            entry(folder, "gone", roles="EXECUTOR", triggers="other", status="obsolete")
        git(self.target, "add", ".")
        git(self.target, "commit", "-qm", "entries")
        head = "## Memory Triggers\n\n- upgrade: AC1\n\n## Relevant Memory\n\n- Executor: "
        for ids, reasons in (("None", ["required_not_listed"]), ("disk-check, absent", ["listed_not_active"]),
                             ("disk-check, gone", ["listed_not_active"]), ("gone", ["required_not_listed", "listed_not_active"])):
            with self.subTest(ids=ids):
                contract.write_text(head + ids + "\n")
                self.query()
                data = self.contract_memory(reasons)
                for private in ("absent", "gone", "disk-check"):
                    self.assertNotIn(private, json.dumps(data))
        contract.write_text(head + "disk-check\n")
        self.query()
        self.check("--preflight")

    def test_preflight_compares_the_listed_entries(self):
        fields = dict(roles="EXECUTOR", triggers="upgrade")
        contract = self.src.parent / "tasks/TASK-001.md"
        contract.write_text("## Memory Triggers\n\n- upgrade: AC1\n\n## Relevant Memory\n\n- Executor: disk-check\n")
        entry(self.src, "disk-check", **fields)
        archive = self.dst / "archive"
        archive.mkdir(parents=True)

        def commit():
            git(self.target, "add", "-A")
            git(self.target, "commit", "-qm", "entries")
        self.query()
        entry(archive, "disk-check", status="obsolete", **fields)
        commit()
        data = self.check("--preflight", code=1)
        self.assertEqual(data["result"], "target_gap")
        self.assertIn("disk-check", [e["id"] for e in data["entries"]])
        (archive / "disk-check.md").unlink()
        for change, result in ((dict(status="obsolete"), "target_gap"), (dict(status="superseded", superseded_by="x"), "target_gap"),
                               (dict(body="older text"), "discrepancy")):
            with self.subTest(change=change):
                entry(self.dst, "disk-check", **{**fields, **change})
                commit()
                self.assertEqual(self.check("--preflight", code=1)["result"], result)
        entry(self.dst, "disk-check", **fields)
        commit()
        self.check("--preflight")

    def test_preflight_only_reports_harmless_differences_of_listed_entries(self):
        contract = self.src.parent / "tasks/TASK-001.md"
        contract.write_text("## Memory Triggers\n\n- upgrade: AC1\n\n## Relevant Memory\n\n- Executor: disk-check, tip\n")
        rule = dict(roles="EXECUTOR", triggers="upgrade")
        tip = dict(roles="EXECUTOR", triggers="other", enforcement="hint", status="unverified")
        self.dst.mkdir(parents=True, exist_ok=True)
        for folder in (self.src, self.dst):
            entry(folder, "disk-check", **rule)
            entry(folder, "tip", **tip)
        git(self.target, "add", "-A")
        git(self.target, "commit", "-qm", "entries")
        self.query()
        self.assertNotIn("listed_differences", self.check("--preflight"))
        for change, stops, listed in (((("disk-check", dict(rule, verified="2030-01-01", evidence="run 7")),), False, ["disk-check"]),
                                      ((("tip", dict(tip, body="new text")),), False, ["tip"]),
                                      ((("disk-check", dict(rule, summary="Other rule")),), True, []),
                                      ((("disk-check", dict(rule, body="new text")), ("tip", dict(tip, body="new text"))), True, ["tip"])):
            with self.subTest(change=change):
                for eid, fields in change:
                    entry(self.src, eid, **fields)
                data = self.check("--preflight", code=int(stops))
                self.assertEqual(data.get("listed_differences", []), listed)
                if stops:
                    self.assertEqual(data["result"], "discrepancy")
                    self.assertEqual([e["comparison"] for e in data["entries"] if e["id"] == "disk-check"], ["different"])
                entry(self.src, "disk-check", **rule)
                entry(self.src, "tip", **tip)
        entry(self.dst, "disk-check", **dict(rule, enforcement="hint"))  # there it is no rule any more
        git(self.target, "commit", "-qam", "weaker")
        self.assertEqual(self.check("--preflight", code=1)["result"], "discrepancy")

    def test_preflight_allows_only_coordinator_gap_for_local_review(self):
        entry(self.src)
        self.query()
        before = self.snapshot()
        data = self.check("--preflight")
        self.assertEqual(data["result"], "target_gap")
        self.assertEqual(data["next"], "review_source_only")
        self.assertEqual(before, self.snapshot())
        entry(self.src, roles="ORCHESTRATOR, EXECUTOR")
        self.assertEqual(self.check("--preflight", code=1)["next"], "resolve_evidence")
        entry(self.src, status="obsolete")
        self.assertEqual(self.check("--preflight", code=1)["entries"][0]["comparison"], "source_obsolete")

    def test_preflight_rejects_coordinator_rule_in_worker_contract(self):
        entry(self.src)
        contract = self.root / ".ai-collab/tasks/TASK-001.md"
        contract.write_text("## Relevant Memory\n\n- Shared: scope-rule\n")
        for present in (False, True):
            if present:
                entry(self.dst)
                git(self.target, "add", ".")
                git(self.target, "commit", "-qm", "worker rule")
            result = self.check("--preflight", code=1)
            self.assertEqual(result["result"], "coordinator_rule_assigned")

    def test_direct_preflight_rechecks_every_role_after_change(self):
        # Shipped framework lessons use the legacy format without trigger fields.
        lessons = self.root / ".ai-collab/improve/LESSONS.md"
        lessons.parent.mkdir()
        lessons.write_text("# Lessons\n\n### F-001 Example\n- Status: validated-framework\n")
        entry(self.src)
        entry(self.dst)
        git(self.target, "add", ".")
        git(self.target, "commit", "-qm", "worker rule")
        for role in ("EXECUTOR", "REVIEWER", "VERIFIER", "SCRIBE"):
            with self.subTest(role=role):
                data = self.check("--preflight", role=role)
                self.assertEqual(data["role"], role)
                self.assertIn(f"TASK-001 [round/attempt] {role}", data["approval_template"])
        entry(self.src, body="narrower")
        self.assertEqual(self.check("--preflight", role="VERIFIER", code=1)["result"], "discrepancy")
