# WORKTREES

This file defines how git worktrees are used for multi-agent execution.

The goal is to let multiple executor agents work in parallel without modifying
the same working directory.

## Core Rule

Use this mapping whenever possible:

```text
1 executor task = 1 branch = 1 worktree = 1 isolated execution area
```

Only executor tasks require worktrees.

Reviewer and verifier roles do not need separate worktrees by default. They may
use one only when running tests, experiments, or verification steps would modify
files.

## Recommended Layout

Example project name:

```text
project/
```

Recommended directory layout:

```text
workspace/
  project/                  # Main control worktree
  project.worktrees/        # Collection folder for all task worktrees
    TASK-001/               # Executor worktree for TASK-001
    TASK-002/               # Executor worktree for TASK-002
    TASK-003/               # Executor worktree for TASK-003
```

The collection folder `../<project>.worktrees/` sits next to the main checkout,
so the parent folder does not fill up with one folder per task. Git creates it
with the first `git worktree add`.

Legacy layout: the older sibling layout `../project.TASK-001` is still accepted
by the location check (see "Worktree Location Check"). Existing worktrees do
not have to move; new worktrees use the collection folder.

Do not place worktrees inside the main repo directory, except under the
conditions in "Worktrees inside the project (exception)".

Avoid this:

```text
project/
  worktrees/
    TASK-001/
```

Reason:

- Search tools may scan nested worktrees.
- Test runners may accidentally include nested worktrees.
- Formatters may modify unrelated worktree files.
- Agents may confuse the main repo with nested worktrees.

## Main Worktree Responsibilities

The main worktree is the control center.

Use it for:

- `.ai-collab/` state files.
- Task planning.
- Task assignment.
- Monitoring.
- Review coordination.
- Verification coordination.
- Arbitration.
- Final merge.
- Final verification.
- Cleanup.

The main worktree should usually stay clean.

Before creating new executor worktrees, check:

```bash
git status --short
```

## Executor Worktree Responsibilities

Executor worktrees are for implementation.

Use executor worktrees for:

- Modifying source code.
- Modifying tests.
- Running task-specific commands.
- Committing task-specific changes.
- Producing executor reports.

Executor agents must stay inside their assigned worktree.

A sandboxed executor's writable area is exactly the folder it was started in,
so always start it with the task worktree as its working directory, never the
main worktree. In such a sandbox the executor usually cannot write git
metadata; the orchestrator then commits its changes (see "Dispatch Rules" in
`ORCHESTRATOR_PROMPT.md`).

Executor agents must not:

- Switch branches.
- Merge branches.
- Rebase branches.
- Modify another worktree.
- Modify files outside their task scope.
- Commit unrelated changes.

## Reviewer Responsibilities

Reviewers do not need a separate worktree by default.

Reviewers should inspect:

- The job file.
- The task file.
- The executor report.
- The executor branch diff.
- The verification report, if available.

Reviewer findings go to:

```text
.ai-collab/reviews/TASK-XXX-R<n>-REVIEW.md
```

Reviewers must not directly modify code.
Reviewers must not directly command executors.
Reviewers only report findings; the orchestrator decides whether each finding is valid.

Useful review commands from the main worktree:

```bash
git diff main..agent/TASK-001 --stat
git diff main..agent/TASK-001
git log --oneline --decorate main..agent/TASK-001
```

If the default branch is `master`, use:

```bash
git diff master..agent/TASK-001 --stat
git diff master..agent/TASK-001
git log --oneline --decorate master..agent/TASK-001
```

## Verifier Responsibilities

Verifiers do not need a separate worktree by default.

Verification can happen in one of three ways.

### Option A: Verify From Executor Worktree

Use this when verification should run against the executor's actual working
directory.

```bash
cd ../project.worktrees/TASK-001
npm test
npm run typecheck
```

### Option B: Verify From The Merged Branch

Use this after accepted changes are merged, and always for the full test suite
of tasks that ran in parallel. Run it in the worktree of the branch the tasks
were merged into: the job branch while the job is open, the default branch after
the job itself is merged. A task worktree lacks the other tasks.

```bash
python scripts/collab/merge_check.py after TASK-001 TASK-002 --at ../project.worktrees/JOB-1
cd ../project.worktrees/JOB-1
npm test
npm run typecheck
```

`merge_check.py after` stops when that worktree has uncommitted files or its
commit lacks one of the tasks. Copy the tested commit it prints into the
verification report.

