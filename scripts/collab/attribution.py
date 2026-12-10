"""Attribute tool usage and time to the protocol's own identifiers (job, task, stage, model).

Used by metrics.py (snapshot section "attribution") and by bench/attribution.py.
Every number keeps its method visible:

  exact        the record itself names the task (subagent prompt, Codex log file name, run pairing,
               or for a main-session call: its own tool inputs name exactly one task)
  propagated   a main-session call that names no task, between two calls of the same session that
               name the same task, within PROPAGATE_MAX_GAP_S and the same job (IP-0007)
  time-window  a main-session call falls inside exactly one job/task window built from events.ndjson
  ambiguous    the single task window disagrees with a nearby call that names another task (IP-0007)
  shared       the call falls inside several task windows at once (parallel tasks); not split
  none         no window covers the call (between jobs, onboarding, framework work)

Main sessions are read through adapters, one per agent CLI (IP-0007): Claude Code transcripts
(`*.jsonl` in the given folders) and Codex rollout files whose session ran in the project root
and is not an `exec` run (those are dispatched runs, attributed by their log file).

Tokens are context tokens (input + cache read + cache write) plus output tokens,
deduplicated by message id like metrics.py. Nothing but IDs and counts leaves this module.
"""
from __future__ import annotations

import bisect
import collections
import glob
import json
import os
import re
from pathlib import Path

import _collab as C

TASK_ID_RE = re.compile(r"\b((?:TASK|TRIAL)-\d{3,})\b")
JOB_ID_RE = re.compile(r"\b(JOB-\d{4}-\d{2}-\d{2}-\d{3})\b")
ROLE_RE = re.compile(r"\b(ORCHESTRATOR|EXECUTOR|REVIEWER|VERIFIER|SCRIBE|IMPROVER)\b")
STAGE_OF_ROLE = {"EXECUTOR": "execute", "REVIEWER": "review", "VERIFIER": "verify", "SCRIBE": "bookkeeping", "IMPROVER": "improve"}
# Model IDs such as gpt-6.1-sol or gpt-5.3-codex. The tool name "Codex CLI" must not match.
MODEL_RE = re.compile(r"\b(gpt-[0-9][\w.\-]*|o[0-9][\w.\-]*)\b", re.I)
START_TYPES = {"agent.dispatched", "task.dispatched", "executor.started"}
END_TYPES = {"agent.exited", "agent.completed", "agent.failed"}


# ------------------------------------------------------------------ events
def event_windows(events_path: Path):
    """Return (job_windows, task_windows, runs, dispatch events by (task, round), tasks with rounds)."""
    jobs = {}
    tasks = {}
    starts = {}
    runs = []
    with_rounds = set()
    by_task_round = collections.defaultdict(list)
    if not events_path.exists():
        return jobs, tasks, runs, by_task_round, with_rounds
    for _, ev in C.iter_jsonl(events_path):
        if not ev:
            continue
        ts = C.parse_ts(ev.get("ts"))
        if ts is None:
            continue
        job, task = ev.get("job"), ev.get("task")
        if job:
            lo, hi = jobs.get(job, (ts, ts))
            jobs[job] = (min(lo, ts), max(hi, ts))
        if task and str(task).startswith(("TASK", "TRIAL")):
            task = str(task)
            lo, hi = tasks.get(task, (ts, ts))
            tasks[task] = (min(lo, ts), max(hi, ts))
            if ev.get("round") is not None:
                with_rounds.add(task)
        et = str(ev.get("type", ""))
        run = ev.get("run")
        if et in START_TYPES:
            by_task_round[(str(task), str(ev.get("round")))].append(ev)
            if run:
                starts[str(run)] = (ts, task, ev.get("round"))
        elif et in END_TYPES and run and str(run) in starts:
            s_ts, s_task, s_round = starts.pop(str(run))
            runs.append({"run": str(run), "task": s_task or task, "round": s_round,
                         "seconds": max(0, int((ts - s_ts).total_seconds())), "end_type": et})
    return jobs, tasks, runs, by_task_round, with_rounds


