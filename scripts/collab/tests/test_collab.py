"""Unit tests for scripts/collab (run: python -m unittest discover -s scripts/collab/tests -v).

All data here is synthetic and built inside temporary folders.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
COLLAB = HERE.parent
# Tests build their own repos; a ledger override from the caller's shell must not leak in (found by IP-0006 attempt 1).
os.environ.pop("COLLAB_IMPROVE_DIR", None)
sys.path.insert(0, str(COLLAB))
sys.path.insert(0, str(COLLAB / "bench"))

import _collab as C  # noqa: E402
import attribution  # noqa: E402
import context_guard  # noqa: E402
import detect  # noqa: E402
import evaluate  # noqa: E402
import event  # noqa: E402
import fwversion  # noqa: E402
import ignored_diff  # noqa: E402
import memory  # noqa: E402
import metrics  # noqa: E402
import release_evidence  # noqa: E402
import summarize  # noqa: E402

FRAMEWORK = COLLAB.parents[1]


GIT_ID = ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]


def git(root: Path, *args):
    return subprocess.run(["git", *GIT_ID, "-C", str(root), *args], check=True, capture_output=True, text=True)


def make_repo(td: Path) -> Path:
    subprocess.run(["git", "init", "-q", "-b", "main", str(td)], check=True)
    (td / ".ai-collab" / "improve").mkdir(parents=True)
    for name in ("event-types.json", "gate.json", "budgets.json", "detectors.json"):
        (td / ".ai-collab" / "improve" / name).write_text((FRAMEWORK / ".ai-collab" / "improve" / name).read_text(encoding="utf-8"), encoding="utf-8")
    (td / ".ai-collab" / "improve" / "templates").mkdir()
    (td / ".ai-collab" / "improve" / "templates" / "PROPOSAL_TEMPLATE.md").write_text(
        (FRAMEWORK / ".ai-collab" / "improve" / "templates" / "PROPOSAL_TEMPLATE.md").read_text(encoding="utf-8"), encoding="utf-8")
    return td


class ParseTs(unittest.TestCase):
    def test_variants(self):
        self.assertIsNotNone(C.parse_ts("2026-11-25T19:07:04.9164541+08:00"))  # PowerShell 7 digits
        self.assertIsNotNone(C.parse_ts("2026-11-14T15:05:22Z"))
        self.assertIsNotNone(C.parse_ts("2026-11-14 23:40:00+08:00"))
        self.assertIsNone(C.parse_ts("YYYY-MM-DDT00:00:00Z"))
        self.assertIsNone(C.parse_ts("yesterday"))


class EventTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = make_repo(Path(self.td.name))

    def tearDown(self):
        self.td.cleanup()

    def denial(self, *args, code=0):
        p = subprocess.run([sys.executable, "-B", str(COLLAB / "event.py"), "denial",
                            "--job", "JOB-1", *args], cwd=self.root, capture_output=True, encoding="utf-8")
        self.assertEqual(p.returncode, code, p.stderr)
        if code == 0:
            return json.loads(p.stdout)

    def test_denial_causes_give_distinct_actions_without_guessing(self):
        for cause, keyword in (("authorization", "missing"), ("platform", "existing"),
                               ("sandbox", "path"), ("agent_tool", "profile"),
                               ("guard_timeout", "timeout"), ("guard_block", "rule"),
                               ("syntax", "syntax"), ("task_scope", "round"), ("unknown", "evidence")):
            with self.subTest(cause=cause):
                row = self.denial(cause)
                self.assertEqual(row["type"], "decision.recorded")
                self.assertEqual(row["cause"], cause)
                self.assertIn(keyword, row["summary"].lower())
                for field in ("stage", "started", "transferred", "side_effects"):
                    self.assertEqual(row[field], "unknown")

    def test_denial_after_success_keeps_attempts_and_effects_separate(self):
        path = self.root / ".ai-collab/events.ndjson"
        first = event.build_event(self.root, "agent.exited", "success", "ORCHESTRATOR",
                                  "TASK-001", "JOB-1", 1, {"run": "first", "exit_code": 0})
        event.append(path, first)
        ids = ["--task", "TASK-001", "--round", "1", "--role", "VERIFIER", "--agent", "example"]
        row = self.denial("platform", *ids, "--run", "second", "--stage", "prelaunch", "--started", "no",
                          "--transferred", "no", "--side-effects", "unknown")
        self.assertEqual(row["type"], "agent.denied")
        self.assertEqual((row["run"], row["role"], row["agent"]), ("second", "VERIFIER", "example"))
        self.assertEqual((row["started"], row["transferred"], row["side_effects"]), ("no", "no", "unknown"))
        live = self.denial("agent_tool", *ids, "--run", "third", "--stage", "execution",
                           "--started", "yes", "--transferred", "unknown", "--side-effects", "yes")
        self.assertEqual((row["stage"], live["stage"]), ("prelaunch", "execution"))
        self.assertEqual((live["started"], live["transferred"], live["side_effects"]), ("yes", "unknown", "yes"))
        self.assertEqual([json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()],
                         [first, row, live])
        self.assertEqual(event.check(self.root, path)["anomalies"], 0)

    def test_invalid_denial_never_appends(self):
        path = self.root / ".ai-collab/events.ndjson"
        event.append(path, event.build_event(self.root, "agent.denied", "legacy", "ORCHESTRATOR"))
        before = path.read_bytes()
        for args in (("other",), ("platform", "--run", "missing-role"), ("syntax", "--round", "0"),
                     ("sandbox", "--task", "private/path"), ("unknown", "--transferred", "maybe"),
                     ("unknown", "--set", "raw=PRIVATE-CONTENT"), ("agent_tool", "--role", "EXECUTOR"),
                     ("platform", "--stage", "prelaunch", "--started", "yes"),
                     ("agent_tool", "--stage", "execution", "--started", "no")):
            with self.subTest(args=args):
                self.denial(*args, code=2)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(event.check(self.root, path)["anomalies"], 0)

    def test_alias_is_canonicalised(self):
        ev = event.build_event(self.root, "merge.done", "merged", "ORCHESTRATOR")
        self.assertEqual(ev["type"], "task.merged")
        self.assertEqual(ev["alias_of"], "merge.done")
        self.assertIsNotNone(C.parse_ts(ev["ts"]))

    def test_unknown_type_refused_unless_allowed(self):
        with self.assertRaises(ValueError):
            event.build_event(self.root, "made.up", "x", "ORCHESTRATOR")
        self.assertEqual(event.build_event(self.root, "made.up", "x", "ORCHESTRATOR", allow_new=True)["type"], "made.up")

    def test_cannot_override_timestamp_via_set(self):
        with self.assertRaises(ValueError):
            event.build_event(self.root, "note", "x", "ORCHESTRATOR", extra={"ts": "2020-01-01T00:00:00Z"})

    def test_append_repairs_missing_newline_and_check_counts(self):
        path = self.root / ".ai-collab" / "events.ndjson"
        path.write_text('{"ts":"YYYY","type":"merge.done","actor":"ORCHESTRATOR","summary":"old"}', encoding="utf-8")
        event.append(path, event.build_event(self.root, "note", "new", "ORCHESTRATOR"))
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        res = event.check(self.root, path)
        self.assertEqual(res["parse_errors"], [])
        self.assertEqual(res["alias_types"], {"merge.done": 1})
        self.assertEqual(len(res["bad_ts"]), 1)

    def test_tool_lines_are_marked_and_hand_written_lines_counted(self):
        """Framework 1.2.5 (IP-0005): `add` marks its lines; lines without the mark after the first marked
        line are hand-written, older ones predate the mark; --strict fails on them."""
        path = self.root / ".ai-collab" / "events.ndjson"
        hand = '{"ts":"2026-12-01T10:00:00+08:00","type":"note","actor":"ORCHESTRATOR","summary":"%s"}\n'
        path.write_text(hand % "before the mark", encoding="utf-8")
        ev = event.build_event(self.root, "note", "tool", "ORCHESTRATOR")
        self.assertEqual(ev["via"], "event.py")
        with self.assertRaises(ValueError):
            event.build_event(self.root, "note", "x", "ORCHESTRATOR", extra={"via": "event.py"})
        event.append(path, ev)
        res = event.check(self.root, path)
        self.assertEqual((res["tool_written"], res["hand_written"], res["lines_since_mark"], res["anomalies"]), (1, [], 1, 0))
        with path.open("a", encoding="utf-8") as fh:
            fh.write(hand % "after the mark")
            fh.write("{not json\n")
        event.append(path, event.build_event(self.root, "note", "tool again", "ORCHESTRATOR"))
        res = event.check(self.root, path)
        self.assertEqual((res["tool_written"], res["hand_written"], res["lines_since_mark"]), (2, [3, 4], 4))
        self.assertEqual(res["anomalies"], 1)  # the unparseable line only: a hand-written line is not an anomaly

    def test_add_run_fields(self):
        import contextlib
        import io
        path = self.root / ".ai-collab" / "events.ndjson"
        path.touch()
        for kind in ("agent.dispatched", "agent.exited", "agent.failed", "agent.not_started", "agent.completed"):
            for fields, missing in ((["--job", "j", "--set", "run=r"], ()),
                                    (["--set", "run=r"], ("job",)), (["--job", "j"], ("run",)),
                                    (["--job", " ", "--set", "run=r"], ("job",)),
                                    (["--job", "j", "--set", "run= "], ("run",)),
                                    ([], ("job", "run")),
                                    (["--allow-incomplete"], ("job", "run") if kind == "agent.dispatched" else ())):
                with self.subTest(kind=kind, fields=fields), mock.patch.object(C, "repo_root", return_value=self.root), \
                        contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
                    before = path.read_bytes()
                    if kind == "agent.dispatched":
                        fields = [*fields, "--set", "worktree=worker"]
                    code = event.main(["add", kind, "test", "--file", str(path), *fields])
                    self.assertEqual(code, 2 if missing else 0)
                    if missing:
                        for field in missing:
                            self.assertIn(field, err.getvalue())
                        self.assertEqual(path.read_bytes(), before)
                    else:
                        self.assertEqual(len(path.read_bytes().splitlines()), len(before.splitlines()) + 1)

    def test_add_start_worktree(self):
        import contextlib
        import io
        path = self.root / ".ai-collab" / "events.ndjson"
        path.touch()
        with mock.patch.object(C, "repo_root", return_value=self.root), contextlib.redirect_stdout(io.StringIO()):
            for kind in ("agent.dispatched", "task.dispatched"):
                args = ["add", kind, "test", "--file", str(path), "--job", "j", "--set", "run=r"]
                for fields in ([], ["--set", "worktree= \t"], ["--allow-incomplete"]):
                    with self.subTest(kind=kind, fields=fields), contextlib.redirect_stderr(io.StringIO()) as err:
                        before = path.read_bytes()
                        self.assertEqual(event.main(args + fields), 2)
                        self.assertIn("worktree", err.getvalue())
                        self.assertEqual(path.read_bytes(), before)
                self.assertEqual(event.main(args + ["--set", "worktree=worker"]), 0)
                start = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
                self.assertEqual((start["type"], start["worktree"]), ("agent.dispatched", "worker"))
                self.assertEqual(event.main(["add", "agent.exited", *args[2:]]), 0)

    def test_strict_fails_on_hand_written_lines_alone(self):
        import contextlib
        import io
        path = self.root / ".ai-collab" / "events.ndjson"
        event.append(path, event.build_event(self.root, "note", "tool", "ORCHESTRATOR"))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(event.main(["check", "--file", str(path), "--strict"]), 0)
        with path.open("a", encoding="utf-8") as fh:
            fh.write('{"ts":"2026-12-01T10:00:00+08:00","type":"note","actor":"ORCHESTRATOR","summary":"by hand"}\n')
        res = event.check(self.root, path)
        self.assertEqual((res["anomalies"], res["hand_written"]), (0, [2]))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            loose = event.main(["check", "--file", str(path)])
            strict = event.main(["check", "--file", str(path), "--strict"])
        self.assertEqual((loose, strict), (0, 1))
        self.assertIn("hand_written=1 (lines 2)", out.getvalue())

    def test_vocabulary_additions_of_1_2_5(self):
        """Types the pilot's orchestrator needed after the trial (IP-0005, HUMAN_OWNER 2026-12-14)."""
        for t in ("verification.ready", "human.feedback", "cleanup.done", "arbitration.done", "branch.created", "task.updated"):
            self.assertEqual(event.build_event(self.root, t, "x", "ORCHESTRATOR")["type"], t)
        self.assertEqual(event.build_event(self.root, "close.push", "x", "ORCHESTRATOR")["type"], "branch.pushed")
        self.assertEqual(event.build_event(self.root, "task.drafted", "x", "ORCHESTRATOR")["type"], "task.created")

    def test_a_clarification_stop_must_say_why(self):
        """Framework 1.2.6 (IP-0002 option D): a stop carries `status` and a reason code, on the executor's
        report.ready and on the orchestrator's agent.exited, so metrics.py can split stops by cause."""
        import contextlib
        import io
        stop = {"status": "NEEDS_CLARIFICATION"}
        for etype, actor in (("report.ready", "EXECUTOR"), ("agent.exited", "ORCHESTRATOR"), ("agent.completed", "ORCHESTRATOR")):
            with self.assertRaises(ValueError):  # the words in the summary alone cannot be counted reliably
                event.build_event(self.root, etype, "NEEDS_CLARIFICATION zero-count segments", actor)
            with self.assertRaises(ValueError):
                event.build_event(self.root, etype, "stopped", actor, extra=stop)
            with self.assertRaises(ValueError):
                event.build_event(self.root, etype, "stopped", actor, extra=dict(stop, reason="scpe"))
            for reason in event.STOP_REASONS:
                ev = event.build_event(self.root, etype, "NEEDS_CLARIFICATION: fixtures", actor, extra=dict(stop, reason=reason))
                self.assertEqual((ev["status"], ev["reason"]), ("NEEDS_CLARIFICATION", reason))
        self.assertEqual(event.STOP_REASONS, ("scope", "spec", "other"))
        with self.assertRaises(ValueError):  # wherever the status is stated, not only on the two run-end types
            event.build_event(self.root, "task.blocked", "x", "EXECUTOR", extra=stop)
        # A run that did not stop may mention an earlier stop once it states its own status.
        ev = event.build_event(self.root, "agent.exited", "REPORT_READY after NEEDS_CLARIFICATION D-1", "ORCHESTRATOR",
                               extra={"status": "REPORT_READY"})
        self.assertNotIn("reason", ev)
        self.assertEqual(event.build_event(self.root, "note", "NEEDS_CLARIFICATION seen in TASK-001", "ORCHESTRATOR")["type"], "note")
        # Replaying events written before the rule (bench/events.py) must not count them as lost.
        old = event.build_event(self.root, "agent.exited", "NEEDS_CLARIFICATION upgrade order", "ORCHESTRATOR", stop_rule=False)
        self.assertNotIn("status", old)
        path = self.root / ".ai-collab" / "events.ndjson"
        with contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(C, "repo_root", return_value=self.root):
            refused = event.main(["add", "agent.exited", "NEEDS_CLARIFICATION", "--file", str(path),
                                  "--job", "j", "--set", "run=r"])
            ok = event.main(["add", "agent.exited", "NEEDS_CLARIFICATION", "--file", str(path),
                             "--job", "j", "--set", "run=r", "--set", "status=NEEDS_CLARIFICATION", "--set", "reason=spec"])
        self.assertEqual((refused, ok), (2, 0))
        self.assertIn("--set reason=<scope|spec|other>", err.getvalue())
        self.assertEqual(len(path.read_text(encoding="utf-8").splitlines()), 1)  # the refused event was not written


class SummarizeTests(unittest.TestCase):
    def test_short_output_passes_through(self):
        out = summarize.summarize("ok\nAll tests passed!", 0)
        self.assertIn("shown in full", out)
        self.assertIn("All tests passed!", out)

    def test_failure_headers_never_dropped_for_space(self):
        noise = [f"#{i} package:foo/bar.dart error handler frame" for i in range(3000)]
        fails = [f"00:0{i % 10} +1 -{i}: test number {i} [E]" for i in range(150)]
        text = "\n".join(noise[:1500] + fails + noise[1500:])
        out = summarize.summarize(text, 1)
        for f in fails:
            self.assertIn(f, out)
        self.assertLess(len(out), len(text) / 3)

    def test_failed_without_signal_prints_tail(self):
        text = "\n".join(f"line {i}" for i in range(500))
        out = summarize.summarize(text, 3)
        self.assertIn("line 499", out)
        self.assertIn("line 440", out)
        self.assertIn("no recognised signal", out)

    def test_run_passes_exit_code_and_keeps_log(self):
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "x.log"
            code = summarize.main(["run", "--log", str(log), "--", sys.executable, "-c", "import sys; print('boom Error: bad'); sys.exit(4)"])
            self.assertEqual(code, 4)
            self.assertIn("boom Error: bad", log.read_text(encoding="utf-8"))


