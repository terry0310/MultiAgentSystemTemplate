#!/usr/bin/env python3
"""Append or check events in .ai-collab/events.ndjson without hand-written JSON.

Usage:
  python scripts/collab/event.py add TYPE "summary" [--task T] [--job J] [--round N]
         [--actor ROLE] [--set key=value ...] [--allow-new] [--file PATH]
  python scripts/collab/event.py denial CAUSE --job J [--task T --round N --run ID --role ROLE --agent ID]
         [--stage STAGE] [--started VALUE] [--transferred VALUE] [--side-effects VALUE] [--file PATH]
  python scripts/collab/event.py check [--file PATH] [--strict] [--job J] [--since D] [--until D]

`add` stamps the CURRENT local time itself (never an estimate), rewrites known
aliases to the canonical type from .ai-collab/improve/event-types.json, refuses
unknown types unless --allow-new, marks the line as its own (`"via":"event.py"`)
and appends it atomically. Write the event when the action has happened; to
record a plan, use STATE.md instead.

An event that states a clarification stop (`--set status=NEEDS_CLARIFICATION`)
must say why: `--set reason=scope|spec|other`. A `report.ready` or `agent.exited`
whose summary says NEEDS_CLARIFICATION is refused without the `status` field.

`check` reports parse errors, unparseable timestamps, unknown or alias types and
missing required fields (the anomalies), and counts hand-written lines: lines
without the mark that come after the first marked line of the file (older lines
predate the mark and are not judged). Exit code 1 with --strict when an anomaly
or a hand-written line is found.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _collab as C  # noqa: E402

REQUIRED = ("ts", "type", "actor", "summary")
# Mark of a line written by `add` (framework 1.2.5, IP-0005): in the pilot the orchestrator kept appending
# events with printf, and nothing in the log told those lines from the tool's.
VIA_KEY, VIA = "via", "event.py"
ACTORS = {"ORCHESTRATOR", "EXECUTOR", "REVIEWER", "VERIFIER", "SCRIBE", "HUMAN_OWNER", "IMPROVER", "EVALUATOR", "SYSTEM"}
# A clarification stop says why it stopped (framework 1.2.6, IP-0002 option D), so metrics.py can count scope
# conflicts and undecided behaviour separately without anyone reading the decisions afterwards.
STOP_STATUS = "NEEDS_CLARIFICATION"
STOP_REASONS = ("scope", "spec", "other")
RUN_END_TYPES = {"report.ready", "agent.exited"}  # the executor's own event and the orchestrator's exit event


# Select from observed evidence. Do not parse or store the raw denial.
DENIALS = {
    "authorization": "Check other grants and ask only for missing transfer scope.",
    "platform": "Report the existing grant, actual platform reason and required confirmation.",
    "sandbox": "Identify the restricted path and operation. Resolve local access only.",
    "agent_tool": "Check the denied tool against the task contract and worker profile.",
    "guard_timeout": "Report the guard timeout. Check whether evaluation completed.",
    "guard_block": "Identify the blocking rule and follow its required review process.",
    "syntax": "Locate the syntax or quoting error and check for partial execution.",
    "task_scope": "Confirm only the missing task or round approval.",
    "unknown": "Reconcile the available evidence before attributing a cause.",
}


def vocabulary(root: Path):
    cfg = C.load_json(C.config_file(root, "event-types.json"), default={}) or {}
    return set(cfg.get("types", [])), dict(cfg.get("aliases", {}))


def coerce(value: str):
    if value.isdigit():
        return int(value)
    if value in ("true", "false"):
        return value == "true"
    return value


def build_event(root: Path, etype: str, summary: str, actor: str, task=None, job=None, rnd=None,
                extra=None, allow_new=False, ts=None, stop_rule=True) -> dict:
    """`stop_rule=False` skips the reason-code rule: for replaying events written before it existed."""
    types, aliases = vocabulary(root)
    original = etype
    etype = aliases.get(etype, etype)
    if types and etype not in types and not allow_new:
        raise ValueError(f"unknown event type '{original}'. Use one of event-types.json or pass --allow-new (and propose adding it).")
    if actor not in ACTORS:
        raise ValueError(f"unknown actor '{actor}' (expected one of {sorted(ACTORS)})")
    if not summary.strip():
        raise ValueError("summary must not be empty")
    ev = {"ts": ts or C.iso_now(), "type": etype, "actor": actor, "summary": summary.strip()}
    if job:
        ev["job"] = job
    if task:
        ev["task"] = task
    if rnd is not None:
        ev["round"] = rnd
    for k, v in (extra or {}).items():
        if k in REQUIRED or k == VIA_KEY:
            raise ValueError(f"--set may not override '{k}'")
        ev[k] = v
    status = ev.get("status")
    if stop_rule and etype in RUN_END_TYPES and status is None and STOP_STATUS in ev["summary"]:
        raise ValueError(f"the summary says {STOP_STATUS}: add --set status={STOP_STATUS} --set reason=<{'|'.join(STOP_REASONS)}>, "
                         "or --set status=<the run's real status> when it did not stop")
    if stop_rule and status == STOP_STATUS and ev.get("reason") not in STOP_REASONS:
        raise ValueError(f"a {STOP_STATUS} stop needs --set reason=<{'|'.join(STOP_REASONS)}> (scope: the change needs a file "
                         "outside Allowed Files; spec: a behaviour is undecided or two decisions conflict; other: say what in the summary)")
    if original != etype:
        ev["alias_of"] = original
    ev[VIA_KEY] = VIA
    return ev


def denial_event(root, args):
    for label in (args.job, args.task, args.run, args.agent):
        if label is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", label):
            raise ValueError("use safe identifiers only")
    if args.round is not None and (not args.task or args.round < 1):
        raise ValueError("a round requires a task and a positive number")
    if (args.stage, args.started) in (("prelaunch", "yes"), ("execution", "no")):
        raise ValueError("stage contradicts worker start evidence")

    kind = "decision.recorded"
    extra = dict(cause=args.cause, stage=args.stage, started=args.started,
                 transferred=args.transferred, side_effects=args.side_effects)
    if args.run or args.agent or args.role:
        if not all((args.task, args.round, args.run, args.agent, args.role)):
            raise ValueError("a dispatch requires task, round, run, agent and role")
        kind = "agent.denied"
        extra.update(run=args.run, role=args.role, agent=args.agent)
    return build_event(root, kind, "Stop. " + DENIALS[args.cause], "ORCHESTRATOR",
                       args.task, args.job, args.round, extra)


def append(path: Path, event: dict) -> None:
    line = json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    # Make sure we start on a fresh line even if the last writer left none.
    needs_nl = path.exists() and path.stat().st_size > 0 and not path.read_bytes().endswith(b"\n")
    fd = os.open(str(path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, (("\n" if needs_nl else "") + line).encode("utf-8"))
    finally:
        os.close(fd)


def check(root: Path, path: Path, job=None, since=None, until=None) -> dict:
    """Anomalies of the whole log, or of one job / time window. A line that cannot be parsed or has no
    usable time belongs to the selection of the last parseable line before it.

    Writer counts: `tool_written` lines carry the mark of `add`; `hand_written` lists the selected lines
    without it that come after the first marked line of the whole file (in file order), unparseable lines
    included; `lines_since_mark` is how many selected lines come from that first marked line on."""
    types, aliases = vocabulary(root)
    res = {"lines": 0, "parse_errors": [], "bad_ts": [], "unknown_types": {}, "alias_types": {}, "missing_fields": [],
           "tool_written": 0, "hand_written": [], "lines_since_mark": 0}
    filtered = bool(job or since or until)
    selected = not filtered
    mark_seen = False
    for n, ev in C.iter_jsonl(path):
        marked = isinstance(ev, dict) and ev.get(VIA_KEY) == VIA
        mark_seen = mark_seen or marked
        if ev is not None and filtered:
            ts = C.parse_ts(ev.get("ts"))
            if ts is not None or job:
                selected = ((not job or ev.get("job") == job)
                            and (ts is None or C.in_window(ts, since, until)))
        if not selected:
            continue
        res["lines"] += 1
        if mark_seen:
            res["lines_since_mark"] += 1
            if marked:
                res["tool_written"] += 1
            else:
                res["hand_written"].append(n)
        if ev is None:
            res["parse_errors"].append(n)
            continue
        if C.parse_ts(ev.get("ts")) is None and ev.get("type") != "template.initialized":
            res["bad_ts"].append(n)
        missing = [f for f in REQUIRED if f not in ev]
        if missing:
            res["missing_fields"].append((n, missing))
        t = str(ev.get("type", ""))
        if t in aliases:
            res["alias_types"][t] = res["alias_types"].get(t, 0) + 1
        elif types and t not in types and t != "template.initialized":
            res["unknown_types"][t] = res["unknown_types"].get(t, 0) + 1
    res["anomalies"] = (len(res["parse_errors"]) + len(res["bad_ts"]) + sum(res["unknown_types"].values())
                        + sum(res["alias_types"].values()) + len(res["missing_fields"]))
    return res


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("type")
    a.add_argument("summary")
    a.add_argument("--actor", default="ORCHESTRATOR")
    a.add_argument("--task")
    a.add_argument("--job")
    a.add_argument("--round", type=int)
    a.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    a.add_argument("--allow-new", action="store_true")
    a.add_argument("--allow-incomplete", action="store_true", help="close an incomplete legacy start")
    a.add_argument("--file")
    d = sub.add_parser("denial", help="record observed facts only, without retrying")
    d.add_argument("cause", choices=DENIALS)
    d.add_argument("--job", required=True)
    d.add_argument("--task")
    d.add_argument("--round", type=int)
    d.add_argument("--run")
    d.add_argument("--role", type=str.upper, choices=("EXECUTOR", "REVIEWER", "VERIFIER", "SCRIBE"))
    d.add_argument("--agent")
    d.add_argument("--stage", choices=("prelaunch", "execution", "unknown"), default="unknown")
    for flag in ("--started", "--transferred", "--side-effects"):
        d.add_argument(flag, choices=("yes", "no", "unknown"), default="unknown")
    d.add_argument("--file")
    k = sub.add_parser("check")
    k.add_argument("--file")
    k.add_argument("--strict", action="store_true")
    k.add_argument("--json", action="store_true")
    k.add_argument("--job", help="only events of this job")
    k.add_argument("--since", help="YYYY-MM-DD or ISO timestamp (inclusive)")
    k.add_argument("--until", help="YYYY-MM-DD or ISO timestamp (exclusive)")
    args = ap.parse_args(argv)
    root = C.repo_root()
    path = Path(args.file) if args.file else C.collab_dir(root) / "events.ndjson"
    if args.cmd == "denial":
        try:
            ev = denial_event(root, args)
        except ValueError as exc:
            print(f"event.py: {exc}", file=sys.stderr)
            return 2
    elif args.cmd == "add":
        extra = {}
        for kv in args.set:
            if "=" not in kv:
                ap.error(f"--set expects KEY=VALUE, got {kv!r}")
            key, val = kv.split("=", 1)
            extra[key] = coerce(val)
        try:
            ev = build_event(root, args.type, args.summary, args.actor, args.task, args.job, args.round, extra, args.allow_new)
            if ev["type"] == "agent.dispatched" or (not args.allow_incomplete and ev["type"] in
                                                     ("agent.exited", "agent.failed", "agent.not_started")):
                required = ("job", "run", "worktree") if ev["type"] == "agent.dispatched" else ("job", "run")
                missing = [k for k in required if ev.get(k) is None or not str(ev[k]).strip()]
                if missing:
                    raise ValueError(f"{ev['type']} requires nonblank {', '.join(missing)}")
        except ValueError as exc:
            print(f"event.py: {exc}", file=sys.stderr)
            return 2
    if args.cmd != "check":
        append(path, ev)
        print(json.dumps(ev, ensure_ascii=False))
        return 0
    res = check(root, path, job=args.job, since=C.parse_day(args.since), until=C.parse_day(args.until))
    res["anomalies_per_100"] = round(100 * res["anomalies"] / res["lines"], 3) if res["lines"] else None
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"{path}: lines={res['lines']} anomalies={res['anomalies']} per_100={res['anomalies_per_100']} parse_errors={len(res['parse_errors'])} "
              f"bad_ts={len(res['bad_ts'])} unknown={res['unknown_types']} aliases={res['alias_types']} missing={len(res['missing_fields'])} "
              f"tool_written={res['tool_written']} hand_written={len(res['hand_written'])}"
              + (f" (lines {', '.join(map(str, res['hand_written'][:20]))}{' ...' if len(res['hand_written']) > 20 else ''})"
                 if res["hand_written"] else ""))
    return 1 if (args.strict and (res["anomalies"] or res["hand_written"])) else 0


if __name__ == "__main__":
    sys.exit(main())