class Windows:
    """Fast lookup of which windows contain a timestamp."""

    def __init__(self, windows: dict):
        self.items = sorted(windows.items(), key=lambda kv: kv[1][0])
        self.starts = [w[0] for _, w in self.items]

    def containing(self, ts):
        i = bisect.bisect_right(self.starts, ts)
        return [k for k, (lo, hi) in self.items[:i] if lo <= ts <= hi]


# ------------------------------------------------------------------ claude
def _usage_tokens(u: dict) -> int:
    return sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens"))


def main_calls(path: Path, since=None, until=None):
    """Yield (message_id, ts, tokens) for one main transcript, deduplicated by message id."""
    seen = set()
    for _, ev in C.iter_jsonl(path):
        if not ev or ev.get("type") != "assistant":
            continue
        msg = ev.get("message")
        if not isinstance(msg, dict) or msg.get("model") == "<synthetic>":
            continue
        u = msg.get("usage")
        mid = msg.get("id")
        ts = C.parse_ts(ev.get("timestamp"))
        if not isinstance(u, dict) or mid in seen or ts is None:
            continue
        if (since and ts < since) or (until and ts >= until):
            continue
        seen.add(mid)
        yield mid, ts, _usage_tokens(u)


def task_ids_in(obj) -> set:
    """TASK ids named anywhere in a tool input (dict, list or string)."""
    s = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
    return set(TASK_ID_RE.findall(s))


def claude_main_session(path: Path, since=None, until=None) -> list:
    """Adapter: one Claude Code main transcript -> calls with the task IDs named in their tool inputs."""
    named = collections.defaultdict(set)
    for _, ev in C.iter_jsonl(path):
        msg = (ev or {}).get("message")
        if ev and ev.get("type") == "assistant" and isinstance(msg, dict) and isinstance(msg.get("content"), list):
            for c in msg["content"]:
                if isinstance(c, dict) and c.get("type") == "tool_use":
                    named[msg.get("id")] |= task_ids_in(c.get("input", {}))
    return [{"agent": "claude", "session": path.name, "file": path.name, "id": mid, "ts": ts, "tokens": tok,
             "named": set(named.get(mid, ()))} for mid, ts, tok in main_calls(path, since, until)]


CODEX_TOOL_ITEMS = {"function_call": "arguments", "custom_tool_call": "input", "local_shell_call": "action"}


def _same_dir(a, b) -> bool:
    try:
        return os.path.normcase(os.path.abspath(str(a))).rstrip("\\/") == os.path.normcase(os.path.abspath(str(b))).rstrip("\\/")
    except (TypeError, ValueError):
        return False


def codex_main_session(path: Path, since=None, until=None) -> list:
    """Adapter: one Codex rollout file -> one call per token_count record, with the task IDs named
    in the tool calls since the previous record. Tokens = input (includes cached) + output."""
    out = []
    pending = set()
    last_total = None
    for n, (_, ev) in enumerate(C.iter_jsonl(path)):
        if not ev:
            continue
        p = ev.get("payload") or {}
        kind = p.get("type")
        if ev.get("type") == "response_item" and kind in CODEX_TOOL_ITEMS:
            pending |= task_ids_in(p.get(CODEX_TOOL_ITEMS[kind]) or "")
        elif ev.get("type") == "event_msg" and kind == "token_count":
            info = p.get("info") or {}
            total = (info.get("total_token_usage") or {}).get("total_tokens")
            if total is None or total == last_total:
                continue  # repeated record without a new response
            last_total = total
            ts = C.parse_ts(ev.get("timestamp"))
            if ts is None or (since and ts < since) or (until and ts >= until):
                pending = set()
                continue
            u = info.get("last_token_usage") or {}
            out.append({"agent": "codex", "session": path.name, "file": path.name, "id": f"{path.name}:{n}", "ts": ts,
                        "tokens": int(u.get("input_tokens") or 0) + int(u.get("output_tokens") or 0), "named": pending})
            pending = set()
    return out


def codex_main_files(root: Path, codex_home=None) -> list:
    """Codex rollout files of interactive sessions run in the project root (not `exec` runs)."""
    base = Path(codex_home) if codex_home else Path(os.path.expanduser("~")) / ".codex"
    out = []
    for sub in ("sessions", "archived_sessions"):
        for f in sorted(glob.glob(str(base / sub / "**" / "rollout-*.jsonl"), recursive=True)):
            try:
                with open(f, encoding="utf-8") as fh:
                    meta = (json.loads(fh.readline() or "{}").get("payload") or {})
            except (OSError, ValueError):
                continue
            if meta.get("source") != "exec" and _same_dir(meta.get("cwd", ""), root):
                out.append(Path(f))
    return out


