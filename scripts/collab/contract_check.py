#!/usr/bin/env python3
"""Scope pre-check of a task contract (IP-0002 option E).

Usage:
  python scripts/collab/contract_check.py TASK-001 [--rev REV] [--contract FILE]
         [--limit N] [--all] [--json]

Reads the contract's `## Allowed Files` section and the tracked files of one
commit (`--rev`, default HEAD: the commit the task's worktree starts from), and
lists the tracked files that refer by name to a file the contract allows to
change and are not allowed themselves. Run it before the contract is confirmed.
For every listed file the orchestrator either adds it to Allowed Files or
writes in the contract why it must not change.

  Allowed entry   a backticked token of a bullet that contains '/', '.' or '*' and no space; a bullet
                  without backticks gives its first word. A bare file name after a full path in the same
                  bullet is in that path's directory; `{a,b}` gives both. An entry matches a path when it
                  equals the path or a trailing part of it at a directory boundary; `*` stays inside one
                  segment, `**` crosses segments, a directory covers everything under it.
  Refers by name  the file's text holds the allowed file's name (`reader_screen.dart`), or its name
                  without the extension where a module is imported (`import metrics`, `from a.metrics
                  import x`, `require('./metrics')`). A document is only found by its full name.
  Order           tests first, then other files, documents last. Inside a group: a test named after an
                  allowed file, then the files whose references are the least shared (each allowed file
                  counts 1 / the number of files that refer to it).
  List            at most --limit files (default 15, at most 10 of them tests while other files also
                  refer). The rest is counted, not printed; --all prints everything.

Only git objects are read (never the working tree), so the same contract text and
commit always give the same list. Matching is by name, not by language: a file
that depends on an allowed file without naming it is not found, and a file that
names it for another reason is. `.ai-collab/` is never searched.

Exit code: 0 when the check ran, 2 when the contract or its Allowed Files could not be read.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import collections
import json
import posixpath
import re
import subprocess
import sys

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _collab as C  # noqa: E402

DEFAULT_LIMIT = 15
TEST_SHARE = 10  # of the default 15; scaled with --limit
SECTION = "Allowed Files"

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$")
_TICK = re.compile(r"`([^`\n]+)`")
_BRACE = re.compile(r"\{([^{}]*,[^{}]*)\}")


# ---------------------------------------------------------------- contract
def section_bullets(text: str, title: str = SECTION) -> list:
    """Bullet lines of the level-2 section whose heading starts with `title` (fenced code left out)."""
    out, inside, fenced = [], False, False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            continue
        h = _HEADING.match(line)
        if h and len(h.group(1)) <= 2:
            inside = len(h.group(1)) == 2 and h.group(2).lower().startswith(title.lower())
            continue
        if inside:
            b = _BULLET.match(line)
            if b:
                out.append(b.group(1))
    return out


def expand_braces(token: str) -> list:
    m = _BRACE.search(token)
    if not m:
        return [token]
    out = []
    for alt in m.group(1).split(","):
        out += expand_braces(token[:m.start()] + alt.strip() + token[m.end():])
    return out


def is_path_like(token: str) -> bool:
    return bool(token) and not re.search(r"\s", token) and any(c in token for c in "/.*")


def bullet_entries(body: str) -> list:
    ticks = _TICK.findall(body)
    if ticks:
        tokens = [t.strip().replace("\\", "/") for t in ticks]
        tokens = [t for t in tokens if is_path_like(t)]
    else:
        words = body.split()
        tokens = [words[0].strip("，、。；：,;:()（）").replace("\\", "/")] if words else []
        tokens = [t for t in tokens if t]
    out, last_dir = [], None
    for t in tokens:
        if "/" in t.strip("/"):
            last_dir = posixpath.dirname(t.rstrip("/")) if not t.endswith("/") else t.rstrip("/")
        elif last_dir and not t.endswith("/"):
            t = f"{last_dir}/{t}"
        out += expand_braces(t)
    return out


def allowed_entries(text: str, title: str = SECTION) -> list:
    """Allowed entries of a contract, in order, without repeats."""
    seen, out = set(), []
    for body in section_bullets(text, title):
        for e in bullet_entries(body):
            if e not in seen:
                seen.add(e)
                out.append(e)
    return out


def entry_regex(entry: str):
    e = entry.strip()
    while e.startswith("./"):
        e = e[2:]
    e = e.strip("/")
    parts, i = [], 0
    while i < len(e):
        if e.startswith("**/", i):
            parts.append("(?:.*/)?")
            i += 3
        elif e.startswith("**", i):
            parts.append(".*")
            i += 2
        elif e[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif e[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(e[i]))
            i += 1
    return re.compile("(?:^|/)" + "".join(parts) + "(?:/|$)")


class Allowed:
    """The allowed entries of one contract as a path test."""

    def __init__(self, entries):
        self.entries = list(entries)
        self._res = [(e, entry_regex(e)) for e in self.entries if e.strip("/. ")]

    def match(self, path: str):
        """The first entry that covers `path`, or None."""
        for e, rx in self._res:
            if rx.search(path):
                return e
        return None

    def __contains__(self, path: str) -> bool:
        return self.match(path) is not None


# ---------------------------------------------------------------- repository
def _git_bytes(root: Path, *args: str, stdin: bytes = None) -> bytes:
    p = subprocess.run(["git", "-C", str(root), *args], input=stdin, capture_output=True)
    if p.returncode not in (0, 1):  # git grep exits 1 when nothing matches
        raise RuntimeError(f"git {' '.join(args[:3])} failed: {p.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return p.stdout


def tracked_files(root: Path, rev: str) -> list:
    out = _git_bytes(root, "ls-tree", "-r", "--name-only", "-z", rev)
    return [p for p in out.decode("utf-8", "replace").split("\0") if p]


def files_holding(root: Path, rev: str, needles) -> list:
    """Tracked text files of `rev` that hold at least one of the fixed strings (binary files left out)."""
    needles = sorted({n for n in needles if n})
    if not needles:
        return []
    out = _git_bytes(root, "grep", "-I", "-l", "-z", "-F", "-f", "-", rev, "--",
                     stdin=("\n".join(needles) + "\n").encode("utf-8"))
    prefix = rev + ":"
    return [p[len(prefix):] if p.startswith(prefix) else p for p in out.decode("utf-8", "replace").split("\0") if p]


def read_files(root: Path, rev: str, paths) -> dict:
    """{path: text} for blobs of `rev`, read in one `git cat-file --batch`."""
    paths = list(paths)
    if not paths:
        return {}
    raw = _git_bytes(root, "cat-file", "--batch", stdin="".join(f"{rev}:{p}\n" for p in paths).encode("utf-8"))
    out, pos = {}, 0
    for p in paths:
        nl = raw.index(b"\n", pos)
        head = raw[pos:nl].split()
        pos = nl + 1
        if len(head) < 3 or head[1] != b"blob":
            continue  # "<name> missing"
        size = int(head[2])
        out[p] = raw[pos:pos + size].decode("utf-8", "replace")
        pos += size + 1
    return out


# ---------------------------------------------------------------- references
_TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs", "integration_test", "integration_tests", "e2e", "testing"}
_TEST_NAME = re.compile(r"(?:^test_|_test\.|\.test\.|\.spec\.|_spec\.|Tests?\.[A-Za-z0-9]+$)")
_DOC_EXT = {".md", ".markdown", ".txt", ".rst", ".adoc"}
_IMPORT_LINE = r"^[ \t]*(?:from|import|export|use|using|require|include|#include|mod|load|source)\b[^\n]*?"


def kind_of(path: str) -> str:
    parts = path.split("/")
    if _TEST_DIRS.intersection(parts[:-1]) or _TEST_NAME.search(parts[-1]):
        return "test"
    return "doc" if posixpath.splitext(path)[1].lower() in _DOC_EXT else "source"


def _alternation(words) -> str:
    return "|".join(re.escape(w) for w in sorted(words, key=lambda w: (-len(w), w)))


class NameIndex:
    """Finds, in a file's text, which of the target files it refers to by name."""

    _IMPORT_START = re.compile(_IMPORT_LINE, re.M)

    def __init__(self, targets):
        self.by_base, self.by_stem = collections.defaultdict(list), collections.defaultdict(list)
        for t in targets:
            base = posixpath.basename(t)
            stem = "" if base.startswith(".") else base.split(".")[0]
            self.by_base[base].append(t)
            if len(stem) >= 3 and stem != base and posixpath.splitext(base)[1].lower() not in _DOC_EXT:
                self.by_stem[stem].append(t)
        self._base_rx = re.compile(r"(?<![\w.\-])(?:" + _alternation(self.by_base) + r")(?![\w\-])") if self.by_base else None
        self._path_rx = self._stem_rx = None
        if self.by_stem:
            alt = _alternation(self.by_stem)
            # The name without its extension counts where a module is named: the last part of a quoted
            # path, or the last part of a name on an import line (not a directory, not `name.attribute`,
            # not an alias after `as`). Documents are named in full only: nothing imports them.
            self._path_rx = re.compile(r"/(" + alt + r")(?=['\"`])")
            self._stem_rx = re.compile(r"(?<![\w\-])(?<!\bas )(" + alt + r")(?![\w/\-])(?!\.\w)")

    def needles(self) -> list:
        return list(self.by_base) + list(self.by_stem)

    def referenced(self, text: str) -> set:
        out = set()
        if self._base_rx:
            for m in self._base_rx.finditer(text):
                out.update(self.by_base[m.group(0)])
        if self._stem_rx:
            for m in self._path_rx.finditer(text):
                out.update(self.by_stem[m.group(1)])
            for start in self._IMPORT_START.finditer(text):
                end = text.find("\n", start.start())
                for m in self._stem_rx.finditer(text, start.start(), len(text) if end == -1 else end):
                    out.update(self.by_stem[m.group(1)])
        return out


