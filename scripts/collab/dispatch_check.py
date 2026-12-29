"""Read-only dispatch memory comparison. Never grants permission or runs a worker.

Run the trusted copy from the control checkout with TASK-001 --role EXECUTOR
[--source DIR] [--target DIR] [--id ID ...] [--json]. Omit the target for
same-checkout dispatch. With --preflight, a coordinator-only target gap
can proceed to local review, and the memory assignment of an executor,
reviewer or verifier must pass contract_check.py --memory ROLE --enforce.
Successful preflight includes a local approval template. Complete it only
after reviewing scope, before the actual request.
Exit 0: review scope or check other evidence,
1: investigate evidence, 2: invalid request or failed inspection.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _collab as C
import memory
import worktree_location
from contract_check import allowed_entries, check_memory, memory_ids

TRIGGER = "agent-dispatch"
OWNER = "ORCHESTRATOR"


def common_dir(root):
    lines = C.git(root, "rev-parse", "--show-toplevel", "--git-common-dir").splitlines()
    if len(lines) != 2 or Path(lines[0]).resolve() != root:
        return None
    return (root / lines[1]).resolve()


def inspect_checkout(root, paths, project_id):
    entries = []
    states = memory.sources(root, entries)
    memory.add_legacy(root, entries, states)
    # Never execute the other checkout's scripts. Recognize the legacy parser
    # declarations as a compatibility diagnostic, not proof that a CLI works.
    cli = root / "scripts/collab/memory.py"
    if cli.is_file():
        commands = set(re.findall(r"""^\s*(?:\w+\s*=\s*)?sub\.add_parser\(["'](\w+)""",
                                  C.read_text(cli), re.M))
        if "search" in commands and not {"sources", "recall", "show"} <= commands:
            states["cli"] = "unsupported"
    info = memory.project_info(root)
    if info["problem"]:
        if "COLLAB_HOME is off" in info["problem"]:
            states["project"] = "disabled"
        elif "no project id" not in info["problem"]:
            states["project"] = "unavailable"
    elif not project_id and states["project"] in ("available", "empty"):
        states["project"] = memory.git_problem(root)
    for e in entries:
        if not memory.safe_id(e["id"]):
            states[e["layer"]] = "invalid"
    entries = [e for e in entries if memory.safe_id(e["id"])]
    plan = memory.rule_plan(entries, [TRIGGER], [OWNER], paths)
    ids = set(plan["required"]) | set(plan["classify"]) | set(plan["scope_review"])
    # rule_plan drops invalid rules, superseded rows and duplicate IDs.
    # Inspect their links before trusting the effective selection.
    # A retired rule in the archive folder is history; a link that leads to it is still followed.
    for e in entries:
        if (e.get("enforcement") == "required" and TRIGGER in e["triggers"] and not e.get("archived")
                and e["status"] != "unverified"
                and (not e["roles"] or OWNER in map(str.upper, e["roles"]))
                and (not e["paths"] or any(memory.rule_scope(p, g) is not False
                                           for p in paths for g in e["paths"]))):
            ids.add(e["id"])
    return states, entries, ids, plan


# What a worker acts on. The rest of an entry (dates, evidence, source, tags) can differ without another rule.
RULE_FIELDS = ("title", "summary", "body", "status", "enforcement", "roles", "paths", "triggers")