PROPAGATE_MAX_GAP_S = 30 * 60
SINGLE_TASK_METHODS = ("exact", "propagated", "time-window")


def _anchor_task(c):
    return next(iter(c["named"])) if len(c["named"]) == 1 else None


def decide_task(calls: list, i: int, anchors: list, hide_self: bool = False, max_gap: int = PROPAGATE_MAX_GAP_S):
    """(task, method) for calls[i] of one session (sorted by time). `anchors` = indices of calls naming
    exactly one task. hide_self ignores the call's own mention (masked validation)."""
    c = calls[i]
    named = set() if hide_self else c["named"]
    windows = c["tasks"]
    if len(named) == 1:
        return next(iter(named)), "exact"
    if len(named) > 1:
        if len(windows) == 1 and windows[0] in named:
            return windows[0], "time-window"
        return None, "shared"
    k = bisect.bisect_left(anchors, i)
    prev = anchors[k - 1] if k > 0 else None
    k2 = bisect.bisect_right(anchors, i)
    nxt = anchors[k2] if k2 < len(anchors) else None
    if prev is not None and nxt is not None:
        a, b = calls[prev], calls[nxt]
        t = _anchor_task(a)
        if (t == _anchor_task(b) and (b["ts"] - a["ts"]).total_seconds() <= max_gap and a["jobs"] == b["jobs"]
                and not any(calls[j]["named"] - {t} for j in range(prev + 1, nxt) if j != i)):
            return t, "propagated"
    if len(windows) == 1:
        near = {_anchor_task(calls[j]) for j in (prev, nxt)
                if j is not None and abs((calls[j]["ts"] - c["ts"]).total_seconds()) <= max_gap}
        if near and windows[0] not in near:
            return None, "ambiguous"
        return windows[0], "time-window"
    return None, ("shared" if windows else "none")


MONITOR_MIN_CALLS = 50       # main calls inside job windows before the exact rate is reported
MONITOR_MIN_PREDICTED = 50   # masked predictions before the masked precision is reported


def masked_validation(sessions: dict, max_gap: int = PROPAGATE_MAX_GAP_S) -> dict:
    """IP-0007 validation in production: hide each single-task mention, recompute, compare.
    Same rule as bench/main_attribution_bench.py; only counts are returned."""
    n = predicted = correct = 0
    for calls in sessions.values():
        anchors = [j for j, c in enumerate(calls) if len(c["named"]) == 1]
        for i in anchors:
            n += 1
            task, _ = decide_task(calls, i, anchors, hide_self=True, max_gap=max_gap)
            if task:
                predicted += 1
                correct += task == _anchor_task(calls[i])
    return {"calls": n, "predicted": predicted, "correct": correct}


def attribute_sessions(sessions: dict, max_gap: int = PROPAGATE_MAX_GAP_S) -> None:
    """Set task / task_method on every call (calls already carry jobs/tasks windows)."""
    for calls in sessions.values():
        anchors = [j for j, c in enumerate(calls) if len(c["named"]) == 1]
        for i, c in enumerate(calls):
            c["task"], c["task_method"] = decide_task(calls, i, anchors, max_gap=max_gap)


def subagent_record(path: Path, since=None, until=None) -> dict:
    """Tokens of one subagent transcript plus the task and role named in its first prompt."""
    first_prompt = None
    tokens = 0
    seen = set()
    first_ts = None
    for _, ev in C.iter_jsonl(path):
        if not ev:
            continue
        msg = ev.get("message")
        if first_prompt is None and ev.get("type") == "user" and isinstance(msg, dict):
            c = msg.get("content")
            first_prompt = c if isinstance(c, str) else " ".join(
                x.get("text", "") for x in (c or []) if isinstance(x, dict) and x.get("type") == "text")
        if ev.get("type") == "assistant" and isinstance(msg, dict) and isinstance(msg.get("usage"), dict):
            ts = C.parse_ts(ev.get("timestamp"))
            if ts is None or (since and ts < since) or (until and ts >= until):
                continue
            if msg.get("id") in seen or msg.get("model") == "<synthetic>":
                continue
            seen.add(msg.get("id"))
            first_ts = first_ts or ts
            tokens += _usage_tokens(msg["usage"])
    head = (first_prompt or "")[:600]
    tm = TASK_ID_RE.search(head)
    rm = ROLE_RE.search(head)
    jm = JOB_ID_RE.search(head)
    role = rm.group(1) if rm else None
    return {"file": path.name, "tokens": tokens, "task": tm.group(1) if tm else None,
            "job_named": jm.group(1) if jm else None,
            "role": role, "stage": STAGE_OF_ROLE.get(role, "other"), "first_ts": first_ts}


