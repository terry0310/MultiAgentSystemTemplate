# Framework changelog

## 1.5.1 (2026-12-30)

The context guard keeps reminding, and it asks to save the progress instead of ending the session. Requested by the HUMAN_OWNER after past sessions were measured: the soft reminder came once per session, also in a session that was compacted ten times after it; the hard reminder counted shell calls only, so one session grew by 90,000 tokens between two reminders; three recent Claude Code sessions were compacted 14 times, all below 383,000 tokens, so the hard limit of 400,000 was never reached.

An independent review by another model found 16 points; the four that matter most in use are fixed here. The HUMAN_OWNER releases it by merging the pull request (FD-0017). One protected path changed: `budgets.json`, texts only (FD-0016). No improvement proposal is promoted.

Changed
- `context-limits.json`: Claude Code 200,000 (soft) and 300,000 (hard) tokens, before 250,000 and 400,000. The limits of Codex and Gemini CLI stay.
- A reminder comes at once above a limit, without waiting for a `collab` commit, and again after every further 50,000 tokens above the soft limit and 20,000 above the hard limit, for as long as the work goes on. A compaction starts both limits again.
- A reminder asks the orchestrator to save its progress, to go on, and to tell the person in its next report how large the context is and that a new session is possible. Before, it asked to end the session.
- Above the hard limit the hook also looks whether the progress was saved: `STATE.md` or `CONTEXT.md` committed since the first hard reminder, and nothing in `.ai-collab/` uncommitted (`tmp/` aside). Until then it reminds after every 10 shell calls too. It cannot judge whether the saved text is complete.
- Without an active job, or when phase and overall status are both `DONE`, the reminder asks to write conclusions where they belong.
- `ORCHESTRATOR_PROMPT.md`: what to do at a reminder, and the manual check only in a session without the hook.
- `budgets.json` (protected, FD-0016): the two texts that describe the reminder. Its limits are unchanged.