def resolve_entry(entries, eid):
    """Follow same-layer replacements and verify both ends of each link."""
    seen = set()
    layer = None
    if memory.LEGACY_ID_RE.fullmatch(eid):
        migrated = [e for e in entries if e["layer"] == "project" and eid.upper() in e["supersedes"]]
        if len(migrated) > 1:
            return None, "ambiguous"
        eid = migrated[0]["id"] if migrated else eid.upper()
    while eid not in seen:
        hits = [e for e in entries if e["id"] == eid]
        if not hits:
            return None, "broken_chain" if seen else "missing"
        if len(hits) != 1:
            return None, "ambiguous"
        e = hits[0]
        if layer and e["layer"] != layer:
            return None, "broken_chain"
        layer = e["layer"]
        peers = [x for x in entries if x["layer"] == layer]
        successors = [x["id"] for x in peers if eid in x["supersedes"]]
        new = e["superseded_by"]
        if new or successors or e["status"] == "superseded":
            if not new or successors != [new] or e["status"] != "superseded":
                return None, "broken_chain"

        for predecessor in e["supersedes"]:
            if memory.LEGACY_ID_RE.fullmatch(predecessor):
                continue
            parents = [x for x in peers if x["id"] == predecessor]
            if len(parents) != 1:
                return None, "broken_chain"
            if parents[0]["superseded_by"] != eid or parents[0]["status"] != "superseded":
                return None, "broken_chain"
        if new:
            seen.add(eid)
            eid = new
            continue
        if e.get("archived"):
            return e, "archived"
        if e["status"] in ("obsolete", "unverified"):
            return e, e["status"]
        if e["store"] == "dir" and (memory.check_entry(e) or e["path"].stem != eid):
            return None, "invalid"
        return e, ""
    return None, "broken_chain"


def compare_entries(source, target, eid):
    a, left = resolve_entry(source, eid)
    b, right = resolve_entry(target, eid)
    av = memory.item(eid, a)["version"]
    bv = memory.item(eid, b)["version"]
    if left:
        comparison = "source_" + left
    elif right:
        comparison = "target_" + right
    elif (a["layer"], a["id"], av) != (b["layer"], b["id"], bv):
        comparison = "different"
    else:
        comparison = "same"
    return dict(id=memory.safe_id(eid), effective_id=memory.safe_id(a["id"]) if a else None,
                target_effective_id=memory.safe_id(b["id"]) if b else None,
                layer=a["layer"] if a else None, status=a["status"] if a else None,
                source_version=av, target_version=bv, comparison=comparison)


def table_rows(path):
    try:
        text = C.read_text(path)
    except FileNotFoundError:
        return
    yield from rows(re.sub(r"<!--.*?(?:-->|\Z)", "", text, flags=re.S))


def rows(text):
    for line in text.splitlines():
        if line.lstrip().startswith("|"):
            yield [cell.strip().strip("`") for cell in line.strip().strip("|").split("|")]


def names_path(text, paths):
    text = text.replace("\\", "/")
    flags = re.I if os.name == "nt" else 0
    for path in paths:
        path = path.replace("\\", "/")
        left = r"(?<!\w)" if re.match(r"[A-Za-z]:/", path) else r"(?<![\w./-])"
        if re.search(left + re.escape(path) + r"(?![\w-]|\.\w)", text, flags):
            return True
    return False


def state_run(folder):
    text = (folder / "STATE.md").read_text(encoding="utf-8-sig")
    text = re.sub(r"^[ \t]*<!--.*?-->", "", text, flags=re.M | re.S)
    found = active = False
    fence = None
    for line in text.splitlines():
        if fence:
            if re.fullmatch(r"[ \t]*" + fence[0] + "{%d,}[ \t]*" % len(fence), line):
                fence = None
        elif marker := re.match(r"[ \t]*([~]{3,}|`{3,})", line):
            fence = marker[1]
        elif line.startswith("## "):
            active = line[3:].strip() == "Active Runs"
            found |= active
        if not active or "|" not in line:
            continue
        cells = [cell.strip().strip("`").strip() for cell in line.strip().strip("|").split("|")]
        if any(cell.casefold() == "worktree" for cell in cells):
            continue
        if all(re.fullmatch(r":?-+:?", cell) for cell in cells):
            continue
        if any(cell not in ("", "-", "None") for cell in cells):
            return True
    if not found:
        raise ValueError("Missing Active Runs")
    return False


def invalid_constant(value):
    raise ValueError(value)


def unfinished_log(folder):
    try:
        logs = list((folder / "logs").iterdir())
    except FileNotFoundError:
        return False
    for path in logs:
        if not re.fullmatch(r"TASK-[0-9]+-R.*\.jsonl", path.name, re.I if os.name == "nt" else 0):
            continue
        with path.open("rb") as stream:
            last = b""
            for last in stream:
                pass
        try:
            event = json.loads(last.decode("utf-8-sig"), parse_constant=invalid_constant)
        except ValueError:
            return True
        if not isinstance(event, dict) or event.get("type") not in (
                "turn.completed", "turn.failed", "result"):
            return True
    return False