def transcript_files(dirs):
    mains, subs = [], []
    for d in dirs:
        d = Path(d)
        mains += sorted(d.glob("*.jsonl"))
        subs += sorted(d.glob("*/subagents/*.jsonl"))
    return mains, subs


# ------------------------------------------------------------------ codex
def codex_session_index():
    base = Path(os.path.expanduser("~")) / ".codex"
    idx = {}
    for sub in ("sessions", "archived_sessions"):
        for f in glob.glob(str(base / sub / "**" / "rollout-*.jsonl"), recursive=True):
            m = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$", f)
            if m:
                idx[m.group(1)] = Path(f)
    return idx


def codex_model_from_session(path: Path):
    for _, ev in C.iter_jsonl(path):
        if ev and ev.get("type") == "turn_context":
            return (ev.get("payload") or {}).get("model")
    return None


CONTRACT_MODEL_RE = re.compile(r"(?ms)^##\s*Model\s*/\s*Effort\s*\n(.*?)(?=^##\s|\Z)")


def contract_model(tasks_dir: Path, task):
    """Model declared in the task contract's '## Model / Effort' section (TASK_TEMPLATE.md)."""
    if not task:
        return None
    f = tasks_dir / f"{task}.md"
    if not f.exists():
        return None
    m = CONTRACT_MODEL_RE.search(C.read_text(f))
    mm = MODEL_RE.search(m.group(1)) if m else None
    return mm.group(1) if mm else None


def price_usage(u: dict, p: dict, threshold: int) -> float:
    """USD for one usage block. cached and cache-write tokens are part of input; reasoning is part of output."""
    rates = p["long_context"] if (threshold and u.get("input_tokens", 0) > threshold and p.get("long_context")) else p
    inp = u.get("input_tokens", 0)
    cached = u.get("cached_input_tokens", 0)
    write = u.get("cache_write_input_tokens", 0) or 0
    uncached = max(0, inp - cached - write)
    return (uncached * rates["input"] + cached * rates["cached_input"] + write * rates["cache_write"]
            + u.get("output_tokens", 0) * rates["output"]) / 1e6


def codex_cost(model, usage, session_file, pricing):
    """(usd, method). exact-per-response when the session file has per-response usage records,
    else lower-bound (aggregate priced at short-context rates), else unpriced."""
    cfg = (pricing or {}).get("codex") or {}
    p = (cfg.get("models") or {}).get(model or "")
    if not p:
        return None, "unpriced"
    threshold = cfg.get("long_context_threshold_input_tokens", 0)
    if session_file is not None:
        total, n = 0.0, 0
        for _, ev in C.iter_jsonl(session_file):
            if ev and ev.get("type") == "token_usage_record":
                u = (ev.get("payload") or {}).get("usage")
                if isinstance(u, dict):
                    total += price_usage(u, p, threshold)
                    n += 1
        if n:
            return round(total, 4), "exact-per-response"
    if usage:
        return round(price_usage(usage, p, 0), 4), "lower-bound"
    return None, "no-usage"


