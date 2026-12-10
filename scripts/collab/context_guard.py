#!/usr/bin/env python3
"""Claude Code PostToolUse hook: tell the orchestrator when its own context is large
at a phase boundary, so it ends the session (or compacts) instead of carrying
hundreds of thousands of tokens into every later turn.

Wired in .claude/settings.json (matcher Bash|PowerShell). Reads the hook JSON on
stdin, looks at the last assistant usage in the transcript (tail only), and:
  - after a `git commit` whose message contains "collab" (a phase boundary)
    with context > soft limit: injects one reminder;
  - with context > hard limit: injects a reminder at most every 10 tool calls.
Limits come from .ai-collab/improve/budgets.json "orchestrator_session".
It never blocks a tool call and exits 0 on any error (a hook must not break work).
Set COLLAB_CONTEXT_GUARD=off to disable for one session.
"""
from __future__ import annotations

import json
import os
import sys

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _collab as C  # noqa: E402

TAIL_BYTES = 400_000


def last_context(transcript: Path):
    try:
        size = transcript.stat().st_size
        with open(transcript, "rb") as fh:
            fh.seek(max(0, size - TAIL_BYTES))
            chunk = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    for line in reversed(chunk.splitlines()):
        if '"usage"' not in line or '"assistant"' not in line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        u = (ev.get("message") or {}).get("usage")
        if isinstance(u, dict):
            return (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
    return None


def decide(hook: dict, ctx, soft: int, hard: int, state: dict):
    """Return (message or None, new_state). Pure function for tests."""
    sid = str(hook.get("session_id", "?"))
    s = dict(state.get(sid, {"calls": 0, "soft_warned_at": None, "hard_last": -100}))
    s["calls"] += 1
    cmd = str((hook.get("tool_input") or {}).get("command", ""))
    boundary = "git commit" in cmd and "collab" in cmd
    msg = None
    if ctx is not None and ctx > hard and s["calls"] - s["hard_last"] >= 10:
        s["hard_last"] = s["calls"]
        msg = (f"[collab context guard] This session's context is about {ctx:,} tokens (hard limit {hard:,}). Every turn now "
               "re-reads all of it. Finish the current bookkeeping batch, commit .ai-collab/, then end the session "
               "(or compact). The next session recovers from STATE.md + CONTEXT.md (Session Recovery).")
    elif ctx is not None and ctx > soft and boundary and s["soft_warned_at"] is None:
        s["soft_warned_at"] = s["calls"]
        msg = (f"[collab context guard] Phase boundary committed with about {ctx:,} tokens of context (soft limit {soft:,}). "
               "Per README 'Tiered Reading', prefer ending this session now: make sure STATE.md Next Expected Action and "
               "CONTEXT.md are current, then stop. Continue only if the next step needs this conversation's details.")
    state = dict(state)
    state[sid] = s
    return msg, state


def main() -> int:
    if os.environ.get("COLLAB_CONTEXT_GUARD", "").lower() == "off":
        return 0
    try:
        hook = json.loads(sys.stdin.read() or "{}")
        root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or hook.get("cwd") or ".")
        budgets = (C.load_json(C.config_file(root, "budgets.json"), default={}) or {}).get("orchestrator_session", {})
        soft = int(budgets.get("context_soft_limit_tokens", 150000))
        hard = int(budgets.get("context_hard_limit_tokens", 300000))
        ctx = last_context(Path(hook.get("transcript_path", "")))
        state_file = root / ".ai-collab" / "logs" / "context-guard.json"
        state = C.load_json(state_file, default={}) or {}
        msg, state = decide(hook, ctx, soft, hard, state)
        C.write_json(state_file, state)
        if msg:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": msg}}))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