def _named_after(path: str, targets) -> bool:
    """A test file whose name carries the name of an allowed file it refers to (reader_screen_test -> reader_screen)."""
    stem = posixpath.basename(path).split(".")[0]
    for t in targets:
        ts = posixpath.basename(t).split(".")[0]
        if len(ts) >= 4 and re.search(r"(?:^|[_\-]|(?<=[a-z0-9])(?=[A-Z]))" + re.escape(ts) + r"(?:$|[_\-]|(?=[A-Z]))", stem):
            return True
    return False


def check(root: Path, text: str, rev: str = "HEAD", limit: int = DEFAULT_LIMIT) -> dict:
    """Run the pre-check for one contract text against the tree of `rev`. No output; returns the result."""
    entries = allowed_entries(text)
    res = {"rev": rev, "entries": entries, "parsed": bool(entries), "targets": [], "entries_without_file": [],
           "referrers": [], "listed": [], "not_listed": {}, "limit": limit}
    if not entries:
        return res
    allowed = Allowed(entries)
    files = tracked_files(root, rev)
    targets = [p for p in files if p in allowed and not p.startswith(C.COLLAB + "/")]
    res["targets"] = targets
    res["entries_without_file"] = [e for e in entries if not any(entry_regex(e).search(p) for p in files)]
    if not targets:
        return res
    index = NameIndex(targets)
    holders = [p for p in files_holding(root, rev, index.needles()) if not p.startswith(C.COLLAB + "/")]
    fan_in, refs = collections.Counter(), {}
    for p, body in read_files(root, rev, holders).items():
        found = index.referenced(body) - {p}
        if not found:
            continue
        for t in found:
            fan_in[t] += 1
        if p not in allowed:
            refs[p] = sorted(found)
    order = {"test": 0, "source": 1, "doc": 2}
    rows = []
    for p, found in refs.items():
        kind = kind_of(p)
        rows.append({"path": p, "kind": kind, "refers_to": found,
                     "named_after": kind == "test" and _named_after(p, found),
                     "score": round(sum(1.0 / fan_in[t] for t in found), 4)})
    rows.sort(key=lambda r: (order[r["kind"]], not r["named_after"], -r["score"], r["path"]))
    res["referrers"] = rows
    res["fan_in"] = dict(fan_in)
    res["listed"] = _pick(rows, limit)
    shown = {r["path"] for r in res["listed"]}
    res["not_listed"] = dict(collections.Counter(r["kind"] for r in rows if r["path"] not in shown))
    return res