class EvaluateTests(unittest.TestCase):
    gate = {"rules": {"min_samples_default": 20, "data_kinds_capped_at_conditional": ["estimated", "simulated"], "partial_target_success": "Conditional"}}
    spec = {"min_samples": 10, "data_kind": "measured",
            "targets": [{"metric": "bytes", "direction": "decrease", "min_change": 50, "mode": "rel"}],
            "guardrails": [{"metric": "recall", "min": 1.0}]}

    def j(self, base, cand, spec=None, ok=True):
        return evaluate.judge(spec or self.spec, base, cand, self.gate, ok)["verdict"]

    def test_accept(self):
        self.assertEqual(self.j({"samples": 20, "bytes": 100, "recall": 1}, {"samples": 20, "bytes": 40, "recall": 1}), "Accepted")

    def test_guardrail_rejects_even_with_big_gain(self):
        self.assertEqual(self.j({"samples": 20, "bytes": 100, "recall": 1}, {"samples": 20, "bytes": 1, "recall": 0.99}), "Rejected")

    def test_too_few_samples_inconclusive(self):
        self.assertEqual(self.j({"samples": 5, "bytes": 100, "recall": 1}, {"samples": 5, "bytes": 40, "recall": 1}), "Inconclusive")

    def test_estimated_capped(self):
        spec = dict(self.spec, data_kind="estimated")
        self.assertEqual(self.j({"samples": 20, "bytes": 100, "recall": 1}, {"samples": 20, "bytes": 40, "recall": 1}, spec), "Conditional")

    def test_target_missing_value_is_partial(self):
        spec = dict(self.spec, targets=self.spec["targets"] + [{"metric": "pilot", "direction": "decrease", "min_change": 10}])
        self.assertEqual(self.j({"samples": 20, "bytes": 100, "recall": 1, "pilot": 5}, {"samples": 20, "bytes": 40, "recall": 1}, spec), "Conditional")

    def test_moved_goalposts_rejected(self):
        self.assertEqual(self.j({"samples": 20, "bytes": 100, "recall": 1}, {"samples": 20, "bytes": 40, "recall": 1}, ok=False), "Rejected")

    def test_freeze_then_edit_spec_is_rejected_end_to_end(self):
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(Path(td))
            ex = root / ".ai-collab" / "improve" / "experiments" / "IP-0001"
            ex.mkdir(parents=True)
            (root / ".ai-collab" / "improve" / "proposals").mkdir()
            (root / ".ai-collab" / "improve" / "proposals" / "IP-0001.md").write_text("# IP-0001 x\n- Status: `EXPERIMENTING`\n", encoding="utf-8")
            C.write_json(ex / "spec.json", self.spec)
            C.write_json(ex / "baseline.json", {"samples": 20, "bytes": 100, "recall": 1})
            cwd = os.getcwd()
            os.chdir(root)
            try:
                self.assertEqual(evaluate.freeze(root, "IP-0001"), 0)
                C.write_json(ex / "candidate.json", {"samples": 20, "bytes": 40, "recall": 1})
                evaluate.run(root, "IP-0001")
                # Not yet committed on the trusted ref: capped.
                self.assertEqual(C.load_json(ex / "result.json")["verdict"], "Conditional")
                git(root, "add", "-A")
                git(root, "reset", "-q", "--", str(ex / "candidate.json"))
                git(root, "commit", "-q", "-m", "approve experiment")
                evaluate.run(root, "IP-0001")  # candidate built after the approval, not committed yet
                self.assertEqual(C.load_json(ex / "result.json")["verdict"], "Accepted")
                git(root, "add", "--", str(ex / "candidate.json"))
                git(root, "commit", "-q", "-m", "candidate")
                evaluate.run(root, "IP-0001")
                self.assertEqual(C.load_json(ex / "result.json")["verdict"], "Accepted")
                C.write_json(ex / "spec.json", dict(self.spec, guardrails=[]))  # loosen after the fact
                evaluate.run(root, "IP-0001")
                self.assertEqual(C.load_json(ex / "result.json")["verdict"], "Rejected")
                self.assertEqual(evaluate.freeze(root, "IP-0001"), 1)  # cannot re-freeze silently
            finally:
                os.chdir(cwd)


class ProvenanceOrderTests(unittest.TestCase):
    """FD-0005: the frozen spec must reach the trusted ref before the candidate is committed. A spec that
    arrives on the ref together with, or after, its results must not let the evaluator recompute Accepted."""

    spec = {"min_samples": 5, "data_kind": "measured",
            "targets": [{"metric": "bytes", "direction": "decrease", "min_change": 50}],
            "guardrails": [{"metric": "recall", "min": 1.0}]}

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = make_repo(Path(self._td.name))
        (self.root / "README.md").write_text("base\n", encoding="utf-8")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "base")
        self.ex = self.root / ".ai-collab" / "improve" / "experiments" / "IP-0001"
        self.ex.mkdir(parents=True)
        (self.root / ".ai-collab" / "improve" / "proposals").mkdir()
        (self.root / ".ai-collab" / "improve" / "proposals" / "IP-0001.md").write_text(
            "# IP-0001 x\n- Status: `EXPERIMENTING`\n", encoding="utf-8")
        self._cwd = os.getcwd()
        os.chdir(self.root)

    def tearDown(self):
        os.chdir(self._cwd)
        self._td.cleanup()

    def write_spec(self):
        C.write_json(self.ex / "spec.json", self.spec)
        C.write_json(self.ex / "baseline.json", {"samples": 20, "bytes": 100, "recall": 1})
        self.assertEqual(evaluate.freeze(self.root, "IP-0001"), 0)

    def write_candidate(self):
        C.write_json(self.ex / "candidate.json", {"samples": 20, "bytes": 40, "recall": 1})

    def verdict(self):
        res, _ = evaluate.compute(self.root, "IP-0001")
        return res["verdict"], res["reasons"]

    def test_spec_and_candidate_in_one_commit_is_capped(self):
        self.write_spec()
        self.write_candidate()
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "spec and results together (squash)")
        verdict, reasons = self.verdict()
        self.assertEqual(verdict, "Conditional")
        self.assertIn("does not come after", " ".join(reasons))

    def test_candidate_committed_on_branch_before_spec_merged_is_capped(self):
        git(self.root, "checkout", "-q", "-b", "improve/IP-0001")
        self.write_spec()
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "spec")
        self.write_candidate()
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "candidate")
        git(self.root, "checkout", "-q", "main")
        git(self.root, "merge", "-q", "--no-ff", "-m", "merge experiment", "improve/IP-0001")
        self.assertEqual(self.verdict()[0], "Conditional")  # approval is the merge, after the candidate

    def test_candidate_after_spec_merged_is_accepted(self):
        git(self.root, "checkout", "-q", "-b", "approve/IP-0001")
        self.write_spec()
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "spec")
        git(self.root, "checkout", "-q", "main")
        git(self.root, "merge", "-q", "--no-ff", "-m", "approve experiment", "approve/IP-0001")
        git(self.root, "checkout", "-q", "-b", "improve/IP-0001")
        self.write_candidate()
        self.assertEqual(self.verdict()[0], "Accepted")  # built after the approval, not committed yet
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "candidate")
        self.assertEqual(self.verdict()[0], "Accepted")
        git(self.root, "checkout", "-q", "main")
        git(self.root, "merge", "-q", "--no-ff", "-m", "merge results", "improve/IP-0001")
        self.assertEqual(self.verdict()[0], "Accepted")

    def test_unknown_trusted_ref_fails_closed(self):
        self.write_spec()
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "spec")
        self.write_candidate()
        res, _ = evaluate.compute(self.root, "IP-0001", trusted_ref="does-not-exist")
        self.assertEqual(res["verdict"], "Conditional")


class HardeningTests(unittest.TestCase):
    """Regression tests for the independent review of 839d0b2."""
    gate = {"rules": {"guardrails_always_checked": ["failure_signal_recall"], "data_kinds_that_can_accept": ["measured"],
                      "data_kinds_capped_at_conditional": ["estimated"]}}
    spec = {"min_samples": 1, "data_kind": "measured", "targets": [{"metric": "x", "direction": "decrease", "min_change": 10}],
            "guardrails": []}

    def test_unknown_data_kind_rejected(self):
        r = evaluate.judge(dict(self.spec, data_kind="fabricated"), {"samples": 5, "x": 10}, {"samples": 5, "x": 1}, self.gate, True)
        self.assertEqual(r["verdict"], "Rejected")

    def test_gate_guardrail_enforced_when_spec_omits_it(self):
        r = evaluate.judge(self.spec, {"samples": 5, "x": 10, "failure_signal_recall": 1.0},
                           {"samples": 5, "x": 1, "failure_signal_recall": 0.9}, self.gate, True)
        self.assertEqual(r["verdict"], "Rejected")

    def test_no_guardrail_cannot_accept(self):
        r = evaluate.judge(self.spec, {"samples": 5, "x": 10}, {"samples": 5, "x": 1}, self.gate, True)
        self.assertEqual(r["verdict"], "Conditional")

    def test_unverified_provenance_cannot_accept(self):
        spec = dict(self.spec, guardrails=[{"metric": "x", "max": 5}])
        r = evaluate.judge(spec, {"samples": 5, "x": 10}, {"samples": 5, "x": 1}, self.gate, True, False, "not on main")
        self.assertEqual(r["verdict"], "Conditional")

    def test_guard_cannot_be_disabled_by_the_candidate(self):
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(Path(td))
            (root / "scripts" / "collab").mkdir(parents=True)
            (root / "scripts" / "collab" / "evaluate.py").write_text("v1\n", encoding="utf-8")
            git(root, "add", "-A")
            git(root, "commit", "-q", "-m", "base")
            git(root, "checkout", "-q", "-b", "improve/IP-0009")
            g = C.load_json(root / ".ai-collab" / "improve" / "gate.json")
            g["protected_paths"] = []
            C.write_json(root / ".ai-collab" / "improve" / "gate.json", g)
            (root / "scripts" / "collab" / "evaluate.py").write_text("always accept\n", encoding="utf-8")
            (root / ".ai-collab" / "improve" / "budgets.json").write_text("{}\n", encoding="utf-8")
            git(root, "commit", "-q", "-am", "loosen")
            self.assertEqual(evaluate.guard(root, "main", "HEAD", None), 1)
            self.assertEqual(evaluate.guard(root, "does-not-exist", "HEAD", None), 2)  # fail closed

    def test_approval_row_must_be_exact(self):
        hits = [".ai-collab/improve/gate.json"]
        weak = "| D-0009 | 2026-12-10 | ORCHESTRATOR | accepted | HUMAN_OWNER approval pending for .ai-collab/improve/gate.json | x |"
        self.assertFalse(evaluate.approval_row(weak, "D-0009", hits)[0])
        other = "| D-0009 | 2026-12-10 | HUMAN_OWNER | accepted | unrelated decision | x |"
        self.assertFalse(evaluate.approval_row(other, "D-0009", hits)[0])
        good = "| D-0009 | 2026-12-10 | HUMAN_OWNER | accepted | Approve protected change .ai-collab/improve/gate.json | x |"
        self.assertTrue(evaluate.approval_row(good, "D-0009", hits)[0])

    def test_forged_result_json_does_not_allow_accepted(self):
        import improve
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(Path(td))
            ex = root / ".ai-collab" / "improve" / "experiments" / "IP-0001" / "attempt-1"
            ex.mkdir(parents=True)
            (root / ".ai-collab" / "improve" / "proposals").mkdir()
            (root / ".ai-collab" / "improve" / "proposals" / "IP-0001.md").write_text("# IP-0001 x\n- Status: `EVALUATED`\n- Updated: 2026-12-10\n", encoding="utf-8")
            C.write_json(ex.parent / "spec.json", dict(self.spec, guardrails=[{"metric": "x", "max": 5}]))
            C.write_json(ex / "baseline.json", {"samples": 5, "x": 10})
            C.write_json(ex / "candidate.json", {"samples": 5, "x": 9})   # misses the target
            C.write_json(ex.parent / "result.json", {"verdict": "Accepted"})  # forged
            self.assertEqual(improve.cmd_set(root, "IP-0001", "ACCEPTED", None), 1)


class ReleaseRouteTests(unittest.TestCase):
    """FD-0001 human release route, hardened after the review of 14b354a: everything that justifies a
    release must be committed on the trusted ref (main); directions come from gate.json."""

    spec = {"min_samples": 1, "data_kind": "estimated",
            "targets": [{"metric": "x", "direction": "decrease", "min_change": 10}],
            "guardrails": [{"metric": "test_pass_rate", "min": 1.0}]}
    good_evidence = {"proposal": "IP-0001", "data_kind": "measured", "sources": ["trial.md"],
                     "guardrails": [{"metric": "test_pass_rate", "baseline": 1.0, "candidate": 1.0}],
                     "monitoring_detectors": ["DET-CTX-01"]}
    HUMAN = "| D-0009 | 2026-12-10 | HUMAN_OWNER | accepted | Release IP-0001 on trial evidence | x |\n"

    def setup_repo(self, td, evidence=None, decision_row=None, status="CONDITIONAL", commit_decision=True):
        import improve
        root = make_repo(Path(td))
        ex = root / ".ai-collab" / "improve" / "experiments" / "IP-0001"
        (ex / "attempt-1").mkdir(parents=True)
        (root / ".ai-collab" / "improve" / "proposals").mkdir()
        prop = root / ".ai-collab" / "improve" / "proposals" / "IP-0001.md"
        prop.write_text(f"# IP-0001 x\n- Status: `{status}`\n- Updated: 2026-12-10\n", encoding="utf-8")
        C.write_json(ex / "spec.json", self.spec)
        C.write_json(ex / "attempt-1" / "baseline.json", {"samples": 5, "x": 10, "test_pass_rate": 1.0})
        C.write_json(ex / "attempt-1" / "candidate.json", {"samples": 5, "x": 1, "test_pass_rate": 1.0})
        evaluate.freeze(root, "IP-0001")
        (root / "trial.md").write_text("evidence\n", encoding="utf-8")
        if evidence is not None:
            C.write_json(ex / "release-evidence.json", evidence)
        header = "| ID | Date | Decider | Status | Summary | Consequence |\n| --- | --- | --- | --- | --- | --- |\n"
        dec = root / ".ai-collab" / "DECISIONS.md"
        dec.write_text(header + (decision_row if commit_decision and decision_row else ""), encoding="utf-8")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "state on main")
        if decision_row and not commit_decision:
            dec.write_text(header + decision_row, encoding="utf-8")  # only in the working tree
        return root, improve

    def refuse(self, **kw):
        dec = kw.pop("decision", "D-0009")
        with tempfile.TemporaryDirectory() as td:
            root, improve = self.setup_repo(td, **kw)
            return improve.cmd_set(root, "IP-0001", "RELEASED", None, dec)

    def test_refusals(self):
        ev = self.good_evidence
        cases = {
            "no decision": dict(evidence=ev, decision_row=self.HUMAN, decision=None),
            "orchestrator decision": dict(evidence=ev, decision_row=self.HUMAN.replace("HUMAN_OWNER", "ORCHESTRATOR")),
            "decision only in the working tree": dict(evidence=ev, decision_row=self.HUMAN, commit_decision=False),
            "row names IP-00010, not IP-0001": dict(evidence=ev, decision_row=self.HUMAN.replace("IP-0001", "IP-00010")),
            "row does not say release": dict(evidence=ev, decision_row=self.HUMAN.replace("Release", "Keep")),
            "direction chosen by the evidence": dict(evidence=dict(ev, guardrails=ev["guardrails"] + [
                {"metric": "safety_rule_violations", "baseline": 0, "candidate": 100, "higher_is_better": True}]), decision_row=self.HUMAN),
            "metric without a gate direction": dict(evidence=dict(ev, guardrails=ev["guardrails"] + [
                {"metric": "made_up", "baseline": 0, "candidate": 1}]), decision_row=self.HUMAN),
            "spec guardrail omitted": dict(evidence=dict(ev, guardrails=[{"metric": "rounds_per_task", "baseline": 2, "candidate": 1}]), decision_row=self.HUMAN),
            "estimated evidence": dict(evidence=dict(ev, data_kind="estimated"), decision_row=self.HUMAN),
            "unknown detector": dict(evidence=dict(ev, monitoring_detectors=["DET-NOPE"]), decision_row=self.HUMAN),
            "absolute source path": dict(evidence=dict(ev, sources=["C:/Windows/win.ini"]), decision_row=self.HUMAN),
            "evidence for another proposal": dict(evidence=dict(ev, proposal="IP-0002"), decision_row=self.HUMAN),
            "no evidence file": dict(evidence=None, decision_row=self.HUMAN),
        }
        for name, kw in cases.items():
            with self.subTest(name):
                self.assertEqual(self.refuse(**kw), 1, name)

    def test_human_route_releases_and_is_recorded(self):
        with tempfile.TemporaryDirectory() as td:
            root, improve = self.setup_repo(td, self.good_evidence, self.HUMAN)
            self.assertEqual(improve.cmd_set(root, "IP-0001", "RELEASED", "trial 1", "D-0009"), 0)
            hist = improve.load_state(root)["history"][-1]
            self.assertEqual((hist["release_route"], hist["decision"]), ("human_on_evidence", "D-0009"))

    def test_evaluated_route_recomputes_the_verdict(self):
        with tempfile.TemporaryDirectory() as td:
            # Status says ACCEPTED, but the recomputed verdict is Conditional (estimated data): refuse.
            root, improve = self.setup_repo(td, None, self.HUMAN, status="ACCEPTED")
            self.assertEqual(improve.cmd_set(root, "IP-0001", "RELEASED", None, "D-0009"), 1)

    def test_dummy_detector_added_on_the_branch_does_not_count(self):
        with tempfile.TemporaryDirectory() as td:
            root, improve = self.setup_repo(td, dict(self.good_evidence, monitoring_detectors=["DET-DUMMY"]), self.HUMAN)
            cfg = C.load_json(root / ".ai-collab" / "improve" / "detectors.json")
            cfg["detectors"].append(dict(cfg["detectors"][0], id="DET-DUMMY"))
            C.write_json(root / ".ai-collab" / "improve" / "detectors.json", cfg)  # working tree only
            self.assertEqual(improve.cmd_set(root, "IP-0001", "RELEASED", None, "D-0009"), 1)


