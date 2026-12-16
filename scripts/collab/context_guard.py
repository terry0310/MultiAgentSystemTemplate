#!/usr/bin/env python3
"""After-tool hook for Claude Code, Codex and Gemini CLI: tell the orchestrator when its own
context is large at a phase boundary, so it ends the session (or compacts) instead of
carrying hundreds of thousands of tokens into every later turn.

Wired in .claude/settings.json (PostToolUse, matcher Bash|PowerShell), .codex/hooks.json
(PostToolUse, matcher ^Bash$) and .gemini/settings.json (AfterTool, matcher
run_shell_command); the three tools give the same kind of hook JSON on stdin and take the
same answer. The script reads the tail of the session's own transcript to learn how large
the context is, and which tool wrote it:
  Claude Code  the last assistant `usage` (input + cache read + cache creation)
  Codex        the last `token_count` event (`last_token_usage.input_tokens`), which also
               gives the model's context window
  Gemini CLI   the `tokens` of the last `gemini` message. Written from the documentation
               only: it has NOT been run with Gemini CLI.
`context_guard.py --check [--transcript PATH]` prints the same advice without any hook.
Then:
  - after a commit whose message contains "collab" (a phase boundary) with context above
    the soft limit: one reminder;
  - with context above the hard limit: a reminder at most every 10 tool calls.
Limits: .ai-collab/context-limits.json is the file to change. It belongs to the project
(copied once, never overwritten by an upgrade, not a protected path) and holds a pair per
agent tool under "tools" (for example "tools": {"codex": {...}}) and, if wanted, a shared
pair. What it leaves out comes from .ai-collab/improve/budgets.json "orchestrator_session";
a tool without its own pair uses the shared pair. A limit at or above the model's window could never be
reached, so when the window is known the hard limit is at most 85 % of it and the soft
limit at most 60 %.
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
LIMITS_FILE = "context-limits.json"  # .ai-collab/context-limits.json: the project's own limits, free to change
WINDOW_SHARE = {"soft": 0.60, "hard": 0.85}  # only a ceiling for limits the model's window makes unreachable


def read_context(transcript: Path):
    """(tokens, tool, window) from the tail of a session transcript; (None, None, None) when it cannot be told."""
    try:
        size = transcript.stat().st_size
        with open(transcript, "rb") as fh:
            fh.seek(max(0, size - TAIL_BYTES))
            chunk = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return None, None, None
    for line in reversed(chunk.splitlines()):
        codex = '"token_count"' in line
        gemini = not codex and '"tokens"' in line and "gemini" in line
        if not codex and not gemini and ('"usage"' not in line or '"assistant"' not in line):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        if gemini and ev.get("type") == "gemini" and isinstance(ev.get("tokens"), dict):
            return gemini_tokens(ev["tokens"]), "gemini", None
        if codex:
            p = ev.get("payload") if isinstance(ev.get("payload"), dict) else ev
            info = p.get("info") if p.get("type") == "token_count" else None
            last = (info or {}).get("last_token_usage") or {}
            if isinstance(last.get("input_tokens"), int):  # cached input is part of input_tokens here
                window = info.get("model_context_window")
                return last["input_tokens"], "codex", window if isinstance(window, int) else None
            continue
        u = (ev.get("message") or {}).get("usage") if isinstance(ev.get("message"), dict) else None
        if isinstance(u, dict):
            return ((u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0)
                    + (u.get("cache_creation_input_tokens") or 0)), "claude", None
    if transcript.suffix == ".json" and size <= 30_000_000:  # older Gemini CLI: one JSON document, not lines
        try:
            doc = json.loads(transcript.read_text(encoding="utf-8", errors="replace"))
            for m in reversed(doc.get("messages") or []):
                if isinstance(m, dict) and m.get("type") == "gemini" and isinstance(m.get("tokens"), dict):
                    return gemini_tokens(m["tokens"]), "gemini", None
        except (OSError, ValueError, AttributeError):
            pass
    return None, None, None


def gemini_tokens(t: dict) -> int:
    """What the model was sent for one Gemini CLI answer. Written from the documented record (`tokens` with
    input, output, cached, thoughts, total); NOT checked against a real session file: whether `input`
    already counts the cached part is not documented, so the total minus what the model wrote is preferred."""
    def n(key):
        return t[key] if isinstance(t.get(key), int) else 0
    if n("total"):
        return max(n("total") - n("output") - n("thoughts"), n("input"))
    return n("input") + (n("cached") if n("cached") > n("input") else 0)


def last_context(transcript: Path):
    return read_context(transcript)[0]


def limits(budgets: dict, tool, window=None):
    """(soft, hard) for one agent tool: its own pair when the project set one, else the shared pair."""
    base = (budgets or {}).get("orchestrator_session") or {}
    own = (base.get("tools") or {}).get(tool or "") or {}
    soft = int(own.get("context_soft_limit_tokens", base.get("context_soft_limit_tokens", 150000)))
    hard = int(own.get("context_hard_limit_tokens", base.get("context_hard_limit_tokens", 300000)))
    if window:
        soft = min(soft, int(window * WINDOW_SHARE["soft"]))
        hard = min(hard, int(window * WINDOW_SHARE["hard"]))
    return soft, hard


def session_budgets(root: Path) -> dict:
    """budgets.json with the project's own .ai-collab/context-limits.json laid over its `orchestrator_session`.

    The limits are a setting people tune, so they live in a file the project owns: copied once, never
    overwritten by an upgrade, not a protected path. What that file leaves out comes from budgets.json."""
    budgets = C.load_json(C.config_file(root, "budgets.json"), default={}) or {}
    try:
        own = C.load_json(C.collab_dir(root) / LIMITS_FILE, default={}) or {}
    except ValueError:
        own = {}
    if not isinstance(own, dict):
        own = {}
    base = dict(budgets.get("orchestrator_session") or {})
    tools = dict(base.get("tools") or {})
    tools.update({k: v for k, v in (own.get("tools") or {}).items() if isinstance(v, dict)})
    base.update({k: v for k, v in own.items() if k.startswith("context_")})
    base["tools"] = tools
    return dict(budgets, orchestrator_session=base)


def command_text(hook: dict) -> str:
    """The command a shell tool ran, or the whole input of a tool that wraps its command in something else."""
    ti = hook.get("tool_input")
    if isinstance(ti, dict) and isinstance(ti.get("command"), str):
        return ti["command"]
    if isinstance(ti, dict) and isinstance(ti.get("command"), list):
        return " ".join(str(x) for x in ti["command"])
    return json.dumps(ti, ensure_ascii=False) if ti else ""


def decide(hook: dict, ctx, soft: int, hard: int, state: dict, tool: str = ""):
    """Return (message or None, new_state). Pure function for tests."""
    sid = str(hook.get("session_id", "?"))
    s = dict(state.get(sid, {"calls": 0, "soft_warned_at": None, "hard_last": -100}))
    s["calls"] += 1
    cmd = command_text(hook)
    boundary = "git commit" in cmd and "collab" in cmd
    who = f" for {tool}" if tool else ""
    msg = None
    if ctx is not None and ctx > hard and s["calls"] - s["hard_last"] >= 10:
        s["hard_last"] = s["calls"]
        msg = (f"[collab context guard] This session's context is about {ctx:,} tokens (hard limit {hard:,}{who}). Every turn now "
               "re-reads all of it. Finish the current bookkeeping batch, commit .ai-collab/, then end the session "
               "(or compact). The next session recovers from STATE.md + CONTEXT.md (Session Recovery).")
    elif ctx is not None and ctx > soft and boundary and s["soft_warned_at"] is None:
        s["soft_warned_at"] = s["calls"]
        msg = (f"[collab context guard] Phase boundary committed with about {ctx:,} tokens of context (soft limit {soft:,}{who}). "
               "Per README 'Tiered Reading', prefer ending this session now: make sure STATE.md Next Expected Action and "
               "CONTEXT.md are current, then stop. Continue only if the next step needs this conversation's details.")
    state = dict(state)
    state[sid] = s
    return msg, state


def project_root(start: Path) -> Path:
    """The folder that holds .ai-collab/, from the tool's working directory upwards."""
    start = start.resolve()
    for p in [start, *start.parents]:
        if (p / ".ai-collab").is_dir():
            return p
    return start