def _pick(rows: list, limit) -> list:
    """The printed list: `limit` files, tests first but leaving room for other files when both exist."""
    if limit is None or len(rows) <= limit:
        return list(rows)
    tests = [r for r in rows if r["kind"] == "test"]
    rest = [r for r in rows if r["kind"] != "test"]
    share = max(1, round(limit * TEST_SHARE / DEFAULT_LIMIT))
    n_tests = min(len(tests), max(share, limit - len(rest)))
    return tests[:n_tests] + rest[:limit - n_tests]


# ---------------------------------------------------------------- command line
def render(task: str, res: dict, show_all: bool = False) -> str:
    rows = res["referrers"] if show_all else res["listed"]
    lines = [f"{task} at {res['rev']}: {len(res['entries'])} allowed entries cover {len(res['targets'])} tracked files"
             + (f"; {len(res['entries_without_file'])} entries match no tracked file (new files, or a path to check)"
                if res["entries_without_file"] else "")]
    for e in res["entries_without_file"]:
        lines.append(f"  no tracked file: {e}")
    if not res["referrers"]:
        lines.append("No tracked file outside Allowed Files refers to them by name.")
        return "\n".join(lines)
    lines.append(f"{len(res['referrers'])} tracked files refer to them by name and are not allowed; {len(rows)} listed.")
    lines.append("For each: add it to Allowed Files, or write in the contract why it must not change.")
    for r in rows:
        names = sorted({posixpath.basename(t) for t in r["refers_to"]})
        more = f" (+{len(names) - 4})" if len(names) > 4 else ""
        lines.append(f"  {r['kind']:6} {r['path']}")
        lines.append(f"         refers to: {', '.join(names[:4])}{more}")
    if not show_all and res["not_listed"]:
        rest = ", ".join(f"{n} {k}" for k, n in sorted(res["not_listed"].items()))
        lines.append(f"Not listed: {sum(res['not_listed'].values())} more ({rest}); --all prints them.")
    return "\n".join(lines)