### Option C: Verify Unmerged Tasks Together

Use this when tasks can only be tested together, such as a page, its server and
the browser tests, and none of them is merged yet. Merge their branches in a
throwaway checkout and test there. Start from the branch they will be merged
into (`main` here).

```bash
git worktree add --detach ../project.worktrees/INT-1 main
git -C ../project.worktrees/INT-1 merge --no-ff --no-edit agent/TASK-001
git -C ../project.worktrees/INT-1 merge --no-ff --no-edit agent/TASK-002
python scripts/collab/merge_check.py after TASK-001 TASK-002 --at ../project.worktrees/INT-1
cd ../project.worktrees/INT-1
npm test
```

- The work of every task is committed on its own branch first.
- Nobody changes code there. A problem, a merge conflict included, goes back to
  the task it belongs to, and the next round uses a new checkout.
- Each task's verification report names the commit of every task branch that
  was tested.
- The result counts as this round's verification of those tasks. After the real
  merge, Option B still applies.
- The coordinator runs this check itself. The dispatch check refuses a checkout
  without a branch, so it cannot be handed to a delegated verifier.
- The checkout has no branch and is never merged. Remove it after the check.

Verification results go to:

```text
.ai-collab/verification/TASK-XXX-R<n>-VERIFY.md
```

Verifiers must not mark unexecuted checks as `PASS`.

## Branch Naming

Use predictable branch names.

Executor branches:

```text
agent/TASK-001
agent/TASK-002
agent/TASK-003
```

Review findings inside a task's scope are fixed as the next round on the same
branch and worktree (`ORCHESTRATOR_PROMPT.md` "Fix Loop"); there are no
separate fix branches. Valid work outside the task's scope becomes a new task
with its own branch, for example `agent/TASK-004`.

Avoid reviewer or verifier branches unless the human owner explicitly asks for them.

## Worktree Naming

Use predictable directory names.

Executor worktrees:

```text
../project.worktrees/TASK-001
../project.worktrees/TASK-002
../project.worktrees/TASK-003
```

Replace `project` with the actual repository directory name. The legacy
sibling layout (see "Recommended Layout") is still accepted, but new worktrees
use the collection folder.

## Worktree Location Check

`scripts/collab/worktree_location.py` checks where a worktree lives. A worktree
is allowed in four locations (`<repo>` is the main checkout's folder name,
`<parent>` its parent folder):

1. The main checkout itself.
2. Inside the collection folder `<parent>/<repo>.worktrees/`.
3. A direct child of `<parent>` named `<repo>.<something>`: the legacy sibling
   layout, also control and trial checkouts such as `<repo>.fw-pilot`. The
   collection folder name `<repo>.worktrees` itself is not a legacy sibling:
   a worktree at that exact folder would block `<repo>.worktrees/<TASK-ID>`.
4. A path inside the main checkout that git ignores (the in-repo exception,
   see "Worktrees inside the project (exception)").

Refused, for example:

- A folder a tool picked on its own, such as Codex's
  `~/.codex/worktrees/<id>/<repo>`.
- Any other path, such as `D:/temp/wt1`.
- An unignored path inside the main checkout, such as `.claude/worktrees/<name>`
  (also refused when git cannot decide whether the path is ignored).
- A worktree at the collection folder itself, `<parent>/<repo>.worktrees`.

Paths that exist are judged by their resolved real location, for both the main
checkout and the worktree: symlinks, junctions and Windows 8.3 short names are
resolved. Paths that do not exist are compared as written. On Windows, Git Bash
forms `/h/...` and `/cygdrive/h/...` are accepted; other POSIX-style paths are
converted with `cygpath` when it is available.

Commands:

```bash
python scripts/collab/worktree_location.py check <worktree-path>
python scripts/collab/worktree_location.py check-all
```

`check` exits 0 when the location is allowed, 1 when it is not (it prints the
path, the reason and a suggested location) and 2 on a usage error. `check-all`
checks every worktree in `git worktree list`; prunable or missing folders are
skipped.

Enforcement: `scripts/codex-preflight.sh` refuses a dispatch into a disallowed
worktree, and `scripts/collab-lint.sh` fails when any existing worktree is
disallowed.

When a worktree is refused, either:

- move it to the collection folder with
  `git worktree move <old-path> ../project.worktrees/TASK-001`, or
- remove it after its work is merged.

Never delete a refused worktree without checking for unmerged work first, for
example `git log --oneline main..agent/TASK-001` and `git status --short` inside
it.