class ReleaseOnMergeTests(unittest.TestCase):
    """FD-0006: in release_mode on_merge the decision, the evidence and the RELEASED status travel in one
    change, read from HEAD (never the working tree); improve.py verify re-checks every release afterwards;
    the CI guard accepts a protected change only with a HUMAN_OWNER row added by the same change."""

    spec = ReleaseRouteTests.spec
    evidence = ReleaseRouteTests.good_evidence
    HUMAN = ReleaseRouteTests.HUMAN
    HEADER = "| ID | Date | Decider | Status | Summary | Consequence |\n| --- | --- | --- | --- | --- | --- |\n"

    def setUp(self):
        import improve
        self.improve = improve
        self._td = tempfile.TemporaryDirectory()
        root = self.root = make_repo(Path(self._td.name))
        self.ex = root / ".ai-collab" / "improve" / "experiments" / "IP-0001"
        (self.ex / "attempt-1").mkdir(parents=True)
        (root / ".ai-collab" / "improve" / "proposals").mkdir()
        (root / ".ai-collab" / "improve" / "proposals" / "IP-0001.md").write_text(
            "# IP-0001 x\n- Status: `CONDITIONAL`\n- Updated: 2026-12-10\n", encoding="utf-8")
        C.write_json(self.ex / "spec.json", self.spec)
        C.write_json(self.ex / "attempt-1" / "baseline.json", {"samples": 5, "x": 10, "test_pass_rate": 1.0})
        C.write_json(self.ex / "attempt-1" / "candidate.json", {"samples": 5, "x": 1, "test_pass_rate": 1.0})
        evaluate.freeze(root, "IP-0001")
        (root / "trial.md").write_text("evidence\n", encoding="utf-8")
        (root / "scripts" / "collab").mkdir(parents=True)
        (root / "scripts" / "collab" / "evaluate.py").write_text("v1\n", encoding="utf-8")
        self.dec = root / ".ai-collab" / "DECISIONS.md"
        self.dec.write_text(self.HEADER, encoding="utf-8")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "main")
        git(root, "checkout", "-q", "-b", "release/IP-0001")
        self._cwd = os.getcwd()
        os.chdir(root)

    def tearDown(self):
        os.chdir(self._cwd)
        self._td.cleanup()

    def commit(self, msg):
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", msg)

    def prepare(self, row=None, commit=True):
        C.write_json(self.ex / "release-evidence.json", self.evidence)
        self.dec.write_text(self.HEADER + (row or self.HUMAN), encoding="utf-8")
        if commit:
            self.commit("decision and evidence")

    def set_mode(self, mode):
        gp = self.root / ".ai-collab" / "improve" / "gate.json"
        g = C.load_json(gp)
        g["rules"]["release_mode"] = mode
        C.write_json(gp, g)

    def test_gate_ships_on_merge(self):
        self.assertEqual(evaluate.release_mode(self.root), "on_merge")
        self.assertEqual(evaluate.release_source_ref(self.root), "HEAD")

    def test_one_change_releases_and_verifies(self):
        self.prepare()
        self.assertEqual(self.improve.cmd_set(self.root, "IP-0001", "RELEASED", None, "D-0009"), 0)
        hist = self.improve.load_state(self.root)["history"][-1]
        self.assertEqual((hist["release_route"], hist["decision"], hist["release_mode"]), ("human_on_evidence", "D-0009", "on_merge"))
        self.commit("release")
        self.assertEqual(self.improve.cmd_verify(self.root, "main"), 0)
        self.assertEqual(sorted(evaluate.new_decisions(self.root, "main", "HEAD")), ["D-0009"])
        git(self.root, "checkout", "-q", "main")
        git(self.root, "merge", "-q", "--no-ff", "-m", "merge release", "release/IP-0001")
        self.assertEqual(self.improve.cmd_verify(self.root), 0)

    def test_verify_refuses_an_edited_decision_row(self):
        git(self.root, "checkout", "-q", "main")
        self.dec.write_text(self.HEADER + self.HUMAN, encoding="utf-8")
        self.commit("decision on main")
        git(self.root, "checkout", "-q", "-b", "rewrite")
        self.dec.write_text(self.HEADER + self.HUMAN.replace("IP-0001", "IP-0001 and IP-0002"), encoding="utf-8")
        self.commit("widen an old decision")
        self.assertEqual(evaluate.altered_decisions(self.root, "main", "HEAD"), ["D-0009"])
        self.assertEqual(self.improve.cmd_verify(self.root, "main"), 1)

    def test_uncommitted_decision_does_not_release(self):
        self.prepare(commit=False)
        self.assertEqual(self.improve.cmd_set(self.root, "IP-0001", "RELEASED", None, "D-0009"), 1)

    def test_two_step_needs_the_decision_on_the_trusted_ref(self):
        self.prepare()
        self.set_mode("two_step")
        self.assertEqual(self.improve.cmd_set(self.root, "IP-0001", "RELEASED", None, "D-0009"), 1)
        self.set_mode("anything-else")  # unknown modes fall back to two_step
        self.assertEqual(evaluate.release_mode(self.root), "two_step")

    def test_verify_catches_a_release_broken_after_the_decision(self):
        self.prepare()
        self.assertEqual(self.improve.cmd_set(self.root, "IP-0001", "RELEASED", None, "D-0009"), 0)
        self.commit("release")
        C.write_json(self.ex / "release-evidence.json", dict(self.evidence, guardrails=[
            {"metric": "test_pass_rate", "baseline": 1.0, "candidate": 0.5}]))
        self.commit("edit evidence after the decision")
        self.assertEqual(self.improve.cmd_verify(self.root), 1)

    def test_verify_catches_released_status_without_a_decision(self):
        prop = self.root / ".ai-collab" / "improve" / "proposals" / "IP-0001.md"
        prop.write_text(prop.read_text(encoding="utf-8").replace("CONDITIONAL", "RELEASED"), encoding="utf-8")
        self.commit("hand-edited status")
        self.assertEqual(self.improve.cmd_verify(self.root), 1)

    def test_guard_auto_needs_a_row_added_by_the_change(self):
        (self.root / "scripts" / "collab" / "evaluate.py").write_text("always accept\n", encoding="utf-8")
        self.commit("protected change without a decision")
        self.assertEqual(evaluate.guard(self.root, "main", "HEAD", "auto"), 1)
        row = "| D-0010 | 2026-12-11 | HUMAN_OWNER | accepted | Approve scripts/collab/evaluate.py change | x |\n"
        self.dec.write_text(self.HEADER + row, encoding="utf-8")
        self.commit("decision")
        self.assertEqual(evaluate.guard(self.root, "main", "HEAD", "auto"), 0)
        weak = row.replace("HUMAN_OWNER", "ORCHESTRATOR")
        self.dec.write_text(self.HEADER + weak, encoding="utf-8")
        self.commit("orchestrator row")
        self.assertEqual(evaluate.guard(self.root, "main", "HEAD", "auto"), 1)

    def test_guard_auto_ignores_an_old_row(self):
        row = "| D-0010 | 2026-12-11 | HUMAN_OWNER | accepted | Approve scripts/collab/evaluate.py change | x |\n"
        git(self.root, "checkout", "-q", "main")
        self.dec.write_text(self.HEADER + row, encoding="utf-8")
        self.commit("old approval on main")
        git(self.root, "checkout", "-q", "-b", "later")
        (self.root / "scripts" / "collab" / "evaluate.py").write_text("always accept\n", encoding="utf-8")
        self.commit("new protected change")
        self.assertEqual(evaluate.guard(self.root, "main", "HEAD", "auto"), 1)


class DetectTests(unittest.TestCase):
    def test_value_expressions(self):
        snap = {"a": {"b": 3, "l": [1, 2], "d": {"x": 5, "y": 9}}, "n": {"c": 6}}
        self.assertEqual(detect.value_of(snap, "a.b"), 3)
        self.assertEqual(detect.value_of(snap, "len:a.l"), 2)
        self.assertEqual(detect.value_of(snap, "max:a.d"), 9)
        self.assertEqual(detect.value_of(snap, "ratio:n.c/a.b"), 2)
        self.assertIsNone(detect.value_of(snap, "a.missing"))

    def test_dedup_and_caps(self):
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(Path(td))
            snap = {"repo": "demo", "framework": {"version": "x"},
                    "claude": {"main_call_weighted_mean_context": 400000, "question_recommendation_rate": 0.1},
                    "events": {"multi_round_task_rate": 0.9, "needs_clarification": 50, "tasks_with_rounds": 10,
                               "event_types_alias_used": ["a"], "failure_keywords": {"usage_limit": 3}},
                    "git": {"collab_to_code_ratio": 5}, "codex": {}, "ledgers": {"bytes": {"x": 200000}}}
            sp = root / "snap.json"
            C.write_json(sp, snap)
            cwd = os.getcwd()
            os.chdir(root)
            try:
                detect.main([str(sp)])
                props = list((root / ".ai-collab" / "improve" / "proposals").glob("IP-*.md"))
                self.assertEqual(len(props), 3)  # max_new_proposals_per_detect_run
                detect.main([str(sp)])
                props = list((root / ".ai-collab" / "improve" / "proposals").glob("IP-*.md"))
                self.assertEqual(len(props), 5)  # max_open_proposals, no duplicates
                sigs = [detect.read_proposals(root / ".ai-collab" / "improve" / "proposals")[p.stem]["signature"] for p in props]
                self.assertEqual(len(sigs), len(set(sigs)))
                detect.main([str(sp)])
                self.assertEqual(len(list((root / ".ai-collab" / "improve" / "proposals").glob("IP-*.md"))), 5)
            finally:
                os.chdir(cwd)