def codex_runs(logdir: Path, by_task_round, since=None, until=None, tasks_dir=None, pricing=None):
    idx = codex_session_index()
    out = []
    for f in sorted(logdir.glob("*.jsonl")) if logdir.exists() else []:
        thread = None
        usage = None
        for _, ev in C.iter_jsonl(f):
            if not ev:
                continue
            if ev.get("type") == "thread.started":
                thread = ev.get("thread_id")
            elif ev.get("type") == "turn.completed" and isinstance(ev.get("usage"), dict):
                usage = ev["usage"]
        if thread is None and usage is None:
            continue
        tm = TASK_ID_RE.search(f.name)
        rm = re.search(r"-R(\d+)", f.name)
        task, rnd = (tm.group(1) if tm else None), (rm.group(1) if rm else None)
        model, source = None, None
        if thread and thread in idx:
            model, source = codex_model_from_session(idx[thread]), "codex-session"
        if not model:
            for ev in by_task_round.get((str(task), str(rnd)), []):
                m = MODEL_RE.search(str(ev.get("agent", "")) + " " + str(ev.get("summary", "")))
                if m:
                    model, source = m.group(1), "dispatch-event"
                    break
        declared = contract_model(tasks_dir, task) if tasks_dir else None
        if not model and declared:
            model, source = declared, "task-contract"
        usd, cost_method = codex_cost(model, usage, idx.get(thread) if thread else None, pricing)
        out.append({"log": f.name, "task": task, "round": rnd, "model": model, "model_source": source, "declared_model": declared,
                    "reference_usd": usd, "cost_method": cost_method,
                    "input": (usage or {}).get("input_tokens", 0), "output": (usage or {}).get("output_tokens", 0)})
    return out


