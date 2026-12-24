#!/usr/bin/env python3
"""Collect development metrics from the files a collab project already has.

Usage:
  python scripts/collab/metrics.py collect [--label NAME] [--since DATE] [--until DATE]
         [--claude-dir auto|none|PATH ...] [--out FILE] [--quiet]
  python scripts/collab/metrics.py show [SNAPSHOT]

Sources (all optional, each recorded under "sources"):
  .ai-collab/events.ndjson            workflow events; executor runs by kind (section "executor_runs":
                                      clarification stop, first implementation, rework; stops by reason)
  git log                             commit mix
  .ai-collab/logs/*.jsonl             `codex exec --json` runs (token usage; per run kind when the log is found)
  ~/.claude/projects/<repo>/**.jsonl  Claude Code transcripts (token usage)
  .ai-collab/*DECISIONS.md            question and decision ledgers

Every value is a count or ID. Nothing from prompts, files or transcripts is
copied into the snapshot. Token figures are MEASURED from tool logs; Claude
usage is deduplicated by message id because the transcript repeats the usage
block for every content block of one message.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import os
import re
import sys

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _collab as C  # noqa: E402
from event import STOP_REASONS  # noqa: E402  (one vocabulary for the tool that writes it and the one that counts it)

SCHEMA = "collab-metrics/1"
TASK_RE = re.compile(r"\b(TASK-\d{3,}|TRIAL-\d{3,})\b")
CODEX_LOG_RE = re.compile(r"^(?P<task>(?:TASK|TRIAL)-\d{3,}(?:-R\d+)?)?.*?(?:-R(?P<round>\d+))?.*\.jsonl$")
QUESTION_RE = re.compile(r"\bQ(\d{1,4})\b")
QUESTION_TEXT_RE = re.compile(r"(?m)^\W{0,4}Q(\d{1,4})\s*[\.．:：)）]")
RECOMMEND_RE = re.compile(r"建議|推薦|\(recommended\)|recommended:|Recommended", re.I)
EVENT_ALIASES = {
    "merge.done": "task.merged", "merge.completed": "task.merged", "branch.merged": "task.merged",
    "executor.started": "agent.dispatched", "task.dispatched": "agent.dispatched",
    "agent.completed": "agent.exited", "arbitration": "arbitration.started",
}
QUESTION_EVENT_TYPES = {"intake.questions", "planning.questions", "question.asked"}
HUMAN_ANSWER_TYPES = {"human.decision", "human.answered", "human.accepted"}
FAILURE_PATTERNS = {
    "usage_limit": re.compile(r"usage limit|用量上限|quota|rate limit", re.I),
    "sandbox": re.compile(r"sandbox|沙箱", re.I),
    "denied": re.compile(r"\bdenied\b|擋下|拒絕", re.I),
    "timeout": re.compile(r"timeout|timed out|逾時|超時", re.I),
    "locked": re.compile(r"\block(ed)?\b|鎖住", re.I),
}
# A collab commit that corrects the protocol's own records (STATE, events, times, paths, worktree rows,
# hand-offs). Widened 2026-12-11 (HUMAN_OWNER, IP-0005): the old rule missed real fixes such as
# "fix ... STATE text lost to shell expansion" and "STATE 修正 ... 狀態文字". Product fixes recorded by a
# collab commit ("9 項修正", "P3 修正", "修正任務 TASK-004") do not name a record and do not match.
_RECORD = (r"(STATE|CONTEXT|BOARD|WORKTREES|Active Runs|Files Currently Touched|事件|時間|時刻|路徑|紀錄|文字|"
           r"\bevents?\b|\btimes?\b|\btimestamps?\b|\bpaths?\b|\brecords?\b|\btext\b|\bhandoff\b|接手)")
_FIX = r"(修正|補正|更正|\bfix(?:ed|es)?\b|\bcorrect(?:ed|s)?\b|\brepair(?:ed|s)?\b)"
# Widened 2026-12-14 (HUMAN_OWNER, IP-0005): a subject that ENDS with the fix word may name the record up to 30
# characters earlier ("STATE question number fix"). Not ending there, "CONTEXT digest AC15 feedback and fix tasks"
# records product fix tasks and must not match. Still a lower bound: a correction whose subject does not say so
# ("STATE next numbers") cannot be found from the subject.
BOOKKEEPING_FIX_RE = re.compile(rf"^collab:.*({_FIX}[^；;，,]{{0,40}}?{_RECORD}|{_RECORD}[^；;，,]{{0,12}}?{_FIX}"
                                rf"|{_RECORD}[^；;，,]{{0,30}}?{_FIX}\s*$)", re.I)


def in_window(ts, since, until) -> bool:
    if ts is None:
        return since is None and until is None
    if since and ts < since:
        return False
    if until and ts >= until:
        return False
    return True


def parse_day(text):
    return C.parse_day(text)


# ---------------------------------------------------------------- events
def known_event_types(root: Path) -> set:
    cfg = C.load_json(C.config_file(root, "event-types.json"), default=None)
    if isinstance(cfg, dict):
        return set(cfg.get("types", []))
    return set()


EVENT_ANOMALY_MIN_LINES = 50  # below this the per-100 rate is not reported (DET-EVT-02)
EVENT_WRITER_MIN_LINES = 50  # lines since the first line marked by event.py; below this no rate (DET-EVT-03)


def collect_events(root: Path, since, until) -> dict:
    path = C.collab_dir(root) / "events.ndjson"
    out = {"present": path.exists()}
    if not path.exists():
        return out
    import event as _event  # noqa: E402  (IP-0005: the same check as `event.py check`)
    chk = _event.check(root, path, since=since, until=until)
    out["event_anomaly_counts"] = {"lines": chk["lines"], "anomalies": chk["anomalies"],
                                   "parse_errors": len(chk["parse_errors"]), "bad_ts": len(chk["bad_ts"]),
                                   "unknown": sum(chk["unknown_types"].values()), "alias": sum(chk["alias_types"].values()),
                                   "missing_fields": len(chk["missing_fields"])}
    out["event_anomalies_per_100"] = (round(100 * chk["anomalies"] / chk["lines"], 3)
                                      if chk["lines"] >= EVENT_ANOMALY_MIN_LINES else None)
    # IP-0005 adoption: who wrote the lines since event.py started marking its own (framework 1.2.5).
    out["event_writer_counts"] = {"lines_since_mark": chk["lines_since_mark"], "tool_written": chk["tool_written"],
                                  "hand_written": len(chk["hand_written"])}
    out["event_tool_written_rate"] = (round(chk["tool_written"] / chk["lines_since_mark"], 4)
                                      if chk["lines_since_mark"] >= EVENT_WRITER_MIN_LINES else None)
    known = known_event_types(root)
    types = collections.Counter()
    bad = placeholder = backwards = 0
    rounds = collections.defaultdict(set)
    dispatch = collections.Counter()
    fail_kw = collections.Counter()
    clarifications = 0
    arbitration = 0
    review_outcomes = collections.Counter()
    q_events = answers = 0
    prev = None
    total = 0
    per_task_first_ts = {}
    asked = {}
    answered = {}
    for _, ev in C.iter_jsonl(path):
        if ev is None:
            bad += 1
            continue
        ts = C.parse_ts(ev.get("ts"))
        if ts is None:
            placeholder += 1
        elif prev is not None and ts < prev - dt.timedelta(minutes=1):
            backwards += 1
        if ts is not None:
            prev = ts if prev is None or ts > prev else prev
        if not in_window(ts, since, until):
            continue
        total += 1
        etype = str(ev.get("type") or ev.get("event") or "")
        types[etype] += 1
        summary = str(ev.get("summary", ""))
        task = ev.get("task")
        task = str(task) if task else None
        if task and ev.get("round") is not None:
            rounds[task].add(str(ev.get("round")))
        if task and etype in ("agent.dispatched", "task.dispatched", "executor.started"):
            dispatch[task] += 1
        if task and task not in per_task_first_ts and ts:
            per_task_first_ts[task] = ts
        if etype in ("agent.failed", "agent.retry", "job.blocked", "task.blocked", "verification.blocked", "agent.denied"):
            for name, rx in FAILURE_PATTERNS.items():
                if rx.search(summary):
                    fail_kw[name] += 1
        if "NEEDS_CLARIFICATION" in summary and etype in ("report.ready", "task.blocked", "agent.exited", "note"):
            clarifications += 1
        if etype.startswith("review.") and etype in ("review.ready", "review.passed", "review.failed"):
            if re.search(r"\bPASS\b", summary) and "NEEDS" not in summary:
                review_outcomes["pass"] += 1
            elif "NEEDS_ARBITRATION" in summary or "NEEDS_FIX" in summary or etype == "review.failed":
                review_outcomes["findings"] += 1
            else:
                review_outcomes["other"] += 1
        if "NEEDS_ARBITRATION" in summary or etype in ("review.arbitrated", "arbitration.started"):
            arbitration += 1
        if etype in QUESTION_EVENT_TYPES:
            q_events += 1
            if ev.get("q") is not None:
                asked[str(ev["q"])] = {"class": str(ev.get("class", "?")), "recommended": ev.get("recommended")}
        if etype == "human.answered" and ev.get("q") is not None:
            answered[str(ev["q"])] = ev.get("choice")
        if etype in HUMAN_ANSWER_TYPES:
            answers += 1
    by_class = collections.defaultdict(lambda: [0, 0])
    for q, a in asked.items():
        if q in answered and a.get("recommended"):
            by_class[a["class"]][0] += 1
            by_class[a["class"]][1] += str(answered[q]).strip().upper() == str(a["recommended"]).strip().upper()
    question_protocol = {
        "asked_with_protocol": len(asked), "answered": sum(1 for q in asked if q in answered),
        "accept_rate_by_class": {c: {"n": n, "accepted": k, "rate": round(k / n, 3)} for c, (n, k) in sorted(by_class.items())},
        "delegation_candidates": sorted(c for c, (n, k) in by_class.items() if c.upper().startswith("A") and n >= 30 and k / n >= 0.85),
    }
    canonical = {t for t in types if t not in EVENT_ALIASES}
    unknown = sorted(t for t in types if known and t not in known and t not in EVENT_ALIASES)
    tasks = [t for t in rounds if t.startswith(("TASK", "TRIAL"))]
    rounds_hist = collections.Counter(len(rounds[t]) for t in tasks)
    disp_hist = collections.Counter(dispatch.values())
    out.update({
        "events": total,
        "parse_errors": bad,
        "placeholder_or_bad_ts": placeholder,
        "ts_backwards_over_1min": backwards,  # includes executor streams merged with merge=union; noisy
        "event_types_distinct": len(types),
        "event_types_alias_used": sorted(t for t in types if t in EVENT_ALIASES),
        "event_types_unknown": unknown,
        "top_types": types.most_common(15),
        "tasks_with_rounds": len(tasks),
        "rounds_hist": dict(sorted(rounds_hist.items())),
        "multi_round_task_rate": round(sum(v for k, v in rounds_hist.items() if k >= 2) / len(tasks), 3) if tasks else None,
        "mean_rounds_per_task": round(sum(len(rounds[t]) for t in tasks) / len(tasks), 2) if tasks else None,
        "dispatch_hist": dict(sorted(disp_hist.items())),
        "mean_dispatch_per_task": round(sum(dispatch.values()) / len(dispatch), 2) if dispatch else None,
        "needs_clarification": clarifications,
        "arbitration_mentions": arbitration,
        "review_outcomes": dict(review_outcomes),
        "failure_keywords": dict(fail_kw),
        "question_events": q_events,
        "question_protocol": question_protocol,
        "human_answer_events": answers,
        "per_lane": lane_stats(root, {t: rounds[t] for t in tasks}, dispatch),
        "per_task_rounds": {t: len(rounds[t]) for t in sorted(tasks)},
        "per_task_dispatch": dict(sorted(dispatch.items())),
    })
    return out


# "Workflow lane: QUICK" field, or the task template's "## Workflow" section whose first line names the lane.
LANE_RE = re.compile(r"(?mi)^(?:\W*Workflow(?: lane)?\W*[:：]|##\s*Workflow(?: lane)?\s*\n+)\s*`?([A-Za-z_]+)")


def lane_stats(root: Path, rounds, dispatch) -> dict:
    """Group tasks by the `Workflow lane:` (or legacy `Workflow:`) field of their task file."""
    lanes = collections.defaultdict(list)
    tdir = C.collab_dir(root) / "tasks"
    for t in rounds:
        f = tdir / f"{t}.md"
        lane = "unrecorded"
        if f.exists():
            m = LANE_RE.search(C.read_text(f))
            if m:
                lane = m.group(1).upper()
        lanes[lane].append(t)
    return {lane: {"tasks": len(ts), "mean_rounds": round(sum(len(rounds[t]) for t in ts) / len(ts), 2),
                   "mean_dispatch": round(sum(dispatch.get(t, 0) for t in ts) / len(ts), 2)}
            for lane, ts in sorted(lanes.items())}


# ---------------------------------------------------------------- git
def collect_git(root: Path, since, until) -> dict:
    args = ["log", "--no-merges", "--format=%cI%x09%s"]
    raw = C.git(root, *args)
    if not raw:
        return {"present": False}
    kinds = collections.Counter()
    merges = C.git(root, "log", "--merges", "--format=%cI")
    merge_n = sum(1 for l in merges.splitlines() if in_window(C.parse_ts(l.strip()), since, until))
    fixes = []
    for line in raw.splitlines():
        if "\t" not in line:
            continue
        ts_s, subj = line.split("\t", 1)
        if not in_window(C.parse_ts(ts_s), since, until):
            continue
        if subj.lower().startswith("collab"):
            kinds["collab"] += 1
            if BOOKKEEPING_FIX_RE.search(subj):
                kinds["collab_bookkeeping_fix"] += 1
        elif TASK_RE.match(subj):
            kinds["task_code"] += 1
        elif subj.lower().startswith("design"):
            kinds["design"] += 1
        else:
            kinds["other"] += 1
    code = kinds["task_code"] or 0
    return {
        "present": True,
        "commits_non_merge": sum(kinds.values()),
        "merges": merge_n,
        "kinds": dict(kinds),
        "collab_to_code_ratio": round(kinds["collab"] / code, 2) if code else None,
    }


# ---------------------------------------------------------------- ledgers
def collect_ledgers(root: Path) -> dict:
    cdir = C.collab_dir(root)
    sizes = {}
    for p in sorted(cdir.glob("*.md")) + [cdir / "events.ndjson"]:
        if p.exists():
            sizes[p.name] = p.stat().st_size
    qids = set()
    letters = {}
    decider = collections.Counter()
    for name in ("DECISIONS.md", "UI-DECISIONS.md"):
        p = cdir / name
        if not p.exists():
            continue
        text = C.read_text(p)
        qids.update(int(q) for q in QUESTION_RE.findall(text))
        for q, a in re.findall(r"\bQ(\d{1,4})\.([A-Z])\b", text):
            letters.setdefault(int(q), a)
        for line in text.splitlines():
            m = re.match(r"\|\s*(U?D)-\d{4}\s*\|", line)
            if not m:
                continue
            cells = [c.strip() for c in line.split("|")]
            who = next((c for c in cells if c.startswith(("HUMAN_OWNER", "ORCHESTRATOR"))), "")
            decider[(m.group(1), "HUMAN_OWNER" if who.startswith("HUMAN") else ("ORCHESTRATOR" if who else "?"))] += 1
    tier0 = sum(sizes.get(n, 0) for n in ("STATE.md", "CONTEXT.md"))
    return {
        "bytes": sizes,
        "tier0_bytes": tier0,
        "largest": sorted(sizes.items(), key=lambda kv: -kv[1])[:6],
        "question_ids_distinct": len(qids),
        "question_id_max": max(qids) if qids else 0,
        "answer_letters": dict(collections.Counter(letters.values())),
        "answer_A_rate": round(sum(1 for v in letters.values() if v == "A") / len(letters), 3) if letters else None,
        "decisions_by_decider": {f"{k[0]}:{k[1]}": v for k, v in sorted(decider.items())},
    }


# ---------------------------------------------------------------- codex
def codex_log_record(f: Path):
    """Usage and item counts of one `codex exec --json` log; None when the file is not such a log."""
    usage = None
    failed = False
    items = collections.Counter()
    out_bytes = 0
    max_out = 0
    for _, ev in C.iter_jsonl(f):
        if ev is None:
            continue
        t = ev.get("type")
        if t == "turn.completed" and isinstance(ev.get("usage"), dict):
            usage = ev["usage"]
        elif t in ("turn.failed", "error"):
            failed = True
        elif t == "item.completed" and isinstance(ev.get("item"), dict):
            it = ev["item"]
            items[it.get("type")] += 1
            if it.get("type") == "command_execution":
                n = len(it.get("aggregated_output") or "")
                out_bytes += n
                max_out = max(max_out, n)
    if usage is None and not items:
        return None
    m = TASK_RE.search(f.name)
    rm = re.search(r"-R(\d+)", f.name)
    return {
        "log": f.name, "task": m.group(1) if m else None, "round": int(rm.group(1)) if rm else None,
        "failed": failed or usage is None,
        "input": (usage or {}).get("input_tokens", 0),
        "cached": (usage or {}).get("cached_input_tokens", 0),
        "output": (usage or {}).get("output_tokens", 0),
        "reasoning": (usage or {}).get("reasoning_output_tokens", 0),
        "commands": items.get("command_execution", 0),
        "file_changes": items.get("file_change", 0),
        "cmd_output_bytes": out_bytes, "max_cmd_output_bytes": max_out,
    }


def collect_codex(root: Path, since, until, logdir=None) -> dict:
    logdir = Path(logdir) if logdir else C.collab_dir(root) / "logs"
    files = sorted(logdir.glob("*.jsonl")) if logdir.exists() else []
    runs = []
    for f in files:
        mtime = dt.datetime.fromtimestamp(f.stat().st_mtime).astimezone()
        if not in_window(mtime, since, until):
            continue
        rec = codex_log_record(f)
        if rec is not None:  # None: not a codex run log
            runs.append(rec)
    ok = [r for r in runs if not r["failed"]]
    tot = lambda k: sum(r[k] for r in runs)  # noqa: E731
    per_task = collections.defaultdict(lambda: collections.Counter())
    for r in runs:
        if r["task"]:
            for k in ("input", "cached", "output", "reasoning", "cmd_output_bytes"):
                per_task[r["task"]][k] += r[k]
            per_task[r["task"]]["runs"] += 1
    return {
        "present": bool(runs),
        "runs": len(runs),
        "failed_or_incomplete_runs": len(runs) - len(ok),
        "input_tokens": tot("input"), "cached_input_tokens": tot("cached"),
        "uncached_input_tokens": tot("input") - tot("cached"),
        "output_tokens": tot("output"), "reasoning_output_tokens": tot("reasoning"),
        "cache_hit_rate": round(tot("cached") / tot("input"), 4) if tot("input") else None,
        "median_input_per_run": C.median(r["input"] for r in ok),
        "median_uncached_per_run": C.median(r["input"] - r["cached"] for r in ok),
        "p90_input_per_run": C.percentile((r["input"] for r in ok), 90),
        "median_commands_per_run": C.median(r["commands"] for r in ok),
        "cmd_output_bytes_total": tot("cmd_output_bytes"),
        "median_cmd_output_bytes_per_run": C.median(r["cmd_output_bytes"] for r in ok),
        "top_runs": sorted(({k: r[k] for k in ("log", "input", "cached", "output", "commands", "cmd_output_bytes")} for r in ok), key=lambda r: -r["input"])[:8],
        "per_task": {t: dict(v) for t, v in sorted(per_task.items())},
    }


# ---------------------------------------------------------------- executor runs
# IP-0002 option D (framework 1.2.6). The round counters in "events" mix three things: a run that stopped to ask,
# the first implementation of a task, and rework after it. Here every executor run gets one kind from its exit
# event, and a stop counts once per run (events.needs_clarification counts every event that carries the words:
# 17 for the pilot's stops after the trial, where the executor's report.ready and the exit event both say it).
RUN_START_TYPES = {"agent.dispatched", "task.dispatched", "executor.started"}
RUN_END_TYPES = {"agent.exited", "agent.completed", "agent.failed", "agent.not_started"}
RUN_REPORT_TYPES = {"report.ready", "task.blocked"}  # written by the executor inside its own run
RUN_STATUS_RE = re.compile(r"\b(NEEDS_CLARIFICATION|REPORT_READY|BLOCKED)\b")
RUN_OUTCOME = {"NEEDS_CLARIFICATION": "stop", "REPORT_READY": "ready", "BLOCKED": "blocked"}
RUN_KINDS = ("stop", "first_implementation", "rework", "blocked", "failed", "unknown", "open", "not_started")
RUN_REPORT_SLACK = dt.timedelta(minutes=2)  # the executor's last event may land just after the exit event's time


def _is_executor_dispatch(ev: dict, etype: str) -> bool:
    role = str(ev.get("role") or "").upper()
    if role:
        return role == "EXECUTOR"
    return etype == "executor.started" or "executor" in str(ev.get("run") or "").lower()  # older logs carry no role


def _stated_status(events):
    """The `status` field of the first event that has a known one, else the first status word in a summary."""
    for e in events:
        s = str(e.get("status") or "").upper()
        if s in RUN_OUTCOME:
            return s, "field"
    for e in events:
        m = RUN_STATUS_RE.search(str(e.get("summary", "")))
        if m:
            return m.group(1), "summary"
    return None, None


def executor_runs(root: Path) -> list:
    """Every executor run of the event log, in dispatch order, labelled from its exit event.

    outcome  stop / ready / blocked, from the run's status: the exit event (`agent.exited`), else the executor's
             own `report.ready` written inside the run. Without a status: `failed` after an `agent.failed`,
             `unknown` after an exit that names none, `open` when the run has no exit event.
    kind     stop = the run ended NEEDS_CLARIFICATION; first_implementation = the task's first run that ended
             REPORT_READY; rework = a later one; every other outcome is its own kind.
    reason   of a stop (scope / spec / other): the exit event's `reason`, else the executor's; None when absent.
    """
    path = C.collab_dir(root) / "events.ndjson"
    runs, ends, reports = {}, collections.defaultdict(list), collections.defaultdict(list)
    for n, ev in (C.iter_jsonl(path) if path.exists() else ()):
        if ev is None:
            continue
        etype = str(ev.get("type") or ev.get("event") or "")
        run, task = str(ev.get("run") or ""), str(ev.get("task") or "")
        if etype in RUN_START_TYPES:
            if not task or not _is_executor_dispatch(ev, etype):
                continue
            run = run or f"{task}-R{ev.get('round')}-executor#{n}"
            if run not in runs:  # a line repeated by a merge keeps its first copy
                runs[run] = {"run": run, "task": task, "round": ev.get("round"), "ts": C.parse_ts(ev.get("ts")),
                             "line": n, "log": ev.get("log")}
        elif etype in RUN_END_TYPES and run:
            ends[run].append(ev)
        elif etype in RUN_REPORT_TYPES and task and str(ev.get("actor")) == "EXECUTOR":
            reports[task].append(ev)
    order = list(runs.values())
    by_task = collections.defaultdict(list)
    for r in order:
        by_task[r["task"]].append(r)
    implemented = set()
    for r in order:
        exits = ends.get(r["run"], [])
        end_ts = [t for t in (C.parse_ts(e.get("ts")) for e in exits) if t]
        nxt = [x["ts"] for x in by_task[r["task"]] if x["line"] > r["line"] and x["ts"]]
        hi = max(end_ts) + RUN_REPORT_SLACK if end_ts else None
        if nxt and (hi is None or min(nxt) < hi):
            hi = min(nxt)  # the task's next dispatch closes this run's window
        own = []
        for e in reports.get(r["task"], []):
            ts = C.parse_ts(e.get("ts"))
            if (str(e.get("round")) == str(r["round"]) and ts is not None
                    and (r["ts"] is None or ts >= r["ts"]) and (hi is None or ts <= hi)):
                own.append(e)
        own.reverse()  # the executor's last word first
        status, how = _stated_status(exits)
        source = "exit-" + how if status else None
        if status is None:
            status, how = _stated_status(own)
            source = "report-" + how if status else None
        if exits and all((e.get("type") or e.get("event")) == "agent.not_started" for e in exits):
            outcome, source = "not_started", None
        elif status:
            outcome = RUN_OUTCOME[status]
        else:
            outcome = ("failed" if any(str(e.get("type")) == "agent.failed" for e in exits)
                       else "unknown" if exits else "open")
        r.update({"outcome": outcome, "status_source": source, "kind": outcome, "reason": None, "reason_source": None,
                  "stop_phase": None})
        if outcome == "stop":
            stated = [(str(e["reason"]).strip().lower(), src) for src, evs in (("exit", exits), ("report", own))
                      for e in evs if e.get("reason") not in (None, "")]
            valid = [x for x in stated if x[0] in STOP_REASONS]
            if stated:
                r["reason"], r["reason_source"] = (valid or stated)[0]
            r["stop_phase"] = "after_first_implementation" if r["task"] in implemented else "before_first_implementation"
        elif outcome == "ready":
            r["kind"] = "rework" if r["task"] in implemented else "first_implementation"
            implemented.add(r["task"])
    return order


def collect_executor_runs(root: Path, since, until, logdir=None) -> dict:
    """Executor runs dispatched in the window, by kind, per task and with the tokens of their Codex logs.

    Kinds use the whole log (a task's first implementation may predate the window). Tokens are joined by the
    dispatch event's `log` path, else by `<run id>.jsonl`; a run without such a log has no tokens here."""
    logdir = Path(logdir) if logdir else C.collab_dir(root) / "logs"
    sel = [r for r in executor_runs(root) if in_window(r["ts"], since, until)]
    out = {"present": bool(sel)}
    if not sel:
        return out
    for r in sel:
        log = str(r.get("log") or "")
        name = re.split(r"[\\/]", log)[-1] if log.endswith(".jsonl") else r["run"] + ".jsonl"
        f = logdir / name
        rec = codex_log_record(f) if "#" not in name and f.is_file() else None
        r["tokens"] = {k: rec[k] for k in ("input", "cached", "output")} if rec else None
    tasks = sorted({r["task"] for r in sel})
    n = len(tasks)
    by_kind = collections.Counter(r["kind"] for r in sel)
    per_task = {t: collections.Counter() for t in tasks}
    for r in sel:
        per_task[r["task"]]["runs"] += 1
        per_task[r["task"]][r["kind"]] += 1
    stops = [r for r in sel if r["kind"] == "stop"]
    by_reason = collections.Counter(r["reason"] if r["reason"] in STOP_REASONS else "unrecorded" if r["reason"] is None else "invalid"
                                    for r in stops)
    recorded = sum(by_reason[k] for k in STOP_REASONS)
    stops_by_task = collections.Counter(r["task"] for r in stops)
    total_in = sum(r["tokens"]["input"] for r in sel if r["tokens"])
    tok = {}
    for kind in RUN_KINDS:
        rs = [r for r in sel if r["kind"] == kind]
        logged = [r["tokens"] for r in rs if r["tokens"]]
        if rs:
            tok[kind] = {"runs": len(rs), "runs_with_log": len(logged),
                         "input_tokens": sum(t["input"] for t in logged), "cached_input_tokens": sum(t["cached"] for t in logged),
                         "output_tokens": sum(t["output"] for t in logged),
                         "input_share": round(sum(t["input"] for t in logged) / total_in, 4) if total_in else None,
                         "median_input_per_run": C.median(t["input"] for t in logged) if logged else None}
    out.update({
        "rule": ("one kind per executor run, from its exit event: stop = ended NEEDS_CLARIFICATION; first_implementation = the "
                 "task's first run that ended REPORT_READY; rework = a later one; blocked / failed / unknown / open otherwise"),
        "runs": len(sel),
        "tasks": n,  # tasks with at least one executor run dispatched in the window
        "by_kind": {k: by_kind[k] for k in RUN_KINDS if by_kind[k] or k in RUN_KINDS[:3]},
        "stops": {
            "runs": len(stops),
            "before_first_implementation": sum(1 for r in stops if r["stop_phase"] == "before_first_implementation"),
            "after_first_implementation": sum(1 for r in stops if r["stop_phase"] == "after_first_implementation"),
            "tasks_with_stop": len(stops_by_task),
            "max_per_task": max(stops_by_task.values()) if stops_by_task else 0,
            "by_reason": {k: by_reason[k] for k in STOP_REASONS + ("unrecorded", "invalid") if by_reason[k] or k in STOP_REASONS},
            "reason_sources": dict(collections.Counter(r["reason_source"] or "none" for r in stops)),
        },
        "stops_per_task": round(len(stops) / n, 3),
        # Per reason only when every stop carries a valid one: a partial split would understate each reason.
        "stops_per_task_by_reason": ({k: round(by_reason[k] / n, 3) for k in STOP_REASONS}
                                     if stops and recorded == len(stops) else None),
        "stop_reason_recorded_rate": round(recorded / len(stops), 4) if stops else None,
        "rework_runs_per_task": round(by_kind["rework"] / n, 3),
        "runs_per_task": round(len(sel) / n, 3),
        "tasks_with_stop_rate": round(len(stops_by_task) / n, 3),
        "single_run_task_rate": round(sum(1 for c in per_task.values() if c["runs"] == 1 and c["first_implementation"] == 1) / n, 3),
        "status_sources": dict(collections.Counter(r["status_source"] or "none" for r in sel)),
        "tokens": {"source": "codex exec --json logs, joined by the run's log path or run id",
                   "runs_with_log": sum(1 for r in sel if r["tokens"]), "input_tokens": total_in, "by_kind": tok},
        "per_task": {t: dict(c) for t, c in per_task.items()},
        "per_run": [{"run": r["run"], "task": r["task"], "round": r["round"], "kind": r["kind"], "stop_phase": r["stop_phase"],
                     "reason": r["reason"], "input_tokens": r["tokens"]["input"] if r["tokens"] else None} for r in sel],
    })
    return out


# ---------------------------------------------------------------- claude
def mangle(path: Path) -> str:
    return re.sub(r"[:\\/.]", "-", str(path))


def claude_dirs(root: Path, spec: list) -> list:
    if spec == ["none"]:
        return []
    dirs = []
    for s in spec:
        if s != "auto":
            dirs.append(Path(s))
            continue
        base = Path(os.path.expanduser("~")) / ".claude" / "projects"
        if not base.exists():
            continue
        want = mangle(root).lower()
        for d in base.iterdir():
            name = d.name.lower()
            if d.is_dir() and (name == want or name.startswith(want + "--worktrees-")):
                dirs.append(d)
    return dirs


def collect_claude(root: Path, spec: list, since, until, global_q: bool = False) -> dict:
    dirs = claude_dirs(root, spec)
    if not dirs:
        return {"present": False}
    by = collections.defaultdict(collections.Counter)
    sessions = []
    tools = collections.Counter()
    q_seen = {}
    files = 0
    for d in dirs:
        for f in d.rglob("*.jsonl"):
            files += 1
            is_sub = "subagents" in f.parts
            seen = set()
            ctx = []
            out_tok = 0
            compactions = 0
            first = last = None
            for _, ev in C.iter_jsonl(f):
                if ev is None:
                    continue
                ts = C.parse_ts(ev.get("timestamp"))
                if ev.get("isCompactSummary"):
                    compactions += 1
                msg = ev.get("message")
                if ev.get("type") != "assistant" or not isinstance(msg, dict):
                    continue
                if not in_window(ts, since, until):
                    continue
                first = first or ts
                last = ts or last
                content = msg.get("content") if isinstance(msg.get("content"), list) else []
                for c in content:
                    if not isinstance(c, dict):
                        continue
                    if c.get("type") == "tool_use":
                        tools[c.get("name")] += 1
                    elif c.get("type") == "text" and not is_sub:
                        text = c.get("text") or ""
                        for m in QUESTION_TEXT_RE.finditer(text):
                            # Projects that number questions globally (Q-ids in the decision ledgers)
                            # repeat a question across sessions; otherwise numbering restarts per session.
                            q = int(m.group(1)) if global_q else (f.stem, int(m.group(1)))
                            if q not in q_seen:
                                window = text[m.start(): m.start() + 900]
                                q_seen[q] = bool(RECOMMEND_RE.search(window))
                usage = msg.get("usage")
                mid = msg.get("id")
                if not isinstance(usage, dict) or mid in seen or msg.get("model") == "<synthetic>":
                    continue
                seen.add(mid)
                i = usage.get("input_tokens") or 0
                cr = usage.get("cache_read_input_tokens") or 0
                cw = usage.get("cache_creation_input_tokens") or 0
                o = usage.get("output_tokens") or 0
                key = f"{msg.get('model')}|{'subagent' if is_sub else 'main'}"
                b = by[key]
                b["calls"] += 1
                b["input_tokens"] += i
                b["cache_read_input_tokens"] += cr
                b["cache_creation_input_tokens"] += cw
                b["output_tokens"] += o
                ctx.append(i + cr + cw)
                out_tok += o
            if ctx and not is_sub:
                sessions.append({
                    "session": f.stem[:8], "calls": len(ctx),
                    "mean_context": int(sum(ctx) / len(ctx)), "max_context": max(ctx),
                    "context_tokens_total": sum(ctx), "output_tokens": out_tok,
                    "compactions": compactions,
                    "start": first.date().isoformat() if first else None,
                    "end": last.date().isoformat() if last else None,
                })
    main_calls = [s for s in sessions]
    all_ctx_calls = sum(s["calls"] for s in main_calls)
    weighted_ctx = sum(s["mean_context"] * s["calls"] for s in main_calls)
    return {
        "present": True,
        "transcript_files": files,
        "by_model_role": {k: dict(v) for k, v in sorted(by.items())},
        "main_sessions": len(sessions),
        "main_calls": all_ctx_calls,
        "main_call_weighted_mean_context": int(weighted_ctx / all_ctx_calls) if all_ctx_calls else None,
        "main_session_mean_context_median": C.median(s["mean_context"] for s in sessions),
        "main_sessions_over_200k_mean": sum(1 for s in sessions if s["mean_context"] > 200_000),
        "sessions_top": sorted(sessions, key=lambda s: -s["context_tokens_total"])[:10],
        "tool_calls_top": tools.most_common(12),
        "questions_seen": len(q_seen),
        "questions_with_recommendation": sum(1 for v in q_seen.values() if v),
        "question_recommendation_rate": round(sum(1 for v in q_seen.values() if v) / len(q_seen), 3) if q_seen else None,
    }


# ---------------------------------------------------------------- cost
def reference_cost(root: Path, claude: dict) -> dict:
    """Equivalent API cost of measured Claude usage. REFERENCE ONLY (not actual spend)."""
    pricing = C.load_json(C.config_file(root, "pricing.json"), default=None)
    if not pricing or not claude.get("present"):
        return {"present": False}
    mult = pricing["cache_write_multiplier"][pricing.get("cache_write_ttl_assumed", "1h")]
    out = {"kind": "reference API cost, not actual spend", "source": pricing.get("source"), "by_model_role": {}, "unpriced": []}
    total = 0.0
    for key, u in claude.get("by_model_role", {}).items():
        model = key.split("|")[0]
        p = pricing["models"].get(model)
        if not p or p.get("cache_read") is None:
            out["unpriced"].append(key)
            continue
        cost = (u.get("input_tokens", 0) * p["input"] + u.get("cache_creation_input_tokens", 0) * p["input"] * mult
                + u.get("cache_read_input_tokens", 0) * p["cache_read"] + u.get("output_tokens", 0) * p["output"]) / 1e6
        parts = {"cache_read": round(u.get("cache_read_input_tokens", 0) * p["cache_read"] / 1e6, 2),
                 "cache_write": round(u.get("cache_creation_input_tokens", 0) * p["input"] * mult / 1e6, 2),
                 "output": round(u.get("output_tokens", 0) * p["output"] / 1e6, 2)}
        out["by_model_role"][key] = {"usd": round(cost, 2), **parts}
        total += cost
    out["total_usd"] = round(total, 2)
    return out


# ---------------------------------------------------------------- main
def collect(args) -> dict:
    root = C.repo_root(args.repo)
    since = parse_day(args.since)
    until = parse_day(args.until)
    snap = {
        "schema": SCHEMA,
        "generated_at": C.iso_now(),
        "label": args.label,
        "repo": root.name,
        "head": C.git(root, "rev-parse", "--short", "HEAD").strip() or None,
        "framework": C.framework_info(root),
        "window": {"since": args.since, "until": args.until},
        "provenance": "MEASURED from local files; see each section's source. Derived ratios are computed from measured counts.",
        "events": collect_events(root, since, until),
        "git": collect_git(root, since, until),
        "ledgers": collect_ledgers(root),
        "codex": collect_codex(root, since, until, args.codex_logs),
        "executor_runs": collect_executor_runs(root, since, until, args.codex_logs),
    }
    snap["claude"] = collect_claude(root, args.claude_dir or ["auto"], since, until,
                                    global_q=snap["ledgers"].get("question_ids_distinct", 0) > 0)
    snap["reference_cost"] = reference_cost(root, snap["claude"])
    import attribution  # noqa: E402  (IP-0006: join tool usage with job/task/stage/model)
    snap["attribution"] = attribution.collect(
        root, claude_dirs(root, args.claude_dir or ["auto"]),
        Path(args.codex_logs) if args.codex_logs else C.collab_dir(root) / "logs", since, until)
    return snap


def fmt(n):
    if n is None:
        return "n/a"
    if isinstance(n, float):
        return f"{n:.3g}"
    if isinstance(n, int) and abs(n) >= 10_000:
        for unit, div in (("B", 1e9), ("M", 1e6), ("K", 1e3)):
            if abs(n) >= div:
                return f"{n / div:.2f}{unit}"
    return str(n)


def show(snap: dict) -> str:
    e, g, l, x, c = (snap.get(k, {}) for k in ("events", "git", "ledgers", "codex", "claude"))
    lines = [f"# metrics {snap.get('repo')} @ {snap.get('head')} ({snap.get('label') or 'unlabelled'}, framework {snap.get('framework', {}).get('version')})"]
    if e.get("present"):
        lines.append(f"workflow: tasks={e.get('tasks_with_rounds')} mean_rounds={e.get('mean_rounds_per_task')} multi_round_rate={fmt(e.get('multi_round_task_rate'))} "
                     f"mean_dispatch={e.get('mean_dispatch_per_task')} needs_clarification={e.get('needs_clarification')} failures={e.get('failure_keywords')}")
        lines.append(f"events: n={e.get('events')} types={e.get('event_types_distinct')} aliases={len(e.get('event_types_alias_used', []))} "
                     f"bad_ts={e.get('placeholder_or_bad_ts')} backwards_ts={e.get('ts_backwards_over_1min')} parse_errors={e.get('parse_errors')}")
    er = snap.get("executor_runs") or {}
    if er.get("present"):
        st, tk = er["stops"], er["tokens"]["by_kind"]
        share = "/".join(fmt((tk.get(k) or {}).get("input_share")) for k in RUN_KINDS[:3])
        lines.append(f"executor runs: n={er['runs']} tasks={er['tasks']} kinds={er['by_kind']} stops/task={er['stops_per_task']} "
                     f"(before first implementation {st['before_first_implementation']}, reasons {st['by_reason']}) "
                     f"rework/task={er['rework_runs_per_task']} single-run tasks={fmt(er['single_run_task_rate'])} "
                     f"input share stop/first/rework={share}")
    if g.get("present"):
        lines.append(f"git: {g.get('kinds')} collab/code={g.get('collab_to_code_ratio')}")
    if l:
        lines.append(f"ledgers: questions={l.get('question_ids_distinct')} answer_A_rate={fmt(l.get('answer_A_rate'))} deciders={l.get('decisions_by_decider')} largest={[(k, fmt(v)) for k, v in l.get('largest', [])[:4]]}")
    if x.get("present"):
        lines.append(f"codex: runs={x['runs']} failed={x['failed_or_incomplete_runs']} input={fmt(x['input_tokens'])} uncached={fmt(x['uncached_input_tokens'])} "
                     f"output={fmt(x['output_tokens'])} median_input/run={fmt(x['median_input_per_run'])} median_uncached/run={fmt(x['median_uncached_per_run'])} "
                     f"cmd_output={fmt(x['cmd_output_bytes_total'])}B")
    if c.get("present"):
        lines.append(f"claude: sessions={c['main_sessions']} main_calls={c['main_calls']} weighted_mean_ctx={fmt(c['main_call_weighted_mean_context'])} "
                     f"sessions_mean_ctx>200K={c['main_sessions_over_200k_mean']} questions={c['questions_seen']} rec_rate={fmt(c['question_recommendation_rate'])}")
        for k, v in c["by_model_role"].items():
            lines.append(f"  {k}: calls={v.get('calls')} cache_read={fmt(v.get('cache_read_input_tokens'))} cache_write={fmt(v.get('cache_creation_input_tokens'))} out={fmt(v.get('output_tokens'))}")
    at = snap.get("attribution") or {}
    if at.get("rates"):
        r = at["rates"]
        lines.append(f"attribution: subagent->task {fmt(r.get('subagent_tokens_attributed_rate'))} "
                     f"subagent->task-or-job {fmt(r.get('subagent_tokens_attributed_task_or_job_rate'))} main->job {fmt(r.get('main_tokens_attributed_to_job_rate'))} "
                     f"main->task window {fmt(r.get('main_tokens_attributed_to_task_rate'))} "
                     f"main->task content {fmt(r.get('main_tokens_attributed_to_task_content_rate'))} tasks timed {fmt(r.get('tasks_with_run_duration_rate'))} "
                     f"codex model known {fmt(r.get('codex_runs_with_model_rate'))} models={list(at.get('codex_models', {}))}")
        cc = at.get("codex_reference_cost") or {}
        if cc:
            lines.append(f"codex reference API cost (NOT actual spend): exact ${cc.get('total_usd_exact')} + lower-bound ${cc.get('total_usd_lower_bound')}; "
                         f"unpriced runs {cc.get('runs_unpriced')}")
    rc = snap.get("reference_cost") or {}
    if rc.get("total_usd") is not None:
        lines.append(f"reference API cost (NOT actual spend): ${rc['total_usd']:,} ("
                     + ", ".join(f"{k} ${v['usd']:,}" for k, v in rc["by_model_role"].items()) + ")"
                     + (f"; unpriced: {rc['unpriced']}" if rc.get("unpriced") else ""))
    return "\n".join(lines)


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("collect")
    a.add_argument("--repo", default=None)
    a.add_argument("--label", default=None)
    a.add_argument("--since", default=None, help="YYYY-MM-DD or ISO timestamp (inclusive)")
    a.add_argument("--until", default=None, help="YYYY-MM-DD or ISO timestamp (exclusive)")
    a.add_argument("--claude-dir", action="append", default=None, help="auto (default), none, or a transcript folder; repeatable")
    a.add_argument("--codex-logs", default=None, help="folder of codex exec --json logs (default .ai-collab/logs; a worktree can point at the main checkout's)")
    a.add_argument("--out", default=None)
    a.add_argument("--quiet", action="store_true")
    s = sub.add_parser("show")
    s.add_argument("snapshot", nargs="?")
    args = ap.parse_args(argv)
    if args.cmd == "collect":
        snap = collect(args)
        root = C.repo_root(args.repo)
        out = Path(args.out) if args.out else C.ledger_dir(root) / "metrics" / f"snapshot-{C.now_local():%Y%m%d-%H%M%S}{('-' + args.label) if args.label else ''}.json"
        C.write_json(out, snap)
        if not args.quiet:
            print(show(snap))
        print(f"snapshot: {out}")
        return 0
    path = Path(args.snapshot) if args.snapshot else max((C.ledger_dir(C.repo_root()) / "metrics").glob("snapshot-*.json"), key=lambda p: p.stat().st_mtime)
    print(show(C.load_json(path)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