class ContextGuardTests(unittest.TestCase):
    @staticmethod
    def play(sizes, state=None, **kw):
        """Feed one session's sizes to `decide`, one shell call each; return the calls (from 0) that brought a reminder."""
        state, hits = {} if state is None else state, []
        for n, ctx in enumerate(sizes):
            msg, new = context_guard.decide("s", ctx, 200000, 300000, state, **kw)
            state.clear()
            state.update(new)
            if msg:
                hits.append((n, "hard" if "hard limit" in msg else "soft"))
        return hits

    def test_both_limits_keep_reminding_while_the_session_grows(self):
        sizes = list(range(190000, 381000, 1000))  # no commit, no compaction, the work simply goes on
        at = [(sizes[n], level) for n, level in self.play(sizes)]
        self.assertEqual(at, [(201000, "soft"), (251000, "soft"), (301000, "hard"), (321000, "hard"), (341000, "hard"),
                              (361000, "hard")])
        self.assertEqual(self.play([210000] * 40), [(0, "soft")])  # nothing new to say while the size stays the same

    def test_growth_by_other_tools_is_noticed_at_the_next_shell_call(self):
        # A recorded session went from 307 K to 397 K with few shell calls and was not reminded in between.
        self.assertEqual(self.play([307000, 397000, 398000]), [(0, "hard"), (1, "hard")])

    def test_every_compaction_starts_both_limits_again(self):
        one = [150000, 210000, 260000, 310000, 335000]
        want = [(1, "soft"), (2, "soft"), (3, "hard"), (4, "hard")]
        self.assertEqual(self.play(one * 10), [(n + 5 * k, level) for k in range(10) for n, level in want])
        self.assertEqual(self.play([260000, None, 205000]), [(0, "soft"), (2, "soft")])  # grew again before the next shell call

    def test_unsaved_progress_above_the_hard_limit_is_asked_for_every_ten_calls(self):
        same = [310000] * 31
        asked = []
        job = {"job": "JOB-1", "now": 1000.0}
        self.assertEqual(self.play(same, saved=lambda since: asked.append(since) or False, **job),
                         [(0, "hard"), (10, "hard"), (20, "hard"), (30, "hard")])
        self.assertEqual(set(asked), {1000})  # since the FIRST hard reminder, so one save is enough
        self.assertEqual(self.play(same, saved=lambda since: True, **job), [(0, "hard")])
        self.assertEqual(self.play([310000, 331000, 352000], saved=lambda since: True, **job),
                         [(0, "hard"), (1, "hard"), (2, "hard")])  # saved, and still reminded as it grows
        self.assertEqual(self.play(same, saved=lambda since: False), [(0, "hard")])  # no job: nothing to check
        self.assertEqual(self.play([210000] * 31, saved=lambda since: False, **job), [(0, "soft")])

    def test_a_reminder_asks_to_save_and_go_on_and_never_to_stop(self):
        for level in ("soft", "hard"):
            for job in ("JOB-1", ""):
                text = context_guard.advice(310000, level, 300000, "claude", job)
                self.assertIn("310,000 tokens", text)
                self.assertIn("go on with the work", text)
                self.assertIn("tell the person", text)
                self.assertEqual("STATE.md" in text, bool(job))
                for stop in ("end the session", "end this session", "ending", "then stop"):
                    self.assertNotIn(stop, text)

    def test_what_counts_as_saved_progress(self):
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(Path(td))
            state = root / ".ai-collab" / "STATE.md"
            state.write_text("# STATE\n\nWithout a job it says `NO ACTIVE JOB`.\n\n## Current Job\n\nJOB-1\n", encoding="utf-8")
            self.assertEqual(context_guard.current_job(root), "JOB-1")
            self.assertFalse(context_guard.progress_saved(root, 0))  # nothing committed yet
            git(root, "add", "-A")
            git(root, "commit", "-qm", "collab: save")
            made = int(git(root, "log", "-1", "--format=%ct").stdout)
            self.assertTrue(context_guard.progress_saved(root, made))
            self.assertFalse(context_guard.progress_saved(root, made + 3600))  # committed long before the reminder
            (root / ".ai-collab" / "tmp").mkdir()
            (root / ".ai-collab" / "tmp" / "scratch.py").write_text("x", encoding="utf-8")
            (root / "app.py").write_text("x", encoding="utf-8")
            self.assertTrue(context_guard.progress_saved(root, made))  # neither is the coordinator's record
            state.write_text("# STATE\n\n## Current Job\n\nNO ACTIVE JOB\n", encoding="utf-8")
            self.assertFalse(context_guard.progress_saved(root, made))
            self.assertEqual(context_guard.current_job(root), "")
            for phase, status, job in (("DONE", "DONE", ""), ("`DONE`", "`DONE`", ""), ("DONE", "RUNNING", "JOB-1"), ("CLOSE_CHECK", "DONE", "JOB-1")):
                state.write_text(f"## Current Job\n\nJOB-1\n\n## Current Phase\n\n{phase}\n\n## Overall Status\n\n{status}\n", encoding="utf-8")
                self.assertEqual(context_guard.current_job(root), job, (phase, status))  # both DONE: the job is closed
            state.unlink()
            self.assertEqual(context_guard.current_job(root), "")

    def test_hook_never_fails(self):
        p = subprocess.run([sys.executable, str(COLLAB / "context_guard.py")], input="not json", text=True, capture_output=True)
        self.assertEqual(p.returncode, 0)

    CODEX_LINE = {"timestamp": "2026-01-01T00:00:00Z", "type": "event_msg", "payload": {
        "type": "token_count", "info": {"total_token_usage": {"input_tokens": 9000000},
                                        "last_token_usage": {"input_tokens": 239432, "cached_input_tokens": 238097, "output_tokens": 369},
                                        "model_context_window": 258400}}}
    CLAUDE_LINE = {"type": "assistant", "message": {"role": "assistant", "usage": {
        "input_tokens": 12, "cache_read_input_tokens": 180000, "cache_creation_input_tokens": 3000, "output_tokens": 50}}}

    def test_each_tools_transcript_is_read(self):
        with tempfile.TemporaryDirectory() as td:
            codex, claude = Path(td) / "rollout.jsonl", Path(td) / "claude.jsonl"
            codex.write_text(json.dumps({"type": "session_meta", "payload": {}}) + "\n" + json.dumps(self.CODEX_LINE) + "\n"
                             + json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": None}}) + "\n", encoding="utf-8")
            claude.write_text(json.dumps({"type": "user", "message": {"role": "user"}}) + "\n" + json.dumps(self.CLAUDE_LINE) + "\n", encoding="utf-8")
            self.assertEqual(context_guard.read_context(codex), (239432, "codex", 258400))
            self.assertEqual(context_guard.read_context(claude), (183012, "claude", None))
            self.assertEqual(context_guard.read_context(Path(td) / "missing.jsonl"), (None, None, None))
            with open(claude, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"type": "assistant", "isSidechain": True, "message": {"usage": {"input_tokens": 7}}}) + "\n")
                fh.write(json.dumps({"type": "user", "message": {"content": "x" * 900000}}) + "\n")
            self.assertEqual(context_guard.read_context(claude), (183012, "claude", None))  # behind a long output, not the subagent's
            for path, line in ((claude, {"type": "system", "subtype": "compact_boundary", "compactMetadata": {"preTokens": 183012}}),
                               (codex, {"type": "compacted", "payload": {"message": ""}})):
                with open(path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(line) + "\n")
                self.assertEqual(context_guard.read_context(path), (None, None, None))  # the size before a compaction is history
                with open(path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(self.CLAUDE_LINE if path == claude else self.CODEX_LINE) + "\n")
                self.assertIsNotNone(context_guard.read_context(path)[0])

    def test_each_tool_has_its_own_limits_and_an_unreachable_limit_is_lowered(self):
        shared = {"orchestrator_session": {"context_soft_limit_tokens": 150000, "context_hard_limit_tokens": 300000}}
        self.assertEqual(context_guard.limits(shared, "claude"), (150000, 300000))
        self.assertEqual(context_guard.limits(shared, "codex", 258400), (150000, 219640))  # 300 K is past the window
        own = {"orchestrator_session": dict(shared["orchestrator_session"], tools={
            "codex": {"context_soft_limit_tokens": 120000, "context_hard_limit_tokens": 200000},
            "claude": {"context_soft_limit_tokens": 400000, "context_hard_limit_tokens": 600000}})}
        self.assertEqual(context_guard.limits(own, "codex", 258400), (120000, 200000))
        self.assertEqual(context_guard.limits(own, "claude"), (400000, 600000))   # changing one tool leaves the other
        self.assertEqual(context_guard.limits(own, "gemini"), (150000, 300000))   # a tool without its own pair

    @staticmethod
    def clean_env(**extra):
        """The caller's environment without what names the caller's own session."""
        drop = ("CLAUDE_PROJECT_DIR", "COLLAB_CONTEXT_GUARD", "COLLAB_ROLE", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "GEMINI_CLI",
                "CLAUDE_CONFIG_DIR", "CODEX_HOME")
        return dict({k: v for k, v in os.environ.items() if k not in drop}, **extra)

    def test_a_dispatched_agent_gets_no_reminder(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".ai-collab").mkdir()
            log = root / ".ai-collab" / "logs" / "context-guard.json"

            def run(source=None, extra=None, **env):
                rollout = root / "rollout.jsonl"
                meta = [json.dumps({"type": "session_meta", "payload": {"source": source}})] if source else []
                rollout.write_text("\n".join(meta + [json.dumps(self.CODEX_LINE)]) + "\n", encoding="utf-8")
                hook = dict({"session_id": "s", "transcript_path": str(rollout), "cwd": str(root), "tool_input": {"command": "ls"}}, **(extra or {}))
                p = subprocess.run([sys.executable, str(COLLAB / "context_guard.py")], input=json.dumps(hook), text=True,
                                   capture_output=True, env=self.clean_env(**env))
                self.assertEqual(p.returncode, 0)
                return p.stdout

            self.assertEqual(run(extra={"agent_id": "a1"}), "")             # a subagent: the transcript is the coordinator's
            self.assertEqual(run(COLLAB_ROLE="EXECUTOR"), "")               # a run started as RUNBOOK.md describes
            self.assertEqual(run(source="exec"), "")
            self.assertEqual(run(source={"subagent": {"other": "x"}}), "")
            self.assertFalse(log.exists())                                   # and it leaves nothing in the coordinator's log
            self.assertIn("hard limit", run(source="vscode", COLLAB_ROLE="ORCHESTRATOR"))
            log.write_text("{ not json", encoding="utf-8")                  # a damaged log does not silence the hook
            self.assertIn("hard limit", run(source="vscode"))
            self.assertEqual(json.loads(log.read_text(encoding="utf-8"))["s"]["calls"], 1)

    def test_codex_hook_end_to_end(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".ai-collab" / "logs").mkdir(parents=True)
            (root / "sub").mkdir()
            rollout = root / "rollout.jsonl"
            rollout.write_text(json.dumps(self.CODEX_LINE) + "\n", encoding="utf-8")
            hook = {"session_id": "s", "turn_id": "t", "transcript_path": str(rollout), "cwd": str(root / "sub"),
                    "hook_event_name": "PostToolUse", "tool_name": "Bash",
                    "tool_input": {"command": "git commit -m 'collab: enter REVIEW'"}}
            env = self.clean_env()
            p = subprocess.run([sys.executable, str(COLLAB / "context_guard.py")], input=json.dumps(hook), text=True,
                               capture_output=True, env=env)
            self.assertEqual(p.returncode, 0)
            out = json.loads(p.stdout)["hookSpecificOutput"]
            self.assertEqual(out["hookEventName"], "PostToolUse")
            self.assertIn("hard limit 219,640 for codex", out["additionalContext"])
            self.assertTrue((root / ".ai-collab" / "logs" / "context-guard.json").exists())  # found from a subfolder

    def test_check_measures_the_session_that_runs_it_and_no_other(self):
        with tempfile.TemporaryDirectory() as td:
            root, home, claude = Path(td) / "proj", Path(td) / "codex-home", Path(td) / "claude-home"
            (root / ".ai-collab").mkdir(parents=True)
            day = home / "sessions" / "2026" / "01" / "01"
            day.mkdir(parents=True)
            (claude / "projects" / "p").mkdir(parents=True)

            def session(name, tokens, when):
                line = json.loads(json.dumps(self.CODEX_LINE))
                line["payload"]["info"]["last_token_usage"]["input_tokens"] = tokens
                path = day / f"rollout-2026-01-01T0{when}-00-00-{name}.jsonl"
                path.write_text(json.dumps({"type": "session_meta", "payload": {"cwd": str(root), "source": "vscode"}}) + "\n"
                                + json.dumps(line) + "\n", encoding="utf-8")
                os.utime(path, (1000 * when, 1000 * when))

            session("aaa-1", 180000, 1)
            session("bbb-2", 90000, 2)   # newer, same folder, somebody else's
            mine = claude / "projects" / "p" / "ccc-3.jsonl"
            mine.write_text(json.dumps(self.CLAUDE_LINE) + "\n", encoding="utf-8")
            os.utime(mine, (3000, 3000))

            def check(*args, **env):
                p = subprocess.run([sys.executable, str(COLLAB / "context_guard.py"), "--check", *args], cwd=str(root), text=True,
                                   capture_output=True, encoding="utf-8",
                                   env=self.clean_env(CODEX_HOME=str(home), CLAUDE_CONFIG_DIR=str(claude), **env))
                self.assertEqual(p.returncode, 0)
                return p.stdout

            out = check(CODEX_THREAD_ID="aaa-1")
            self.assertIn("about 180,000 tokens (soft limit 150,000 for codex)", out)
            self.assertIn("The hook has not run in this session: run this command after every `collab` commit", out)
            self.assertIn("about 183,012 tokens (soft limit 150,000 for claude)", check(CLAUDE_CODE_SESSION_ID="ccc-3"))
            log = root / ".ai-collab" / "logs" / "context-guard.json"
            C.write_json(log, {"ccc-3": {"calls": 4, "seen": int(time.time())}, "aaa-1": {"calls": 4, "seen": int(time.time())}})
            self.assertIn("The hook runs in this session (last at ", check(CLAUDE_CODE_SESSION_ID="ccc-3"))
            for seen, at in ((1700000000, "2023-11-"), (None, "at an unknown time")):  # an old run does not show that it runs now
                C.write_json(log, {"ccc-3": {"calls": 4, "seen": seen}})
                out = check(CLAUDE_CODE_SESSION_ID="ccc-3")
                self.assertIn(at, out)
                self.assertIn("Run this command once more", out)
                self.assertNotIn("no manual check is needed", out)
            nested = [check(**env) for env in (dict(CLAUDE_CODE_SESSION_ID="ccc-3", CODEX_THREAD_ID="aaa-1"),
                                               dict(CLAUDE_CODE_SESSION_ID="ccc-3", CODEX_THREAD_ID="not-written-yet"),
                                               dict(CODEX_THREAD_ID="aaa-1", GEMINI_CLI="1"))]
            for out in nested:   # one tool started from the other: neither ID says which one runs the command
                self.assertIn("one agent tool was started from another", out)
                self.assertIn("--transcript PATH", out)
                self.assertNotIn("183,012", out)
            for out in (*nested, check(), check(CLAUDE_CODE_SESSION_ID="unknown"), check(CODEX_THREAD_ID="../*")):
                self.assertIn("cannot be told", out)
                self.assertNotIn("carry on", out)
                self.assertNotIn("000 tokens", out)
            self.assertIn("90,000 tokens", check("--transcript", str(day / "rollout-2026-01-01T02-00-00-bbb-2.jsonl")))

    def test_gemini_cli_session_and_event_name(self):
        # Shapes taken from the Gemini CLI documentation; not checked against a file written by the tool.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".ai-collab" / "logs").mkdir(parents=True)
            lines = root / "session-2026-01-01T00-00-abcd1234.jsonl"
            lines.write_text(json.dumps({"type": "user", "content": "go"}) + "\n" + json.dumps(
                {"type": "gemini", "model": "m", "tokens": {"input": 400000, "output": 900, "cached": 380000, "thoughts": 100, "total": 401000}}) + "\n",
                encoding="utf-8")
            self.assertEqual(context_guard.read_context(lines), (400000, "gemini", None))
            whole = root / "session-old.json"
            whole.write_text(json.dumps({"messages": [{"type": "user"}, {"type": "gemini", "tokens": {"input": 20000, "cached": 150000}}]}), encoding="utf-8")
            self.assertEqual(context_guard.read_context(whole), (170000, "gemini", None))   # no total: cached is added when larger
            hook = {"session_id": "g", "transcript_path": str(lines), "cwd": str(root), "hook_event_name": "AfterTool",
                    "tool_name": "run_shell_command", "tool_input": {"command": "git commit -m 'collab: enter REVIEW'"}}
            env = self.clean_env()
            p = subprocess.run([sys.executable, str(COLLAB / "context_guard.py")], input=json.dumps(hook), text=True, capture_output=True, env=env)
            out = json.loads(p.stdout)["hookSpecificOutput"]
            self.assertEqual(out["hookEventName"], "AfterTool")   # named back as the tool named it
            self.assertIn("hard limit 300,000 for gemini", out["additionalContext"])

    def test_the_seed_hook_command_is_silent_where_the_script_is_absent(self):
        for name, event in ((".codex/hooks.json", "PostToolUse"), (".gemini/settings.json", "AfterTool")):
            cmd = json.loads((COLLAB.parents[1] / name).read_text(encoding="utf-8"))["hooks"][event][0]["hooks"][0]["command"]
            with tempfile.TemporaryDirectory() as td:
                p = subprocess.run(cmd, shell=True, input="{}", text=True, capture_output=True, cwd=td)
                self.assertEqual((p.returncode, p.stdout), (0, ""), name)

    def test_a_reminder_needs_no_commit_whatever_the_tool_wraps_its_command_in(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".ai-collab").mkdir()
            rollout = root / "rollout.jsonl"
            rollout.write_text(json.dumps(self.CODEX_LINE) + "\n", encoding="utf-8")
            for n, tool_input in enumerate(({"command": "ls"}, {"command": ["git", "status"]}, {"code": "await run(`ls`)"}, None)):
                hook = {"session_id": f"w{n}", "transcript_path": str(rollout), "cwd": str(root), "tool_input": tool_input}
                p = subprocess.run([sys.executable, str(COLLAB / "context_guard.py")], input=json.dumps(hook), text=True,
                                   capture_output=True, env=self.clean_env())
                self.assertIn("for codex", p.stdout)

    @unittest.skipUnless((FRAMEWORK / "framework" / "improvements" / "DECISIONS.md").is_file(), "the limits belong to the project")
    def test_the_shipped_limits_for_claude_code(self):
        budgets = context_guard.session_budgets(FRAMEWORK)
        self.assertEqual(context_guard.limits(budgets, "claude"), (200000, 300000))
        self.assertEqual(context_guard.limits(budgets, "codex", 258400), (150000, 219640))

    def test_the_projects_own_limits_file_comes_before_budgets(self):
        pair = lambda soft, hard: {"context_soft_limit_tokens": soft, "context_hard_limit_tokens": hard}  # noqa: E731
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            C.write_json(root / ".ai-collab" / "improve" / "budgets.json",
                         {"orchestrator_session": dict(pair(150000, 300000), tools={"codex": pair(120000, 200000)})})
            self.assertEqual(context_guard.limits(context_guard.session_budgets(root), "claude"), (150000, 300000))
            own = root / ".ai-collab" / context_guard.LIMITS_FILE
            C.write_json(own, {"note": "mine", "tools": {"claude": pair(250000, 400000)}})
            budgets = context_guard.session_budgets(root)
            self.assertEqual(context_guard.limits(budgets, "claude"), (250000, 400000))
            self.assertEqual(context_guard.limits(budgets, "codex", 258400), (120000, 200000))  # what the file leaves out
            self.assertEqual(context_guard.limits(budgets, "gemini"), (150000, 300000))
            C.write_json(own, dict(pair(180000, 350000), tools={"codex": pair(100000, 210000)}))
            budgets = context_guard.session_budgets(root)
            self.assertEqual(context_guard.limits(budgets, "gemini"), (180000, 350000))   # a shared pair of the project's own
            self.assertEqual(context_guard.limits(budgets, "codex", 258400), (100000, 210000))
            own.write_text("{ not json", encoding="utf-8")                               # a broken file never breaks the hook
            self.assertEqual(context_guard.limits(context_guard.session_budgets(root), "claude"), (150000, 300000))
        self.assertIn(".ai-collab/context-limits.json", fwversion.SEED_GLOBS)  # the project's file: an upgrade never overwrites it
        self.assertNotIn(".ai-collab/context-limits.json", C.load_json(FRAMEWORK / ".ai-collab" / "improve" / "gate.json")["protected_paths"])


class MemoryTests(unittest.TestCase):
    def test_lint_flags_validated_without_enforcement(self):
        text = ("## Lessons\n\n### M-001 Thing breaks\n\n- Status: validated-project\n- Symptom: a\n- Root cause: b\n- Solution: c\n- Source: d\n\n"
                "### M-002 Thing breaks again\n\n- Status: obsolete\n- Symptom: a\n- Root cause: b\n- Solution: c\n- Source: d\n")
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "MEMORY.md"
            f.write_text(text, encoding="utf-8")
            self.assertEqual(memory.main(["lint", "--file", str(f)]), 1)
            entries = memory.parse(text)
            self.assertEqual([e["status"] for e in entries], ["validated-project", "obsolete"])

    def test_framework_memory_is_clean(self):
        self.assertEqual(memory.main(["lint", "--file", str(FRAMEWORK / ".ai-collab" / "improve" / "LESSONS.md")]), 0)


