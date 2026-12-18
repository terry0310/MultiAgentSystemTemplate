"""Unit tests for the shared memory (run: python -m unittest discover -s scripts/collab/tests -v).

All data here is synthetic and built inside temporary folders; the person's own memory is never read.
"""
from __future__ import annotations

import contextlib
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
        (self.root / ".ai-collab" / "logs").mkdir(parents=True)
        (self.root / ".ai-collab" / "tasks").mkdir()
        self.addCleanup(self.tmp.cleanup)

    def entry(self, eid):
        return memory.read_entry(self.root / ".ai-collab" / "memory" / f"{eid}.md", "project")


class AddTests(Project):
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


class LedgerAndFrameworkTests(Project):
    def test_decisions_search_reads_the_ledger_rows(self):
        (self.root / ".ai-collab" / "DECISIONS.md").write_text(
            "| ID | Date | Decider | Status | Summary | Consequence |\n| --- | --- | --- | --- | --- | --- |\n"
            "| D-0001 | 2026-01-01 | HUMAN_OWNER | accepted | Keep the old language pack backup. | Do not clean it. |\n"
            "| D-0002 | 2026-01-02 | HUMAN_OWNER | accepted | Use merge commits. | No squash. |\n", encoding="utf-8")
        rc, out = run(self.root, "decisions", "backup")
        self.assertIn("D-0001 (2026-01-01 HUMAN_OWNER accepted; DECISIONS.md): Keep the old language pack backup.", out)
        self.assertNotIn("D-0002", out)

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