def memory_ids(text, role):
    ids = []
    for line in section_bullets(re.sub(r"<!--.*?-->", "", text, flags=re.S), "Relevant Memory"):
        group, sep, rest = line.partition(":")
        if sep and group.upper() in ("SHARED", "EXECUTOR", "REVIEWER", "VERIFIER"):
            if group.upper() not in ("SHARED", role):
                continue
            line = rest.strip()
        for part in line.split(" - ")[0].split(","):
            match = re.match(r"[\x60 ]*([\w.-]+)", part)
            if match and match[1].lower() != "none":
                ids.append(match[1])
    return list(dict.fromkeys(ids))


def memory_diff(text, plan, identity, records, reads):
    ids = memory_ids(text, identity["role"])
    required = plan["required"]
    missing = sorted(set(required).difference(ids))
    queried, delivered, stale = False, set(), set()
    drift = set()
    versions = plan.get("versions", required)
    dispatched = False
    for row in records:
        if not all(identity[k] and identity[k] == row.get(k) for k in ("task", "contract")):
            continue
        if (identity["job"] or "") != (row.get("job") or ""):
            continue
        if row.get("cmd") == "recall" and row.get("action") == "task":
            queried = True
        if not all(identity[k] and row.get(k) == identity[k]
                   for k in ("round", "run", "role")):
            continue
        if row.get("cmd") == "dispatch" and reads:
            dispatched = True
            snapshot = {item.get("id"): item.get("version") for item in row.get("items") or []
                        if isinstance(item, dict) and isinstance(item.get("id"), str)}
            drift.update(eid for eid in ids if eid in versions and snapshot.get(eid) != versions[eid]["version"])
        if row.get("cmd") != "show":
            continue
        for entry in row.get("items") or []:
            if not isinstance(entry, dict):
                continue
            eid = entry.get("id")
            if eid in versions and entry.get("result") == "ok":
                if entry.get("version") == versions[eid]["version"]:
                    delivered.add(eid)
                else:
                    stale.add(eid)
    unread = sorted(set(required).difference(delivered)) if reads else []
    inactive = plan.get("inactive", [])
    reasons = [name for name, found in (
        ("missing_query", not queried), ("required_not_listed", missing), ("listed_not_active", inactive),
        ("source_unavailable", plan.get("partial")), ("rule_conflict", plan["conflicts"]),
        ("required_not_read", unread), ("no_dispatch_record", reads and ids and not dispatched),
        ("dispatch_changed", drift.intersection(required))) if found]
    return dict(ids=ids, required=required, conflicts=plan["conflicts"], missing_query=not queried,
                unassigned=missing, unread=unread, stale=sorted(drift.union(stale.difference(delivered))),
                unknown_reads=sorted(set(ids).difference(delivered)) if reads else [],
                unavailable=inactive, reasons=reasons, would_block=bool(reasons))


