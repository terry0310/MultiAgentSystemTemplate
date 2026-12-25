"""Synthetic phase-two replays, independent of real memory stores."""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import contract_check as cc


class DispatchTests(unittest.TestCase):
    contract = """## Relevant Memory
- Shared: common
- Executor: build
- Reviewer: inspect
- Verifier: db, maybe
## Memory Triggers
- reopen: AC2
"""
    identity = dict(job="job", task="TASK-119", role="VERIFIER", run="verify", round="1", contract="abc")
    db = dict(id="db", version="v1", result="ok")
    plan = dict(required={"db": dict(db, layer="project")}, conflicts=[], classify=[])

    lookup = dict(identity, cmd="recall", action="task", items=[db])
    sent = dict(identity, cmd="dispatch", items=[db])

    def check(self, text=None, rows=(), reads=True):
        return cc.memory_diff(text or self.contract, self.plan, self.identity, rows, reads)

    def test_reasons(self):
        read = dict(self.identity, cmd="show", items=[self.db])
        good = [self.lookup, self.sent, read]
        for rows, reads, reasons in [
                ((), False, ["missing_query"]), ([self.lookup], False, []),
                ([self.lookup], True, ["required_not_read", "no_dispatch_record"]),
                ([self.lookup, read], True, ["no_dispatch_record"]), (good, True, []),
                ([self.lookup, read, dict(self.sent, run="old")], True, ["no_dispatch_record"]),
                ([self.lookup, read, dict(self.sent, items=[])], True, ["dispatch_changed"])]:
            with self.subTest(rows=rows, reads=reads):
                diff = self.check(rows=rows, reads=reads)
                self.assertEqual(diff["reasons"], reasons)
                self.assertEqual(diff["would_block"], bool(reasons))
        # A worker without any listed entry needs no dispatch list.
        plan = dict(self.plan, required={})
        self.assertEqual(cc.memory_diff("## Relevant Memory\n- None\n", plan, self.identity, [self.lookup], True)["reasons"], [])

    def test_job_is_compared_even_when_unknown(self):
        for ours, theirs, missing in [("", "", False), (None, "", False), ("", "job", True), ("job", "", True)]:
            diff = cc.memory_diff(self.contract, self.plan, dict(self.identity, job=ours), [dict(self.lookup, job=theirs)], False)
            self.assertEqual(diff["missing_query"], missing)

    def test_explicit_trigger_bullets_only(self):
        import memory
        text = self.contract + ("- None\n- <trigger>: example\n- reopen: AC3\n"
                                "<!--\n- ignored\n-->\n- write-test\n"
                                "## Memory Triggers example\n- ignored\n")
        self.assertEqual(memory.task_values(text, "Memory Triggers"), ["reopen", "write-test"])

    def test_flat_and_scoped(self):
        self.assertEqual(cc.memory_ids("## Relevant Memory\n- old-rule - why\n", "REVIEWER"), ["old-rule"])
        self.assertEqual(cc.memory_ids(self.contract, "EXECUTOR"), ["common", "build"])
        self.assertEqual(cc.memory_ids(self.contract, "REVIEWER"), ["common", "inspect"])
        self.assertEqual(cc.memory_ids(self.contract, "VERIFIER"), ["common", "db", "maybe"])

    def test_synthetic_112_later_hit(self):
        diff = self.check(self.contract.replace("db, ", ""), [self.lookup])
        self.assertEqual(diff["unassigned"], ["db"])
        self.assertFalse(diff["missing_query"])

    def test_synthetic_119_missing_stale_wrong_role_and_success(self):
        self.assertTrue(self.check()["missing_query"])
        self.assertEqual(self.check()["unread"], ["db"])
        read = dict(self.identity, cmd="show", items=[self.db])
        for wrong in (dict(read, role="EXECUTOR"), dict(read, run="old"), dict(read, contract="old"),
                      dict(read, items=[dict(self.db, version="old")]), dict(read, items=[dict(self.db, result="missing")])):
            self.assertEqual(self.check(rows=[wrong])["unread"], ["db"])
        diff = self.check(rows=[self.lookup, self.sent, read])
        self.assertEqual(diff["unread"], [])
        self.assertIn("maybe", diff["unknown_reads"])
        self.assertFalse(diff["would_block"])


    def test_dispatch_drift_survives_successful_read(self):
        dispatch = dict(self.identity, cmd="dispatch", items=[dict(self.db, version="old")])
        read = dict(self.identity, cmd="show", items=[self.db])
        for row in [dispatch, dict(dispatch, items=[])]:
            diff = self.check(rows=[self.lookup, row, read])
            self.assertEqual(diff["stale"], ["db"])
            self.assertEqual(diff["reasons"], ["dispatch_changed"])
            self.assertTrue(diff["would_block"])
        for row in [dict(dispatch, role="EXECUTOR"), dict(dispatch, round="0"),
                    dict(dispatch, run="retry"), dict(dispatch, items=[self.db])]:
            self.assertFalse(self.check(rows=[self.lookup, self.sent, row, read])["would_block"])


class BehaviorTests(unittest.TestCase):
    def test_behavior_independent_of_delivery(self):
        for delivery, evidence, expected in [
            ("read", "FAIL | test: only in-memory database", "FAIL"),
            ("unassigned", "PASS | test: test_disk.py reopened file and verified row", "PASS"),
            ("read", "PASS | ", "UNKNOWN"),
            ("read", "PASS | show real-db", "UNKNOWN"),
        ]:
            text = f"- Rule | real-db | {delivery} | {evidence}\n"
            self.assertEqual(cc.report_evidence(text)["rules"]["real-db"], expected)

    def test_sqlite_reopen_counterexamples(self):
        with tempfile.TemporaryDirectory() as tmp:
            for db, delivery, expected in [(":memory:", "read", "FAIL"),
                                           (Path(tmp) / "data.db", "unassigned", "PASS")]:
                conn = sqlite3.connect(db)
                conn.execute("CREATE TABLE evidence (n INTEGER)")
                conn.execute("INSERT INTO evidence VALUES (1)")
                conn.commit()
                conn.close()
                conn = sqlite3.connect(db)
                try:
                    survived = conn.execute("SELECT n FROM evidence").fetchone() == (1,)
                except sqlite3.OperationalError as exc:
                    self.assertIn("no such table", str(exc))
                    survived = False
                finally:
                    conn.close()
                result = "PASS" if survived else "FAIL"
                report = f"- Rule | db | {delivery} | {result} | test: reopened row survived={survived}"
                self.assertEqual(cc.report_evidence(report)["rules"]["db"], expected)

    def test_disposition_requires_reason(self):
        for outcome in ("adopt", "merge", "defer", "reject"):
            text = f"- Candidate | db | {outcome} | duplicate of existing rule"
            self.assertEqual(cc.report_evidence(text)["candidates"]["db"], outcome)
        for text in ("- Candidate | db | adopt | ", "- Candidate | db | skip | reason"):
            self.assertEqual(cc.report_evidence(text)["candidates"]["db"], "pending")

    def test_template_instructions(self):
        base = Path(__file__).resolve().parents[3] / ".ai-collab/templates"
        for name in ("EXECUTOR_REPORT", "REVIEW", "VERIFY"):
            doc = (base / (name + "_TEMPLATE.md")).read_text(encoding="utf-8")
            for token in ("- Rule |", "- Candidate |", "UNKNOWN", "in-memory"):
                self.assertTrue(token in doc, name + " missing " + token)