## Worktrees inside the project (exception)

Some projects require all work to stay inside the project folder. A worktree
may then live in `<repo>/.worktrees/<TASK-ID>`. This is an exception to the
rule in "Recommended Layout", allowed only when all of these hold:

1. A HUMAN_OWNER decision for it is recorded in `.ai-collab/DECISIONS.md`.
2. `.worktrees/` is ignored by git. It is in the template `.gitignore` and in
   `init.py` by default; confirm with `git check-ignore -v .worktrees/TASK-001`.
3. Root-level search, test, format and analyse commands exclude `.worktrees/`
   or run in subfolders only, so they never scan nested worktrees (the risks
   listed under "Recommended Layout" apply).
4. Dispatch contracts give the full absolute worktree path.

Example:

```bash
git worktree add -b agent/TASK-001 .worktrees/TASK-001 main
```

The location check accepts such a worktree only while git ignores its path. If
the ignore line is removed, `check` refuses it and lint fails.

## Active Worktrees

Maintain this table while executor agents are running.

| Task | Purpose | Branch | Worktree Path | Assigned Role | Assigned Agent | Status | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- |

## Status Values

- `TODO`
- `CREATED`
- `RUNNING`
- `BLOCKED`
- `REPORT_READY`
- `REVIEW_PENDING`
- `VERIFY_PENDING`
- `MERGED`
- `CLEANED_UP`
- `CANCELLED`
- `UNAVAILABLE`

Use `UNAVAILABLE` when this template is used outside a git repository.

## Standard Commands

### List Existing Worktrees

```bash
git worktree list
```

### Create Executor Worktree From Main

Use this when starting a new executor task.

```bash
git worktree add -b agent/TASK-001 ../project.worktrees/TASK-001 main
```

If the default branch is `master`, use:

```bash
git worktree add -b agent/TASK-001 ../project.worktrees/TASK-001 master
```

### Create Executor Worktree From Current HEAD

Use this when the new task should start from the current checked-out commit.

```bash
git worktree add -b agent/TASK-001 ../project.worktrees/TASK-001 HEAD
```

### Check Executor Branch Diff From Main

Run from the main worktree:

```bash
git diff main..agent/TASK-001 --stat
git diff main..agent/TASK-001
```

If the default branch is `master`, use:

```bash
git diff master..agent/TASK-001 --stat
git diff master..agent/TASK-001
```

### Check Executor Branch Commits

```bash
git log --oneline --decorate main..agent/TASK-001
```

If the default branch is `master`, use:

```bash
git log --oneline --decorate master..agent/TASK-001
```

### Merge Executor Branch Back To Main

Only the human owner or orchestrator should do this.

```bash
git switch main
git merge --no-ff agent/TASK-001
```

If the default branch is `master`, use:

```bash
git switch master
git merge --no-ff agent/TASK-001
```

### Remove Completed Executor Worktree

```bash
git worktree remove ../project.worktrees/TASK-001
```

### Delete Branch After Merge

```bash
git branch -d agent/TASK-001
```

If Git refuses because the branch is not merged, do not force delete unless the
human owner approves.

Force delete only when intentionally discarding:

```bash
git branch -D agent/TASK-001
```

### Prune Broken Worktree Metadata

Use this if a worktree folder was manually deleted or metadata is stale.

```bash
git worktree prune
```

## Agent Rules

Every executor working inside a worktree must follow these rules.

### Required

- Stay inside the assigned worktree.
- Stay on the assigned branch.
- Modify only files allowed by the task file.
- Write reports to the paths specified by the task.
- Record commands run and results.
- Update event log when required.
- Stop and report if requirements are unclear.

### Forbidden

Executor agents must not run:

```bash
git switch
git checkout
git merge
git rebase
git reset --hard
git clean -fd
git push --force
```

Unless explicitly instructed by the human owner or orchestrator.

Executor agents must not:

- Modify another task's worktree.
- Modify forbidden files.
- Commit unrelated changes.
- Rewrite history.
- Delete worktrees.
- Delete branches.
- Merge their own branch into main.

## Executor Startup Checklist

Before an executor starts:

- [ ] Task file exists.
- [ ] Branch name is assigned.
- [ ] Worktree path is assigned.
- [ ] Worktree has been created.
- [ ] Executor is inside the correct worktree.
- [ ] Executor has read the task file.
- [ ] Executor understands allowed files.
- [ ] Executor understands forbidden files.
- [ ] Executor understands required verification.
- [ ] Executor knows where to write the report.