PROCESS_LIST_SECONDS = 30  # a busy or slow machine needs more than 10


def ps_output(fields):
    return subprocess.run(["ps", "-Aww", "-o", fields], capture_output=True,
                          check=True, timeout=PROCESS_LIST_SECONDS, encoding="utf-8").stdout.splitlines()


def agent_name(name):
    return re.fullmatch(r"(claude|codex|node)(\.exe)?", name, re.I)


def unix_processes(proc=Path("/proc")):
    try:
        # Cygwin and MSYS2 have a /proc that does not show native Windows programs.
        if sys.platform != "linux":
            raise OSError("No complete /proc")
        (proc / "self/stat").read_bytes()
    except OSError:
        yield from ps_processes()
        return

    for directory in proc.iterdir():
        if not directory.name.isdecimal():
            continue
        try:
            stat = os.fsdecode((directory / "stat").read_bytes())
            pid, rest = stat.split("(", 1)
            name, fields = rest.rsplit(")", 1)
            state, parent, *_ = fields.split()
            if state in ("Z", "X"):
                continue
            args = os.fsdecode((directory / "cmdline").read_bytes()).rstrip("\0")
        except (FileNotFoundError, ProcessLookupError):
            continue
        first = Path(args.partition("\0")[0]).name
        yield int(pid), int(parent), first if agent_name(first) else name, args.replace("\0", " "), 0


def ps_processes():
    arguments = {}
    for line in ps_output("pid=,args="):
        pid, *args = line.split(None, 1)
        arguments[int(pid)] = args[0].strip() if args else ""
    for line in ps_output("pid=,ppid=,comm="):
        pid, parent, name = line.split(None, 2)
        pid = int(pid)
        if pid in arguments:
            name = Path(name.strip()).name
            args = arguments[pid]
            if args in (f"[{name}]", f"({name})"):
                args = None
            elif args:
                first = Path(args.split(None, 1)[0]).name
                if agent_name(first):
                    name = first
            # Reparenting makes all surviving parent links valid.
            yield pid, int(parent), name, args, 0


def process_list():
    if os.name != "nt":
        yield from unix_processes()
        return
    command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
               "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; "
               "Get-CimInstance Win32_Process | ForEach-Object { "
               "ConvertTo-Json -Compress -InputObject @($_.ProcessId,$_.ParentProcessId,"
               "$_.Name,$_.CommandLine,$_.CreationDate.Ticks) }"]
    output = subprocess.run(command, capture_output=True, check=True, timeout=PROCESS_LIST_SECONDS,
                            encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW).stdout
    for line in output.splitlines():
        row = json.loads(line)
        if not isinstance(row, list):
            raise ValueError("Invalid process row")
        yield row


def process_run(paths, task):
    processes = {}
    for row in process_list():
        if not isinstance(row, (list, tuple)) or len(row) != 5:
            raise ValueError("Invalid process row")
        pid, parent, name, args, created = row
        if (type(pid) is not int or type(parent) is not int or not isinstance(name, str)
                or not name.strip() or (args is not None and not isinstance(args, str))
                or (created is not None and type(created) is not int)):
            raise ValueError("Invalid process fields")
        processes[pid] = parent, name, args, created
    if not processes:
        raise ValueError("Empty process list")
    pid = os.getpid()
    while pid in processes:
        parent, _, _, created = processes.pop(pid)
        if parent not in processes:
            break
        older = processes[parent][3]
        if created is None or older is None or older > created:
            break
        pid = parent
    for _, name, args, _ in processes.values():
        if not agent_name(name):
            continue
        if not args or not args.strip():
            raise ValueError("Missing command line")
        if names_path(args, paths) or re.search(r"\b" + task + r"\b", args):
            return True
    return False