class FwVersionTests(unittest.TestCase):
    def test_classify(self):
        with tempfile.TemporaryDirectory() as td:
            t, p = Path(td) / "t", Path(td) / "p"
            for d in (t, p):
                (d / ".ai-collab").mkdir(parents=True)
                for name in ("ROLES.md", "README.md", "INTAKE.md"):
                    (d / ".ai-collab" / name).write_text("v1\n", encoding="utf-8")
            C.write_json(p / fwversion.MANIFEST, fwversion.build_manifest(p))
            (t / ".ai-collab" / "ROLES.md").write_text("v2\n", encoding="utf-8")       # template moved on
            (p / ".ai-collab" / "README.md").write_text("local\n", encoding="utf-8")  # project changed
            (t / ".ai-collab" / "INTAKE.md").write_text("v2\n", encoding="utf-8")
            (p / ".ai-collab" / "INTAKE.md").write_text("mine\n", encoding="utf-8")   # both changed
            (t / ".ai-collab" / "ONBOARDING.md").write_text("new\n", encoding="utf-8")
            _, rows = fwversion.classify(p, t)
            st = {r: s for r, _, s in rows}
            self.assertEqual(st[".ai-collab/ROLES.md"], "outdated")
            self.assertEqual(st[".ai-collab/README.md"], "local")
            self.assertEqual(st[".ai-collab/INTAKE.md"], "conflict")
            self.assertEqual(st[".ai-collab/ONBOARDING.md"], "missing")


class AttributionTests(unittest.TestCase):
    """IP-0006: joining tool usage with job / task / stage / model."""

    def build(self, td: Path):
        root = make_repo(td / "repo")
        ev = [
            {"ts": "2026-12-01T10:00:00+08:00", "type": "job.started", "actor": "ORCHESTRATOR", "summary": "j", "job": "JOB-1"},
            {"ts": "2026-12-01T10:05:00+08:00", "type": "agent.dispatched", "actor": "ORCHESTRATOR", "summary": "Codex CLI gpt-9.9-test high",
             "job": "JOB-1", "task": "TASK-001", "round": 1, "run": "r1", "agent": "Codex CLI gpt-9.9-test high"},
            {"ts": "2026-12-01T10:35:00+08:00", "type": "agent.exited", "actor": "ORCHESTRATOR", "summary": "x", "job": "JOB-1", "task": "TASK-001", "round": 1, "run": "r1"},
            {"ts": "2026-12-01T11:00:00+08:00", "type": "task.done", "actor": "ORCHESTRATOR", "summary": "d", "job": "JOB-1", "task": "TASK-001", "round": 1},
            {"ts": "2026-12-01T12:00:00+08:00", "type": "job.done", "actor": "ORCHESTRATOR", "summary": "j", "job": "JOB-1"},
        ]
        (root / ".ai-collab" / "events.ndjson").write_text("\n".join(json.dumps(e) for e in ev) + "\n", encoding="utf-8")
        logs = root / ".ai-collab" / "logs"
        logs.mkdir()
        (logs / "TASK-001-R1-executor.jsonl").write_text(
            json.dumps({"type": "thread.started", "thread_id": "00000000-0000-0000-0000-000000000000"}) + "\n"
            + json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100, "cached_input_tokens": 50, "output_tokens": 7}}) + "\n",
            encoding="utf-8")
        cl = td / "claude"
        (cl / "s1" / "subagents").mkdir(parents=True)

        def asst(mid, ts, n):
            return {"type": "assistant", "timestamp": ts, "message": {"id": mid, "model": "claude-test",
                    "usage": {"input_tokens": n, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "output_tokens": 0}}}
        main = [asst("m1", "2026-12-01T02:10:00Z", 10),  # 10:10 +08: inside JOB-1 and TASK-001
                asst("m1", "2026-12-01T02:10:00Z", 10),  # duplicate usage block of the same message
                asst("m2", "2026-12-01T05:00:00Z", 5)]   # 13:00 +08: after the job
        (cl / "s1.jsonl").write_text("\n".join(json.dumps(x) for x in main) + "\n", encoding="utf-8")
        sub = [{"type": "user", "timestamp": "2026-12-01T02:20:00Z", "message": {"role": "user", "content": "You are the REVIEWER for TASK-001, round 1."}},
               asst("s1", "2026-12-01T02:21:00Z", 20)]
        (cl / "s1" / "subagents" / "agent-a1.jsonl").write_text("\n".join(json.dumps(x) for x in sub) + "\n", encoding="utf-8")
        return root, cl, logs

    def test_collect_attributes_and_conserves(self):
        with tempfile.TemporaryDirectory() as td:
            root, cl, logs = self.build(Path(td))
            r = attribution.collect(root, [cl], logs)
            self.assertEqual(r["claude_main"]["tokens_total"], 15)  # deduplicated
            self.assertEqual(r["claude_main"]["job_buckets"], {"time-window": 10, "none": 5})
            self.assertEqual(r["claude_main"]["by_job"], {"JOB-1": 10})
            self.assertEqual(r["per_task"]["TASK-001"]["subagent_by_stage"], {"review": 20})
            self.assertEqual(r["per_task"]["TASK-001"]["run_seconds"], 1800)
            self.assertEqual(r["rates"]["subagent_tokens_attributed_rate"], 1.0)
            self.assertEqual(r["rates"]["tasks_with_run_duration_rate"], 1.0)
            self.assertEqual(r["codex_models"], {"gpt-9.9-test": {"runs": 1, "input": 100, "output": 7}})
            self.assertEqual(r["codex_model_sources"], {"dispatch-event": 1})

    def test_codex_price_tiers_and_methods(self):
        p = {"input": 2.0, "cached_input": 0.1, "cache_write": 2.5, "output": 10.0,
             "long_context": {"input": 4.0, "cached_input": 0.2, "cache_write": 5.0, "output": 15.0}}
        short = {"input_tokens": 100_000, "cached_input_tokens": 60_000, "cache_write_input_tokens": 0, "output_tokens": 1_000, "reasoning_output_tokens": 400}
        # 40k uncached * 2 + 60k cached * 0.1 + 1k output * 10 (reasoning is inside output, not added again)
        self.assertAlmostEqual(attribution.price_usage(short, p, 272_000), (40_000 * 2 + 60_000 * 0.1 + 1_000 * 10) / 1e6)
        long = dict(short, input_tokens=300_000, cached_input_tokens=200_000)
        self.assertAlmostEqual(attribution.price_usage(long, p, 272_000), (100_000 * 4 + 200_000 * 0.2 + 1_000 * 15) / 1e6)
        pricing = {"codex": {"long_context_threshold_input_tokens": 272_000, "models": {"m": p}}}
        self.assertEqual(attribution.codex_cost("m", short, None, pricing)[1], "lower-bound")
        self.assertEqual(attribution.codex_cost("other", short, None, pricing), (None, "unpriced"))

    def test_subagent_without_task_counts_for_its_job(self):
        with tempfile.TemporaryDirectory() as td:
            root, cl, logs = self.build(Path(td))
            sub = [{"type": "user", "timestamp": "2026-12-01T02:40:00Z", "message": {"role": "user", "content": "You are the VERIFIER for the overall T2 verification."}},
                   {"type": "assistant", "timestamp": "2026-12-01T02:41:00Z", "message": {"id": "v1", "model": "claude-test",
                    "usage": {"input_tokens": 30, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "output_tokens": 0}}}]
            (cl / "s1" / "subagents" / "agent-a2.jsonl").write_text("\n".join(json.dumps(x) for x in sub) + "\n", encoding="utf-8")
            r = attribution.collect(root, [cl], logs)
            self.assertEqual(r["rates"]["subagent_tokens_attributed_rate"], round(20 / 50, 4))   # task only
            self.assertEqual(r["rates"]["subagent_tokens_attributed_task_or_job_rate"], 1.0)    # job window covers it
            self.assertEqual(r["claude_subagents"]["by_job"], {"JOB-1": 50})

    def test_overlapping_windows_are_shared_not_split(self):
        w = attribution.Windows({"A": (C.parse_ts("2026-12-01T10:00:00Z"), C.parse_ts("2026-12-01T12:00:00Z")),
                                 "B": (C.parse_ts("2026-12-01T11:00:00Z"), C.parse_ts("2026-12-01T13:00:00Z"))})
        self.assertEqual(sorted(w.containing(C.parse_ts("2026-12-01T11:30:00Z"))), ["A", "B"])
        self.assertEqual(w.containing(C.parse_ts("2026-12-01T10:30:00Z")), ["A"])
        self.assertEqual(w.containing(C.parse_ts("2026-12-01T14:00:00Z")), [])


