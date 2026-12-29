# Multi-Agent Collaboration Protocol

**English** | [繁體中文](README.zh-TW.md)

![framework](https://img.shields.io/badge/framework-1.5.1-blue)
![python](https://img.shields.io/badge/python-3.8%2B%20stdlib-informational)
![agents](https://img.shields.io/badge/agents-Claude%20Code%20%7C%20Codex%20%7C%20Gemini%20CLI%20%7C%20Ollama-lightgrey)

A file-based protocol that lets multiple AI agents — Claude Code, Codex CLI,
Gemini CLI, Cursor, local models via Ollama, or any mix — collaborate on one
codebase with clear authority boundaries, durable memory, and verifiable
results. The protocol also measures its own development process and improves
itself from that evidence, behind an acceptance gate it cannot change.

No server, no SDK, no database, no model API. The protocol is Markdown
contracts, git worktrees, an append-only event log, and a set of
standard-library Python scripts. If an agent can read files, write files, and
run commands in a directory, it can participate.

## What's Inside

| Area | What it gives you |
| --- | --- |
| **Role protocol** | Orchestrator, executor, reviewer, verifier and scribe with separated powers; every task is a written contract run in its own git worktree. |
| **Crash-safe state** | `STATE.md`, `CONTEXT.md` and `events.ndjson` committed at every phase transition; any session can resume with at most one step lost. |
| **Task lanes** | QUICK, Standard, UI and HIGH_RISK lanes with pre-dispatch checks ([`WORKFLOW_ROUTING.md`](.ai-collab/WORKFLOW_ROUTING.md)), plus a scope pre-check of every contract (`contract_check.py`). |
| **Context guard** | A hook for Claude Code, Codex and Gemini CLI that reminds a long orchestrator session to save its progress and to tell you that a new session is possible, with limits each project can set ([`context-limits.json`](.ai-collab/context-limits.json)). |
| **Self-improvement loop** | Metrics, detectors, proposals, frozen-spec experiments, an acceptance gate and human-approved releases ([`improve/`](.ai-collab/improve/README.md)). |
| **UI workflow** | Opt-in delegation for design and interaction work: a `UD-####` decision ledger, per-defect repair counts, checkpoints, and an optional VMware guest runner. |
| **Shared skills & memory** | Tool-neutral skills in [`.ai-collab/skills/`](.ai-collab/skills/README.md) and one memory for every agent tool: the person's preferences, project facts and lessons, one Markdown file per entry, found with `memory.py recall` ([`memory/`](.ai-collab/memory/README.md)). |
| **Versioned framework** | `FRAMEWORK.json` + per-file hashes, a one-command set-up/upgrade script, and CI that guards protected files and re-verifies every release. |

## Why

A single AI agent asked to "keep working" on a large task drifts: it defines
its own "done", reviews its own work, forgets decisions after a context reset,
and expands scope. This protocol splits the work into roles with separated
powers:

| Role | Does | Must not |
| --- | --- | --- |
| **Human Owner** | Sets direction, accepts final behavior and risk, approves framework releases | — |
| **Orchestrator** | Clarifies the request, splits narrow tasks, arbitrates review findings, controls scope | Skip verification, close without evidence |
| **Executor** | Implements one task in an isolated git worktree | Define "done", merge, expand scope |
| **Reviewer** | Finds real bugs with evidence and severity | Decide what gets fixed, command the executor |
| **Verifier** | Runs tests/build/smoke; only observed results count | Mark unexecuted checks as PASS |
| **Scribe** | Keeps state, decisions, and handoff notes durable | Change decisions |
| **Improver** | Analyses drafted improvement proposals and builds candidates | Change the gate, budgets or safety rules, release its own work |

Reviewers can doubt but not rule. Executors can fix but not close.
The orchestrator decides but must verify. The human owner accepts the result.

Every round has the same shape:
**goal → constraints → diff → tests → review → arbitration → close.**

## How It Survives Interruptions

All coordination lives in files under [`.ai-collab/`](.ai-collab/), committed
to git at every phase transition. Chat context is treated as disposable:

- `STATE.md` holds the current phase and the next expected action;
  `CONTEXT.md` is a compressed digest of the job, read instead of the archive.
- `events.ndjson` is an append-only machine-readable event stream, written
  with `scripts/collab/event.py` (which validates types and marks its lines).
- Every new session starts with a recovery procedure: read state, replay
  recent events, reconcile against `git status` / `git worktree list` —
  when files and repository disagree, the repository wins.
- Agents follow tiered reading rules, so a resumed session loads only the
  files the current step needs.

A session can die at any moment and the next one resumes with at most one
step lost. The context guard (`scripts/collab/context_guard.py`) reads the
session's own transcript and reminds the orchestrator, again and again while the
session grows, to save its progress before the model's window is full. Whether
to start a new session stays your decision.

## Quick Start

Requirements: git, Python 3.8+ (standard library only), bash (Git for Windows
works on Windows), and at least one agentic CLI.

1. **Set your repository up** from a checkout of this template:

   ```bash
   cd your-project
   python <template>/scripts/collab/init.py
   ```

   It checks the environment (git, Python, bash, which agent CLIs are on
   PATH), shows one line per step, asks once, then makes the changes; commit
   the result. What you already have is kept: your entry files (`CLAUDE.md`,
   `AGENTS.md`, `GEMINI.md`) get the protocol added after their text, and your
   agent tools' settings files get the framework's hooks added. Files outside
   the repository are touched only when you say yes to a question of their
   own. Running it again changes only what is still missing; `--yes` skips the
   question for scripts. The same command upgrades a project to a newer
   framework version.

   If you create the repository with GitHub's "Use this template", remove
   `framework/` afterwards: it is this template's own history, and the
   improvement scripts stop until it is gone (or `COLLAB_IMPROVE_DIR` is set).
2. **Open your preferred agentic CLI** at the repo root and state your
   request. The entry file routes the agent into the protocol:
   intake → confirmed job → narrow tasks → isolated worktrees → verify →
   review → arbitrate → close.
3. **Assign agents to roles** with one sentence ("use codex as executor,
   ollama as reviewer") or a preset name — `solo`, `standard`, or `offline`.
   Say nothing and you get `solo`. Models and thinking effort per role come
   from [`MODELS.md`](.ai-collab/MODELS.md). See
   [`AGENT_REGISTRY.md`](.ai-collab/AGENT_REGISTRY.md).

For design and interaction tasks, authorize the
[UI workflow](.ai-collab/UI-POLICY.md) at intake. It uses the existing roles
and worktrees, a shared [UI decision ledger](.ai-collab/UI-DECISIONS.md) with
`UD-####` IDs, repair counts for individual defects, and a checkpoint every
few rounds instead of a round limit. UI checks can run inside a VMware
Workstation Windows guest (`scripts/vm/vm-ui.ps1`), so they work with the host
screen off and never move the operator's mouse.

## Bridging Different Agents

| Tier | What | How it joins |
| --- | --- | --- |
| 1 | Agentic CLIs (Claude Code, Codex, Gemini CLI, Cursor, aider/opencode/goose + Ollama) | Started in the right worktree with a one-line bootstrap prompt; the entry file does the rest. Headless dispatch: `claude -p` / `codex exec` / `gemini -p`, each role with its own sandbox profile ([`RUNBOOK.md`](.ai-collab/RUNBOOK.md)). |
| 2 | Text-only models (raw Ollama, chat UIs) | An adapter script gathers inputs, calls the model once, writes the contract file. Example: `scripts/ollama-review.sh TASK-001 qwen2.5-coder`. Fits REVIEWER/SCRIBE. |
| 3 | Deterministic tools (terminal, CI, pytest) | Serve as VERIFIER; command output is the whole contract. |

Which agents exist on a machine is detected at job intake
(`command -v claude codex gemini ollama`), never hardcoded in the repo.

## Self-Improvement

The protocol measures its own development process and improves itself from
that evidence:

1. **Observe** — `metrics.py collect` snapshots events, git history, executor
   runs, and tokens/time attributed to job, task, stage and model.
2. **Detect** — `detect.py` compares the snapshot with thresholds and drafts
   an improvement proposal (`IP-####`).
3. **Experiment** — the improver freezes a spec, builds a candidate on its own
   branch, and a bench measures baseline and candidate.
4. **Judge** — `evaluate.py` applies rules in `gate.json`, which the improver
   cannot change: Accepted, Conditional, Rejected, Deferred or Inconclusive.
5. **Release** — only a human-owner decision releases a proposal; CI
   re-verifies every release on each push to `main`.

Proposals so far: IP-0001, IP-0002, IP-0004 and IP-0006 released;
IP-0005 and IP-0007 conditional (waiting for production evidence); IP-0003
proposed; IP-0008 deferred. See
[`.ai-collab/improve/README.md`](.ai-collab/improve/README.md),
[`framework/CHANGELOG.md`](framework/CHANGELOG.md), and for the analysis that
motivated the loop, [`framework/ANALYSIS.md`](framework/ANALYSIS.md).

## Tooling

All scripts are in `scripts/collab/` (Python 3.8+, standard library):

| Script | Purpose |
| --- | --- |
| `init.py` | Set up or upgrade a project from the template. |
| `fwversion.py` | Framework version, manifest hashes, drift check, upgrade plan. |
| `context_guard.py` | Context-size hook for Claude Code, Codex and Gemini CLI; `--check` shows the size of the current session and whether the hook runs in it. |
| `event.py` | Append and check events in `events.ndjson`. |
| `contract_check.py` | Scope pre-check: files that name a contract's allowed files but are not allowed. |
| `merge_check.py` | Before a merge: job state, other tasks' files or other jobs' events on a task branch. After it: whether the tested checkout contains every task. |
| `memory.py` | Shared memory: recall, add, update and check entries of the person's layer and the project's; search framework lessons (`LESSONS.md`) and decision ledgers. |
| `summarize.py` | Run a noisy command, keep the full log in a file, print only a faithful summary. |
| `metrics.py`, `attribution.py`, `detect.py` | Observe the process and draft proposals. |
| `improve.py`, `evaluate.py`, `release_evidence.py` | Run the loop, judge experiments, verify releases. |
| `ignored_diff.py` | List git-ignored local data a new worktree would miss. |

CI ([`.github/workflows/collab-checks.yml`](.github/workflows/collab-checks.yml))
runs the unit tests, a protected-path guard and release verification on every
pull request and push to `main`.

## Layout

```
CLAUDE.md / AGENTS.md / GEMINI.md   entry files (route any agent in)
.claude/ .codex/ .gemini/            hook settings (context guard) per agent tool
.ai-collab/
  README.md          full workflow reference
  ONBOARDING.md      first-contact briefing
  INTAKE.md          raw request -> confirmed job
  ROLES.md           role powers and limits
  *_PROMPT.md        dispatchable role contracts
  AGENT_REGISTRY.md  agent types, tiers, presets
  MODELS.md          model and thinking effort per role
  ASSIGNMENT.md      per-job role assignment + availability
  RUNBOOK.md         environment-specific tool bindings (the only tool-aware file)
  WORKTREES.md       worktree/branch policy and commands
  WORKFLOW_ROUTING.md task lanes and pre-dispatch checks
  UI-POLICY.md UI-DECISIONS.md   opt-in UI workflow and its decision ledger
  STATE.md CONTEXT.md BOARD.md DECISIONS.md events.ndjson   live state
  memory/            shared memory rules (a project's entries live outside the repository unless it chooses the repository)
  context-limits.json  context guard limits per agent tool (project-owned)
  FRAMEWORK.json     framework version (+ framework-manifest.json hashes)
  improve/           self-improvement loop: config, gate, budgets, templates
  skills/            tool-neutral custom skills
  templates/         job/task/report/review/verify/handoff templates
scripts/             tier-2 adapters (e.g. ollama-review.sh), preflight, lint
  collab/            deterministic tools (see Tooling), benches and tests
  vm/                VMware guest runner for UI checks (screen-off, no host mouse)
framework/           the template's own history (not copied into projects):
  CHANGELOG.md, ANALYSIS.md, DESIGN.md, EXPERIMENTS.md,
  improvements/ (proposals, experiments, evidence), zh-TW/ (translations)
```

## Documentation

- Complete workflow: [`.ai-collab/README.md`](.ai-collab/README.md)
- Release notes: [`framework/CHANGELOG.md`](framework/CHANGELOG.md)
- Design and experiments: [`framework/DESIGN.md`](framework/DESIGN.md),
  [`framework/EXPERIMENTS.md`](framework/EXPERIMENTS.md)
- Traditional Chinese: [`README.zh-TW.md`](README.zh-TW.md) and the
  translations in [`framework/zh-TW/`](framework/zh-TW/) (the English files
  are authoritative).

## License

[MIT](LICENSE). The vendored skills in
[`.ai-collab/skills/interaction-design/`](.ai-collab/skills/interaction-design/)
and [`.ai-collab/skills/design-critique/`](.ai-collab/skills/design-critique/)
keep their own upstream MIT licenses.
