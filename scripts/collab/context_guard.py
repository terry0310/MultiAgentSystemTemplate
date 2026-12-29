#!/usr/bin/env python3
"""After-tool hook for Claude Code, Codex and Gemini CLI: tell the orchestrator when its own
context is large, so that it saves its progress in time and tells the person, who decides
whether to go on or to start a new session.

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
It then reminds for as long as the context stays above a limit, also when the work goes on:
  - above the soft limit: at once, and again after every further 50,000 tokens;
  - above the hard limit: at once, and again after every further 20,000 tokens. While the
    progress is not saved (see `progress_saved`) also after 10 shell calls.
What counts is the size, so growth caused by other tools is noticed at the next shell call.
A compaction starts both limits again. A dispatched agent gets no reminder: the text asks for
STATE.md, which only the coordinator writes.
`context_guard.py --check [--transcript PATH]` prints the size of the session that runs it and
whether the hook runs there. It never measures another session instead.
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
import re
import sys
import time

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _collab as C  # noqa: E402

TAIL_BYTES = (400_000, 4_000_000, 40_000_000)  # read further back only when the shorter tail holds no usage
LIMITS_FILE = "context-limits.json"  # .ai-collab/context-limits.json: the project's own limits, free to change
WINDOW_SHARE = {"soft": 0.60, "hard": 0.85}  # only a ceiling for limits the model's window makes unreachable
STEP = {"soft": 50_000, "hard": 20_000}  # a session that goes on is reminded again after this much more context
HOOK_FRESH = 300  # seconds: a hook that ran longer ago may have been switched off since
UNSAVED_CALLS = 10  # above the hard limit and not saved: also again after this many shell calls


def read_context(transcript: Path):
    """(tokens, tool, window) from the tail of a session transcript; (None, None, None) when it cannot be told."""
    try:
        size = transcript.stat().st_size
    except OSError:
        return None, None, None
    for tail in TAIL_BYTES:
        found = read_tail(transcript, size, tail)
        if found is not None:
            return found
        if tail >= size:
            break
    return None, None, None


def read_tail(transcript: Path, size: int, tail: int):
    """What `read_context` returns, from the last `tail` bytes; None when they hold no answer."""
    try:
        with open(transcript, "rb") as fh:
            fh.seek(max(0, size - tail))
            chunk = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    for line in reversed(chunk.splitlines()):
        codex = '"token_count"' in line
        gemini = not codex and '"tokens"' in line and "gemini" in line
        compacted = '"compactMetadata"' in line or '"compacted"' in line
        if not codex and not gemini and not compacted and ('"usage"' not in line or '"assistant"' not in line):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict) or ev.get("isSidechain"):  # a subagent's own context
            continue
        if ev.get("compactMetadata") or ev.get("type") == "compacted":
            return None, None, None  # every size before this line is history, and none is known after it yet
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
    return None


def gemini_tokens(t: dict) -> int:
    """What the model was sent for one Gemini CLI answer. Written from the documented record (`tokens` with
    input, output, cached, thoughts, total); NOT checked against a real session file: whether `input`
    already counts the cached part is not documented, so the total minus what the model wrote is preferred."""
    def n(key):
        return t[key] if isinstance(t.get(key), int) else 0
    if n("total"):
        return max(n("total") - n("output") - n("thoughts"), n("input"))
    return n("input") + (n("cached") if n("cached") > n("input") else 0)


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


def current_job(root: Path) -> str:
    """The `Current Job` of STATE.md; "" when there is no active job, when phase and overall status are both
    DONE (the job is closed), or when there is no such file."""
    try:
        text = C.read_text(C.collab_dir(root) / "STATE.md")
    except OSError:
        return ""

    def value(heading):
        m = re.search(rf"^## {heading}[ \t]*\r?\n\s*(\S[^\r\n]*)", text, re.M)
        return m.group(1).strip().strip("`") if m else ""

    job = value("Current Job")
    closed = value("Current Phase") == value("Overall Status") == "DONE"
    return "" if closed or job.startswith(("NO ACTIVE JOB", "#")) else job


def progress_saved(root: Path, since: float) -> bool:
    """True when STATE.md or CONTEXT.md was committed after `since` and .ai-collab/ holds nothing uncommitted.

    This shows that something was saved, not that it is complete: only the coordinator can judge that."""
    when = C.git(root, "log", "-1", "--format=%ct", "--", f"{C.COLLAB}/STATE.md", f"{C.COLLAB}/CONTEXT.md").strip()
    # one minute of tolerance: the first reminder often comes with the output of the commit that saved everything
    if not when.isdigit() or int(when) < since - 60:
        return False
    return not C.git(root, "status", "--porcelain", "--", C.COLLAB, f":(exclude){C.COLLAB}/tmp").strip()


def advice(ctx: int, level: str, limit: int, tool: str, job: str) -> str:
    """The reminder. It asks to save and to tell the person; it never asks to stop the work."""
    who = f" for {tool}" if tool else ""
    head = f"[collab context guard] This session's context is about {ctx:,} tokens ({level} limit {limit:,}{who}). "
    if job:
        save = ("Save the progress now: bring STATE.md (Next Expected Action) and CONTEXT.md up to date and commit "
                ".ai-collab/. ")
        later = "recovers from these files (Session Recovery)"
    else:
        save = ("No job is active in this checkout: write the conclusions worth keeping where they belong, within what you "
                "may write to. ")
        later = "starts from what was written down"
    risk = "An automatic compaction can come at any time and drops details of this conversation. " if level == "hard" else ""
    return (head + save + risk + f"Then go on with the work. In your next report tell the person how large the context is and that "
            f"they can start a new session, which {later}. The decision is theirs. This reminder returns as the context grows.")


def decide(session: str, ctx, soft: int, hard: int, state: dict, tool: str = "", job: str = "", saved=None, now=None):
    """Return (message or None, new_state). `saved(since)` is asked only when the answer matters."""
    s = dict(state.get(session) or {})
    now = time.time() if now is None else now
    calls = s["calls"] = int(s.get("calls") or 0) + 1
    s["seen"] = int(now)
    msg = None
    if ctx is not None:
        before = s.get("ctx")
        if ctx <= soft or (before and ctx < before * 0.9):  # compacted (or cleared): both limits start again
            for key in ("level", "at", "at_call", "hard_since"):
                s.pop(key, None)
        s["ctx"] = ctx
        level = "hard" if ctx > hard else "soft" if ctx > soft else None
        if level:
            at = s.get("at")
            due = at is None or (level == "hard" and s.get("level") != "hard") or ctx - at >= STEP[level]
            if not due and level == "hard" and job and saved and calls - s.get("at_call", calls) >= UNSAVED_CALLS:
                due = not saved(s.get("hard_since", now))
            if due:
                if level == "hard":
                    s.setdefault("hard_since", int(now))
                s.update(level=level, at=ctx, at_call=calls)
                msg = advice(ctx, level, hard if level == "hard" else soft, tool, job)
    state = dict(state)
    state[session] = s
    return msg, state


def dispatched(hook: dict, transcript: Path) -> bool:
    """True for an agent somebody dispatched: a subagent, a run started with a worker's COLLAB_ROLE, or `codex exec`."""
    if hook.get("agent_id") or os.environ.get("COLLAB_ROLE", "ORCHESTRATOR").strip().upper() not in ("", "ORCHESTRATOR"):
        return True
    try:
        with open(transcript, encoding="utf-8", errors="replace") as fh:
            first = json.loads(fh.readline())
    except (OSError, ValueError):
        return False
    if not isinstance(first, dict) or first.get("type") != "session_meta":  # not a Codex transcript
        return False
    source = (first.get("payload") or {}).get("source")
    return source == "exec" or isinstance(source, dict)  # a dict names the parent session of a subagent