def check_worktree(source, target, task, role, contract, result=None):
    def resolve(cell):
        return (source / cell.replace("\\", "/")).resolve()

    def registered(cell):
        try:
            return resolve(cell) == target
        except (OSError, RuntimeError, ValueError):
            return False

    folder = C.collab_dir(source)

    fallback = "no_start_no_run_found"
    starts = []
    partial_ends = []
    ends = ("agent.exited", "agent.completed", "agent.failed", "agent.not_started")
    try:
        with (folder / "events.ndjson").open(encoding="utf-8-sig") as events:
            for line in events:
                if not line.strip():
                    continue
                event = json.loads(line, parse_constant=invalid_constant)
                if not isinstance(event, dict):
                    return 2, "event_log_unreadable", "repair_event_log"
                kind = event.get("type")
                if kind == "agent.dispatched" or kind in ends:
                    key = {k: event[k] for k in ("job", "run")
                           if event.get(k) is not None and str(event[k]).strip()}
                    if kind == "agent.dispatched":
                        fallback = None
                        starts.append((key, event.get("worktree")))
                    else:
                        if "run" not in key:
                            # No end identifies which worktree was released until all are closed.
                            count = sum(k == key for k, _ in starts)
                            if not count:
                                continue
                            partial_ends.append(key)
                            if partial_ends.count(key) < count:
                                continue
                            partial_ends = [k for k in partial_ends if k != key]
                        starts = [start for start in starts if start[0] != key]
    except FileNotFoundError:
        fallback = "missing_no_run_found"
    except (OSError, ValueError):
        return 2, "event_log_unreadable", "repair_event_log"

    if fallback:
        try:
            paths = {target.as_posix()}
            for row in table_rows(folder / "WORKTREES.md"):
                if len(row) < 4:
                    continue
                try:
                    path = resolve(row[3])
                except (OSError, RuntimeError, ValueError):
                    continue
                if path != source:
                    paths.add(path.as_posix())
                    if Path(row[3].replace("\\", "/")).is_absolute():
                        paths.add(row[3])
            if state_run(folder) or unfinished_log(folder):
                return 1, "active_run", "apply_run_recovery"
        except (OSError, ValueError, subprocess.SubprocessError):
            return 2, "event_log_unreadable", "repair_event_log"
        try:
            if process_run(paths, task):
                return 1, "active_run", "apply_run_recovery"
        except (OSError, ValueError, subprocess.SubprocessError):
            return 2, "process_list_unavailable", "provide_process_list"
        if result is not None:
            result["event_log"] = fallback

    for _, path in starts:
        path = path.strip().strip("`").strip() if isinstance(path, str) else ""
        try:
            # Some Python versions resolve a path with a NUL instead of raising.
            if path and "\ufffd" not in path and "\0" not in path and resolve(path) != target:
                continue
        except (OSError, RuntimeError, ValueError):
            pass  # An unresolved path cannot rule out the target.
        return 1, "active_run", "apply_run_recovery"

    branch = C.git(target, "--no-optional-locks", "branch", "--show-current").strip()
    if not branch or not any(len(row) >= 4 and row[0] == task and row[2] == branch and registered(row[3])
                             for row in table_rows(folder / "WORKTREES.md")):
        return 1, "worktree_mismatch", "check_worktree_registration"

    status = subprocess.run(["git", "--no-optional-locks", "-C", target, "status",
                             "--porcelain", "--untracked-files=all"], capture_output=True)
    if status.returncode:
        return 2, "inspection_failed", "check_environment"
    state = re.search(r"^## Status[ \t]*\n\s*(.*)$", contract, re.M)
    if status.stdout and not (role == "EXECUTOR" and state and state[1].strip() == "RESUMING"):
        return 1, "uncommitted_changes", "commit_or_arbitrate"