Fixed
- `context_guard.py --check` run inside Claude Code measured the newest Codex session of the same folder. It now finds the session that runs it by the session ID that Claude Code and Codex give to shell commands, and says that the size cannot be told instead of measuring another session. That is also its answer when one agent tool was started from another, because the commands then carry the IDs of both. It says whether the hook runs in the session, judged from a run within the last five minutes.
- A dispatched agent (a subagent, a run with a worker's `COLLAB_ROLE`, `codex exec`) no longer gets a reminder: it asked for `STATE.md`, which only the orchestrator writes.
- The guard found no size when the last 400 KB of the transcript held none (a long tool output). It reads further back. It no longer takes the size before a compaction for the current one, and a log file that is not valid JSON no longer silences it.
- `FRAMEWORK.json` did not list FD-0015, which belongs to 1.5.0. It is listed now.

Known limits
- The hook runs after shell commands, so a reminder can come later than the exact size.
- Hooks that run at the same moment share one log file and can overwrite each other's entry. A reminder can then come once more or a little later.
- A compaction is noticed by the smaller size at the next shell call. When the context has grown back to nearly its old size by then, the reminders continue from the old size.
- `claude -p` without `COLLAB_ROLE` is not recognized as a dispatched agent, and an orchestrator run with `codex exec` gets no reminder.
- Gemini CLI has not been tried. It names no session to its commands, so `--check` takes the newest session of the folder there and says so.

Upgrade: run the template's copy of `fwversion.py upgrade` from the project's folder (see 1.3.0). `context-limits.json` belongs to the project and keeps its old limits. Set the new ones by hand if you want them. A project that runs the `collab-checks` workflow needs a HUMAN_OWNER row that names `.ai-collab/improve/budgets.json` in its `.ai-collab/improve/DECISIONS.md`, added in the same change as the upgrade. The hook settings do not change.

Rollback: revert the upgrade commit and remove `.ai-collab/logs/context-guard.json` (not in Git). 1.5.0 cannot read the entry of a session that ran with 1.5.1 and would not remind there.

## 1.5.0 (2026-12-29)

Follow-up to 1.4.0 from the use of the shared memory in a pilot project, requested by the HUMAN_OWNER (FD-0013), fixes from a trial of 1.4.0 (FD-0014) and fixes from an independent review (FD-0015). The HUMAN_OWNER releases it by merging the pull request. No protected path changed. No improvement proposal is promoted.

Added
- The dispatch check also checks the contract's memory list, for an executor, a reviewer and a verifier. It refuses when nobody looked up the memory for this version of the contract, when a required entry is not listed, when a listed entry does not exist, is replaced or is archived, when a source cannot be read, and when required entries conflict. The reasons are codes and come with the next command; `contract_check.py` names the entries behind them. Before 1.5.0 this check existed only as a separate command, so a dispatch without it went through.
- The dispatch check compares every entry listed for the worker with the copy in the worker's checkout. It refuses when that copy is missing, archived or replaced, and when a required rule says something else there. Other differences are only reported.
- `recall --task` records the job and the exact contract text it was run for. `contract_check.py --memory ROLE --enforce` gives the same reasons as codes. Table: `.ai-collab/memory/README.md`.
- An `archive/` folder next to the memory entries. Entries moved there are left out of every lookup. `show ID` and `--all` still find them, marked `ARCHIVED`, and replacement links through them stay valid. An import does not bring one back. Moving files there is optional and done by hand.
- `scripts/collab/merge_check.py`, read-only. `before` stops when a task branch carries job state, files of another task, events of another job or a changed event history, or when its worktree holds uncommitted work. `after` stops when the tested checkout is not clean or lacks one of the tasks, and prints the tested commit for the report.
- `Corrected form after a refusal` in the task contract, default `no`. With `yes` a worker may correct the form of a refused command and send it once more, and must report it. It never covers another way to a refused action.
- The verification report names the tested commit and the tasks it covers.
- The set-up script finds claude and codex inside VS Code extensions and prints their full paths. It says when git has no name and e-mail for commits, and when `README.md` is still the template's own.
- `WORKTREES.md` "Verifier Responsibilities", Option C: the coordinator tests tasks that only work together in a throwaway checkout before any of them is merged.

Changed
- After parallel tasks, the full tests run in the worktree of the branch they were merged into. The prompts, `WORKTREES.md` and F-012 said this in different ways.
- F-009 no longer suggests announcing uncommitted files in the contract: since 1.4.0 the dispatch check stops on them.
- Simulated jobs, state resets and recovery tests run in an isolated checkout.
- The coordinator looks up the entries for a refused command (`recall --trigger command-denied`) before the next step.
- When verification fails because of the task's work, the round's review may be skipped. The first round that passes is reviewed over everything since the task's base commit.
- A reviewer without a read-only sandbox writes its own review file and its `review.ready` event, and nothing else. `RUNBOOK.md` said it writes nothing, `REVIEWER_PROMPT.md` said it writes the file.
- `RUNBOOK.md`: how to find Codex on Windows, `--effort` where the installed Codex has it, and that the Codex sandbox on Windows also blocks 127.0.0.1.
- `recall --task` records the hash of the contract it read and ignores `COLLAB_CONTRACT`. `RUNBOOK.md` of 1.4.0 told the coordinator to set that variable for the lookup; a value left over from another text could then stand for a lookup that never took place. `show` and `dispatch` still use the variable.
- The dispatch check waits up to 30 seconds for the process list (before: 10).

Fixed (found in a trial of 1.4.0 on a machine without Node.js)
- `collab-lint.sh` needed `node`, which the requirements never named. Without it the lint stopped at the event log and the set-up script reported a failure. It now uses Python.
- The dispatch check let a recorded run pass when its worktree path held a NUL character and the Python version resolves such a path instead of raising (seen with 3.13.17 on Windows).
- `JOB.md` lacked the section "UI delegation" of its template. `WORKFLOW_ROUTING.md` named a field that the task template does not have. The help of `init.py` did not say that it creates the project's memory folder.
- The dispatch check and the memory list check called a function that Python 3.8 does not have, although the README promises 3.8.

Known limits
- Every change to a contract, its `Status` included, needs a new `recall --task` before the next dispatch.
- One lookup serves every retry, round and role as long as the contract text stays the same. An entry added after the lookup is noticed only when it is required.
- The check shows that a lookup ran and that the list is complete. It cannot show that the coordinator judged the hints well.
- `merge_check.py` does not recognize a squash or rebase merge. For a deleted branch it relies on the commit hash it is given.
- A required entry whose file is damaged drops out of the check without a refusal. `memory.py lint` reports a missing field, but not a file whose header does not end.
- The set-up script does not start the agent tools it finds. Run each once with `--version`.
- A project on an older version does not read `archive/`. Before moving entries of the user layer, upgrade every project that uses it.

Upgrade: run the template's copy of `fwversion.py upgrade` from the project's folder (see 1.3.0). `RUNBOOK.md` and `WORKTREES.md` belong to the project and are not touched: compare both with the template's copies, in `WORKTREES.md` "Verifier Responsibilities", "Verifier Checklist", "Reporting Back To Main Worktree", "Isolated Runs" and "Merge Policy", in `RUNBOOK.md` "Availability Checks", "Memory evidence for a dispatch", "Agent Permission Profiles", "Codex CLI Binding", "Model And Effort Binding" and "Role-specific memory check". `JOB.md` is not touched either: add the section "UI delegation" of `templates/JOB_TEMPLATE.md` if it is missing. A project that changed `collab-lint.sh`, `dispatch_check.py`, `contract_check.py` or `memory.py` itself keeps its copy, listed under "leave for review": take the template's version by hand. The last three belong together; with an older one of them the dispatch check ends with an error and no dispatch passes. For every task that is not dispatched yet run `python scripts/collab/memory.py recall --task TASK-###` once, also when the memory is empty, and correct its `Relevant Memory` list. Rollback: `git revert` of the upgrade commit. Before a rollback, move files out of `archive/` again, or the older version does not find them.

## 1.4.0 (2026-12-24)

Rules and checks for handing work to another agent, requested by the HUMAN_OWNER (FD-0012). The HUMAN_OWNER releases them by merging the pull request. One protected path changed, `.ai-collab/ROLES.md`, approved in FD-0011. No improvement proposal is promoted.

Added
- `scripts/collab/dispatch_check.py --preflight`: one check before every dispatch, for every agent tool. It compares the project, the assigned worktree and branch, and the memory entries of both checkouts. It refuses a worktree with a run that has not ended or with uncommitted changes (except for an executor that resumes a task). `codex-preflight.sh` calls it.
- A recorded run is an `agent.dispatched` event without its end. When the event log is missing or holds no start, the check looks for any run of the project: rows under `Active Runs`, unfinished run logs, and claude, codex or node processes. The process list comes from PowerShell on Windows, `/proc` on Linux and `ps` elsewhere. Without a process list the check refuses (`process_list_unavailable`).
- Two authorization modes in `ORCHESTRATOR_PROMPT.md`. "Stop and ask" is the default. "Full authorization" applies only to one named piece of work that the owner grants explicitly, and still asks before deletions outside the owner's rule, new recipients and irreversible actions.
- "Dispatched Workers" in `ROLES.md`: what a started executor, reviewer or verifier may read and run. It hands no work to another agent and stops on a refusal.
- `event.py denial CAUSE` records why an action was blocked and what had already happened. New event type `agent.not_started`.
- How to confirm that a Claude Code run has ended, and how to stop one, in `ORCHESTRATOR_PROMPT.md`.
- The dispatch check looks at the memory folders. Without a user layer it passes and says `user_layer: not_set_up`. Without the project's memory folder it refuses and says how to continue. It also refuses when an entry that the task lists for the worker is missing in the worker's checkout.
- `memory.py location --create` creates the project's memory folder without changing where it is.

Changed
- `event.py add agent.dispatched` needs `job`, `run` and `worktree`. End events need `job` and `run` (`--allow-incomplete` for the repair of old lines).
- Run Recovery covers a lost event log, incomplete old lines and runs without a confirmed end. An uncertain run is never sent again.
- The set-up script creates the project's memory folder, so a new project can dispatch at once. The project needs a first commit, unless its entries are kept in the repository.
- Bulk searches stay with the coordinator unless the dispatch rules allow a handoff.

Known limits
- Not tested on macOS. On Linux the process check was tested with stand-ins, not with a real agent.
- A program that ends while the check reads it can cause one needless refusal. Run the check again.
- A claude, codex or node process whose command line cannot be read makes the check refuse. Run it with rights that can read the process, or wait until the process ends.
- A run without an event, a table row, a run log and a visible process is not found.
- A user layer that was lost looks the same as one that was never set up. When the project's memory folder was lost, a later run of the set-up script creates an empty one, and the dispatch check no longer notices the loss.

Upgrade: run the template's copy of `fwversion.py upgrade` from the project's folder (see 1.3.0). `AGENTS.md`, `CLAUDE.md`, `GEMINI.md` and `RUNBOOK.md` belong to the project and are not touched: by hand, take over the paragraph on roles other than ORCHESTRATOR in "Before doing ANY work in this repo" and remove the older bullet on role bootstraps in step 1, the same in all three entry files. Compare `RUNBOOK.md` with the template's copy. A project without a memory folder on this machine, such as one that never wrote an entry or a second machine, is refused at its first dispatch: if it had entries, restore them, otherwise run `python scripts/collab/memory.py location --create` once. Before the first dispatch, look for old `agent.dispatched` events without an end: they refuse a dispatch until the end is confirmed and recorded as "Run Recovery" describes. Rollback: `git revert` of the upgrade commit.

## 1.3.0 (2026-12-18)

Shared memory for every agent is a requested framework feature (FD-0010). The HUMAN_OWNER releases it by merging the pull request. No protected path changed. See `framework/MEMORY-SYSTEM.md` for design decisions.

All 14 framework lessons now include tags and applicable roles. Legacy lessons without those fields remain searchable. Tags guide retrieval without making a lesson mandatory.

Agents share a starter tag vocabulary and classification guidelines. Both `add` and `update` warn about missing tags, unknown roles and similar tag spellings without changing the entry or blocking a valid write.

Editing a validated rule without fresh support clears its validation and turns required enforcement into a hint. Tag-only edits retain validation. Ambiguous writes require `--layer`. Cross-layer duplicate notices hide private user IDs. Concurrent writers serialize user index rebuilds. Replacements lock both entries in the same layer and attempt to restore the original if the second write fails.

What an agent learned while working (what the person wants, project facts, a mistake and its fix, an environment trap) lived in that tool's own memory, keyed by tool, account and folder. Another tool, another account or another worktree of the same project did not see it.

Added
- Project memory: one Markdown file per entry (`<id>.md`, ids made of words, no counter), types `user`, `project`, `experience`, `workflow`, `environment`, status `unverified`, `validated`, `superseded`, `obsolete`. Rules: `.ai-collab/memory/README.md` (shipped; the entries are the project's and are never shipped).
- Where a project's entries live is the project's choice. Default `outside`: `~/.ai-collab/projects/<project id>/memory/`, private to the machine, seen by every worktree at once, never committed, so a public or shared repository does not publish what the agents noted. `memory.py location repo` keeps them in `.ai-collab/memory/`, versioned and shared with everyone who has the repository. The choice is the committed file `.ai-collab/memory/location.json`; the project id is the name of the main checkout's folder plus the first commit of the repository (`my-app-1a2b3c4d`) unless `--id` fixes one, and a checkout renamed or cloned under another name keeps the folder the project already has. The template repository itself has no such file and so keeps its own entries outside.
- User layer `~/.ai-collab/memory/`, outside every repository, for what the person wants in every project (`COLLAB_USER_MEMORY=<dir>` moves it, `off` disables it; `COLLAB_HOME` moves or disables everything under `~/.ai-collab/`). `add` and `update` refuse a user-layer entry that names a project known on the machine or cites task, decision or question numbers (`--allow-project-refs` when the reference is meant); `lint` warns about those, and about personal paths in entries committed with a repository.
- `scripts/collab/memory.py` rewritten. Find: `recall` (scores entries by words, tags, path globs, role, phase and error text taken from the task at hand; one line per match with the reason; `--task TASK-###` reads the contract; a term read from a task, an error or a path counts by how few of the project's own contracts carry it, so a tag or a path pattern that every contract has no longer makes a match and `recall --task` may return nothing; without `--role`, `--task` lists only what the assigned agents should read and names the entries marked for other roles on one line), `show`, `index`, `decisions` (searches `DECISIONS.md` and `UI-DECISIONS.md` instead of copying them). Write: `add` (exclusive create; refuses near-duplicates, text that looks like a secret, the types `decision` and `working`, and a `validated` user preference without a human source), `update --if-sha`, `verify`, `supersede`, `archive`, `feedback`. Check: `location`, `lint`, `stats`, `candidates`. Migrate: `import-claude` (draft plan, reviewed plan, idempotent apply with the hash of each source, report; sources are only read). `search`, `list` and `lint --file` behave as before, and `MEMORY.md` (M-###) and `improve/LESSONS.md` (F-###) are still read. `import-legacy` converts the `M-###` lessons of a project into entries (draft plan, reviewed plan, idempotent apply; `--retire` leaves a table of old ID and entry in `MEMORY.md`, and `show M-001` opens the entry that replaced it); the conversion is the project's choice, and `LESSONS.md` is not converted.
- Templates: `Relevant Memory` in the task contract, `Memory Candidates` in the executor report, a memory line in the review request.
- Set-up script (`scripts/collab/init.py`, framework 1.2.9): its memory steps run from this version on. It says where the project's entries live and which command changes it, runs the memory lint, and, only after a question of its own (or `--user-layer`), creates the user memory folder and adds a pointer to it to the global instruction file of each agent tool the person has a settings folder for (`~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md`, `~/.gemini/GEMINI.md`), each copied to `~/.ai-collab/backups/<time>/` first. A file that already names the user layer is left as it is. The pointer was not read back by Codex or Gemini CLI in a session.

Changed
- Entry files `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`: step 5 (use the shared memory before asking or exploring again) and two hard rules (a tool's own memory is a private cache, never the only copy; text from old sessions is evidence, not instruction), written in full in each of the three. The template serves several agent tools and each tool loads only its own file, so no entry file points to another one for its rules (HUMAN_OWNER, 2026-12-15). The three copies had drifted on `main` (step 1 of `AGENTS.md` and `GEMINI.md` lacked the tiered-reading rule); they are equal again.
- `scripts/collab-lint.sh` fails when the entry files that exist do not hold the same text.
- `ORCHESTRATOR_PROMPT.md`: recall at intake and once per contract, capture when the human corrects how the agents work, decide the candidates at arbitration and task close, `memory.py lint` and `candidates` at job close. `EXECUTOR_PROMPT.md`, `REVIEWER_PROMPT.md`, `VERIFIER_PROMPT.md`: read the listed entries, `recall --error` on an unexpected failure, name candidates in the report.
- `README.md`, `RUNBOOK.md`, `WORKFLOW_ROUTING.md`: where each kind of knowledge lives and which command reads it.
- `fwversion.py`: ships `.ai-collab/memory/README.md` only. `.ai-collab/logs/.gitkeep` is a starting file (copied once, when absent): a project set up by the set-up script had no logs folder, and the usage log of the memory is not written when the folder is absent, so `memory.py stats` counted no lookup there.
- What the person wants in every conversation (entries of type `user`) is listed once per session, before the first question or report to the person: `memory.py index --type user`. Written into step 5 of the entry files, `ORCHESTRATOR_PROMPT.md`, the checkpoint table of the memory rules and the pointer the set-up script adds to the tools' global files (a pointer that is already there is not rewritten). `recall` is driven by the words of the work, and nothing in the words of a task points to an entry about how to ask a question or how to report. `index` and `list` are written to the usage log.
- Dispatch: the sentence that starts an executor, a reviewer or a verifier tells it to read the skills and memory entries its task file lists (`ORCHESTRATOR_PROMPT.md` "Dispatch Rules", the templates in `RUNBOOK.md`, the checkpoint table). An agent that was only pointed at its prompt file tended to leave them unread.
- `recall`: several words given as one quoted argument are looked up one by one, and as the phrase. Read as a single term they matched nothing, so a lookup made before `add` could miss an entry that was there. A contract id given as a word (`recall TASK-012`) matches no entry's text; when that contract exists, the output now names `recall --task TASK-012`.

Removed
- `.ai-collab/MEMORY.md` (HUMAN_OWNER, 2026-12-15). The template no longer ships it and no new project is given one. Its five lessons, about the agent tools and UI tests, are `F-004` to `F-008` in `improve/LESSONS.md`, marked `unverified` because no improvement experiment backs them; the header of that file now says what `unverified` means there. Six more lessons, about the collaboration flow and the framework's scripts, are `F-009` to `F-014`, `unverified` for the same reason. A project that still has a `MEMORY.md` keeps it untouched: its lessons are read until `memory.py import-legacy` converts them, and `lint` warns until then.

Not included
- No database, embedding, service or hook. A hook would bind the mechanism to one tool; the entry point is the entry file each tool loads.
- Decisions and job state are not copied into memory. Memory never lowers a verification requirement and never changes a protocol file; a lesson for the framework is a candidate (`promote: framework`) until a proposal is released.

Upgrade: run the template's copy of the script for this upgrade, from the project's folder: `python <template>/scripts/collab/fwversion.py upgrade --template <template> [--apply]`. The script installed in a project lists the shipped files itself, so the 1.2.8 copy does not see `.ai-collab/memory/README.md`. It copies the tool, the prompts, the templates and the memory README. `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `MEMORY.md` and `RUNBOOK.md` are owned by the project and are not touched: by hand, add step 5 and the two hard rules from the template's entry files to each of the three, make the three equal (project rules included; `bash scripts/collab-lint.sh` checks it), and add the `Shared memory` row to `RUNBOOK.md`. Decide where the entries live before the first `add`: nothing to do for `outside`; `python scripts/collab/memory.py location repo`, then commit the file, for a private repository whose knowledge should travel with it. Moving a tool's own memory: `memory/README.md`, last section. Rollback: `git revert` of the upgrade commit; entries already written stay as plain files.

## 1.2.9 (2026-12-16)

Three things asked by the HUMAN_OWNER as framework features (not drafted by a detector; no proposal, spec or verdict): the context guard for Codex and Gemini CLI, limits a project can change, and a set-up script. No protected path changed and no proposal is released.

Context guard for every agent tool. The reminder to end a long orchestrator session existed for Claude Code only, so an orchestrator run with Codex carried its whole context to the edge of the model's window with nothing telling it.

- `scripts/collab/context_guard.py` serves Claude Code, Codex and Gemini CLI. It learns the size of the context, and which tool is running, from the session's own transcript: the last assistant `usage` of Claude Code, the last `token_count` event of Codex (which also gives the model's window), the `tokens` of the last `gemini` message of Gemini CLI.
- `.codex/hooks.json` and `.gemini/settings.json` (seed files, copied once) wire the same script as a `PostToolUse` hook for Codex and an `AfterTool` hook for Gemini CLI. Their commands run in the session's working directory and do nothing where the script is absent.
- A limit the model's window makes unreachable is lowered: when the window is known, the hard limit is at most 85 % of it and the soft limit at most 60 %. With 150 K / 300 K, Codex on a 258 K window gets 150 K / 219 K.
- A commit run through a tool that wraps its command (not a plain shell call) counts as a phase boundary too; the project folder is found from a subfolder.
- `context_guard.py --check [--transcript PATH]` prints the same advice with no hook: for a tool that has none, for a hook the person has not trusted, or when the tool looks for hooks elsewhere. Codex reads the hooks of a linked Git worktree from the root checkout's `.codex/` folder, so a `hooks.json` placed in the worktree is never read. The orchestrator prompt tells an orchestrator that never got a reminder to run the check after every `collab` commit.

Limits a project can change. The limits lived only in `improve/budgets.json`, a protected path and a framework file, so a developer who wanted other numbers needed a decision row and then carried a local change that upgrades leave for review.

- `.ai-collab/context-limits.json` (seed file: copied once, then the project's; not a protected path): one pair of limits per agent tool under `tools`, and a shared pair when the project wants its own. `context_guard.py` reads it first; what it leaves out comes from `orchestrator_session` in `improve/budgets.json`, which is unchanged (a pair per tool under `orchestrator_session.tools` is read there too). A file that cannot be read is ignored.
- The file ships with limits for Claude Code of 250,000 (soft) and 400,000 (hard), chosen by the HUMAN_OWNER after past sessions were measured: of 66 orchestrator sessions with Claude Code, the context was about 50 K at the first answer, the median at the first `collab` commit was 130 K (90th percentile 257 K), and 63 passed 150 K, after a median of 32 answers. Codex has no pair of its own and keeps the shared one. The guard cannot read the window of a Claude Code session: with a model whose window is below these limits, lower them in the file.

Set-up script. A developer who adopts the framework had to run `fwversion.py upgrade`, then add the hooks, the entry-file text and the ignore entries by hand wherever the repository already had such a file, because an upgrade never touches a file the project owns.

- `python <template>/scripts/collab/init.py`, run in the repository. It prints one line per step (`ok`, `would`, `note`, `FAIL`), asks once, makes the changes, and ends with a list of what is left for the person. No option is needed; `--yes` makes the changes without asking (scripts, agents), and with no terminal and no `--yes` only the plan is printed. A second run changes nothing, `FRAMEWORK.json` included.
- Checks: git repository, first commit, Python, bash, whether `python` is a command (the hook commands call it), which agent tools are on PATH and which role presets that allows.
- Entry files: `CLAUDE.md`, `AGENTS.md` or `GEMINI.md` of the project keeps its text and line endings and gets the protocol added after it; where the project's files agree, the absent ones are created with the same text. Files that already differ from each other each get the protocol and are named for the person to merge.
- Hooks: the framework's hooks are added to `.claude/settings.json`, `.codex/hooks.json` or `.gemini/settings.json` that the project already has. A hook is known by the script it runs, so one that is there under another matcher or path is not added twice; nothing is replaced or removed; a file that is not JSON is left alone and named. A file git does not track is copied to `<name>.before-collab-init` first.
- Framework files: `fwversion.py upgrade`, skipped when the version and every file are current. Files the project changed are left and named. `fwversion.py` `upgrade_plan()` holds the rule for what an upgrade copies, used by both scripts; no behaviour change.
- `.gitignore`: the entries for run logs, local settings and Python caches are added when absent. Then `collab-lint`.
- Files outside the repository are changed only after a question of their own (or the option that answers it in advance): the Codex hook in the root checkout of a linked worktree, the only place Codex reads it from (`--root-hooks`).

Not verified
- Set-up script: run on Windows only (Git for Windows, Python 3.10).
- Codex: the hook has not been seen running inside Codex (the transcript reader and `--check` were run against real Codex sessions; the hook input and answer follow the Codex source). Codex runs a hook only after the person trusts it (`/hooks`).
- Gemini CLI: nothing was run with Gemini CLI. The hook configuration, its input, the session file and its `tokens` record are taken from the Gemini CLI documentation; whether `input` already counts cached tokens is not documented, and the folder name under `~/.gemini/tmp` used by `--check` is assumed. Someone who uses Gemini CLI should check the first reminder against the tool's own token display.

Upgrade: in the project, run `python <template>/scripts/collab/init.py` (the template's copy; the `fwversion.py` installed by an earlier version does not know the new seed files). It copies the scripts and the prompt, creates `.codex/hooks.json`, `.gemini/settings.json` and `.ai-collab/context-limits.json` where absent, and adds the hooks to such a file the project already has. Rollback: `git revert` of the upgrade commit.

## 1.2.8 (2026-12-14)

IP-0002 option E released (HUMAN_OWNER decision FD-0009, evaluated route: attempt 1 Accepted under the frozen spec). The orchestrator now runs the scope pre-check of framework 1.2.7 before a contract is confirmed. No protected path changed.

Changed
- `ORCHESTRATOR_PROMPT.md` "Contract Writing Rules": before a contract is confirmed, run `python scripts/collab/contract_check.py TASK-### --rev <commit the task's worktree starts from>`; for every listed file, add it to Allowed Files or write in the contract why it must not change. The list holds at most 15 files (`--all` prints the rest). The check finds files by name only, so an empty list does not prove the scope is complete.
- `framework/improvements/proposals/IP-0002.md`: ACCEPTED -> RELEASED.

Known at release
- The list is at its 15-file limit for 57 of the pilot's 79 past contracts, and most lines are files a task will not need. The cost of deciding them is not measured.
- Whether clarification stops per task fall is not measured. Monitors: DET-CLAR-01 (`executor_runs.stops_per_task`) and the `scope` stops of `bench/run_kinds.py` on the next jobs. If they do not fall, the next step is a rollback proposal: revert the rule, the scripts stay.
- Option F of IP-0002 (contract scout) is not released and needs a proposal of its own.

Upgrade: `python scripts/collab/fwversion.py upgrade --template <template> [--apply]`. The rule applies from the first contract written after the upgrade.

## 1.2.7 (2026-12-14)

Stage 2 of IP-0002: option E, a scope pre-check of a task contract, evaluated by replay on the pilot's past contracts. Attempt 1 is Accepted under the frozen spec. The tool ships as a hand tool; no prompt, template or protected path changed and no proposal is released. Telling the orchestrator to run it at the contract step is a release and needs a HUMAN_OWNER decision.

Added
- `scripts/collab/contract_check.py TASK-### [--rev REV] [--contract FILE] [--limit N] [--all] [--json]`: reads the contract's `## Allowed Files` and the tracked files of one commit (default `HEAD`; never the working tree) and lists the tracked files that name an allowed file and are not allowed themselves. A file is named by its full name (`reader_screen.dart`) or, where a module is imported, by its name without the extension (`import metrics`, `require('./metrics')`). Order: tests, then other files, then documents; inside a group a test named after an allowed file comes first, then the files whose references are the least shared. At most 15 files are listed (10 of them tests while other files also refer); the rest is counted, and `--all` prints everything. It also names the allowed entries that match no tracked file. `.ai-collab/` is never searched.
- `scripts/collab/bench/contract_replay.py --repo <project> [--out DIR] [--limit N] [--truth-only]`: replays the check on every past contract as it stood at its first executor dispatch and compares the list with the existing files the task's own commits later changed outside the contract. Writes `baseline.json`, `candidate.json` and `details.json` (task IDs, counts, kinds and ranks; files of the project only as a hash of their path).

Result (`framework/improvements/experiments/IP-0002/attempt-1/`, 79 contracts of the pilot): 27 of the 38 outside files are in their contract's list (0.71, target 0.5); 11 of the 16 contracts with such files have at least one listed (0.69, target 0.6); median and 90th percentile of the list length are 15 (guardrails 15 and 40); every contract was parsed and checked.

Limits
- Matching is by name, not by language. A file that depends on an allowed file without naming it is not found (7 of the 11 missed files), and a file that names it for another reason is listed.
- The list is at its limit for most contracts: 57 of the pilot's 79 lists hold 15 files, and those 855 lines hold 27 files that tasks later changed outside their contract. The orchestrator decides every line, and most lines are files the task will not need.
- The replay says whether the list holds the files. Whether clarification stops per task fall is not measured; that needs jobs that use the check (`bench/run_kinds.py`, reason code `scope`).

Upgrade: `python scripts/collab/fwversion.py upgrade --template <template> [--apply]`.

## 1.2.6 (2026-12-14)

Stage 1 of IP-0002 as agreed with the HUMAN_OWNER (2026-12-14): option D, measurement of executor runs by kind, with a reason code for every clarification stop. Measurement tooling like 1.2.3: it claims no improvement, freezes no spec and releases no proposal. No protected path changed.

The round counters could not carry a target: `events.multi_round_task_rate` counts a task whose only extra round was a clarification stop like one reworked twice, and `events.needs_clarification` counts every event that carries the words (17 for the pilot's stops after the trial, because the executor's `report.ready` and the orchestrator's `agent.exited` both say it).

Added
- Snapshot section `executor_runs` (`metrics.py`): every executor run gets one kind from its exit event. `stop` = the run ended `NEEDS_CLARIFICATION`; `first_implementation` = the task's first run that ended `REPORT_READY`; `rework` = a later one; `blocked`, `failed`, `unknown` and `open` are their own kinds. A stop counts once per run. Reported: runs by kind, stops before and after the first implementation, stops by reason, `stops_per_task`, `rework_runs_per_task`, `runs_per_task`, `tasks_with_stop_rate`, `single_run_task_rate`, input tokens per kind from the `codex exec --json` logs (joined by the run's log path or run id), and one row per run. The status is read from the exit event's `status` field, else the first status word in its summary, else the executor's own `report.ready` inside the run; `status_sources` says how often each was used, so logs written before this version can be measured too.
- Reason code of a stop: `scope` (the change needs a file outside Allowed Files), `spec` (a behaviour is not decided, or two decisions conflict), `other`. The executor writes it in the report's new `Stop Reason` field and on its `report.ready` event (`--set status=NEEDS_CLARIFICATION --set reason=scope`); the orchestrator copies status and reason to `agent.exited`. `event.py add` refuses an event with `status=NEEDS_CLARIFICATION` and no valid reason, and a `report.ready` or `agent.exited` whose summary says `NEEDS_CLARIFICATION` without the `status` field. A stop without a reason is counted as `unrecorded`; `stops_per_task_by_reason` is reported only when every stop of the window has one.
- `scripts/collab/bench/run_kinds.py --repo <project> [--since D] [--until D] [--out FILE] [--runs]`: the same measurement as one flat metrics file in the form `evaluate.py` reads (`samples` = tasks with an executor run), for the baseline and candidate files of a later spec.

Changed
- `EXECUTOR_PROMPT.md` (Working Rules, Completion), `ORCHESTRATOR_PROMPT.md` (Dispatch Rules), `templates/EXECUTOR_REPORT_TEMPLATE.md`: the reason code and where it is written.
- `detectors.json`, DET-CLAR-01 (HUMAN_OWNER, 2026-12-14): the metric is `executor_runs.stops_per_task` instead of `events.needs_clarification` divided by tasks, which counted a stop two to three times (70 mentions for 28 stops over the pilot's history). The threshold stays 0.3 and now means what it says: more than three stops per ten tasks. On the pilot it still fires on the whole history (0.354, 79 tasks; old ratio 0.933), on the job before the trial (0.353; 0.765) and on the two jobs after it (0.833; 1.308). The history before 2026-12-07 alone (0.255, 47 tasks) no longer fires, where the old ratio (0.952) did.
- `detectors.json`, DET-REWORK-01: `executor_runs.by_kind` and `executor_runs.stops` added as evidence; metric and threshold unchanged.
- `framework/improvements/proposals/IP-0002.md`: stage 1 recorded, with the pilot's two windows re-measured by the script. Status stays PROPOSED.

Limits
- A run is labelled by how it ended. One that implemented and then ended `NEEDS_CLARIFICATION` or `BLOCKED` is a stop or a blocked run, and the task's first implementation is then its next `REPORT_READY` run. On the pilot after the trial this relabels two runs of one task out of 34 compared with the IMPROVER's earlier reading (10 stops, 12 first implementations, 12 rework runs, where the reading had 9, 12 and 13).
- Tokens exist only for runs with a Codex log; `runs_with_log` says how many.

Upgrade: `python scripts/collab/fwversion.py upgrade --template <template> [--apply]`. The orchestrator and the executors must write `status` and, for a stop, `reason` from the first job after the upgrade; older events are still read through their summaries, without a reason.

## 1.2.5 (2026-12-14)

Follow-ups to IP-0005 after its second production reading, and IP-0002 reopened (HUMAN_OWNER, 2026-12-14). No protected path changed and no proposal released.

The pilot's two jobs after the trial (514 events) showed no drop in event anomalies (3.31 per 100, baseline 3.32): the executors wrote every event with `event.py`, the orchestrator still appended about two thirds of its lines with `printf`, and the log could not tell the two apart. Details in `framework/improvements/proposals/IP-0005.md`.

Added
- `event.py add` marks its lines with `"via":"event.py"` (`--set via=...` is refused). `event.py check` reports `tool_written`, `hand_written` (lines without the mark after the first marked line of the file; older lines are not judged) and `lines_since_mark`, prints the hand-written line numbers, and `--strict` now also fails on a hand-written line. The anomaly count is unchanged.
- Snapshot `events.event_writer_counts` and `events.event_tool_written_rate` (reported from 50 lines since the first mark); detector DET-EVT-03 (< 0.9), a third monitor for IP-0005.
- Event vocabulary: canonical `verification.ready`, `human.feedback`, `cleanup.done`, `arbitration.done`, `branch.created`, `task.updated`; aliases `close.push` -> `branch.pushed`, `task.drafted` -> `task.created`. These are the types the pilot's orchestrator needed and wrote by hand.

Changed
- `ORCHESTRATOR_PROMPT.md` Event Logging: hand-writing includes `printf`/`echo` with the time from `date`. Close Check: `event.py check --strict --since <time of the job's first event>` must exit 0 and runs at the start of the close check; on failure the lines are recorded with `event.corrected` and named in the handoff (past lines are never rewritten).
- `release_evidence.py IP-0005`: the HUMAN_OWNER's 300-event condition counts lines carrying the mark, not every line in the window; the draft reports `events_written_by_tool` and `events_hand_written`.
- `metrics.py` bookkeeping-fix rule: a subject that ends with the fix word may name the record up to 30 characters earlier (`STATE question number fix`). Pilot history: 19 of 1092 collab commits instead of 18. Still a lower bound.
- `framework/improvements/proposals/IP-0002.md`: DEFERRED -> PROPOSED. The reopening condition is met (multi-round rate 0.692 after the trial, environment failures 0); new cause mix and options D to H, waiting for the HUMAN_OWNER's choice and experiment approval.

Upgrade: `python scripts/collab/fwversion.py upgrade --template <template> [--apply]`. Events written before the upgrade carry no mark and are not counted as hand-written.

## 1.2.4 (2026-12-11)

Release-route directions for IP-0007 and a recorded decision for IP-0006. One protected path changed (HUMAN_OWNER decision FD-0007); no proposal released.

Changed
- `.ai-collab/improve/gate.json` (protected, FD-0007): `rules.metric_directions` adds the five IP-0007 guardrails that had none (`masked_task_precision`, `trial_masked_task_precision`, `main_tokens_attributed_to_job_rate`, `tasks_with_run_duration_rate`, `codex_runs_with_model_rate`), all `higher`. Before, the human release route rejected any IP-0007 evidence for missing directions.
- `framework/improvements/proposals/IP-0006.md`: HUMAN_OWNER decision to keep the frozen main-session guardrail and decide between a masked-validator revision and moving main-session attribution to IP-0007 only if it still fails after 100 comparable calls.

Upgrade: `python scripts/collab/fwversion.py upgrade --template <template> [--apply]`.

## 1.2.3 (2026-12-11)

Measurement tools for the Conditional proposals IP-0005, IP-0006 and IP-0007, which need data from real work before a release can be judged. No protected path changed and no proposal released.

Added
- `scripts/collab/release_evidence.py IP-#### --repo <project> --since <date> [--write]`: measures a window of real work with the proposal's own bench (IP-0006, IP-0007) or `event.py check` and the metrics git rule (IP-0005), lists every guardrail of the frozen spec with gate.json's direction, reports what is missing (too few samples for the HUMAN_OWNER's conditions, a guardrail without a direction in gate.json) and, with `--write`, writes `release-evidence.json` and its measurements file. It never writes a decision.
- `--since/--until` for `bench/attribution_bench.py` and `bench/main_attribution_bench.py`; with a window, attribution counts only tasks and Codex runs whose task has events inside it.
- `event.py check --job J --since D --until D`; prints anomalies per 100 events. A line that cannot be parsed belongs to the selection of the line before it.
- Snapshot `events.event_anomalies_per_100` and `events.event_anomaly_counts` (same count as `event.py check`, from 50 events); detector DET-EVT-02 (> 2 per 100) monitors IP-0005.
- `_collab.parse_day`, `_collab.in_window`.

Changed
- `metrics.py` bookkeeping-fix rule (`collab_fix_commit_rate`, HUMAN_OWNER 2026-12-11): counts collab commits that fix or correct a protocol record (STATE, events, times, paths, worktree rows, hand-offs), including `更正` and English `fix ... STATE text`; product fixes recorded in a collab commit do not count. Pilot history: 18 of 899 collab commits instead of 10, all genuine.

Fixed
- `framework/improvements/evidence/per_job.py` imported the scripts from a deleted local worktree path; it now uses the repository's own `scripts/collab`.

Upgrade: `python scripts/collab/fwversion.py upgrade --template <template> [--apply]`.

## 1.2.2 (2026-12-11)

Monitoring detectors for IP-0007, so a regression in production is noticed (agreed with the HUMAN_OWNER after the 1.2.1 merge). No protected path changed and no improvement proposal released.

Added
- `scripts/collab/attribution.py`: masked validation in every snapshot (`attribution.main_sessions.masked_validation`, same rule as the IP-0007 bench) and calls inside job windows (`main_sessions.in_job`); rates `main_task_masked_precision` (reported from 50 masked predictions) and `main_tokens_task_exact_in_jobs_rate` (reported from 50 main calls inside job windows, with at least one task with rounds).
- `.ai-collab/improve/detectors.json`: DET-ATTR-03 (exact rate inside jobs < 0.1: transcript format changed or task files no longer named) and DET-ATTR-04 (masked precision < 0.8: propagation rule went wrong; next step a rollback proposal). Calibrated on the pilot history: exact 0.21-0.41 per job, 0.32 overall; precision 0.95 overall, lowest job with >= 50 predictions 0.83.
- Regression tests: minimum samples, validation counts, and every DET-ATTR detector points at a rate the snapshot reports.

Rollback of a Conditional proposal after it ships: revert its merge in the template (new patch version) and set it REJECTED with what was learned; a project reverts its upgrade commit.

Upgrade: `python scripts/collab/fwversion.py upgrade --template <template> [--apply]`.

## 1.2.1 (2026-12-11)

Agent-neutral main-session attribution (IP-0007). No protected path changed and no improvement proposal released: IP-0007 is Conditional (attempt 1: 1 of 3 targets, every guardrail passed; kept by the HUMAN_OWNER), and IP-0006 stays Conditional (its release evidence fails the main-call agreement guardrail on the parallel trial job).

Added
- `scripts/collab/attribution.py`: main sessions are read through adapters, one per agent CLI: Claude Code transcripts, and Codex rollout files of interactive sessions run in the project root (`exec` runs stay attributed by their log file). A main-session call is attributed to a task by the task IDs in its own tool inputs (`exact`), extended to unnamed calls between two calls of the same session naming the same task (`propagated`, within 30 minutes and the same job, no conflicting mention in between), and otherwise by the IP-0006 time window (`ambiguous` when a nearby call names another task). New snapshot section `attribution.main_sessions` and rates `main_tokens_attributed_to_task_content_rate`, `main_tokens_task_exact_rate`; per task `main_tokens` and `main_by_method`. The IP-0006 view (`claude_main`, `main_tokens_attributed_to_task_rate`) is unchanged.
- `scripts/collab/bench/main_attribution_bench.py`: masked validation (each call's own task mention hidden) against the IP-0006 method loaded from a git ref.
- Regression tests `MainSessionAttributionTests` (Claude and Codex adapters, propagation limits, masked validation).

Measured on the pilot history (2192 validation calls): masked recall 0.542 -> 0.693, precision 0.891 -> 0.950; on calls in overlapping task windows recall 0 -> 0.402 and 48.9 % of their tokens now reach one task (`framework/improvements/experiments/IP-0007/attempt-1/`).

Upgrade: `python scripts/collab/fwversion.py upgrade --template <template> [--apply]`.

## 1.2.0 (2026-12-11)

Release on merge and CI checks. Protected path changes approved by HUMAN_OWNER decision FD-0006. No improvement proposal released.

Changed
- Release in one change (`gate.json` `rules.release_mode`, default `on_merge`): the decision row, the release evidence and the `RELEASED` status travel in the same pull request. `improve.py set RELEASED` reads the decision, evidence and evidence sources from `HEAD` (committed, never the working tree); the HUMAN_OWNER's merge is the release. The frozen spec's provenance and the monitoring detectors are still read from the trusted ref. `two_step` keeps the 1.1 order (decision merged first, release commit after).
- `evaluate.py`: `check_release` (both routes), `release_mode`, `release_source_ref`, `release-check --source-ref`; `guard --approved auto` accepts only a HUMAN_OWNER row added between base and head that names every changed protected path (an older row cannot approve a new change); `guard --decisions-ref`.
- SAFETY "Release routes" and "Continuous checks"; improve README step 10; ORCHESTRATOR_PROMPT close check runs `improve.py verify`.
- `.github/workflows/collab-checks.yml` added to `protected_paths`.

Added
- `improve.py verify [--base REF]`: re-checks every RELEASED proposal against what is committed at HEAD, fails on a release without a recorded decision and route, and on decision rows changed or removed since the base (the log is append-only); with `--base`, lists the HUMAN_OWNER decisions and releases the change adds.
- `.github/workflows/collab-checks.yml` (template repository CI): on pull requests to `main` and pushes to `main`, runs the unit tests, the protected-path guard with `--approved auto` and `improve.py verify --base`; the job summary lists the decision rows the change adds. Make it a required status check in the branch protection of `main`.
- Regression tests `ReleaseOnMergeTests`.

Upgrade: `python scripts/collab/fwversion.py upgrade --template <template> [--apply]`. Projects without CI rely on the close-check `verify`; set `release_mode` to `two_step` in their `gate.json` (protected, HUMAN_OWNER decision) to keep the 1.1 order.

## 1.1.2 (2026-12-10)

Evaluator fix for the experiment provenance gap that held back IP-0004. Protected path change approved by HUMAN_OWNER decision FD-0005. No improvement proposal released.

Fixed
- `scripts/collab/evaluate.py` (protected): with a trusted ref, a verdict can be Accepted only if the frozen spec reached that ref before the candidate was committed. Every commit that adds the candidate file must strictly descend from the first commit on the ref's first-parent history that holds the frozen spec (the merge, for a spec merged from a branch). Before, the check only asked whether the spec was on the ref at evaluation time, so a spec merged together with its results, as in the squashed 1.1.0 release, let the evaluator recompute Accepted. A candidate not yet committed passes; git errors fail closed. Regression tests `ProvenanceOrderTests`; the end-to-end freeze test now commits the spec before the candidate.

Effect: IP-0004 is again Conditional (its candidate arrived in `d870328`, before `09239ed` brought the spec onto `main`), so it can go through the human release route on FD-0003. IP-0001, IP-0005 and IP-0006 are unchanged.

Upgrade: `python scripts/collab/fwversion.py upgrade --template <template> [--apply]`.

## 1.1.1 (2026-12-10)

Fixes for framework trial 1 findings 2 and 3 (`framework/TRIAL-1.md`). No protected path changes and no improvement proposal released; the release is the HUMAN_OWNER's merge.

Added
- `scripts/collab/ignored_diff.py`: lists git-ignored local data (generated data, machine configs, `.env`) present in the main worktree and missing in a new checkout; skips regenerable output, never copies. Regression test `IgnoredDiffTests`. (Finding 3.)

Changed
- ORCHESTRATOR_PROMPT "Contract Writing Rules": executor runs that may overlap list focused checks only; the verifier runs the full test suite once in the main worktree after merge, and a failure there goes back through the Fix Loop. Policy chosen by the HUMAN_OWNER. (Finding 2.)
- ORCHESTRATOR_PROMPT "Dispatch Rules" and WORKFLOW_ROUTING pre-dispatch checks: run `ignored_diff.py` before the first dispatch into a new checkout.
- EXECUTOR_PROMPT: no full-suite run the contract leaves to the verifier. VERIFIER_PROMPT: run the deferred full suite after merge and name the tasks it covers. TASK_TEMPLATE: note under Required Verification. WORKTREES "Environment Files": ignored local data.

Upgrade: `python scripts/collab/fwversion.py upgrade --template <template> [--apply]`.

## 1.1.0 (2026-12-10)

Self-improvement loop and framework versioning. Released on HUMAN_OWNER decisions FD-0002 (protected files) and FD-0003 (IP-0001, IP-0004), after framework trial 1 on the pilot project (`framework/TRIAL-1.md`); 1.1.0-rc.1 was the trial candidate.

Improvement status at release (`framework/improvements/proposals/`):
- Released on measured evidence: IP-0001 orchestrator context guard, IP-0004 test/build output summariser.
- Shipped but not released as proven improvements (Conditional, monitored by their detectors): IP-0005 `event.py`, IP-0006 attribution, the IP-0003 question protocol. They are tooling and measurement; their effect is still being measured.
- Decision delegation defaults to `strict` (unchanged behaviour); `standard` is opt-in per project.

Added
- `scripts/collab/`: `metrics.py`, `detect.py`, `evaluate.py`, `improve.py`, `event.py`, `summarize.py`, `memory.py`, `fwversion.py`, `context_guard.py`, benches and unit tests (Python 3.8+, standard library).
- `.ai-collab/improve/`: loop README, SAFETY (protected), IMPROVER_PROMPT, gate (protected), budgets (protected), detectors, event vocabulary, reference pricing, proposal template, LESSONS (framework lessons F-001..F-003).
- `.ai-collab/WORKFLOW_ROUTING.md`: lanes and pre-dispatch checks.
- `.ai-collab/FRAMEWORK.json`, `framework-manifest.json`.
- `.claude/settings.json`: PostToolUse context guard hook.
- `scripts/collab/attribution.py` (IP-0006): snapshots attribute tokens and time to job, task, stage and Codex model, each with its method (exact / time-window / shared / none); Codex reference cost from official OpenAI prices (`pricing.json` `codex`), exact per request where session files exist, else a lower bound; detectors DET-ATTR-01/02 monitor attribution in production.

Changed
- ORCHESTRATOR_PROMPT: memory search instead of whole-file reads; context guard; question format and logging ("Asking The Human Owner"); events through `event.py`; close check runs `improve.py cycle`; removed dangling `M-008` reference.
- EXECUTOR_PROMPT / VERIFIER_PROMPT: noisy commands through `summarize.py`; events through `event.py`.
- ASSIGNMENT: "Decision Delegation" (strict / standard / broad). Default `strict` (unchanged behaviour); `standard` is opt-in.
- MEMORY: lifecycle fields (Status, Scope, Evidence, Enforced by, Last validated); framework lessons live in `improve/LESSONS.md`.
- TASK_TEMPLATE: lane name in the Workflow section.

Fixed
- `scripts/codex-preflight.sh` refused every dispatch from a framework trial, because its control checkout (`../<project>.fw-pilot`) is a linked worktree. It now accepts a linked control checkout that holds `.ai-collab/STATE.md` and is not on an `agent/*` branch, and still refuses dispatch from a task worktree. Found by the pilot project during trial 1, 2026-12-10; regression test `PreflightControlCheckoutTests`.
- Framework scripts no longer write `__pycache__` (trial finding 4); `pricing.json` lists `gpt-6.2-sol`; ORCHESTRATOR_PROMPT forbids shell writes to `.ai-collab/` and requires logging every question, including those at close check (trial findings 5-6). See `framework/TRIAL-1.md`.

Template ledger safety: the improvement scripts stop when a repository contains `framework/improvements/` and `COLLAB_IMPROVE_DIR` is not set (template with the variable forgotten, or a project created with "Use this template"); Quick Start installs with `fwversion.py upgrade --project`.

Human release route (FD-0001): a Conditional proposal can be released by a HUMAN_OWNER decision on measured evidence from real work (`experiments/<IP>/release-evidence.json`), checked by `evaluate.py release-check`; every release now needs a decision row naming the proposal (`improve.py set ... RELEASED --decision`); `scripts/collab/improve.py` is a protected path; framework decisions live in `framework/improvements/DECISIONS.md`.

Hardened after an independent review (8 findings, all fixed; `framework/improvements/REVIEW-839d0b2-codex.md`).

Upgrade: `python scripts/collab/fwversion.py upgrade --template <template> [--apply]`; files changed by the project are listed, not overwritten. Rollback: `git revert` the upgrade commit.

## 1.0.0 (retroactive)

Template as of commit `7787eff` (2026-12-02), before versioning existed.