def codex_transcript(root: Path):
    """The newest Codex session a person started in this folder (not a dispatched agent), or None."""
    base = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"
    want = os.path.normcase(str(root.resolve()))
    for f in sorted(base.rglob("rollout-*.jsonl"), key=lambda p: p.name, reverse=True)[:60]:
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                meta = json.loads(fh.readline()).get("payload") or {}
            here = os.path.normcase(str(Path(str(meta.get("cwd") or "")).resolve()))
        except (OSError, ValueError, AttributeError):
            continue
        if here == want and isinstance(meta.get("source"), str) and meta.get("source") != "exec":
            return f
    return None


def gemini_transcript(root: Path):
    """The newest Gemini CLI session of this folder, or None. The folder name under ~/.gemini/tmp is taken to be
    the SHA-256 of the project path (not checked against an installed Gemini CLI); `--transcript` names it otherwise."""
    import hashlib
    base = Path.home() / ".gemini" / "tmp"
    for spelling in {str(root.resolve()), str(root.resolve()).replace("\\", "/")}:
        chats = base / hashlib.sha256(spelling.encode("utf-8")).hexdigest() / "chats"
        files = sorted(chats.glob("session-*.json*"), key=lambda p: p.name, reverse=True) if chats.is_dir() else []
        if files:
            return files[0]
    return None