# ------------------------------------------------------------------ main entry
def collect(root: Path, claude_dirs, codex_logdir: Path, since=None, until=None, detail=False,
            codex_home=None, codex_main=True) -> dict:
    jobs, tasks, runs, by_task_round, with_rounds = event_windows(C.collab_dir(root) / "events.ndjson")
    jw, tw = Windows(jobs), Windows(tasks)
    mains, subs = transcript_files(claude_dirs)
    # Main sessions of every agent with an adapter (IP-0007).
    sessions = {}
    for f in mains:
        sessions["claude:" + f.name] = claude_main_session(f, since, until)
    if codex_main:
        for f in codex_main_files(root, codex_home):
            sessions["codex:" + f.name] = codex_main_session(f, since, until)
    for calls_ in sessions.values():
        calls_.sort(key=lambda c: c["ts"])
        for c in calls_:
            c["jobs"], c["tasks"] = jw.containing(c["ts"]), tw.containing(c["ts"])
    attribute_sessions(sessions)
    validation = masked_validation(sessions)
    main_total = 0
    in_job = collections.Counter()  # main calls inside exactly one job window (monitoring, DET-ATTR-03)
    by_job = collections.Counter()
    job_bucket = collections.Counter()
    by_task_main = collections.Counter()      # IP-0006 time-window attribution (Claude only, kept for comparison)
    task_bucket = collections.Counter()
    claude_total = 0
    claude_by_job = collections.Counter()
    claude_job_bucket = collections.Counter()
    all_total = 0
    by_agent = collections.Counter()
    task_methods = collections.Counter()
    by_task_all = collections.defaultdict(collections.Counter)
    calls = []
    for calls_ in sessions.values():
        for c in calls_:
            tok, js, ts_ = c["tokens"], c["jobs"], c["tasks"]
            all_total += tok
            by_agent[c["agent"]] += tok
            if len(js) == 1:
                by_job[js[0]] += tok
                job_bucket["time-window"] += tok
                in_job["calls"] += 1
                in_job["tokens"] += tok
                in_job["exact"] += tok if c["task_method"] == "exact" else 0
            else:
                job_bucket["shared" if js else "none"] += tok
            task_methods[c["task_method"]] += tok
            if c["task"]:
                by_task_all[c["task"]][c["task_method"]] += tok
            if c["agent"] == "claude":
                claude_total += tok
                if len(js) == 1:
                    claude_by_job[js[0]] += tok
                    claude_job_bucket["time-window"] += tok
                else:
                    claude_job_bucket["shared" if js else "none"] += tok
                if len(ts_) == 1:
                    by_task_main[ts_[0]] += tok
                    task_bucket["time-window"] += tok
                else:
                    task_bucket["shared" if ts_ else "none"] += tok
            if detail:
                calls.append(c)
    main_total = all_total
    sub_records = [subagent_record(f, since, until) for f in subs]
    sub_total = sub_task_or_job = 0
    sub_by_task = collections.defaultdict(collections.Counter)
    sub_by_job = collections.Counter()
    sub_by_stage = collections.Counter()
    sub_unattr = 0
    for r in sub_records:
        sub_total += r["tokens"]
        sub_by_stage[r["stage"]] += r["tokens"]
        # Job: named in the prompt (exact), else the single job window containing the first call.
        js = jw.containing(r["first_ts"]) if r["first_ts"] else []
        r["job"], r["job_method"] = ((r["job_named"], "exact") if r["job_named"]
                                     else (js[0], "time-window") if len(js) == 1 else (None, "shared" if js else "none"))
        if r["job"]:
            sub_by_job[r["job"]] += r["tokens"]
        if r["task"]:
            sub_by_task[r["task"]][r["stage"]] += r["tokens"]
        else:
            sub_unattr += r["tokens"]
        if r["task"] or r["job"]:
            sub_task_or_job += r["tokens"]
    pricing = C.load_json(C.config_file(root, "pricing.json"), default=None)
    cx = codex_runs(codex_logdir, by_task_round, since, until, tasks_dir=C.collab_dir(root) / "tasks", pricing=pricing)
    # With a window, tasks and Codex runs count only when the task has events inside it (logs carry no time).
    in_win = {t for t, (lo, hi) in tasks.items() if (since is None or hi >= since) and (until is None or lo < until)}
    if since or until:
        cx = [r for r in cx if r["task"] in in_win]
    models = collections.defaultdict(collections.Counter)
    for r in cx:
        key = r["model"] or "unknown"
        models[key]["runs"] += 1
        models[key]["input"] += r["input"]
        models[key]["output"] += r["output"]
    per_task = collections.defaultdict(dict)
    for t in tasks:
        lo, hi = tasks[t]
        per_task[t]["span_seconds"] = int((hi - lo).total_seconds())
    for r in runs:
        t = str(r["task"])
        d = per_task[t]
        d["runs_timed"] = d.get("runs_timed", 0) + 1
        d["run_seconds"] = d.get("run_seconds", 0) + r["seconds"]
    for t, stages in sub_by_task.items():
        per_task[t]["subagent_tokens"] = sum(stages.values())
        per_task[t]["subagent_by_stage"] = dict(stages)
    for t, tok in by_task_main.items():
        per_task[t]["main_tokens_time_window"] = tok
    for t, methods in by_task_all.items():
        per_task[t]["main_tokens"] = sum(methods.values())
        per_task[t]["main_by_method"] = dict(methods)
    for r in cx:
        if r["task"]:
            d = per_task[r["task"]]
            d["codex_input"] = d.get("codex_input", 0) + r["input"]
            d["codex_output"] = d.get("codex_output", 0) + r["output"]
            if r["reference_usd"] is not None:
                d["codex_reference_usd"] = round(d.get("codex_reference_usd", 0) + r["reference_usd"], 4)
    cost_by_model = collections.defaultdict(lambda: collections.defaultdict(float))
    for r in cx:
        key = r["model"] or "unknown"
        cost_by_model[key][r["cost_method"]] += r["reference_usd"] or 0
        cost_by_model[key]["runs_" + r["cost_method"]] += 1
    task_ids = sorted(t for t in with_rounds if t in in_win)  # same population as metrics.py "tasks_with_rounds"
    out = {
        "methods": ("exact = record names the task (main call: its tool inputs name exactly one task); "
                    "propagated = unnamed main call between two calls of its session naming the same task; "
                    "time-window = inside exactly one job/task window from events; ambiguous = window disagrees with a nearby named call; "
                    "shared = several windows; none = no window"),
        # IP-0006 view: Claude main transcripts, task by time window only.
        "claude_main": {"tokens_total": claude_total, "job_buckets": dict(claude_job_bucket), "task_buckets": dict(task_bucket),
                        "by_job": dict(sorted(claude_by_job.items()))},
        # IP-0007 view: main sessions of every agent with an adapter, task by content first.
        "main_sessions": {"tokens_total": main_total, "sessions": len(sessions), "by_agent": dict(by_agent),
                          "job_buckets": dict(job_bucket), "task_buckets": dict(task_methods),
                          "by_job": dict(sorted(by_job.items())),
                          "propagate_max_gap_s": PROPAGATE_MAX_GAP_S,
                          "in_job": dict(in_job),
                          "masked_validation": dict(validation, min_predicted_for_rate=MONITOR_MIN_PREDICTED)},
        "claude_subagents": {"tokens_total": sub_total, "transcripts": len(sub_records), "unattributed_tokens": sub_unattr,
                             "by_stage": dict(sub_by_stage), "transcripts_with_task": sum(1 for r in sub_records if r["task"]),
                             "by_job": dict(sorted(sub_by_job.items())),
                             "job_methods": dict(collections.Counter(r["job_method"] for r in sub_records))},
        "codex_models": {m: dict(v) for m, v in sorted(models.items())},
        "codex_reference_cost": {
            "kind": "reference API cost from pricing.json codex section, NOT actual spend (subscription)",
            "methods": "exact-per-response = per-request usage priced with the long-context rule; lower-bound = run total at short-context rates (per-request sizes unknown); unpriced = model has no recorded price",
            "by_model": {m: {k: (round(v, 2) if not k.startswith("runs_") else int(v)) for k, v in d.items()} for m, d in sorted(cost_by_model.items())},
            "total_usd_exact": round(sum(r["reference_usd"] for r in cx if r["cost_method"] == "exact-per-response"), 2),
            "total_usd_lower_bound": round(sum(r["reference_usd"] for r in cx if r["cost_method"] == "lower-bound"), 2),
            "runs_unpriced": sum(1 for r in cx if r["reference_usd"] is None)},
        "codex_runs": len(cx), "codex_runs_with_model": sum(1 for r in cx if r["model"]),
        "codex_model_sources": dict(collections.Counter(r["model_source"] or "none" for r in cx)),
        # How often the contract's declared model matches the model the run really used (where both are known).
        "codex_contract_vs_actual": {
            "both_known": sum(1 for r in cx if r["declared_model"] and r["model_source"] == "codex-session"),
            "agree": sum(1 for r in cx if r["declared_model"] and r["model_source"] == "codex-session" and r["declared_model"] == r["model"])},
        "runs_timed": len(runs),
        "tasks": len(task_ids),
        "tasks_with_run_duration": sum(1 for t in task_ids if per_task[t].get("runs_timed")),
        "per_task": {t: per_task[t] for t in sorted(per_task)},
    }
    out["rates"] = {
        "subagent_tokens_attributed_rate": round((sub_total - sub_unattr) / sub_total, 4) if sub_total else None,
        # Revised metric approved by HUMAN_OWNER 2026-12-10 (IP-0006): job-level work counts when no single task applies.
        "subagent_tokens_attributed_task_or_job_rate": round(sub_task_or_job / sub_total, 4) if sub_total else None,
        "main_tokens_attributed_to_job_rate": round(job_bucket["time-window"] / main_total, 4) if main_total else None,
        # IP-0006: Claude main tokens whose time falls in exactly one task window.
        "main_tokens_attributed_to_task_rate": round(task_bucket["time-window"] / claude_total, 4) if claude_total else None,
        # IP-0007: main tokens of every agent attributed to one task (exact, propagated or time-window).
        "main_tokens_attributed_to_task_content_rate": (round(sum(task_methods[m] for m in SINGLE_TASK_METHODS) / main_total, 4)
                                                        if main_total else None),
        "main_tokens_task_exact_rate": round(task_methods["exact"] / main_total, 4) if main_total else None,
        # Monitoring for IP-0007 (DET-ATTR-03/04); None when the window holds too little task work to judge.
        "main_tokens_task_exact_in_jobs_rate": (round(in_job["exact"] / in_job["tokens"], 4)
                                                if in_job["calls"] >= MONITOR_MIN_CALLS and with_rounds and in_job["tokens"] else None),
        "main_task_masked_precision": (round(validation["correct"] / validation["predicted"], 4)
                                       if validation["predicted"] >= MONITOR_MIN_PREDICTED else None),
        "tasks_with_run_duration_rate": round(out["tasks_with_run_duration"] / len(task_ids), 4) if task_ids else None,
        "codex_runs_with_model_rate": round(out["codex_runs_with_model"] / len(cx), 4) if cx else None,
    }
    if detail:
        out["_calls"] = calls
        out["_subagents"] = sub_records
        out["_codex"] = cx
    return out
