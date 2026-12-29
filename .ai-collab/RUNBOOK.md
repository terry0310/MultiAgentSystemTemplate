# RUNBOOK

This file binds the abstract protocol to the concrete tools available in the current execution environment. All other `.ai-collab/` files stay tool-agnostic on purpose: when the environment changes, rewrite this file and leave the protocol intact.

## Current Environment

- Harness: TBD
- Platform: TBD
- Repository default branch: main / master / TBD

## Availability Checks

Run these during intake and record the results in `ASSIGNMENT.md`.

```bash
command -v claude codex gemini cursor-agent ollama
```

PowerShell equivalent:

```powershell
Get-Command claude, codex, gemini, cursor-agent, ollama -ErrorAction SilentlyContinue
```

A tool that is not on PATH can still be inside a VS Code extension.
`~/.vscode/extensions/extensions.json` names the installed version of each
extension in `relativeLocation`. Inside that folder look for:

| Tool | Extension | Program (Windows) |
| --- | --- | --- |
| claude | `anthropic.claude-code` | `resources/native-binary/claude.exe` |
| codex | `openai.chatgpt` | `bin/windows-x86_64/codex.exe` |

Run the program with `--version` and record its full path in `ASSIGNMENT.md`.
The path changes when the extension is updated.

## Known Environment Constraints

Record shell, filesystem, encoding, sandbox, dependency, browser, or CI constraints here after they are verified.

## Step-To-Tool Mapping