def check(root: Path, transcript=None) -> str:
    """One line for an orchestrator whose tool runs no hook: how large its context is and what to do."""
    path = Path(transcript) if transcript else (codex_transcript(root) or gemini_transcript(root))
    if not path:
        return "[collab context guard] no session transcript found for this folder; name one with --transcript PATH."
    ctx, tool, window = read_context(path)
    if ctx is None:
        return f"[collab context guard] the size of the context could not be read from {path.name}."
    budgets = session_budgets(root)
    soft, hard = limits(budgets, tool, window)
    if ctx > hard:
        return (f"[collab context guard] This session's context is about {ctx:,} tokens (hard limit {hard:,} for {tool}). "
                "Every turn now re-reads all of it. Finish the current bookkeeping batch, commit .ai-collab/, then end "
                "the session (or compact). The next session recovers from STATE.md + CONTEXT.md (Session Recovery).")
    if ctx > soft:
        return (f"[collab context guard] About {ctx:,} tokens of context (soft limit {soft:,} for {tool}). At this phase "
                "boundary prefer ending the session: make sure STATE.md Next Expected Action and CONTEXT.md are current, "
                "commit, then stop. Continue only if the next step needs this conversation's details.")
    return f"[collab context guard] About {ctx:,} tokens of context ({tool}; soft limit {soft:,}, hard limit {hard:,}): carry on."


def main() -> int:
    if os.environ.get("COLLAB_CONTEXT_GUARD", "").lower() == "off":
        return 0
    if "--check" in sys.argv:  # for a tool that runs no hook: the orchestrator asks at every phase transition
        try:
            C.force_utf8_stdout()
            given = sys.argv[sys.argv.index("--transcript") + 1] if "--transcript" in sys.argv[:-1] else None
            print(check(project_root(Path.cwd()), given))
        except Exception as exc:
            print(f"[collab context guard] check failed: {exc}")
        return 0
    try:
        hook = json.loads(sys.stdin.read() or "{}")
        root = project_root(Path(os.environ.get("CLAUDE_PROJECT_DIR") or hook.get("cwd") or "."))
        budgets = session_budgets(root)
        ctx, tool, window = read_context(Path(hook.get("transcript_path") or ""))
        soft, hard = limits(budgets, tool, window)
        state_file = root / ".ai-collab" / "logs" / "context-guard.json"
        state = C.load_json(state_file, default={}) or {}
        msg, state = decide(hook, ctx, soft, hard, state, tool or "")
        C.write_json(state_file, state)
        if msg:  # the event is named back as the tool named it: PostToolUse (Claude Code, Codex), AfterTool (Gemini CLI)
            print(json.dumps({"hookSpecificOutput": {"hookEventName": str(hook.get("hook_event_name") or "PostToolUse"),
                                                     "additionalContext": msg}}))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