def report_evidence(text):
    """Summarize human judgments. A reviewer still validates each citation."""
    rules, candidates = {}, {}
    for line in re.sub(r"<!--.*?-->", "", text, flags=re.S).splitlines():
        fields = [part.strip() for part in line.split("|")]
        if len(fields) == 5 and fields[0] == "- Rule":
            _, eid, delivery, verdict, evidence = fields
            valid = verdict in ("PASS", "FAIL") and re.match(r"^(test|output|review): +\S", evidence)
            value = verdict if valid else "UNKNOWN"
            rules[eid] = value if rules.get(eid, value) == value else "UNKNOWN"
        if len(fields) == 4 and fields[0] == "- Candidate":
            _, key, decision, reason = fields
            valid = decision in ("adopt", "merge", "defer", "reject") and reason
            candidates[key] = decision if valid else "pending"
    return dict(rules=rules, candidates=candidates)


def check_memory(root, path, args):
    import memory

    text = C.read_text(path)
    triggers = memory.task_values(text, "Memory Triggers")
    identity = {k: os.environ.get("COLLAB_" + k.upper()) for k in ("round", "run")}
    identity.update(job=memory.current_job(root), task=args.task, role=args.memory,
                    contract=hashlib.sha256(path.read_bytes()).hexdigest().upper())
    entries = []
    states = memory.sources(root, entries)
    memory.add_legacy(root, entries, states)
    entries = memory.selected_entries(entries)
    # A user layer that nobody set up is not a gap; one that COLLAB_USER_MEMORY names is.
    absent = "" if "COLLAB_USER_MEMORY" in os.environ else "missing"
    partial = any(state not in ("available", "empty", "disabled") and (layer, state) != ("user", absent)
                  for layer, state in states.items())
    plan = memory.rule_plan(entries, triggers, [args.memory], allowed_entries(text))
    # An older lesson ID counts when `show` opens an active entry for it.
    listed = {eid: memory.find(entries, eid) for eid in memory_ids(text, args.memory)}
    plan.update(partial=partial, inactive=sorted(eid for eid, e in listed.items() if not e or not memory.active(e)))
    plan["versions"] = {e["id"]: memory.item(e["id"], e) for e in entries if memory.active(e)}
    logs = C.collab_dir(root) / "logs"
    records = []
    for log in [logs / memory.USAGE_LOG, *logs.glob("memory-evidence-*.ndjson")]:
        if log.exists():
            records.extend(row for _, row in C.iter_jsonl(log) if isinstance(row, dict))
    diff = memory_diff(text, plan, identity, records, args.reads)
    diff.update(scope_review=plan["scope_review"],
                coverage="partial" if partial else "complete", sources=states, triggers=triggers,
                contract=identity["contract"])
    return diff


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("task", help="task ID; the contract is .ai-collab/tasks/<ID>.md in the working tree")
    ap.add_argument("--rev", default="HEAD", help="commit whose tracked files are searched (default HEAD)")
    ap.add_argument("--contract", help="read the contract from this file instead")
    ap.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help=f"files to list (default {DEFAULT_LIMIT})")
    ap.add_argument("--all", action="store_true", help="list every file, not only the first --limit")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    ap.add_argument("--report", help="summarize human evidence and dispositions from a report")
    ap.add_argument("--memory", choices=("EXECUTOR", "REVIEWER", "VERIFIER"),
                    help="check the role's memory assignment instead of the file scope (prints JSON)")
    ap.add_argument("--enforce", action="store_true", help="with --memory: exit 1 when `reasons` is not empty")
    ap.add_argument("--reads", action="store_true", help="with --memory: also check the dispatch list and the reads of the run")
    args = ap.parse_args(argv)
    root = C.repo_root()
    path = Path(args.contract) if args.contract else C.collab_dir(root) / "tasks" / f"{args.task}.md"
    if not path.is_file():
        print(f"contract_check: no contract at {path}", file=sys.stderr)
        return 2
    if args.report:
        print(json.dumps(report_evidence(C.read_text(Path(args.report)))))
        return 0
    if args.memory:
        result = check_memory(root, path, args)
        print(json.dumps(result))
        return int(args.enforce and result["would_block"])
    try:
        res = check(root, C.read_text(path), args.rev, args.limit)
    except RuntimeError as exc:
        print(f"contract_check: {exc}", file=sys.stderr)
        return 2
    if not res["parsed"]:
        print(f"contract_check: {path} has no entry under '## {SECTION}'", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"task": args.task, **res}, ensure_ascii=False, indent=1))
    else:
        print(render(args.task, res, args.all))
    return 0


if __name__ == "__main__":
    sys.exit(main())