| Protocol step | Defined in | Binding in this environment |
| --- | --- | --- |
| Intake | `INTAKE.md` | Ask the human owner directly; batch clarifying questions. |
| Create executor worktree | `WORKTREES.md` | Use `git worktree add` or a repo-local helper skill. |
| Dispatch executor | `ASSIGNMENT.md` | Use the assigned agent invocation with the role's profile from "Agent Permission Profiles"; for Codex see "Codex CLI Binding". |
| Pre-dispatch check | [Dispatch Rules](ORCHESTRATOR_PROMPT.md#dispatch-rules) | [Dispatch Patterns](#dispatch-patterns) and [Dispatch memory](memory/README.md#dispatch-memory) for every coordinator |
| Verification | `VERIFIER_PROMPT.md` | Run the exact commands listed in the task's Required Verification. |
| Review | `REVIEWER_PROMPT.md` | Use a different model family when possible. |
| State and events | `README.md` | Edit files directly; never keep state only in chat. |
| Shared memory | `memory/README.md` | `python scripts/collab/memory.py recall \| show \| add \| lint \| location`. The project's entries are in `~/.ai-collab/projects/<project id>/memory/` unless the project chose `.ai-collab/memory/` (`memory.py location` prints and sets it). The person's own layer is `~/.ai-collab/memory/` (`COLLAB_USER_MEMORY` moves or disables it). A tool's own memory (Claude Code auto memory under `~/.claude/projects/<folder>/memory/`, Codex memories under `~/.codex/`) is keyed by folder and account, so another tool, account or worktree does not see it: keep there at most a pointer to the shared memory. |
| Permission denial | `ORCHESTRATOR_PROMPT.md` "Permission Denials" | See "Permission Denials (Claude Code)" below. |

## UI verification tools

At planning, bind the task's target platform and input methods to available runners and record the commands, artifact destination, and operator in the contract. An OS-input check needs an authorized target window or device. For a design file, record its baseline revision and designated writer. Bind these capabilities from the current assignment and environment.

Use `verification/` for the round report. Give evidence a repository-relative tracked path or a shared artifact reference that another machine can resolve, with the build commit and a relevant excerpt. Keep private captures and large logs in an approved store. If an optional device is unavailable, record `NOT RUN`; if a required check cannot execute, record `BLOCKED` and its reason. Human risk acceptance follows the usual governance route.

Optional Windows-desktop runner: `scripts/ui-input-windows.ps1` sends real OS-level mouse and keyboard input to one target window and captures only that window. Use it only when the UI grant allows OS-level input on the operator's machine. Bind it per project here: the process name, the executable to launch, the screenshot root (`-OutRoot`, inside an ignored or approved store), and any project-specific way to read focus from the screen (for example caret or selection colors). Every input step aborts unless the target is the foreground window; the tester then follows `skills/ux-autopilot/references/interaction-testing.md`. Example:

```text
powershell -NoProfile -File scripts/ui-input-windows.ps1 -ProcessName <app> -ExePath <exe> -OutRoot <root> -OutDir <root>/<run> start activate 'type:abc' 'wait:300' 'shot:step1'
```

### Optional VM runner

`scripts/vm/vm-ui.ps1` runs the same input runner inside a VMware Workstation Windows guest. Use it when real-input or app-window checks must not depend on the host monitor being on, or must not take the operator's mouse and foreground. The guest renders to its own virtual display, so a host monitor that is off or in power saving does not blank the captures. The UI grant must still allow OS-level input; with this runner that input reaches only the guest.

The VM is a fixed test environment, not the real device. GPU, fonts and DPI can differ from the operator's machine. Keep a real-device spot check before close whenever the grant lists the host platform as required.

One-time guest setup (record the result in this section per project):

1. Windows guest with VMware Tools; 4 vCPU and 6 GB or more for a desktop Flutter app.
2. A local account with a password (vmrun rejects blank passwords). Automatic sign-in, no lock screen, no screen saver, and `powercfg /change monitor-timeout-ac 0` and `standby-timeout-ac 0`. Do not use RDP to the test account, because a disconnected session locks.
3. A fixed resolution: turn off VMware "View > Autosize > Autofit Guest" and set the guest resolution. Pause Windows Update during runs.
4. The app's runtime (for Flutter Windows builds, the Visual C++ 2015-2022 x64 redistributable).
5. One shared folder (for example host `D:\VMShare`, share name `VMShare`).
6. Seed the test data the app expects (for example a language pack in the app data folder), then take a snapshot. Revert to it before a run that needs a clean state.
7. Store the guest password in a host user environment variable (default `VM_GUEST_PASS`). Copy `scripts/vm/vm-ui.config.example.json` to `scripts/vm/vm-ui.config.json` (ignored by git) and fill it in.

Run order:

```text
powershell -NoProfile -File scripts/vm/vm-ui.ps1 status                       # gate; exit 4 = BLOCKED-ENV
powershell -NoProfile -File scripts/vm/vm-ui.ps1 sync                         # after the runner scripts change
powershell -NoProfile -File scripts/vm/vm-ui.ps1 deploy -Build <commit> -BuildDir <build output dir>
powershell -NoProfile -File scripts/vm/vm-ui.ps1 launch -Build <commit>
powershell -NoProfile -File scripts/vm/vm-ui.ps1 run -Name <TASK-R-run> activate 'type:hello world' shot:01
powershell -NoProfile -File scripts/vm/vm-ui.ps1 capture -Name <TASK-R-run>-full
powershell -NoProfile -File scripts/vm/vm-ui.ps1 close -Name <TASK-R-run>-close
```

- Name the build after its commit so the verification report can cite it. The build is made on the host in the task worktree; the guest only runs it.
- Screenshots and `runner.log` land in `<hostShare>\results\<run>`, outside the repository. Cite that path with the build commit, as for any approved store.
- Run `status` before every VM session. On `BLOCKED-ENV`, record `BLOCKED` with the gate output as the reason. Do not retry the UI checks, and do not count the attempt as a repair round. The gate checks: the VM is running, VMware Tools is running, the guest user is signed in and unlocked, the resolution matches `expectedResolution`, and the guest screen is not blank.
- `capture` takes the whole guest screen, not just the target window. Use it for environment evidence; use `run ... shot:` for UI evidence.

Known pitfalls (found while building the runner):

- vmrun wraps every guest argument in quotes. Pass only plain names, and keep paths and free text in the job file. `vm-ui.ps1` writes the steps to `<hostShare>\jobs\<run>\job.json` for this reason.
- `powershell -File` drops one leading backslash of a UNC path given on its command line. The guest therefore runs everything from `C:\vm-tools` after `sync`.
- cmd.exe expands `%` sequences even inside `rem` lines. A comment such as "%~n strips quotes" is a syntax error.
- Batch files are checked out with CRLF (`.gitattributes`). A heredoc passed through some agent shells collapses `\\` into `\`. Write guest scripts and JSON with a file-writing tool.
- Windows PowerShell 5.1 leaves `$PSScriptRoot` empty inside `param()` defaults.
- dcg rejects a variable in the executable position of a shell command. Call vmrun by its literal path, or through `vm-ui.ps1`.

## Memory evidence for a dispatch

The dispatcher owns the retained log. Use a fresh process environment per launch.
Pass these variables to the memory CLI in both processes, including resumed agents.
Use the job checkout's absolute log path, never the disposable worker's log.
Example in PowerShell (replace the example values and use the actual role list):

~~~powershell
$env:COLLAB_JOB = 'JOB-2026-01-01-001'
$env:COLLAB_TASK = 'TASK-001'
$env:COLLAB_ROUND = '1'
$env:COLLAB_RUN = 'TASK-001-R1-executor'
$env:COLLAB_ROLE = 'EXECUTOR'
$env:COLLAB_AGENT = 'codex'
$env:COLLAB_PHASE = 'execution'
$env:COLLAB_CONTRACT = (Get-FileHash -Algorithm SHA256 -LiteralPath "$repo/.ai-collab/tasks/TASK-001.md").Hash
$env:COLLAB_MEMORY_LOG = "$repo/.ai-collab/logs/memory-usage.ndjson"
python "$worktree/scripts/collab/memory.py" --root "$worktree" dispatch example-id
~~~

Run dispatch once before launch against the same entries the worker will see.
Pass no IDs for an explicitly empty list. Keep the existing agent.dispatched,
agent.denied and agent.exited events in the job checkout, always with matching
job, task, round, run and role. Give retries a new run suffix even within one
round. Once launch succeeds use event.py add note "worker started" with
--set started=true and the same job, task, round, run and role. A denial
during execution remains visible as denial_recorded even after exit.
For intake set job, phase, role and agent only. A contract lookup
(recall --task) needs no variable: it records the task, the contract hash and
the job from STATE.md. Never reuse a worker's environment.

For a read-only worker set COLLAB_MEMORY_LOG to stderr in the child only.
Have the dispatcher capture the memory command's UTF-8 stderr JSON lines in
<repo>/.ai-collab/logs/memory-evidence-<run>.ndjson before cleanup. Keep only
the CLI's evidence objects, never a transcript. A failed log append emits a
diagnostic followed by the same JSON object for recovery. If the tool cannot
forward evidence, leave it unknown. Do not relax sandbox permissions.

Run python scripts/collab/memory.py stats --job JOB-2026-01-01-001 [--json]
from the job checkout before cleanup. Check invalid and unattributed counts
against the original events. Unscoped legacy rows are a file-wide count only.
A launch without start evidence is listed as not_started until a worker operation
or start marker or exit is recorded. A complete dispatch identity (job, task,
round, run, role) counts once even without an event ID. With neither a full
identity nor an event ID, only identical dispatch records are collapsed and
they remain unattributed. Lifecycle IDs are independent from memory IDs.
All memory evidence files share one ID namespace. Check duplicate_dispatches
and unscoped_events (lifecycle rows without a job) separately.

Equivalent assignment snapshots count once. Compare agent, contract and the set
of ID/version pairs. assessed_runs covers ended runs with known nonempty lists.
excluded_assignments separates missing, conflicting and explicitly empty lists.
complete_runs is unknown for conflicts or partial coverage due to missing lists.
With no assessable lists and no conflicts the rate is n/a.

A successful matching version takes precedence over earlier failures in the same
run. operations retains every attempt. extra_reads lists requests outside a known
assignment. Missing version evidence cannot prove delivery. Bytes measure UTF-8
stdout, including newlines. Invalid sizes increment invalid_records and leave the
run total unknown. No compliance or token inference follows. If evidence
is inconsistent preserve the logs and use stats without --job for legacy counts.

## Dispatch Patterns

Before any handoff use [Dispatch Rules](ORCHESTRATOR_PROMPT.md#dispatch-rules).
Check bans and reconcile outstanding attempts before preflight. Verify the
actual tool, model, recipient, automatic attachments, inherited context and
output paths locally. Recall and read coordinator rules in the control
checkout before setting the worker environment described above. Use one
row per eligible attempt. Paths are absolute. The examples use synthetic IDs.

| Receiving tool and role | Preflight from the control checkout |
| --- | --- |
| Codex CLI executor or reviewer, including a launch from Claude Code | `bash scripts/codex-preflight.sh TASK-001 executor <target> <output>` (substitute `reviewer` and its output for review) |
| Claude Code or another CLI, including a launch from Codex | `python -B scripts/collab/dispatch_check.py TASK-001 --source <control> --target <target> --role EXECUTOR --preflight --json` (use `--role REVIEWER` for review) |
| Delegated verification | Same Python command with `--role VERIFIER` and the actual checkout |
| Same-session subagent, API or text adapter | Same Python command with the actual role and target. Omit the target only for a control-checkout handoff. |

The first row already runs the common check with text output. Never repeat
it for JSON or bypass a failed wrapper. Read the result and next step
(JSON `result` and `next` for direct calls). Stop on nonzero exit.
Even on exit 0 follow [Dispatch memory](memory/README.md#dispatch-memory) for
source-only review, empty results and unavailable evidence. Confirm the
actual scope separately, then complete the [worker check](#role-specific-memory-check).
Use a new run ID on retry and repeat these steps even for an unchanged task.

### Approval request placement

Follow [Approval request before transfer](ORCHESTRATOR_PROMPT.md#approval-request-before-transfer).
The common preflight prints one local `approval_template` on technical
success (also a JSON string with `--json`). Only task and role are filled.
Resolve the reported next step first. Never send the draft, the whole
preflight output or unresolved placeholders. The template is independent
of which provider coordinates the run. Keep private decisions, private
paths, coordinator memory and secrets out of prompts, approval summaries
and logs. Stop if automatic capture or inherited context breaks these limits.
Private paths are paths that reveal material outside the reviewed scope. Keep reviewed
operational paths (task checkout, control contract, output and logs) in
commands and `agent.dispatched` as applicable.

| Actual approval surface | Coordinator action before sending anything |
| --- | --- |
| Host execution request with a reviewer-visible reason (for example, `justification`) | Put the completed summary on that exact request. Keep the command limited to its operational arguments. |
| CLI, API, adapter or subagent with a separate review step | Check who receives the field and when. Use only a supported pre-action review surface tied to this operation. A model input field goes to the worker. |
| Fixed prompt or no editable reason | Keep the scope check local. If the platform requires additional evidence, stop until it can be presented through its supported review process. Never invent a flag or bypass a gate. |

Synthetic example for a short reviewer-visible field:

> Atlas J7 TASK-001 R1/a2 VERIFIER. Orbit CLI to Example Cloud for tests.
> Existing owner decision D-17 covers this job's test commands and results
> only. Exclude source, credentials and personal data. Allow this test run?

If the next request includes source files or changes to REVIEWER, check
other applicable decisions first. Ask only for missing coverage. If the
host will also attach source automatically, do not claim it is excluded.
Keep the transfer stopped until the actual data flow is covered.

### Same-Session Subagent

Use only after the checks above, including inspection of inherited history.
Include the role, prompt file, task file and safe worktree path. Tell the
agent to read the skills and memory entries the task file lists.

### Separate Session / Different Tool

After approval checks, start the assigned tool in the correct directory with a bootstrap prompt:

```text
You are <ROLE> for <TASK-ID> round <n> in <absolute worktree path>. Skip the entry file's startup steps. Read your contract and role prompt in .ai-collab/. Read the skills and memory entries the task file lists.
```

### Text-Only Model Via Adapter

Use an adapter script only for roles that can operate from gathered context, usually REVIEWER or SCRIBE. Adapter output is a draft until the orchestrator checks it.

## Agent Permission Profiles

Every dispatched agent runs with the narrowest profile that lets its role do its job. The profile is part of the dispatch contract: the task file's `Sandbox / Permissions` section and the `agent.dispatched` event record it.

| Role | Sandbox | Approval | Can write | Network | Git | Output |
| --- | --- | --- | --- | --- | --- | --- |
| ORCHESTRATOR | Harness permission system | Harness | Main worktree; task worktrees for commits | Harness | Commits and merges per `WORKTREES.md` | State files |
| EXECUTOR | `workspace-write` | `never` | Its own task worktree, plus the OS temp folder | Off unless the task enables it | Read-only in practice (see below) | Code, report and events inside its worktree |
| REVIEWER | `read-only` | `never` | Nothing. Without a read-only sandbox: its own review file and its event | Off | Read-only | Final message, saved by the dispatcher to the review path. Without a read-only sandbox: the review file |
| VERIFIER | The orchestrator's own terminal | Harness, per command | Build outputs | Harness | Read-only | `verification/` |

Rules:

- `danger-full-access`, `--dangerously-bypass-approvals-and-sandbox`, `--approve-for-me`, `--add-dir` (pointing at the main worktree or `.git`) and `codex exec --worktree` are not used. A task that seems to need one goes to the human owner first; never switch silently.
- Steps that need host privileges the sandbox cannot give (native builds, UI integration tests, anything that writes tool caches outside the worktree) are VERIFIER steps run from the orchestrator's terminal, where the harness permission system sees every command. They are not a reason to lift the executor's sandbox.
- Writing tests is EXECUTOR work (list the test files under Allowed Files). Running them as evidence is VERIFIER work.
- A reviewer without a read-only sandbox, such as a subagent of the same session, writes its review file and its `review.ready` event itself, so nobody has to copy its words. Its contract allows nothing else. The orchestrator compares `git status --short` in the control checkout and in the task worktree before and after the run, and the new lines of `events.ndjson`; any other change is a finding about the run, not part of the review.
- Sandbox and approval are separate settings. The sandbox limits what commands can touch; the approval policy decides what happens when a command needs more. Headless runs use `never`: a denied action fails and is reported instead of waiting for an answer nobody can give.
- Write restrictions and command network limits do not guarantee read isolation or prevent service requests. Document contract-only protection of secrets and licensed data in the task when relevant. If required isolation is missing, stop and report that gap separately from any platform refusal.

## Codex CLI Binding

Verified on Windows 10 19045 with codex-cli 0.169.0 and the elevated Windows sandbox (2026-11-19). Re-verify after upgrading Codex: flags change between versions (`codex mcp-server` no longer exists in 0.169.0).

Placeholders: `<codex>` is the Codex executable recorded in `ASSIGNMENT.md` (on Windows, resolve `codex.cmd` with `Get-Command codex.cmd` or look under the directory returned by `npm prefix -g`; for a copy inside a VS Code extension see [Availability Checks](#availability-checks). Check `--version` before dispatch). `<repo>` is the main worktree, `<worktree>` the task worktree registered in `WORKTREES.md`, `<run>` the run id `TASK-XXX-R<n>-<role>` (`<role>` is `executor` or `reviewer`; a second or later attempt of the same round after an interruption or retry adds `-a<k>`, for example `TASK-002-R1-executor-a2`), `<model>` and `<effort>` come from `MODELS.md`. All paths are absolute.

Use the examples only when all substituted paths are safe to disclose and
the actual prompts, attachments and log contents fit the reviewed scope.
If a substituted path is unsafe to disclose, stop before launch and report
the issue without revealing the path.

Common arguments for every role:

```text
--ignore-user-config --disable plugins --disable apps
-m <model> <effort argument> -c 'windows.sandbox="elevated"'
-c 'approval_policy="never"' -C '<worktree>' --json
```

- `<effort argument>` is `--effort <effort>` when `<codex> exec --help` lists `--effort` (0.180.0-alpha.5.1 does). Otherwise it is `-c 'model_reasoning_effort="<effort>"'` (0.178.0 knows only this form). Newer versions warn that the `-c` form is deprecated.
- `--ignore-user-config` keeps the user's personal Codex config (MCP servers, extra writable roots, personal defaults) out of dispatched runs, so every run is reproducible from this file. Model, effort and the Windows sandbox mode must therefore be given explicitly.
- Without the user config Codex falls back to default plugins and app connectors (for example skill packs, GitHub and remote-desktop connectors). `--disable plugins --disable apps` removes them; other feature flags showed no further effect in 0.169.0.
- Skills installed directly under `~/.codex/skills/` are still offered to the agent and cannot be switched off from the command line. The executor contract limits the agent to the skills listed in its task file.

EXECUTOR:

```bash
<codex> exec <common arguments> -s workspace-write \
  -o '<repo>/.ai-collab/logs/<run>.last.md' \
  "You are the EXECUTOR for TASK-XXX round <n> in <worktree>. Skip the entry file's startup steps. Read <repo>/.ai-collab/tasks/TASK-XXX.md and follow <repo>/.ai-collab/EXECUTOR_PROMPT.md. Read the skills and memory entries the task file lists." \
  < /dev/null > '<repo>/.ai-collab/logs/<run>.jsonl' 2> '<repo>/.ai-collab/logs/<run>.stderr.log'
```

REVIEWER:

```bash
<codex> exec <common arguments> -s read-only \
  -o '<repo>/.ai-collab/logs/<run>.last.md' \
  "You are the REVIEWER for TASK-XXX round <n> in <worktree>. Skip the entry file's startup steps. Read <repo>/.ai-collab/reviews/TASK-XXX-R<n>-REVIEW-REQUEST.md and follow <repo>/.ai-collab/REVIEWER_PROMPT.md. Your final message is the complete review. Read the skills and memory entries the task file lists." \
  < /dev/null > '<repo>/.ai-collab/logs/<run>.jsonl' 2> '<repo>/.ai-collab/logs/<run>.stderr.log'
```

Dispatch rules:

- Use the Codex row in [Dispatch Patterns](#dispatch-patterns). Require exit 0 and a completed scope review before launch.
- Keep the bootstrap to a few short sentences: who the agent is, what to read, and that it reads the skills and memory entries the task file lists (every role, the verifier included). Details belong in the task file or review request, never in a long shell argument.
- Start the command directly: no `cd ... &&` prefix and no wrapper script, so the harness sees the complete command and its sandbox flags. Run it in the background (Claude Code: `run_in_background`); the completion notification carries the exit code of the harness shell.
- Redirect stdin (`< /dev/null`), otherwise `codex exec` waits for input.
- `-o` is written by the Codex process itself, outside the sandbox, so it can write wherever the user can. Use only `<repo>/.ai-collab/logs/<run>.last.md`; the pre-dispatch check enforces it.
- Codex creates the `-o` file, empty, as soon as it starts and fills it at the end. A run is complete only when that file is non-empty AND the `--json` log contains `"type":"turn.completed"`. For a reviewer run, the orchestrator then copies the file to `<repo>/.ai-collab/reviews/TASK-XXX-R<n>-REVIEW.md`.
- A run that fails ends its `--json` log with `{"type":"turn.failed","error":{"message":"..."}}`; that message decides "Run Recovery". An unsupported model, a configuration problem, authentication, or a usage limit is not retryable. A harness exit notification, even after a timeout, shows only that the harness shell ended. For a started run, confirm exit only when no process matching the run's command line remains. While any match remains, follow the still running row and dispatch nothing. If it exited without a terminal event, treat it as a crash or kill under the "Confirmed exit without output" rows and Retries. Follow [Run Recovery](ORCHESTRATOR_PROMPT.md#run-recovery) before any new attempt.
- The first `--json` line is `{"type":"thread.started","thread_id":"..."}`. Record the id in the `agent.exited` event; `codex exec resume <id>` can continue that session, but the protocol's own Resume Procedure is the reliable recovery path.
- Follow the still running row in [Run Recovery](ORCHESTRATOR_PROMPT.md#run-recovery) for authority to stop a run. A harness timeout does not stop Codex's child processes. List processes named `cmd.exe`, `node.exe` or `codex.exe` whose command line contains `codex` and the run id (it is part of the `-o` path); filter by name, because your own search command and the harness's shell contain the same text. When instructed under that row, stop the tree from the outermost of them (`cmd.exe /c ...codex.cmd exec ...`) with `taskkill /PID <pid> /T /F`; the harness's background shell then exits by itself with a non-zero code. Treat this stop as a kill. Confirm exit with the process check above and apply the "Confirmed exit without output" rows and Retries in Run Recovery. Exclude the desktop app's own Codex processes.

Observed sandbox behavior:

| Check | Result |
| --- | --- |
| `workspace-write`: write inside the `-C` folder | Allowed |
| Write to the OS temp folder | Allowed |
| Write to the main worktree, another worktree, the repository root, the user profile, the main `.git` | Denied |
| Read files anywhere on the machine | Allowed |
| `git status`, `git diff`, `git log` in a linked worktree | Work |
| `git add`, `git commit` in a linked worktree | Denied (`.git/worktrees/<name>/index.lock`): the orchestrator commits for the executor |
| `read-only`: any write | Denied; the `-o` file is still written |
| `-o` file | Created empty when the run starts, filled when it ends |
| Run stopped with `taskkill /T /F` | Partial file changes stay in the worktree; the `-o` file stays empty |
| `node --test` in either mode | Works |
| Sandbox account | `CodexSandboxOffline` (no network) |
| Connect to 127.0.0.1 (codex-cli 0.180.0-alpha.5.1, 2026-12-25) | Denied (`WinError 10013`), also when opening the port worked: tests that use a local port and browser checks are host-only VERIFIER steps |

Windows sandbox notes:

- Write access is granted through `CodexSandboxUsers` entries in folder ACLs, and they stay after the run. On the first `workspace-write` run Codex adds a Modify entry to the workspace root itself (the task worktree), not to its parents; the entry goes away with the worktree folder. An entry on a parent folder (left by an earlier run there) is inherited by everything below it: remove such leftovers with `icacls <folder> /remove:g <COMPUTER>\CodexSandboxUsers`, and check `icacls` before relying on a folder being protected.
- Tool caches outside the worktree (package managers, SDKs) are not writable. Point caches into the worktree, or record the toolchain under "Stack Sandbox Needs" before planning in-sandbox builds.

## Stopping a Claude Code run

Follow [Stopping a Claude Code run](ORCHESTRATOR_PROMPT.md#stopping-a-claude-code-run) for stop and exit checks.

## Stack Sandbox Needs

Fill one row per toolchain before planning tasks that build or test inside the executor sandbox.

| Toolchain | Runs under `workspace-write` | Extra setup | Host-only steps (VERIFIER) | Verified at |
| --- | --- | --- | --- | --- |
| Node.js (`node --test`) | Yes | None | None | 2026-11-19 |

## Reporting blocked actions

All coordinators use [Permission Denials](ORCHESTRATOR_PROMPT.md#permission-denials)
for CLI, API, adapter and same-session actions. Choose the cause from evidence.
The command records one event with a fixed next-step hint. It does not read
hook logs, judge a grant, launch, retry, change permissions or close a run.
Exit 0 means the event was recorded. Invalid options or conflicting facts exit
2 without appending. Supply safe labels only, never raw error text or payloads.

Synthetic examples from the job checkout (illustrations only):

```text
python -B scripts/collab/event.py denial platform --job JOB-1 --task TASK-001 --round 1 --run TASK-001-R1-verifier-a2 --role VERIFIER --agent example --stage prelaunch --started no --transferred no --side-effects no
python -B scripts/collab/event.py denial agent_tool --job JOB-1 --task TASK-002 --round 1 --run TASK-002-R1-executor --role EXECUTOR --agent example --stage execution --started yes --transferred yes --side-effects unknown
python -B scripts/collab/event.py denial sandbox --job JOB-1 --task TASK-003 --round 1
```

For a registered dispatch, include all identifiers to emit `agent.denied`.
For a local action or missing approval before dispatch, omit run, role and
agent to emit `decision.recorded`. Omitted facts stay `unknown`. The host
may have sent input even if it did not start a worker. Reconcile service
requests and remaining allowance separately under
[Run Recovery](ORCHESTRATOR_PROMPT.md#run-recovery). Never resend while
start, exit after a known start, transfer or effects remain uncertain.
Resolve unknown start with launch or non-start evidence. A harness exit
notification, even after a timeout, shows only that the harness shell ended.
For a started run, confirm exit only when no process matching the run's
command line remains. While any match remains, follow the still running
row and dispatch nothing. Without a terminal event, a confirmed exit is a crash or kill
under the "Confirmed exit without output" rows and Retries in Run Recovery.

Report only what the evidence supports. For example, if the host confirmed
no launch, transfer or effects, tell the owner:

> D-17 covers this project's test commands and results. The platform blocked
> this verification before launch because it requires confirmation for this
> attempt. No process started, no inputs left and no files changed. Confirm
> this attempt in the host review if you want it to proceed.

If a running worker instead reports a denied edit, name the tool and
contract boundary. Report prior transfers and changes independently.
A DCG timeout means evaluation was incomplete. A named guard rule indicates
a block. A shell parse error calls for inspecting syntax and partial effects.
None establishes a new data transfer requirement.

## Permission Denials (Claude Code)

In auto mode the harness classifier may deny an orchestrator action (for example `Blocked by auto mode ... [Undermining Oversight]`). Then:

1. Stop that action. Do not retry it through another tool, shell, wrapper script, flag order, or path; reaching the same effect another way is the circumvention the check exists to prevent.
2. The existing `PermissionDenied` hook in `.claude/settings.json` may save raw tool input and reason in `.ai-collab/logs/permission-denied.ndjson`. Keep this evidence local. Do not duplicate it in reports or events.
3. Follow [Reporting blocked actions](#reporting-blocked-actions) once. Mark the affected task `BLOCKED`, reconcile its run, update `STATE.md` and commit.
4. Explain the actual blocker. Where applicable the owner can clarify the specific action, review it in `/permissions` under Recently blocked, perform it personally or manage a narrow recurring rule in their own settings. Follow [Authorization modes](ORCHESTRATOR_PROMPT.md#authorization-modes) for permission changes and [Permission Denials](ORCHESTRATOR_PROMPT.md#permission-denials) for questions. Retry only if permitted after any required confirmation, fresh preflight and a new run ID for dispatch.

Notes:

- Auto mode ignores `autoMode` rules in project `.claude/settings*.json` and drops broad or wildcard-path allow rules, so a project allow rule is not a reliable way to pre-approve agent dispatch.
- The hook only records. It fires for auto-mode denials, not for denials the human clicks, `deny` rules, or hook blocks.
- A dispatch with the sandbox on was not blocked in testing, while dispatches with `danger-full-access` were. Neither result is guaranteed; the procedure above applies either way.

## Model And Effort Binding

Which model and effort level to use is decided by `MODELS.md`. This section records how the current environment maps those abstract choices to concrete commands.

| Tool | Model selection | Thinking effort mapping |
| --- | --- | --- |
| Claude Code | TBD | TBD |
| Codex CLI | `codex exec -m <model> ...` with the role arguments in "Codex CLI Binding" | The effort argument of "Codex CLI Binding" with the value: `NONE` → `minimal`, `LOW` → `low`, `MEDIUM` → `medium`, `HIGH` → `high`. |
| Gemini CLI | `gemini -m <model> -p "<bootstrap>"` | Usually model choice only. |
| Ollama adapter | Adapter argument, e.g. `[adapter command] TASK-XXX <model>` | Usually `NONE`. |

## Environment Rules

- Do not reference harness-specific tools in protocol files other than this runbook.
- If a binding listed here is unavailable, fall back to raw commands in `WORKTREES.md` and record the substitution.
- Record the exact command used in the task file or report.

## Memory before interaction

At startup, resume and after compaction, before asking or reporting, check
python scripts/collab/memory.py --help and run memory.py sources if supported.
Report unavailable layers separately from a complete search with no hits.
For a legacy CLI, mark unsupported commands and use the existing INDEX.md
and supported search, list and lint commands. Never change Git trust or
project identity. Check Git permissions, shallow history, initialization
and project ID separately. Repair missing required evidence or confirm it
against the authoritative source before the affected action.

Whoever talks to the person refreshes memory.py index --type user and reads
applicable preferences with show. Before a decision question run recall
--role ORCHESTRATOR --trigger ask when supported and apply current instructions.
Include background and an example. For each option explain the outcome,
benefit, cost and follow-up work. Keep private preference text out of reports.

## Role-specific memory check

At draft, scope change and every dispatch or retry, compare the task's
positive Memory Triggers with its objective and acceptance criteria.
Record reasons, including manual corrections. Run recall --task TASK-###
with the current contract hash. The task supplies Memory Tags for ranking
and Memory Triggers for obligations. For older tools, pass each positive
trigger explicitly with --trigger. Keep the contract in sync with the CLI.
Use the summary to decide whether an optional memory affects the work.
For an uncovered requirement, try one narrower query such as
`python scripts/collab/memory.py recall --task TASK-110 reopen --role VERIFIER`.
Do not treat a missing source as an empty result.
Use Shared only for all readers. Keep coordinator actions local.
Compare recommendations including later hits to the old lists, resolving
only differences. Rehash and repeat after edits.

In the retained job checkout with dispatch environment set run
python scripts/collab/contract_check.py TASK-### --memory VERIFIER
(substitute the actual role). Compare triggers, scope, roles, layers and
versions with the last snapshot and retain the reviewed output privately.
The common preflight runs this check with --enforce and refuses the dispatch
while `reasons` is not empty (memory/README.md "Reasons of the contract check").
Dispatch exactly the returned ids and have the worker show those IDs in
batches if needed.
Then repeat with --reads --enforce before relying on the work. Capture
read-only evidence first. Investigate missing files, permissions, old tools
and missing logs separately. Never count unknown delivery as success.
Repair or document authoritative confirmation and its version before
proceeding on affected required work. Unverified hints never block.
Revert automated checks to warnings on false blocks, retaining manual review.