def check_dispatch(source, target, task, role, ids, preflight=False):
    result = dict(task=task, role=role, trigger=TRIGGER, entries=[], conflicts=[], project_match=None)

    def finish(code, outcome, action="resolve_evidence"):
        if preflight and not code and role in memory.CONTRACT_READERS:
            # Last, so that every other refusal keeps its own result. IDs stay in contract_check's output.
            reasons = check_memory(source, contract, argparse.Namespace(task=task, memory=role, reads=False))["reasons"]
            if reasons:
                result["reasons"] = reasons
                lookup = reasons == ["missing_query"]
                result["command"] = "python scripts/collab/" + (
                    f"memory.py recall --task {task}" if lookup else f"contract_check.py {task} --memory {role}")
                return 1, dict(result, result="contract_memory",
                               next="recall_task" if lookup else "review_contract_memory")
        return code, dict(result, result=outcome, next=action)

    common = common_dir(source)
    other = common_dir(target) if target != source else common
    if not common or not other:
        for side, path, directory in (("source", source, common), ("target", target, other)):
            if not directory:
                result[side + "_git"] = "missing" if not path.is_dir() else "inaccessible_or_not_root"
        return finish(2, "checkout_unavailable", "check_git_access")
    try:
        registered = worktree_location.list_worktrees(str(source))
    except SystemExit:  # The location CLI's error includes the private source path.
        return finish(2, "checkout_unavailable", "check_git_access")
    roots = {Path(w["path"]).resolve() for w in registered if not w["prunable"]}
    if common != other or not {source, target} <= roots:
        result["project_match"] = False
        return finish(1, "project_mismatch")

    contract = C.collab_dir(source) / "tasks" / (task + ".md")
    if not contract.is_file():
        return finish(2, "contract_unavailable")
    text = C.read_text(contract)
    paths = allowed_entries(text)
    memory._INFO.clear()
    src, dst = memory.project_info(source), memory.project_info(target)
    # An explicit directory override need not declare a project ID.
    source_id = src["id"] or memory.git_project_id(source)
    target_id = dst["id"] or memory.git_project_id(target)
    if source_id and target_id and source_id != target_id:
        result["project_match"] = False
        return finish(1, "project_mismatch")
    if source_id and target_id:
        result["project_match"] = True
    result["locations"] = dict(source=src["location"], target=dst["location"])
    if preflight and target != source:
        failure = check_worktree(source, target, task, role, text, result)
        if failure:
            return finish(*failure)
    result["sources"], entries, required, plan = inspect_checkout(source, paths, source_id)
    if target == source:
        result["target_sources"], others, extra, peer = result["sources"], entries, required, plan
    else:
        result["target_sources"], others, extra, peer = inspect_checkout(target, paths, target_id)

    result["conflicts"] = plan["conflicts"] + [c for c in peer["conflicts"] if c not in plan["conflicts"]]
    result["scope_review"] = sorted(set(plan["scope_review"] + peer["scope_review"]))
    result["classify"] = sorted(set(plan["classify"] + peer["classify"]))
    assigned_ids = memory_ids(text, role)
    optional_user = result["sources"]["user"] == "missing" and "COLLAB_USER_MEMORY" not in os.environ
    if optional_user:
        result["user_layer"] = "not_set_up"
        if any(not memory.find(entries, eid) for eid in assigned_ids):
            return finish(1, "source_unavailable")
    result["entries"] = [compare_entries(entries, others, eid) for eid in sorted(required | extra | set(ids))]
    failures = [(side, layer, state) for side in ("sources", "target_sources")
                for layer, state in result[side].items()
                if state not in ("available", "empty") and (layer, state) != ("user", "disabled")
                and not (optional_user and (layer, state) == ("user", "missing"))]
    if failures:
        outcome = "source_unavailable" if failures[0][0] == "sources" else "target_unavailable"
        named = os.environ.get("COLLAB_PROJECT_MEMORY", "").strip().lower() not in ("", "repo")
        if not named and all((layer, state) == ("project", "missing") for _, layer, state in failures):
            return finish(1, outcome, "create_project_memory")
        return finish(1, outcome)
    if result["conflicts"] or result["scope_review"] or result["classify"]:
        return finish(1, "rule_review")
    if src["location"] != dst["location"]:
        return finish(1, "location_changed")
    if preflight:
        # The coordinator reads its own rules locally, even when the target
        # has a copy. Never send one through the worker's assignment.
        local = {e["id"] for e in entries if TRIGGER in e.get("triggers", [])
                 and {r.upper() for r in e["roles"]} == {OWNER}}
        for eid in assigned_ids:
            assigned = memory.find(entries, eid)
            if assigned and assigned["id"] in local:
                return finish(1, "coordinator_rule_assigned", "review_worker_assignment")

    if any(memory.find(entries, eid) and not memory.find(others, eid) for eid in assigned_ids):
        return finish(1, "target_gap")
    # The worker reads its list in its own checkout: each entry must apply there, and a required rule must say the
    # same. Another date or evidence, or another text of a hint, is only reported.
    gap = different = False
    for eid in assigned_ids if target != source else ():
        a, b = memory.find(entries, eid), memory.find(others, eid)
        if not a or not memory.active(a):
            continue  # refused below, by the check of the list itself
        inactive = not memory.active(b)
        if not inactive and memory.item(eid, a)["version"] == memory.item(eid, b)["version"]:
            continue
        if not inactive and not (a.get("enforcement") == "required" and a["status"] == "validated"
                                 and any(a.get(k) != b.get(k) for k in RULE_FIELDS)):
            result.setdefault("listed_differences", []).append(memory.safe_id(eid))
        else:
            gap, different = gap or inactive, True
            if eid not in {r["id"] for r in result["entries"]}:
                result["entries"].append(dict(compare_entries(entries, others, eid),
                                              comparison="target_not_active" if inactive else "different"))
    if different:
        return finish(1, "target_gap" if gap else "discrepancy")
    differences = {r["comparison"] for r in result["entries"]} - {"same"}
    if differences == {"target_missing"}:
        if preflight:
            missing = {r["id"] for r in result["entries"] if r["comparison"] == "target_missing"}
            if missing <= local.intersection(plan["required"]):
                return finish(0, "target_gap", "review_source_only")
            return finish(1, "target_gap")
        return finish(1, "target_gap", "review_source_only")
    if differences:
        return finish(1, "discrepancy")
    if not result["entries"]:
        return finish(0, "no_matching_entry", "check_other_evidence")
    return finish(0, "consistent", "review_authorization_scope")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task")
    parser.add_argument("--role", required=True, type=str.upper,
                        choices=(*memory.CONTRACT_READERS, "SCRIBE"))
    parser.add_argument("--source", type=Path)
    parser.add_argument("--target", type=Path)
    parser.add_argument("--id", action="append", default=[])
    parser.add_argument("--preflight", action="store_true",
                        help="Check worker assignment. Only missing coordinator-only required rules "
                             "may proceed to local source review (exit 0).")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if not re.fullmatch(r"TASK-[0-9]+", args.task) or any(
            not (memory.ID_RE.fullmatch(i) or memory.LEGACY_ID_RE.fullmatch(i)) for i in args.id):
        parser.error("invalid task or memory ID")
    try:
        source = args.source.resolve() if args.source else C.repo_root()
        target = args.target.resolve() if args.target else source
        code, result = check_dispatch(source, target, args.task, args.role, args.id, args.preflight)
    except json.JSONDecodeError:
        code, result = 2, dict(result="invalid_location", next="check_configuration")
    except (OSError, RuntimeError, UnicodeError):
        code, result = 2, dict(result="inspection_failed", next="check_environment")
    if args.preflight and code == 0:
        # Only validated routing fields belong in the draft. Evidence stays local.
        result["approval_template"] = (
            f"[project] [job] {args.task} [round/attempt] {args.role} | "
            "[tool] to [recipient] for [purpose] | send [data] | exclude [exclusions] | "
            "[existing/new] owner decision [basis] | limits [limits]"
        )
    if args.json:
        print(json.dumps(result))
    else:
        print(result["result"], "->", result["next"])
        if "user_layer" in result:
            print("user_layer:", result["user_layer"])
        if result["next"] == "create_project_memory":
            print("python scripts/collab/memory.py location --create")
        if "listed_differences" in result:
            print("differs in the worker's checkout, not refused for that:", ", ".join(result["listed_differences"]))
        if "reasons" in result:
            print("reasons:", ", ".join(result["reasons"]))
            print(result["command"])
        for side in ("event_log", "source_git", "target_git", "sources", "target_sources"):
            if side in result:
                print(side, result[side])
        for row in result.get("entries", []):
            print(row["id"], row["comparison"], row["source_version"], row["target_version"])
        if "approval_template" in result:
            print("approval_template:", result["approval_template"])
    return code


if __name__ == "__main__":
    sys.exit(main())