def project_root(start: Path) -> Path:
    """The folder that holds .ai-collab/, from the tool's working directory upwards."""
    start = start.resolve()
    for p in [start, *start.parents]:
        if (p / ".ai-collab").is_dir():
            return p
    return start


def own_transcript():
    """(session id, transcript or None) of the session that runs this command; (None, None) when the tool names none.

    Claude Code and Codex give every shell command the ID of its session. `check` asks only when one tool is named."""
    claude, codex = os.environ.get("CLAUDE_CODE_SESSION_ID"), os.environ.get("CODEX_THREAD_ID")
    session = claude or codex
    if not session or not re.fullmatch(r"[\w-]+", session):
        return None, None
    if claude:
        found = (Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects").glob(f"*/{session}.jsonl")
    else:
        found = (Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions").rglob(f"rollout-*{session}.jsonl")
    return session, max(found, key=lambda p: p.stat().st_mtime, default=None)


def hook_seen(root: Path, session: str):
    """When the hook last ran in this session (epoch seconds, 0 = before the time was recorded), or None.

    The hook writes its log in the checkout the session was started in, which may be another worktree."""
    roots = [root] + [Path(line[9:]) for line in C.git(root, "worktree", "list", "--porcelain").splitlines()
                      if line.startswith("worktree ")]
    seen = [int(entry.get("seen") or 0) for entry in (load_state(r).get(session) for r in roots) if isinstance(entry, dict)]
    return max(seen) if seen else None


def state_path(root: Path) -> Path:
    return C.collab_dir(root) / "logs" / "context-guard.json"


def load_state(root: Path) -> dict:
    """What the hook remembers per session; a damaged file must not silence it for good."""
    try:
        state = C.load_json(state_path(root), default={})
    except (OSError, ValueError):
        state = {}
    return state if isinstance(state, dict) else {}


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
    """How large this session's context is, what to do, and whether the hook does this by itself."""
    session, path, note = None, None, ""
    # A tool that was started from another one inherits its ID, and neither ID says which of the two runs the command.
    nested = sum(bool(os.environ.get(k)) for k in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "GEMINI_CLI")) > 1
    if transcript:
        path = Path(transcript)
    elif not nested:
        session, path = own_transcript()
        if not session and os.environ.get("GEMINI_CLI"):
            path = gemini_transcript(root)
            note = " This is the newest Gemini CLI session of this folder; Gemini CLI does not say which one runs the command."
    if session:
        seen = hook_seen(root, session)
        if seen is None:
            note = (" The hook has not run in this session: run this command after every `collab` commit. If this is the "
                    "session's first shell command, run it once more to be sure.")
        elif time.time() - seen <= HOOK_FRESH:
            note = f" The hook runs in this session (last at {time.strftime('%H:%M:%S', time.localtime(seen))}): no manual check is needed."
        else:
            at = time.strftime("at %Y-%m-%d %H:%M:%S", time.localtime(seen)) if seen else "at an unknown time"
            note = (f" The hook last ran {at} in this session. Run this command once more: if it then still does not say that the "
                    "hook runs, run it after every `collab` commit.")
    unknown = "[collab context guard] The size of this session's context cannot be told: "
    after = " Save the progress at every phase transition." + note
    if not path:
        why = ("its transcript was not found." if session else
               ("one agent tool was started from another here, and both name a session." if nested else
                "the tool does not name its session.") + " Name the transcript with --transcript PATH.")
        return unknown + why + after
    ctx, tool, window = read_context(path)
    if ctx is None:
        return unknown + f"{path.name} holds no usage since its start or its last compaction." + after
    soft, hard = limits(session_budgets(root), tool, window)
    if ctx > soft:
        level, limit = ("hard", hard) if ctx > hard else ("soft", soft)
        return advice(ctx, level, limit, tool, current_job(root)) + note
    return f"[collab context guard] About {ctx:,} tokens of context ({tool}; soft limit {soft:,}, hard limit {hard:,}): carry on.{note}"


def main() -> int:
    if os.environ.get("COLLAB_CONTEXT_GUARD", "").lower() == "off":
        return 0
    if "--check" in sys.argv:  # the orchestrator asks when no hook does it
        try:
            C.force_utf8_stdout()
            given = sys.argv[sys.argv.index("--transcript") + 1] if "--transcript" in sys.argv[:-1] else None
            print(check(project_root(Path.cwd()), given))
        except Exception as exc:
            print(f"[collab context guard] check failed: {exc}")
        return 0
    try:
        hook = json.loads(sys.stdin.read() or "{}")
        transcript = Path(hook.get("transcript_path") or "")
        if dispatched(hook, transcript):
            return 0
        root = project_root(Path(os.environ.get("CLAUDE_PROJECT_DIR") or hook.get("cwd") or "."))
        ctx, tool, window = read_context(transcript)
        soft, hard = limits(session_budgets(root), tool, window)
        msg, state = decide(str(hook.get("session_id", "?")), ctx, soft, hard, load_state(root), tool or "", current_job(root),
                            lambda since: progress_saved(root, since))
        if msg:  # the event is named back as the tool named it: PostToolUse (Claude Code, Codex), AfterTool (Gemini CLI)
            print(json.dumps({"hookSpecificOutput": {"hookEventName": str(hook.get("hook_event_name") or "PostToolUse"),
                                                     "additionalContext": msg}}))
        C.write_json(state_path(root), state)  # after the answer: parallel hooks may collide here, and that must not cost a reminder
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
