# Shared memory across agents (framework 1.3.0)

Why the shared memory exists and why it is built this way. The rules an agent follows are in `.ai-collab/memory/README.md`; what changed is in `framework/CHANGELOG.md`. Requested by the HUMAN_OWNER on 2026-12-15 as a framework feature (not drafted by a detector; no proposal, spec or verdict).

## Why

Knowledge gathered while developing with one agent (preferences of the person, project facts, mistakes and their fixes, environment traps) lived in that agent's own memory, keyed by tool, account and folder. Another agent tool or another account did not see it, and asked or explored again; a tool that shares its own memory between the worktrees of one repository still shares it with no other tool.

## What existed and what was missing

| Kind of knowledge | Already had a single source | Gap |
| --- | --- | --- |
| Decisions | `DECISIONS.md`, `UI-DECISIONS.md` | too large to open; no search |
| Job state, handoff | `STATE.md`, `CONTEXT.md`, task files | none |
| Tool bindings | `RUNBOOK.md` | none |
| Lessons | `MEMORY.md` (M-###), `improve/LESSONS.md` (F-###) | one file with a shared counter that collides across worktrees; no place for preferences, project facts, environment notes |
| The person's preferences | one tool's own memory and global config | no shared store |
| Entry instructions | `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, already drifted | nothing checked that they stay equal |

## Design and the reason for each choice

| Choice | Reason |
| --- | --- |
| Decisions and job state are not copied into memory; `memory.py decisions` searches the ledgers | one source per kind of knowledge |
| One Markdown file per entry, ids made of words, no counter, no index stored in a repository | two worktrees or two agents can add entries at once without colliding |
| The person's cross-project layer is `~/.ai-collab/memory/`, outside every repository | it holds for every project and belongs to no repository |
| A project's entries are outside the repository by default (`~/.ai-collab/projects/<project id>/memory/`); `memory.py location repo` keeps them in `.ai-collab/memory/` | the template is open to others: a folder of entries in a public repository publishes what an agent noted, including the person's words and paths |
| The project id is the name of the main checkout's folder plus the first commit of the repository (8 characters), such as `my-app-1a2b3c4d` | the commit is shared by every worktree and clone with nothing to set up, and differs in a project copied from the template (a committed id would be inherited); the name alone would mix two projects whose folders have the same name and lose the entries when a folder is renamed, so it is only there for the person who reads the folders |
| A user-layer entry may not name a project or cite task, decision or question numbers | every project reads that layer |
| `AGENTS.md`, `CLAUDE.md`, `GEMINI.md` each hold the full rules, checked equal by `scripts/collab-lint.sh` | a tool loads only its own file; an entry file that points to another one serves one tool at the others' cost |
| No database, embedding, service or hook | they bind the mechanism to one tool or one machine |
| Review `recall` summaries first. Follow up once on a specific gap. Workers read assigned IDs in full | avoid repeated, unrelated reads |
| A term `recall` reads by itself (from a task, an error, a path) is weighted `log(N / n) / log(N)` when `n` of the project's `N` contracts carry it; no discount below 8 contracts; what the caller names counts in full | a tag or a path pattern that every contract carries matched every task, so every contract got the same full list |
| For a contract, entries marked only for roles that do not read contracts are left out and named on one line | the list is read by the assigned agents |
| What the person wants in every conversation (type `user`) is listed at startup, resume and after compaction, without words, by whoever talks to the person | `recall` is driven by the words of the work, and nothing in the words of a task points to an entry about how to ask a question or how to report |
| The sentence that starts a dispatched agent tells it to read the skills and memory entries its task file lists | an entry reaches a dispatched agent only through its contract; an agent that is only pointed at its prompt file tends to leave the list unread |
| `unverified` entries are hints; a user preference is `validated` only with the person's own words as source | an agent's inference must not become a rule |
| A memory entry marked `promote: framework` is only a candidate | the framework changes through released proposals only |

## Classifying and reading entries

When adding a lesson, choose its audience first. A SQLite test failure specific to this project belongs in the project layer with type `experience` and tags `test,sqlite`. Leave roles empty if everyone should see it. Reuse the starter tags in the [shared memory guide](../.ai-collab/memory/README.md) where they fit. `memory.py add` warns about missing tags, unfamiliar roles and similar spellings. It keeps the values you supply.

Check `python scripts/collab/memory.py sources` before interpreting an empty result. `python scripts/collab/memory.py index --layer project --role VERIFIER --tags test sqlite` lists entries with both tags for verifiers or any role. An empty role list is valid. Legacy lessons may lack tags, so use a keyword lookup when needed.

For example, `python scripts/collab/memory.py index --layer framework --role VERIFIER --tags ui desktop` finds F-007, which explains how to test with the input device used in the real application.

List one task category or topic per bullet in `Memory Tags` to guide `recall --task` ranking. Reserve `Memory Triggers` for explicit actions. A `sqlite` tag alone does not require reopening a database. Add `- persist-reopen: AC2` if the acceptance criterion requires checking persistence after reopening.