class MainSessionAttributionTests(unittest.TestCase):
    """IP-0007: main-session calls attributed by the task IDs in their own tool inputs, for any agent with an adapter."""

    def repo(self, td: Path):
        root = make_repo(td / "repo")
        ev = [  # TASK-001 10:00-11:00 and TASK-002 10:10-11:00 overlap (parallel tasks); job 10:00-12:00 (+08)
            {"ts": "2026-12-01T10:00:00+08:00", "type": "job.started", "actor": "ORCHESTRATOR", "summary": "j", "job": "JOB-1"},
            {"ts": "2026-12-01T10:00:00+08:00", "type": "task.created", "actor": "ORCHESTRATOR", "summary": "t", "job": "JOB-1", "task": "TASK-001"},
            {"ts": "2026-12-01T10:10:00+08:00", "type": "task.created", "actor": "ORCHESTRATOR", "summary": "t", "job": "JOB-1", "task": "TASK-002", "round": 1},
            {"ts": "2026-12-01T11:00:00+08:00", "type": "task.merged", "actor": "ORCHESTRATOR", "summary": "m", "job": "JOB-1", "task": "TASK-001"},
            {"ts": "2026-12-01T11:00:00+08:00", "type": "task.merged", "actor": "ORCHESTRATOR", "summary": "m", "job": "JOB-1", "task": "TASK-002"},
            {"ts": "2026-12-01T12:00:00+08:00", "type": "job.closed", "actor": "ORCHESTRATOR", "summary": "j", "job": "JOB-1"},
        ]
        (root / ".ai-collab" / "events.ndjson").write_text("\n".join(json.dumps(e) for e in ev) + "\n", encoding="utf-8")
        return root

    @staticmethod
    def claude_call(mid, hhmm, n, path=None):
        content = [{"type": "tool_use", "name": "Read", "input": {"file_path": path}}] if path else [{"type": "text", "text": "ok"}]
        return {"type": "assistant", "timestamp": f"2026-12-01T{hhmm}:00Z", "message": {
            "id": mid, "model": "claude-test", "content": content,
            "usage": {"input_tokens": n, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "output_tokens": 0}}}

    def claude_dir(self, td: Path, calls):
        cl = td / "claude"
        cl.mkdir()
        (cl / "s1.jsonl").write_text("\n".join(json.dumps(x) for x in calls) + "\n", encoding="utf-8")
        return cl

    def by_id(self, r):
        return {c["id"]: (c["task"], c["task_method"]) for c in r["_calls"]}

    def test_exact_and_propagated_resolve_parallel_windows(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            root = self.repo(td)
            cl = self.claude_dir(td, [  # UTC; +08 is 10:20..10:50, inside both task windows
                self.claude_call("a", "02:20", 10, ".ai-collab/tasks/TASK-002.md"),
                self.claude_call("b", "02:25", 20),
                self.claude_call("c", "02:30", 30, ".ai-collab/reports/TASK-002-R1.md"),
                self.claude_call("d", "02:40", 40, ".ai-collab/tasks/TASK-001.md"),
                self.claude_call("e", "02:45", 50),
            ])
            r = attribution.collect(root, [cl], root / ".ai-collab" / "logs", detail=True, codex_home=td / "nocodex")
            got = self.by_id(r)
            self.assertEqual(got["a"], ("TASK-002", "exact"))
            self.assertEqual(got["b"], ("TASK-002", "propagated"))   # between two TASK-002 calls
            self.assertEqual(got["e"], (None, "shared"))             # no closing anchor: not guessed
            ms = r["main_sessions"]
            self.assertEqual(ms["tokens_total"], 150)
            self.assertEqual(sum(ms["task_buckets"].values()), 150)  # conservation
            self.assertEqual(r["per_task"]["TASK-002"]["main_by_method"], {"exact": 40, "propagated": 20})
            self.assertEqual(r["claude_main"]["task_buckets"], {"shared": 150})  # IP-0006 view unchanged
            self.assertEqual(r["rates"]["main_tokens_attributed_to_task_content_rate"], round(100 / 150, 4))

    def test_masked_validation_hides_own_mention(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            root = self.repo(td)
            cl = self.claude_dir(td, [
                self.claude_call("a", "02:20", 1, "TASK-002"), self.claude_call("c", "02:30", 1, "TASK-002"),
                self.claude_call("d", "02:40", 1, "TASK-001")])
            r = attribution.collect(root, [cl], root / ".ai-collab" / "logs", detail=True, codex_home=td / "nocodex")
            calls = sorted(r["_calls"], key=lambda c: c["ts"])
            anchors = [0, 1, 2]
            # c hidden: neighbours a (TASK-002) and d (TASK-001) disagree -> not propagated; windows are shared.
            self.assertEqual(attribution.decide_task(calls, 1, anchors, hide_self=True), (None, "shared"))
            # a hidden: no previous anchor -> falls back to windows.
            self.assertEqual(attribution.decide_task(calls, 0, anchors, hide_self=True), (None, "shared"))

    def test_propagation_respects_gap_and_conflicting_mentions(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            root = self.repo(td)
            cl = self.claude_dir(td, [
                self.claude_call("a", "02:11", 1, "TASK-002"), self.claude_call("b", "02:12", 1),
                {"type": "assistant", "timestamp": "2026-12-01T02:13:00Z", "message": {
                    "id": "x", "model": "claude-test", "usage": {"input_tokens": 1, "output_tokens": 0},
                    "content": [{"type": "tool_use", "name": "Bash", "input": {"command": "diff TASK-001 TASK-002"}}]}},
                self.claude_call("c", "02:14", 1, "TASK-002"),
                self.claude_call("d", "02:15", 1), self.claude_call("e", "02:55", 1, "TASK-002")])
            r = attribution.collect(root, [cl], root / ".ai-collab" / "logs", detail=True, codex_home=td / "nocodex")
            got = self.by_id(r)
            self.assertEqual(got["b"][1], "shared")       # a TASK-001 mention sits between the anchors
            self.assertEqual(got["x"], (None, "shared"))  # names two tasks, windows overlap
            self.assertEqual(got["d"][1], "shared")       # anchors 41 minutes apart > PROPAGATE_MAX_GAP_S

    def test_monitoring_rates_need_enough_data(self):
        """DET-ATTR-03/04 inputs: reported only above the minimum sample, counted like the bench."""
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            root = self.repo(td)
            cl = self.claude_dir(td, [
                self.claude_call("a", "02:20", 10, "TASK-002"), self.claude_call("b", "02:25", 20),
                self.claude_call("c", "02:30", 30, "TASK-002"), self.claude_call("d", "02:40", 40, "TASK-001"),
                self.claude_call("e", "02:45", 50)])
            logs = root / ".ai-collab" / "logs"
            r = attribution.collect(root, [cl], logs, codex_home=td / "nocodex")
            self.assertIsNone(r["rates"]["main_tokens_task_exact_in_jobs_rate"])  # 5 calls < MONITOR_MIN_CALLS
            self.assertIsNone(r["rates"]["main_task_masked_precision"])
            # a, c, d name one task; hidden one at a time none can be recovered (windows overlap, neighbours disagree).
            self.assertEqual({k: r["main_sessions"]["masked_validation"][k] for k in ("calls", "predicted", "correct")},
                             {"calls": 3, "predicted": 0, "correct": 0})
            self.assertEqual(r["main_sessions"]["in_job"], {"calls": 5, "tokens": 150, "exact": 80})
            with mock.patch.object(attribution, "MONITOR_MIN_CALLS", 1):
                r = attribution.collect(root, [cl], logs, codex_home=td / "nocodex")
            self.assertEqual(r["rates"]["main_tokens_task_exact_in_jobs_rate"], round(80 / 150, 4))

    def test_attribution_detectors_point_at_reported_rates(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            root = self.repo(td)
            cl = self.claude_dir(td, [self.claude_call("a", "02:20", 1, "TASK-002")])
            r = attribution.collect(root, [cl], root / ".ai-collab" / "logs", codex_home=td / "nocodex")
        dets = json.loads((COLLAB.parents[1] / ".ai-collab" / "improve" / "detectors.json").read_text(encoding="utf-8"))["detectors"]
        attr = [d for d in dets if d["id"].startswith("DET-ATTR-")]
        self.assertEqual(len(attr), 4)
        for d in attr:
            self.assertTrue(d["metric"].startswith("attribution.rates."), d["id"])
            self.assertIn(d["metric"].split(".")[-1], r["rates"], d["id"])

    def test_codex_main_session_adapter(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            root = self.repo(td)
            day = td / "codex" / "sessions" / "2026" / "12" / "01"
            day.mkdir(parents=True)

            def tc(ts, total, inp, out):
                return {"timestamp": ts, "type": "event_msg", "payload": {"type": "token_count", "info": {
                    "total_token_usage": {"total_tokens": total},
                    "last_token_usage": {"input_tokens": inp, "cached_input_tokens": inp // 2, "output_tokens": out}}}}
            main = [{"timestamp": "2026-12-01T02:15:00Z", "type": "session_meta", "payload": {"source": "cli", "cwd": str(root)}},
                    {"timestamp": "2026-12-01T02:20:00Z", "type": "response_item", "payload": {
                        "type": "function_call", "name": "shell", "arguments": json.dumps({"command": ["cat", ".ai-collab/tasks/TASK-001.md"]})}},
                    tc("2026-12-01T02:20:05Z", 110, 100, 10),
                    tc("2026-12-01T02:20:06Z", 110, 100, 10),    # repeated record: counted once
                    {"timestamp": "2026-12-01T02:25:00Z", "type": "response_item", "payload": {
                        "type": "custom_tool_call", "name": "apply_patch", "input": "*** Update File: .ai-collab/reports/TASK-001-R1.md"}},
                    tc("2026-12-01T02:25:05Z", 330, 200, 20)]
            (day / "rollout-2026-12-01T10-15-00-main.jsonl").write_text("\n".join(json.dumps(x) for x in main) + "\n", encoding="utf-8")
            exec_run = [{"timestamp": "2026-12-01T02:15:00Z", "type": "session_meta", "payload": {"source": "exec", "cwd": str(root)}},
                        tc("2026-12-01T02:20:05Z", 999, 999, 0)]
            (day / "rollout-2026-12-01T10-15-00-exec.jsonl").write_text("\n".join(json.dumps(x) for x in exec_run) + "\n", encoding="utf-8")
            cl = td / "claude"
            cl.mkdir()
            r = attribution.collect(root, [cl], root / ".ai-collab" / "logs", detail=True, codex_home=td / "codex")
            ms = r["main_sessions"]
            self.assertEqual(ms["by_agent"], {"codex": 330})  # exec run excluded, repeat skipped
            self.assertEqual(ms["task_buckets"], {"exact": 330})
            self.assertEqual(r["per_task"]["TASK-001"]["main_tokens"], 330)
            self.assertEqual(r["claude_main"]["tokens_total"], 0)


class MeasurementGapTests(unittest.TestCase):
    """Framework 1.2.3: windows, per-job event checks, bookkeeping-fix rule, release evidence drafts."""

    def test_bookkeeping_fix_rule_names_a_record(self):
        fixes = ["collab: JOB-1 fix UD-0186 and STATE text lost to shell expansion", "collab: handoff 路徑字元修正",
                 "collab: 修正事件時間", "collab: 更正事件時間（先前寫成估計值）", "collab: STATE 修正 TASK-059 狀態文字",
                 "collab: TASK-022 派工；修正 WORKTREES 的列", "collab: corrected event times",
                 "collab: STATE question number fix"]  # 1.2.5: the record named further from a closing fix word
        others = ["collab: AC16 驗收未通過（9 項修正）", "collab: D-0187；TASK-051 合約（P3 修正與建置錯誤處理）",
                  "collab: 記錄 D-0068（更正查字設計的兩個錯誤例子）", "collab: 記錄 D-0020，新增修正任務 TASK-004",
                  "collab: framework preflight fix", "collab: TASK-079 fix loop round 2", "TASK-001 fix STATE parser",
                  "collab: CONTEXT digest AC15 feedback and fix tasks"]  # 1.2.5: product fix tasks, not a record fix
        self.assertEqual([s for s in fixes if not metrics.BOOKKEEPING_FIX_RE.search(s)], [])
        self.assertEqual([s for s in others if metrics.BOOKKEEPING_FIX_RE.search(s)], [])

    def test_event_tool_written_rate_counts_from_the_first_marked_line(self):
        """DET-EVT-03 input (1.2.5): lines before event.py marked its own are not judged; no rate below 50 lines."""
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(Path(td))
            path = root / ".ai-collab" / "events.ndjson"
            hand = {"ts": "2026-12-01T10:00:00+08:00", "type": "note", "actor": "ORCHESTRATOR", "summary": "a"}
            tool = dict(hand, via="event.py")
            path.write_text((json.dumps(hand) + "\n") * 30 + (json.dumps(tool) + "\n") * 10, encoding="utf-8")
            ev = metrics.collect_events(root, None, None)
            self.assertEqual(ev["event_writer_counts"], {"lines_since_mark": 10, "tool_written": 10, "hand_written": 0})
            self.assertIsNone(ev["event_tool_written_rate"])
            path.write_text((json.dumps(hand) + "\n") * 30 + (json.dumps(tool) + "\n") * 45 + (json.dumps(hand) + "\n") * 15, encoding="utf-8")
            ev = metrics.collect_events(root, None, None)
            self.assertEqual(ev["event_writer_counts"], {"lines_since_mark": 60, "tool_written": 45, "hand_written": 15})
            self.assertEqual(ev["event_tool_written_rate"], 0.75)
            self.assertEqual(ev["event_anomaly_counts"]["anomalies"], 0)  # the anomaly count does not change
        dets = json.loads((COLLAB.parents[1] / ".ai-collab" / "improve" / "detectors.json").read_text(encoding="utf-8"))["detectors"]
        d = next(x for x in dets if x["id"] == "DET-EVT-03")
        self.assertEqual((d["metric"], d["op"]), ("events.event_tool_written_rate", "<"))
        self.assertTrue(detect.fires(detect.value_of({"events": ev}, d["metric"]), d["op"], d["threshold"]))
        self.assertFalse(detect.fires(detect.value_of({"events": {"event_tool_written_rate": None}}, d["metric"]), d["op"], d["threshold"]))

    def test_ip5_release_evidence_counts_marked_events(self):
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(Path(td))
            path = root / ".ai-collab" / "events.ndjson"
            hand = {"ts": "2026-12-12T10:00:00+08:00", "type": "note", "actor": "ORCHESTRATOR", "summary": "a"}
            path.write_text(json.dumps(dict(hand, via="event.py")) + "\n" + (json.dumps(hand) + "\n") * 3, encoding="utf-8")
            args = mock.Mock(repo=str(root), since="2026-12-11", until=None)
            _, cand, _ = release_evidence.measure_ip5(args)
            self.assertEqual((cand["events"], cand["events_written_by_tool"], cand["events_hand_written"]), (4, 1, 3))

    def test_event_check_by_job_and_window(self):
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(Path(td))
            path = root / ".ai-collab" / "events.ndjson"
            lines = [json.dumps({"ts": "2026-12-01T10:00:00+08:00", "type": "job.started", "actor": "ORCHESTRATOR", "summary": "a", "job": "JOB-A"}),
                     json.dumps({"ts": "2026-12-02T10:00:00+08:00", "type": "job.started", "actor": "ORCHESTRATOR", "summary": "b", "job": "JOB-B"}),
                     "{not json",  # belongs to JOB-B, the last parseable line before it
                     json.dumps({"ts": "2026-12-02T11:00:00+08:00", "type": "made.up", "actor": "ORCHESTRATOR", "summary": "b", "job": "JOB-B"})]
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            whole = event.check(root, path)
            a = event.check(root, path, job="JOB-A")
            b = event.check(root, path, job="JOB-B")
            win = event.check(root, path, since=C.parse_day("2026-12-02"))
            self.assertEqual((whole["lines"], a["lines"], b["lines"], win["lines"]), (4, 1, 3, 3))
            self.assertEqual((a["anomalies"], b["anomalies"]), (0, 2))
            self.assertEqual(b["parse_errors"], whole["parse_errors"])

    def test_events_anomaly_rate_needs_enough_events(self):
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(Path(td))
            ev = {"ts": "2026-12-01T10:00:00+08:00", "type": "job.started", "actor": "ORCHESTRATOR", "summary": "a", "job": "JOB-A"}
            path = root / ".ai-collab" / "events.ndjson"
            path.write_text(json.dumps(ev) + "\n", encoding="utf-8")
            self.assertIsNone(metrics.collect_events(root, None, None)["event_anomalies_per_100"])
            path.write_text((json.dumps(ev) + "\n") * 60 + json.dumps(dict(ev, type="made.up")) + "\n", encoding="utf-8")
            self.assertEqual(metrics.collect_events(root, None, None)["event_anomalies_per_100"], round(100 / 61, 3))

    def test_release_evidence_guardrails(self):
        spec = {"guardrails": [{"metric": "masked_task_precision", "min": 0.9}, {"metric": "token_conservation_error", "max": 0},
                               {"metric": "codex_runs_with_model_rate", "no_worse_than_baseline": True}]}
        g = release_evidence.guardrails_from(spec, {"codex_runs_with_model_rate": 0.8},
                                             {"masked_task_precision": 0.85, "token_conservation_error": 0, "codex_runs_with_model_rate": 0.8})
        self.assertEqual([(x["metric"], x["baseline"], x["candidate"]) for x in g],
                         [("masked_task_precision", 0.9, 0.85), ("token_conservation_error", 0, 0), ("codex_runs_with_model_rate", 0.8, 0.8)])
        gate = {"rules": {"metric_directions": {"masked_task_precision": "higher", "token_conservation_error": "lower"}}}
        problems = release_evidence.check_guardrails(gate, g)
        self.assertEqual(len(problems), 2)
        self.assertIn("regressed", problems[0])
        self.assertIn("no direction", problems[1])

    def test_attribution_window_counts_only_tasks_inside_it(self):
        with tempfile.TemporaryDirectory() as td:
            root, cl, logs = AttributionTests("test_collect_attributes_and_conserves").build(Path(td))
            r = attribution.collect(root, [cl], logs, since=C.parse_day("2026-12-02"), codex_home=Path(td) / "nocodex")
            self.assertEqual((r["tasks"], r["codex_runs"]), (0, 0))
            self.assertIsNone(r["rates"]["tasks_with_run_duration_rate"])


def git_bash():
    """The bash that ships with Git. On Windows a bare `bash` may resolve to WSL, which cannot read
    Windows worktree paths; the protocol's scripts run under Git Bash."""
    if sys.platform.startswith("win"):
        try:
            exec_path = subprocess.run(["git", "--exec-path"], capture_output=True, text=True, check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None
        root = Path(exec_path).parents[2]  # <Git>/mingw64/libexec/git-core -> <Git>
        cand = root / "bin" / "bash.exe"
        return str(cand) if cand.exists() else None
    return shutil.which("bash")


@unittest.skipUnless(git_bash(), "Git Bash not available")
class PreflightControlCheckoutTests(unittest.TestCase):
    """codex-preflight.sh must accept a trial control worktree and refuse a task worktree (framework trial 1)."""

    def run_preflight(self, cwd: Path, task_wt: Path) -> str:
        p = subprocess.run([git_bash(), "scripts/codex-preflight.sh", "TASK-001", "executor", str(task_wt),
                            str(cwd / ".ai-collab" / "logs" / "TASK-001-R1-executor.last.md")],
                           cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        return p.stdout + p.stderr

    def test_control_checkout_rules(self):
        with tempfile.TemporaryDirectory() as td:
            main = make_repo(Path(td) / "main")
            (main / "scripts").mkdir()
            shutil.copy(FRAMEWORK / "scripts" / "codex-preflight.sh", main / "scripts" / "codex-preflight.sh")
            (main / "scripts" / "collab").mkdir()
            shutil.copy(COLLAB / "worktree_location.py", main / "scripts" / "collab" / "worktree_location.py")
            (main / ".ai-collab" / "STATE.md").write_text("# STATE\n", encoding="utf-8")
            # Real projects carry the template's .gitattributes; without it Git for Windows checks shell scripts out with CRLF.
            shutil.copy(FRAMEWORK / ".gitattributes", main / ".gitattributes")
            git(main, "add", "-A")
            git(main, "commit", "-q", "-m", "base")
            pilot = Path(td) / "main.fw-pilot"
            task = Path(td) / "main.worktrees" / "task"  # an allowed location (worktree_location.py)
            git(main, "worktree", "add", "-q", "-b", "trial/fw-x", str(pilot))
            git(main, "worktree", "add", "-q", "-b", "agent/TASK-001", str(task))
            msg = "run this from the"
            self.assertNotIn(msg, self.run_preflight(pilot, task))
            self.assertIn("note: control checkout is a linked worktree", self.run_preflight(pilot, task))
            self.assertIn("not from a task worktree", self.run_preflight(task, task))
            self.assertNotIn(msg, self.run_preflight(main, task))


class TemplateLedgerTests(unittest.TestCase):
    """framework/improvements/ is the template's own ledger: never used silently, never installed into projects."""

    def test_ledger_dir_stops_when_template_ledger_present_without_variable(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "framework" / "improvements").mkdir(parents=True)
            with self.assertRaises(SystemExit) as cm:
                C.ledger_dir(root)
            self.assertIn("COLLAB_IMPROVE_DIR", str(cm.exception))
            os.environ["COLLAB_IMPROVE_DIR"] = "framework/improvements"
            try:
                self.assertEqual(C.ledger_dir(root), root / "framework" / "improvements")
            finally:
                os.environ.pop("COLLAB_IMPROVE_DIR", None)

    def test_install_into_new_repo_leaves_template_history_out(self):
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "newproject"
            subprocess.run(["git", "init", "-q", "-b", "main", str(proj)], check=True)
            env = {k: v for k, v in os.environ.items() if k != "COLLAB_IMPROVE_DIR"}
            p = subprocess.run([sys.executable, str(COLLAB / "fwversion.py"), "upgrade", "--template", str(FRAMEWORK),
                                "--project", str(proj), "--apply"], capture_output=True, text=True, env=env)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertFalse((proj / "framework").exists())
            for rel in (".ai-collab/STATE.md", ".ai-collab/improve/gate.json", "scripts/collab/improve.py", "CLAUDE.md", ".gitattributes"):
                self.assertTrue((proj / rel).exists(), rel)
            self.assertFalse(list((proj / ".ai-collab" / "improve").glob("proposals/*")))
            s = subprocess.run([sys.executable, str(proj / "scripts" / "collab" / "improve.py"), "status"],
                               cwd=proj, capture_output=True, text=True, env=env)
            self.assertEqual(s.returncode, 0, s.stderr)


class IgnoredDiffTests(unittest.TestCase):
    """Git-ignored local data that a new checkout lacks is listed before dispatch (framework trial 1, finding 3)."""

    def test_lists_missing_local_data(self):
        with tempfile.TemporaryDirectory() as td:
            main = Path(td) / "main"
            subprocess.run(["git", "init", "-q", "-b", "main", str(main)], check=True)
            (main / ".gitignore").write_text("secret.env\ndata/\nnode_modules/\n.worktrees/\n*.log\n", encoding="utf-8")
            git(main, "add", "-A")
            git(main, "commit", "-q", "-m", "base")
            (main / "secret.env").write_text("K=1\n", encoding="utf-8")
            (main / "data").mkdir()
            (main / "data" / "pack.bin").write_bytes(b"x" * 10)
            (main / "node_modules" / "lib").mkdir(parents=True)
            (main / "node_modules" / "lib" / "index.js").write_text("x\n", encoding="utf-8")
            (main / "run.log").write_text("log\n", encoding="utf-8")
            target = Path(td) / "main.trial"
            git(main, "worktree", "add", "-q", "-b", "trial/x", str(target))
            git(main, "worktree", "add", "-q", "-b", "agent/TASK-001", str(main / ".worktrees" / "TASK-001"))
            (main / ".worktrees" / "TASK-001" / "secret.env").write_text("K=2\n", encoding="utf-8")

            res = ignored_diff.compare(main, target)
            self.assertEqual(sorted(e["path"] for e in res["missing"]), ["data/", "secret.env"])
            self.assertEqual(res["present"], [])
            self.assertEqual(res["skipped_regenerable"], 3)  # node_modules/, run.log, .worktrees/

            everything = ignored_diff.compare(main, target, include_all=True, sizes=True)
            self.assertIn("node_modules/", [e["path"] for e in everything["missing"]])
            self.assertNotIn(".worktrees/", [e["path"] for e in everything["missing"]])
            self.assertEqual({e["path"]: e["bytes"] for e in everything["missing"]}["data/"], 10)

            (target / "secret.env").write_text("K=1\n", encoding="utf-8")
            self.assertEqual(ignored_diff.main(["--target", str(target), "--json"]), 1)  # default source: main worktree
            (target / "data").mkdir()
            self.assertEqual(ignored_diff.main(["--source", str(main), "--target", str(target)]), 0)
            self.assertEqual(ignored_diff.main(["--source", str(main), "--target", str(main)]), 2)


class ExecutorRunKindTests(unittest.TestCase):
    """Framework 1.2.6 (IP-0002 option D): one kind per executor run, a stop counted once, tokens per kind."""

    @staticmethod
    def _ev(ts, etype, summary, actor="ORCHESTRATOR", **extra):
        return dict({"ts": f"2026-12-{ts}:00+08:00", "type": etype, "actor": actor, "summary": summary}, **extra)

    def _project(self, td, t4_reason=None):
        root = make_repo(Path(td))
        E = self._ev

        def disp(ts, run, task, rnd, **extra):
            return E(ts, "agent.dispatched", "d", run=run, task=task, round=rnd, **extra)

        def done(ts, run, task, rnd, summary, etype="agent.exited", **extra):
            return E(ts, etype, summary, run=run, task=task, round=rnd, **extra)

        t4 = {"status": "NEEDS_CLARIFICATION", "reason": t4_reason} if t4_reason else {}
        lines = [
            # TASK-005: first implementation before the window, rework inside it.
            disp("01T09:00", "TASK-005-R1-executor", "TASK-005", 1),
            done("01T09:30", "TASK-005-R1-executor", "TASK-005", 1, "REPORT_READY"),
            # TASK-001: implemented, a stop during rework (reason on the exit event), then the rework itself.
            disp("02T10:00", "TASK-001-R1-executor", "TASK-001", 1, role="EXECUTOR", log=".ai-collab/logs/TASK-001-R1-executor.jsonl"),
            done("02T10:10", "TASK-001-R1-executor", "TASK-001", 1, "REPORT_READY; committed abc1234"),
            done("02T10:10", "TASK-001-R1-executor", "TASK-001", 1, "REPORT_READY; committed abc1234"),  # merged twice
            disp("02T10:11", "TASK-001-R1-reviewer", "TASK-001", 1, role="REVIEWER"),
            done("02T10:20", "TASK-001-R1-reviewer", "TASK-001", 1, "NEEDS_ARBITRATION P2"),
            disp("02T11:00", "TASK-001-R2-executor", "TASK-001", 2, role="EXECUTOR", log=r".ai-collab\logs\TASK-001-R2-executor.jsonl"),
            done("02T11:05", "TASK-001-R2-executor", "TASK-001", 2, "exit 0", status="NEEDS_CLARIFICATION", reason="scope"),
            disp("02T11:20", "TASK-001-R2-executor-a2", "TASK-001", 2, role="EXECUTOR"),
            done("02T11:40", "TASK-001-R2-executor-a2", "TASK-001", 2, "REPORT_READY after NEEDS_CLARIFICATION D-1"),
            # TASK-002: no role on the dispatch (older logs); the stop and its reason come from the executor's own event.
            disp("02T10:00", "TASK-002-R1-executor", "TASK-002", 1),
            E("02T10:05", "report.ready", "questions listed", actor="EXECUTOR", task="TASK-002", round=1,
              status="NEEDS_CLARIFICATION", reason="spec"),
            done("02T10:06", "TASK-002-R1-executor", "TASK-002", 1, "exit 0"),
            disp("02T10:30", "TASK-002-R1-executor-a2", "TASK-002", 1),
            E("02T10:50", "report.ready", "ready", actor="EXECUTOR", task="TASK-002", round=1, status="REPORT_READY"),
            done("02T10:51", "TASK-002-R1-executor-a2", "TASK-002", 1, "exit 0"),
            # TASK-003: a failed run and one still open.
            disp("02T12:00", "TASK-003-R1-executor", "TASK-003", 1, role="EXECUTOR"),
            done("02T12:05", "TASK-003-R1-executor", "TASK-003", 1, "usage limit", etype="agent.failed"),
            disp("02T12:30", "TASK-003-R1-executor-a2", "TASK-003", 1, role="EXECUTOR"),
            # TASK-004: a stop written the old way, no reason.
            disp("02T12:00", "TASK-004-R1-executor", "TASK-004", 1, role="EXECUTOR"),
            done("02T12:04", "TASK-004-R1-executor", "TASK-004", 1, "NEEDS_CLARIFICATION upgrade order", **t4),
            disp("02T13:00", "TASK-005-R2-executor", "TASK-005", 2, role="EXECUTOR"),
            done("02T13:20", "TASK-005-R2-executor", "TASK-005", 2, "REPORT_READY"),
        ]
        (root / ".ai-collab" / "events.ndjson").write_text("\n".join(json.dumps(l) for l in lines) + "\n", encoding="utf-8")
        logs = root / ".ai-collab" / "logs"
        logs.mkdir()
        for run, tokens in (("TASK-001-R1-executor", 1000), ("TASK-001-R2-executor", 100), ("TASK-001-R2-executor-a2", 400)):
            (logs / f"{run}.jsonl").write_text(json.dumps({"type": "turn.completed", "usage": {
                "input_tokens": tokens, "cached_input_tokens": tokens // 2, "output_tokens": 10}}) + "\n", encoding="utf-8")
        return root

    def test_confirmed_non_start(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._project(td)
            path = root / ".ai-collab" / "events.ndjson"
            start = dict(type="agent.dispatched", task="TASK-001", role="EXECUTOR", run="r", job="j",
                         ts="2026-12-02T10:00:00+08:00")
            for kind, expected in (("agent.not_started", "not_started"), ("agent.exited", "unknown")):
                end = dict(start, type=kind)
                path.write_text(json.dumps(start) + "\n" + json.dumps(end) + "\n", encoding="utf-8")
                runs = metrics.collect_executor_runs(root, None, None)
                self.assertEqual(runs["per_run"][0]["kind"], expected)
                counts = runs["by_kind"]
                self.assertEqual(counts[expected], 1)
                self.assertEqual(counts["first_implementation"], 0)
                self.assertEqual(counts["rework"], 0)

    def test_legacy_run_events(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._project(td)
            path = root / ".ai-collab" / "events.ndjson"
            start = dict(event="agent.dispatched", task="TASK-001", role="EXECUTOR", run="r", job="j")
            for event, kind in (("agent.exited", "first_implementation"), ("agent.not_started", "not_started")):
                end = dict(start, event=event)
                if event == "agent.exited":
                    end["status"] = "REPORT_READY"
                path.write_text(json.dumps(start) + "\n" + json.dumps(end) + "\n", encoding="utf-8")
                self.assertEqual(metrics.executor_runs(root)[0]["kind"], kind)

    def test_exit_with_non_start(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._project(td)
            path = root / ".ai-collab" / "events.ndjson"
            start = dict(type="agent.dispatched", task="TASK-001", role="EXECUTOR", run="r", job="j")
            end = dict(start, type="agent.exited", status="REPORT_READY")
            non_start = dict(start, type="agent.not_started")
            for events in ((start, end), (start, non_start, end), (start, end, non_start)):
                path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
                self.assertEqual(metrics.executor_runs(root)[0]["kind"], "first_implementation")

    def test_kinds_stops_and_tokens(self):
        with tempfile.TemporaryDirectory() as td:
            root = self._project(td)
            er = metrics.collect_executor_runs(root, C.parse_day("2026-12-02"), None)
            kinds = {r["run"]: r["kind"] for r in er["per_run"]}
            self.assertEqual(kinds, {
                "TASK-001-R1-executor": "first_implementation", "TASK-001-R2-executor": "stop", "TASK-001-R2-executor-a2": "rework",
                "TASK-002-R1-executor": "stop", "TASK-002-R1-executor-a2": "first_implementation",
                "TASK-003-R1-executor": "failed", "TASK-003-R1-executor-a2": "open",
                "TASK-004-R1-executor": "stop", "TASK-005-R2-executor": "rework"})  # the reviewer's run is not there
            self.assertEqual((er["runs"], er["tasks"]), (9, 5))
            self.assertEqual(er["by_kind"], {"stop": 3, "first_implementation": 2, "rework": 2, "failed": 1, "open": 1})
            self.assertEqual(er["stops"], {
                "runs": 3, "before_first_implementation": 2, "after_first_implementation": 1, "tasks_with_stop": 3, "max_per_task": 1,
                "by_reason": {"scope": 1, "spec": 1, "other": 0, "unrecorded": 1},
                "reason_sources": {"exit": 1, "report": 1, "none": 1}})
            self.assertEqual((er["stops_per_task"], er["rework_runs_per_task"], er["runs_per_task"], er["tasks_with_stop_rate"],
                              er["single_run_task_rate"]), (0.6, 0.4, 1.8, 0.6, 0.0))
            self.assertEqual(er["stop_reason_recorded_rate"], 0.6667)
            self.assertIsNone(er["stops_per_task_by_reason"])  # one stop has no reason: no partial split
            self.assertEqual(er["status_sources"], {"exit-summary": 4, "exit-field": 1, "report-field": 2, "none": 2})
            tok = er["tokens"]
            self.assertEqual((tok["runs_with_log"], tok["input_tokens"]), (3, 1500))
            self.assertEqual({k: (v["runs"], v["runs_with_log"], v["input_tokens"], v["input_share"]) for k, v in tok["by_kind"].items()},
                             {"stop": (3, 1, 100, 0.0667), "first_implementation": (2, 1, 1000, 0.6667), "rework": (2, 1, 400, 0.2667),
                              "failed": (1, 0, 0, 0.0), "open": (1, 0, 0, 0.0)})
            # The old counter counts every event that carries the words; the new one counts runs.
            self.assertEqual(metrics.collect_events(root, C.parse_day("2026-12-02"), None)["needs_clarification"], 2)
            # Without a window TASK-005's first implementation is there too.
            whole = metrics.collect_executor_runs(root, None, None)
            self.assertEqual((whole["runs"], whole["by_kind"]["first_implementation"], whole["single_run_task_rate"]), (10, 3, 0.0))
            self.assertIn("executor runs: n=9 tasks=5", metrics.show({"executor_runs": er}))
            self.assertEqual(metrics.collect_executor_runs(root, C.parse_day("2027-01-01"), None), {"present": False})

    def test_reason_split_and_bench_file(self):
        import contextlib
        import io
        import run_kinds
        with tempfile.TemporaryDirectory() as td:
            root = self._project(td, t4_reason="other")
            er = metrics.collect_executor_runs(root, C.parse_day("2026-12-02"), None)
            self.assertEqual(er["stops_per_task_by_reason"], {"scope": 0.2, "spec": 0.2, "other": 0.2})
            self.assertEqual(er["stop_reason_recorded_rate"], 1.0)
            out = Path(td) / "out" / "baseline.json"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(run_kinds.main(["--repo", str(root), "--since", "2026-12-02", "--out", str(out), "--runs"]), 0)
            res = json.loads(out.read_text(encoding="utf-8"))
            flat = {k: v for k, v in res.items() if k != "details"}
            self.assertEqual(flat, {
                "samples": 5, "clarification_stops_per_task": 0.6, "scope_stops_per_task": 0.2, "spec_stops_per_task": 0.2,
                "other_stops_per_task": 0.2, "rework_runs_per_task": 0.4, "executor_runs_per_task": 1.8, "tasks_with_stop_rate": 0.6,
                "single_run_task_rate": 0.0, "stop_reason_recorded_rate": 1.0, "stop_input_token_share": 0.0667,
                "rework_input_token_share": 0.2667})
            self.assertEqual(res["details"]["window"], {"since": "2026-12-02", "until": None})
            self.assertEqual(len(res["details"]["per_run"]), 9)
            empty = run_kinds.measure(root, C.parse_day("2027-01-01"))
            self.assertEqual(empty["samples"], 0)

    def test_rework_detectors_carry_the_run_kinds_as_evidence(self):
        dets = {d["id"]: d for d in json.loads((FRAMEWORK / ".ai-collab" / "improve" / "detectors.json").read_text(encoding="utf-8"))["detectors"]}
        for det in ("DET-REWORK-01", "DET-CLAR-01"):
            self.assertIn("executor_runs.by_kind", dets[det]["evidence"])
            self.assertIn("executor_runs.stops", dets[det]["evidence"])
        # DET-CLAR-01 counts a stop once per run (HUMAN_OWNER, 2026-12-14); it used the mention count before.
        clar = dets["DET-CLAR-01"]
        self.assertEqual((clar["metric"], clar["op"], clar["threshold"]), ("executor_runs.stops_per_task", ">", 0.3))
        with tempfile.TemporaryDirectory() as td:
            snap = {"executor_runs": metrics.collect_executor_runs(self._project(td), None, None)}
            for path in set(clar["evidence"]) | set(dets["DET-REWORK-01"]["evidence"][-2:]):
                self.assertIsNotNone(detect.dig(snap, path), path)
            self.assertEqual(detect.value_of(snap, clar["metric"]), 0.6)  # 3 stops over 5 tasks
            self.assertTrue(detect.fires(detect.value_of(snap, clar["metric"]), clar["op"], clar["threshold"]))
        self.assertFalse(detect.fires(detect.value_of({"executor_runs": {"present": False}}, clar["metric"]), clar["op"], clar["threshold"]))


class ContractCheckTests(unittest.TestCase):
    """IP-0002 option E: the scope pre-check of a contract and its replay on past contracts."""

    CONTRACT = "\n".join([
        "# TASK-001", "", "## Objective", "", "- `lib/ignored/elsewhere.dart` is not an allowed entry", "",
        "## Allowed Files", "", "In the worktree `H:\\x\\.worktrees\\TASK-001`:", "",
        "- `lib/reader/reader_screen.dart`、`reader_panel.dart`（only the new parameter `ReaderPanel`）",
        "- `lib/ui/tokens.dart`: constants only",
        "- `test/reader/new_*_test.dart` (new files), `scripts/{tool,gen}.py`",
        "- `web/**`",
        "- docs/reader.md and nothing else",
        "- `lib/ui/tokens.dart` again",
        "", "## Forbidden Files", "", "- `lib/app/home.dart`", "", "## Round 2", "", "- `lib/late/added.dart`", ""])

    FILES = {
        "lib/reader/reader_screen.dart": "class ReaderScreen {}\n",
        "lib/reader/reader_panel.dart": "import 'reader_screen.dart';\n",
        "lib/ui/tokens.dart": "const a = 1;\n",
        "lib/app/home.dart": "import 'package:x/reader/reader_screen.dart';\nimport 'package:x/ui/tokens.dart';\n",
        "lib/app/other.dart": "import 'package:x/ui/tokens.dart';\n",
        "lib/app/my_reader_screen.dart": "// part of my_reader_screen.dart, about the reader_screen\n",
        "test/reader/reader_screen_test.dart": "import 'package:x/reader/reader_screen.dart';\n",
        "test/reader/new_thing_test.dart": "import 'package:x/reader/reader_screen.dart';\n",
        "test/app/home_test.dart": "import 'package:x/ui/tokens.dart';\n",
        "docs/reader.md": "See reader_screen.dart.\n",
        "docs/design.md": "The file `lib/reader/reader_screen.dart` draws the page; docs/reader.md says how.\n",
        "scripts/tool.py": "X = 1\n",
        "scripts/run.py": "import os\nimport tool as T\n",
        "scripts/attr.py": "import os\nx = self.tool\ny = 'tool'\n",
        "scripts/pkg.py": "from tool.sub import x\n",
        "web/app.js": "export const a = 1;\n",
        "server/main.js": "const a = require('../web/app');\n",
        ".ai-collab/tasks/TASK-001.md": None,  # the contract itself: never searched
    }

    def _repo(self, td):
        root = Path(td) / "proj"
        subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
        for rel, body in self.FILES.items():
            f = root / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(self.CONTRACT if body is None else body, encoding="utf-8")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "base")
        return root

    def test_allowed_entries_and_matching(self):
        import contract_check as K
        entries = K.allowed_entries(self.CONTRACT)
        self.assertEqual(entries, [
            "lib/reader/reader_screen.dart", "lib/reader/reader_panel.dart", "lib/ui/tokens.dart",
            "test/reader/new_*_test.dart", "scripts/tool.py", "scripts/gen.py", "web/**", "docs/reader.md"])
        self.assertEqual(sum(len(K.bullet_entries(b)) for b in K.section_bullets(self.CONTRACT)), 9)  # tokens.dart twice
        allowed = K.Allowed(entries)
        for path in ("lib/reader/reader_screen.dart", "app/client/lib/reader/reader_screen.dart", "web/a/b/c.js",
                     "test/reader/new_thing_test.dart", "pkg/docs/reader.md"):
            self.assertIn(path, allowed, path)
        for path in ("lib/reader/my_reader_screen.dart", "lib/reader/reader_screen.dart.bak", "xlib/ui/tokens.dart",
                     "test/reader/sub/new_thing_test.dart", "test/reader/reader_screen_test.dart", "website/app.js",
                     "lib/app/home.dart", "lib/late/added.dart"):
            self.assertNotIn(path, allowed, path)
        self.assertIn("lib/features/reader/deep/x.dart", K.Allowed(["lib/features/reader/"]))  # a directory covers its files
        self.assertIn("a/lib/features/reader/x.dart", K.Allowed(["features/reader"]))
        self.assertNotIn("lib/features/reader_x/x.dart", K.Allowed(["features/reader"]))
        self.assertEqual(K.allowed_entries("# T\n\n## Allowed Files\n\nNone yet.\n"), [])
        # A name without its extension counts only where a module is named: not as an import alias, not for a document.
        index = K.NameIndex(["docs/reader.md", "scripts/metrics.py", "lib/ui/tokens.dart"])
        self.assertEqual(index.referenced("import '../reader/flow_test.dart' as reader;\nimport numpy as metrics\n"
                                          "import 'x.dart' as tokens;\nimport 'package:x/tokens/all.dart';\nself.metrics = 1\n"), set())
        self.assertEqual(index.referenced("import metrics as M\nSee docs/reader.md.\nimport 'package:x/ui/tokens.dart' as t;\n"),
                         {"docs/reader.md", "scripts/metrics.py", "lib/ui/tokens.dart"})
        self.assertEqual(K.kind_of("app/client/integration_test/flow.dart"), "test")
        self.assertEqual(K.kind_of("src/FooTest.java"), "test")
        self.assertEqual(K.kind_of("lib/contest/latest.dart"), "source")
        self.assertEqual(K.kind_of("docs/reader.md"), "doc")

    def test_check_lists_files_that_refer_to_allowed_files(self):
        import contract_check as K
        with tempfile.TemporaryDirectory() as td:
            root = self._repo(td)
            res = K.check(root, self.CONTRACT, "HEAD")
            self.assertEqual(sorted(res["targets"]), [
                "docs/reader.md", "lib/reader/reader_panel.dart", "lib/reader/reader_screen.dart", "lib/ui/tokens.dart",
                "scripts/tool.py", "test/reader/new_thing_test.dart", "web/app.js"])
            self.assertEqual(res["entries_without_file"], ["scripts/gen.py"])
            rows = {r["path"]: r for r in res["referrers"]}
            # Tests first (the one named after an allowed file leads), then other files by how unshared their
            # references are, documents last. Allowed files, the contract folder and near-names are not there.
            self.assertEqual([r["path"] for r in res["referrers"]], [
                "test/reader/reader_screen_test.dart", "test/app/home_test.dart",
                "scripts/run.py", "server/main.js", "lib/app/home.dart", "lib/app/other.dart", "docs/design.md"])
            self.assertTrue(rows["test/reader/reader_screen_test.dart"]["named_after"])
            self.assertEqual(rows["lib/app/home.dart"]["refers_to"], ["lib/reader/reader_screen.dart", "lib/ui/tokens.dart"])
            self.assertEqual(rows["docs/design.md"]["refers_to"], ["docs/reader.md", "lib/reader/reader_screen.dart"])
            self.assertEqual(rows["scripts/run.py"]["refers_to"], ["scripts/tool.py"])  # `import tool`, not `self.tool`
            self.assertEqual(rows["server/main.js"]["refers_to"], ["web/app.js"])
            # reader_screen.dart: panel, new test (both allowed), home, its test, reader.md (allowed), design.md
            self.assertEqual(res["fan_in"]["lib/reader/reader_screen.dart"], 6)
            self.assertEqual(res["listed"], res["referrers"])
            self.assertEqual(res["not_listed"], {})

            short = K.check(root, self.CONTRACT, "HEAD", limit=3)  # room is kept for files that are not tests
            self.assertEqual([r["path"] for r in short["listed"]],
                             ["test/reader/reader_screen_test.dart", "test/app/home_test.dart", "scripts/run.py"])
            self.assertEqual(short["not_listed"], {"source": 3, "doc": 1})
            self.assertEqual([r["kind"] for r in K._pick([{"kind": "test"}] * 20 + [{"kind": "source"}] * 20, 15)],
                             ["test"] * 10 + ["source"] * 5)
            self.assertEqual(len(K._pick([{"kind": "test"}] * 20 + [{"kind": "source"}] * 2, 15)), 15)

            # Only the commit is read: a later file is not seen at the old commit, and the working tree never is.
            (root / "lib" / "app" / "late.dart").write_text("import 'package:x/ui/tokens.dart';\n", encoding="utf-8")
            self.assertNotIn("lib/app/late.dart", [r["path"] for r in K.check(root, self.CONTRACT, "HEAD")["referrers"]])
            git(root, "add", "-A")
            git(root, "commit", "-q", "-m", "late")
            self.assertIn("lib/app/late.dart", [r["path"] for r in K.check(root, self.CONTRACT, "HEAD")["referrers"]])
            self.assertNotIn("lib/app/late.dart", [r["path"] for r in K.check(root, self.CONTRACT, "HEAD~1")["referrers"]])

    def test_command_line(self):
        import contextlib
        import io
        import contract_check as K
        with tempfile.TemporaryDirectory() as td:
            root = self._repo(td)
            with mock.patch.object(K.C, "repo_root", return_value=root):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    self.assertEqual(K.main(["TASK-001", "--limit", "2"]), 0)
                out = buf.getvalue()
                self.assertIn("8 allowed entries cover 7 tracked files; 1 entries match no tracked file", out)
                self.assertIn("no tracked file: scripts/gen.py", out)
                self.assertIn("7 tracked files refer to them by name and are not allowed; 2 listed.", out)
                self.assertIn("test   test/reader/reader_screen_test.dart", out)
                self.assertIn("Not listed: 5 more (1 doc, 3 source, 1 test)", out)
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    self.assertEqual(K.main(["TASK-001", "--json"]), 0)
                self.assertEqual(len(json.loads(buf.getvalue())["listed"]), 7)
                empty = root / "empty.md"
                empty.write_text("# T\n\n## Allowed Files\n\nNone.\n", encoding="utf-8")
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(K.main(["TASK-009"]), 2)  # no such contract
                    self.assertEqual(K.main(["TASK-001", "--contract", str(empty)]), 2)  # nothing allowed
                    self.assertEqual(K.main(["TASK-001", "--rev", "no-such-rev"]), 2)

    def test_replay_bench(self):
        import contextlib
        import io
        import contract_replay as R

        def commit(root, msg, hhmm):
            when = f"2026-12-01T{hhmm}:00+08:00"
            env = dict(os.environ, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
            subprocess.run(["git", *GIT_ID, "-C", str(root), "add", "-A"], check=True, capture_output=True)
            subprocess.run(["git", *GIT_ID, "-C", str(root), "commit", "-q", "-m", msg], check=True, capture_output=True, env=env)

        def write(root, rel, body):
            f = root / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(body, encoding="utf-8")

        def contract(*entries):
            return "# T\n\n## Allowed Files\n\n" + "".join(f"- `{e}`\n" for e in entries) + "\n## Report\n\n- `lib/zzz.dart`\n"

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "proj"
            subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
            ev = lambda hhmm, task, **extra: json.dumps(dict({  # noqa: E731
                "ts": f"2026-12-01T{hhmm}:00+08:00", "type": "agent.dispatched", "actor": "ORCHESTRATOR", "role": "EXECUTOR",
                "task": task, "round": 1, "run": f"{task}-R1-executor", "summary": "d"}, **extra))
            write(root, ".ai-collab/events.ndjson", "\n".join([
                ev("09:30", "TASK-002"), ev("11:00", "TASK-001"), ev("11:05", "TASK-001", run="TASK-001-R1-reviewer", role="REVIEWER"),
                ev("11:30", "TASK-001", run="TASK-001-R2-executor", round=2), ev("14:00", "TASK-003")]) + "\n")
            write(root, "lib/a.dart", "class A {}\n")
            write(root, "lib/b.dart", "import 'a.dart';\n")
            write(root, "test/a_test.dart", "import '../lib/a.dart';\n")
            write(root, "test/b_test.dart", "import '../lib/b.dart';\n")
            write(root, "README.md", "readme\n")
            commit(root, "base", "09:00")
            write(root, ".ai-collab/tasks/TASK-001.md", contract("lib/a.dart"))
            commit(root, "collab: TASK-001 contract draft", "10:00")
            write(root, ".ai-collab/tasks/TASK-001.md", contract("lib/a.dart", "test/a_new_test.dart"))
            commit(root, "collab: TASK-001 contract approved", "10:30")
            for rel in ("lib/a.dart", "lib/b.dart", "test/a_test.dart", "README.md"):
                write(root, rel, (root / rel).read_text(encoding="utf-8") + "// changed\n")
            write(root, "test/a_new_test.dart", "import '../lib/a.dart';\n")
            write(root, "lib/c.dart", "import 'a.dart';\n")  # outside, but new: no pre-check could have listed it
            write(root, ".ai-collab/reports/TASK-001-R1-EXECUTOR-REPORT.md", "report\n")
            commit(root, "TASK-001: implement", "12:00")
            write(root, ".ai-collab/tasks/TASK-001.md", contract("lib/a.dart", "test/a_new_test.dart", "test/a_test.dart", "lib/b.dart"))
            commit(root, "collab: TASK-001 allowed files widened after the stop", "12:30")  # after the dispatch: not the replayed contract
            write(root, ".ai-collab/tasks/TASK-002.md", contract("lib/b.dart"))
            commit(root, "collab: TASK-002 contract", "13:00")  # its dispatch (09:30) is older than this first commit
            write(root, "lib/b.dart", "import 'a.dart';\n// again\n")
            commit(root, "TASK-002 R1: change", "13:30")
            write(root, "lib/zzz.dart", "z\n")
            commit(root, "TASK-0010: another task whose ID starts the same way", "13:40")
            write(root, ".ai-collab/tasks/TASK-003.md", "# T\n\n## Allowed Files\n\nTo be decided.\n")
            commit(root, "collab: TASK-003 contract", "13:50")

            rows = R.ground_truth(root)
            by = {r["task"]: r for r in rows}
            self.assertEqual([r["task"] for r in rows], ["TASK-002", "TASK-001", "TASK-003"])
            self.assertEqual(by["TASK-001"]["entries"], ["lib/a.dart", "test/a_new_test.dart"])
            self.assertEqual(by["TASK-001"]["outside_all"], ["README.md", "lib/b.dart", "lib/c.dart", "test/a_test.dart"])
            self.assertEqual(by["TASK-001"]["outside"], ["README.md", "lib/b.dart", "test/a_test.dart"])
            self.assertTrue(by["TASK-002"]["dispatch_predates_contract"])
            self.assertEqual(by["TASK-002"]["outside_all"], [])
            self.assertEqual(R.truth_summary(rows), {
                "tasks_with_executor_dispatch": 3, "replayed_contracts": 2, "allowed_entries": 3, "distinct_allowed_entries": 3,
                "files_changed_outside_collab": 7, "outside_allowed_entries": 4, "outside_existing_at_replay_commit": 3,
                "contracts_with_outside_file": 1, "outside_test_files": 1, "outside_other_files": 2,
                "dispatches_before_first_contract_commit": 1})

            out = Path(td) / "attempt"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(R.main(["--repo", str(root), "--out", str(out), "--no-tests"]), 0)
            cand = json.loads((out / "candidate.json").read_text(encoding="utf-8"))
            self.assertEqual(cand, {
                "samples": 2, "outside_file_recall": 0.6667, "contracts_with_outside_file_hit_rate": 1.0,
                "median_listed_files_per_contract": 1.5, "p90_listed_files_per_contract": 2, "contracts_checked_rate": 1.0,
                "existing_tests_pass_rate": None})
            base = json.loads((out / "baseline.json").read_text(encoding="utf-8"))
            self.assertEqual((base["samples"], base["outside_file_recall"], base["contracts_with_outside_file_hit_rate"],
                              base["median_listed_files_per_contract"], base["contracts_checked_rate"]), (2, 0.0, 0.0, 0, 1.0))
            det = json.loads((out / "details.json").read_text(encoding="utf-8"))
            t1 = next(p for p in det["per_contract"] if p["task"] == "TASK-001")
            self.assertEqual({o["file"]: (o["kind"], o["listed"], o["rank"]) for o in t1["outside"]}, {
                C.sha256_text("README.md")[:12]: ("doc", False, None), C.sha256_text("lib/b.dart")[:12]: ("source", True, 2),
                C.sha256_text("test/a_test.dart")[:12]: ("test", True, 1)})
            self.assertEqual(t1["outside_not_existing_at_replay"], 1)  # lib/c.dart
            self.assertNotIn("a_test.dart", (out / "details.json").read_text(encoding="utf-8"))  # no path of the project
            self.assertEqual(det["missed"], {"not_a_referrer": 1, "referrer_below_the_limit": 0, "by_kind": {"doc": 1}})
            self.assertFalse(next(p for p in det["per_contract"] if p["task"] == "TASK-003")["replayed"])
            # With a list of one file per contract, the file below the limit is counted, not listed.
            R.replay(root, rows, 1)
            self.assertEqual(R.metrics_of(rows, 1.0)["outside_file_recall"], 0.3333)
            # A contract the candidate cannot check lowers contracts_checked_rate instead of stopping the replay.
            with mock.patch.object(R.K, "check", side_effect=RuntimeError("boom")):
                R.replay(root, rows, 15)
            self.assertEqual(R.metrics_of(rows, 1.0)["contracts_checked_rate"], 0.0)


class ContractRuleTests(unittest.TestCase):
    def test_contract_rule_points_at_the_script(self):
        """IP-0002 released (FD-0009): the orchestrator's contract rules name the pre-check, and the script is shipped."""
        text = (FRAMEWORK / ".ai-collab" / "ORCHESTRATOR_PROMPT.md").read_text(encoding="utf-8")
        self.assertIn("python scripts/collab/contract_check.py TASK-### --rev", text)
        self.assertTrue((COLLAB / "contract_check.py").is_file())
        manifest = (FRAMEWORK / ".ai-collab" / "framework-manifest.json").read_text(encoding="utf-8")
        self.assertIn("scripts/collab/contract_check.py", manifest)


class MetricsTests(unittest.TestCase):
    def test_events_and_question_protocol(self):
        with tempfile.TemporaryDirectory() as td:
            root = make_repo(Path(td))
            lines = []
            for i in range(31):
                lines.append({"ts": f"2026-12-01T10:{i:02d}:00+08:00", "type": "question.asked", "actor": "ORCHESTRATOR", "summary": f"Q{i}", "q": i, "class": "A3", "recommended": "A"})
                lines.append({"ts": f"2026-12-01T11:{i:02d}:00+08:00", "type": "human.answered", "actor": "HUMAN_OWNER", "summary": f"Q{i}", "q": i, "choice": "A"})
            lines.append({"ts": "2026-12-01T12:00:00+08:00", "type": "agent.dispatched", "actor": "ORCHESTRATOR", "summary": "d", "task": "TASK-001", "round": 1})
            lines.append({"ts": "2026-12-01T13:00:00+08:00", "type": "agent.dispatched", "actor": "ORCHESTRATOR", "summary": "d", "task": "TASK-001", "round": 2})
            (root / ".ai-collab" / "events.ndjson").write_text("\n".join(json.dumps(l) for l in lines) + "\n", encoding="utf-8")
            ev = metrics.collect_events(root, None, None)
            self.assertEqual(ev["question_protocol"]["delegation_candidates"], ["A3"])
            self.assertEqual(ev["rounds_hist"], {2: 1})
            self.assertEqual(ev["per_lane"], {"unrecorded": {"tasks": 1, "mean_rounds": 2.0, "mean_dispatch": 2.0}})


if __name__ == "__main__":
    unittest.main()