Recommended check:

```bash
pwd
git branch --show-current
git status --short
```

## Executor Completion Checklist

Before an executor reports completion:

- [ ] Required implementation is complete.
- [ ] Only allowed files were modified.
- [ ] Required verification was run or clearly marked `NOT RUN` with reason.
- [ ] `git status --short` was checked.
- [ ] `git diff --stat` was checked.
- [ ] Executor report was written.
- [ ] Event log was updated.
- [ ] Changes were committed if the task requires a commit, or, when git
      writes are denied, left in the worktree and listed in the report.
- [ ] Remaining risks were documented.

Recommended commands:

```bash
git status --short
git diff --stat
git diff
```

If committing:

```bash
git add <allowed-files>
git commit -m "TASK-001: <short summary>"
```

## Reviewer Checklist

Before a reviewer writes findings:

- [ ] Read the job file.
- [ ] Read the task file.
- [ ] Read the executor report.
- [ ] Inspect changed files.
- [ ] Inspect diff against base branch.
- [ ] Check forbidden file modifications.
- [ ] Check acceptance criteria.
- [ ] Check verification evidence.
- [ ] Write findings with evidence.
- [ ] Do not directly command executor.

Useful commands from the main worktree:

```bash
git diff main..agent/TASK-001 --stat
git diff main..agent/TASK-001
git log --oneline main..agent/TASK-001
```

## Verifier Checklist

Before a verifier marks verification as `PASS`:

- [ ] Required commands were actually run.
- [ ] Results were recorded.
- [ ] Failures include relevant log excerpts.
- [ ] `NOT RUN` items include reasons.
- [ ] Generated files were checked.
- [ ] Smoke test result is recorded if required.
- [ ] Real data test result is recorded if required.

Verification can be run from the executor worktree:

```bash
cd ../project.worktrees/TASK-001
npm test
npm run lint
npm run typecheck
npm run build
```

Final verification runs in the worktree of the branch the work was merged into
("Verifier Responsibilities", Option B):

```bash
cd ../project
npm test
npm run lint
npm run typecheck
npm run build
```

## Isolated Runs

Simulated jobs, state resets and recovery tests run in an isolated checkout: a
clone, or a new repository with made-up data. Never run them in the main
worktree or in a worktree of a real job. Their state, tasks and events never
reach the real job's files, and their branches are never merged. When the test
writes to the shared memory, also set `COLLAB_HOME` to a temporary folder and
remove `COLLAB_PROJECT_MEMORY`, `COLLAB_USER_MEMORY` and `COLLAB_MEMORY_LOG`
from its environment: each of them names a place that `COLLAB_HOME` does not move.

## External Resource Isolation

Git worktrees isolate files only. They do not isolate external resources.

Multiple agents may still conflict through:

- Ports.
- Databases.
- Redis.
- Queues.
- Docker containers.
- `.env`.
- Log files.
- API quota.
- Test data.
- Browser sessions.
- Local caches.
- Background services.
- Generated artifacts outside the repo.

When running multiple agents in parallel, assign separate resources when needed.

Examples:

```text
TASK-001 uses port 3001
TASK-002 uses port 3002

TASK-001 uses database app_test_task_001
TASK-002 uses database app_test_task_002
```

## Environment Files

New worktrees may not have local untracked files such as `.env`.

Git-ignored local data does not follow a new worktree either: generated data
packs, machine-specific configs, downloaded assets. List what the main
worktree has and the new one lacks before the first dispatch:

```bash
python scripts/collab/ignored_diff.py --target ../project.worktrees/TASK-001
```

It skips regenerable output (dependencies, build output, caches, run logs;
`--all` lists them too), adds sizes with `--sizes`, and exits 1 when something
is missing. It only lists; copying is a decision per file.

Options:

```bash
cp ../project/.env ../project.worktrees/TASK-001/.env
```

```text
.env.task-001
.env.task-002
.env.example
```

Agents must not commit secret files.

Before committing, check:

```bash
git status --short
```

## Dependency Installation

Each worktree is a separate directory.

Some ecosystems require installing dependencies per worktree.

Examples:

```bash
npm install
pnpm install
yarn install
pip install -r requirements.txt
```

Prefer package managers with shared caches when possible.

Agents must not modify dependency lockfiles unless the task explicitly allows it.

## Reporting Back To Main Worktree

Executors write their report and events inside their OWN worktree. A
sandboxed executor can write nowhere else, and the files travel with the task
branch. Report filenames are unique per task, round and role, so there is no
write contention.

Example:

```text
../project.worktrees/TASK-001/.ai-collab/reports/TASK-001-R1-EXECUTOR-REPORT.md
../project.worktrees/TASK-001/.ai-collab/events.ndjson
```

The orchestrator reads them from the worktree and commits them with the
task's changes when the executor could not commit; the merge brings them to
the target branch.

Reviews and verification reports belong to the main control worktree:

```text
../project/.ai-collab/reviews/TASK-001-R1-REVIEW.md
../project/.ai-collab/verification/TASK-001-R1-VERIFY.md
```

A reviewer in a read-only sandbox does not write this file itself: its final
message is the review, and the dispatcher saves it to the review path.

## Event Logging

Agents should append events to:

```text
.ai-collab/events.ndjson
```

Events must be append-only.
Do not rewrite previous events.

Concurrency rule: agents in the main worktree append to the main event log
directly. Executors append to the `events.ndjson` INSIDE their own worktree and
commit it on their task branch; `merge=union` in `.gitattributes` combines the
streams at merge time. This avoids two agents appending to the same file at
the same moment.

Example:

```json
{"ts":"YYYY-MM-DDTHH:mm:ss+08:00","type":"task.started","actor":"EXECUTOR","summary":"Started TASK-001 in worktree ../project.worktrees/TASK-001","job":"JOB-YYYY-MM-DD-001","task":"TASK-001","agent":"Agent B"}
```

## Merge Policy

Only the human owner or orchestrator should merge task branches.

Before merging:

- [ ] Executor report exists.
- [ ] Verification report exists, or missing verification is explicitly accepted.
- [ ] Review findings were arbitrated.
- [ ] No unresolved blocking findings remain.
- [ ] Diff is understood.
- [ ] No forbidden files were modified.
- [ ] Acceptance criteria are satisfied.
- [ ] Human owner approval is obtained if required.
- [ ] `python scripts/collab/merge_check.py before TASK-001 --into <branch>` passes.

The merge check stops on job state (`STATE.md`, `CONTEXT.md`, `BOARD.md` and so
on), files of other tasks and events of other jobs that a task branch carries,
and on work left in the task worktree. A file is accepted when the contract
names its full path under Allowed Files; a pattern such as `**/STATE.md` does
not name it. It is for task branches only: a job branch
carries its state files on purpose. Exit code 0 passed, 1 stop, 2 could not
check. Do not merge on 1 or 2.

Merge command, in the worktree of the target branch:

```bash
git merge --no-ff agent/TASK-001
```

After the merge, verify as in "Verifier Responsibilities", Option B.

## Cleanup Policy

After successful merge and final verification:

```bash
git worktree remove ../project.worktrees/TASK-001
git branch -d agent/TASK-001
git worktree prune
```

Also update:

- `.ai-collab/BOARD.md`
- `.ai-collab/STATE.md`
- `.ai-collab/WORKTREES.md`
- `.ai-collab/handoff/[final handoff file].md`

Do not delete logs or reports unless the human owner approves.

## Worktree Request Template

```markdown
### Worktree Request

- Task:
- Owner:
- Base branch:
- Proposed branch:
- Proposed path:
- Files expected to change:
- Cleanup owner:
```

## Minimal Workflow

For a simple task:

```bash
# In main worktree
git status --short
git worktree add -b agent/TASK-001 ../project.worktrees/TASK-001 main

# In executor worktree
cd ../project.worktrees/TASK-001
git branch --show-current
git status --short

# Executor performs task
# Executor writes report

# In main worktree
git diff main..agent/TASK-001 --stat
git diff main..agent/TASK-001

# Reviewer reviews diff and report from main worktree
# Verifier runs checks from executor worktree or after merge

# If accepted:
git switch main
git merge --no-ff agent/TASK-001

# Cleanup
git worktree remove ../project.worktrees/TASK-001
git branch -d agent/TASK-001
git worktree prune
```

## Summary

Use the main worktree as the control center.

Use separate worktrees only for parallel executor tasks.

Reviewer and verifier roles do not need their own worktrees by default.

Use separate branches for each executor task.

Use `.ai-collab` files for state, reports, reviews, verification, decisions, and
handoff.

Never let multiple executor agents edit the same working directory at the same
time.

