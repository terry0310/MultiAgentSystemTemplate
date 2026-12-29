#!/usr/bin/env python3
"""Shared memory for every agent: capture, find, check and migrate knowledge without loading it whole.

One tool reads every store. No model, service, database or embedding is used.

  project    one entry per file, owned by the project. By default outside the repository, in
             ~/.ai-collab/projects/<project id>/memory/<id>.md (private to this machine, seen by every
             worktree at once); a project that wants its entries versioned and shared with everyone who
             has the repository keeps them in .ai-collab/memory/<id>.md (`location repo`)
  legacy     .ai-collab/MEMORY.md           older lessons (M-###) of a project that has not converted them
             yet (`import-legacy`); the framework no longer ships or writes this file
  framework  .ai-collab/improve/LESSONS.md  framework lessons (F-###), replaced by upgrades
  user       ~/.ai-collab/memory/<id>.md    the person's preferences on this machine, for every project
             (COLLAB_USER_MEMORY=<dir> moves it, COLLAB_USER_MEMORY=off disables it;
             COLLAB_HOME=<dir> moves everything kept outside repositories, COLLAB_HOME=off disables it)

Decisions stay in DECISIONS.md / UI-DECISIONS.md (`decisions` searches them). The state of the
current job stays in STATE.md / CONTEXT.md / the task files. Neither is copied into memory.

Find (cheapest first):
  memory.py recall [WORD ...] [--task TASK-### | FILE] [--paths P ...] [--tags T ...] [--role R]
                   [--phase P] [--error TEXT] [--limit 8] [--full] [--budget 6000]
      The entries that match the work at hand, one line each, with the reason for the match.
  memory.py show ID [ID ...]        One entry in full, with the sha that `update --if-sha` checks.
  memory.py index [--type T] [--layer L] [--role R] [--tags T ...] [--all]      One line per entry.
  memory.py search WORD [WORD ...] [--all]            Entries containing every word, in full.
  memory.py decisions WORD [WORD ...] [--limit 8]     Matching rows of the decision ledgers, newest first.

Write:
  memory.py add --id ID --type T --title .. --summary .. --source .. (--body TEXT | --body-file F)
                [--tags a,b] [--paths g,h] [--roles R,S] [--status S] [--evidence ..] [--enforced-by ..]
                [--layer project|user] [--promote framework] [--allow-similar] [--allow-project-refs]
  memory.py update ID [--if-sha SHA] [field options] [--body-file F]
  memory.py verify ID [--evidence ..]            Mark as checked today (status validated).
  memory.py supersede OLD --by NEW [--reason ..]
  memory.py archive ID --reason ..       Marks the entry obsolete. A replaced or obsolete file may then be moved to
      `archive/` next to the entries: lookups leave it out, `show ID` and `--all` still find it.
  memory.py feedback ID helped|irrelevant|wrong [--note ..]

Check:
  memory.py location                      Where each layer lives for this checkout.
  memory.py location repo|outside [--id ID]
      Choose where this project's entries live (writes .ai-collab/memory/location.json; commit it).
  memory.py lint [--stale-days 60] [--file LEGACY.md]
  memory.py dispatch [ID ...]       Record the assigned list before launching a run.
  memory.py stats [--job JOB] [--json]
  memory.py candidates                    Entries proposed for the framework (promote: framework).

Migrate an agent's own memory (source files are only read, never changed):
  memory.py import-claude --source DIR [--source DIR ...] --draft PLAN.json
  memory.py import-claude --plan PLAN.json [--apply] [--report REPORT.md]

Convert the older lessons file (M-###) into entries, one file each:
  memory.py import-legacy --draft PLAN.json [--file LEGACY.md]
  memory.py import-legacy --plan PLAN.json [--apply] [--retire]
      --retire replaces the lessons file by a table "old ID -> entry"; `show M-001` keeps working.

Types: user, project, experience, workflow, environment. Status: unverified, validated, obsolete,
superseded. Format and rules: .ai-collab/memory/README.md.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import difflib
import fnmatch
import hashlib
import json
import math
import os
import re
import sys
import time
import uuid

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _collab as C  # noqa: E402

# A standalone copy may ship only memory.py and _collab.py.
if Path(__file__).with_name("contract_check.py").is_file():
    from contract_check import allowed_entries, entry_regex
else:
    allowed_entries = entry_regex = None

# Legacy lesson files (MEMORY.md, LESSONS.md)
STATUSES = {"unverified", "validated-project", "validated-framework", "obsolete"}
REQUIRED = ("Symptom", "Root cause", "Solution", "Source")

# One-file-per-entry store
TYPES = ("user", "project", "experience", "workflow", "environment")
ENTRY_STATUSES = ("unverified", "validated", "obsolete", "superseded")
FM_KEYS = ("id", "type", "title", "summary", "tags", "paths", "roles", "triggers", "enforcement", "status", "source", "source_sha",
           "created", "verified", "evidence", "enforced_by", "supersedes", "superseded_by", "promote")
LIST_KEYS = {"tags", "paths", "roles", "triggers", "supersedes"}
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,63}$")
NOT_MEMORY = {
    "decision": "decisions are recorded in .ai-collab/DECISIONS.md or UI-DECISIONS.md, by their decider; "
                "a memory entry may cite the decision ID under --evidence",
    "working": "the state of the current job belongs in STATE.md, CONTEXT.md and the task files",
}
SECRET_PATTERNS = [
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"\bAKIA[0-9A-Z]{16}\b",
    r"\bsk-[A-Za-z0-9_-]{20,}",
    r"\bgh[pousr]_[A-Za-z0-9]{30,}",
    r"\bglpat-[A-Za-z0-9_-]{20,}",
    r"\bxox[baprs]-[A-Za-z0-9-]{10,}",
    r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}",
    r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|(?:access[_-]?|auth[_-]?)?token)\b\s*[:=]\s*['\"]?[^\s'\"`<>{}$%()\[\]]{8,}",
]
TASK_SECTIONS = ("objective", "background", "allowed files", "acceptance criteria", "workflow", "relevant skills",
                 "required verification")
SKIP_FILES = {"README.md", "INDEX.md"}
ARCHIVE = "archive"  # folder next to the entries: history that `show` and `--all` find and nothing recommends
LOCATION_FILE = "location.json"  # project-owned, committed; never shipped by the framework
LOCATIONS = ("outside", "repo")
PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$")
OFF = ("", "off", "none", "0")
# What must not reach the user layer (it is read in every project) or a shared repository
LEDGER_ID_RE = re.compile(r"\b(?:TASK-\d+|(?:UD|FD|IP|D|M|F)-\d{2,}|Q\d{3,})\b")
PERSONAL_PATH_RE = re.compile(r"(?i)(?:\b[a-z]:[\\/]+users[\\/]+|(?<![a-z0-9._-])/(?:home|users)/)([^\\/\s`'\"<>*|]+)")
GENERIC_USERS = {"public", "default", "shared", "user", "username", "name", "me", "you"}
_INFO: dict = {}
LEGACY_ID_RE = re.compile(r"^[MF]-\d+$", re.I)
USAGE_LOG = "memory-usage.ndjson"
CONTRACT_READERS = ("EXECUTOR", "REVIEWER", "VERIFIER")  # the roles a task contract is written for
MIN_CORPUS = 8  # with fewer task contracts than this, how common a term is cannot be told: every match counts in full


# ---------------------------------------------------------------- legacy files

def parse(text: str):
    """Entries of a legacy lesson file (### M-001 Title / - Field: value)."""
    entries = []
    parts = re.split(r"(?m)^### ", text)
    for part in parts[1:]:
        head, _, body = part.partition("\n")
        m = re.match(r"([MF]-\d+)\s+(.*)", head.strip())
        if not m or "[Short Title]" in head:
            continue
        body = body.split("\n## ", 1)[0]
        fields = {}
        for fm in re.finditer(r"(?m)^- ([A-Za-z ]+):[ \t]*(.*)$", body):
            fields[fm.group(1).strip()] = fm.group(2).strip()
        entries.append({"id": m.group(1), "title": m.group(2).strip(), "body": body.strip(), "fields": fields,
                        "status": fields.get("Status", "unverified").strip("`"), "scope": fields.get("Scope", "?")})
    return entries


def legacy_entries(path: Path):
    out = []
    for e in parse(C.read_text(path)):
        f = e["fields"]
        status = "validated" if e["status"].startswith("validated") else e["status"]
        out.append({
            "id": e["id"], "layer": "framework" if e["id"].startswith("F-") else "project", "store": "file",
            "path": path, "type": "experience", "title": e["title"],
            "summary": e["title"], "tags": split_list(f.get("Tags", "")), "paths": [],
            "roles": split_list(f.get("Roles", "")),
            "status": status, "source": f.get("Source", ""), "source_sha": "", "created": "",
            "verified": f.get("Last validated", ""), "evidence": f.get("Evidence", ""),
            "enforced_by": f.get("Enforced by", ""), "supersedes": [], "superseded_by": "", "promote": "",
            "body": e["body"], "legacy": e})
    return out


# ---------------------------------------------------------------- entry files

def split_list(value: str):
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return [v.strip().strip("'\"") for v in value.split(",") if v.strip().strip("'\"")]


def parse_entry(text: str):
    """(meta, body) of an entry file, or (None, text) when it has no front matter."""
    if not text.startswith("---"):
        return None, text
    head, sep, body = text[3:].partition("\n---")
    if not sep:
        return None, text
    meta = {}
    for line in head.splitlines():
        m = re.match(r"^([a-z_]+):\s*(.*)$", line)
        if m:
            meta[m.group(1)] = m.group(2).strip()
    return meta, body.strip("\r\n")


def read_entry(path: Path, layer: str):
    text = C.read_text(path)
    meta, body = parse_entry(text)
    if meta is None:
        return None
    e = {k: (split_list(meta.get(k, "")) if k in LIST_KEYS else meta.get(k, "")) for k in FM_KEYS}
    e.update({"id": e["id"] or path.stem, "layer": layer, "store": "dir", "path": path, "body": body.strip(),
              "sha": C.sha256_text(text.replace("\r\n", "\n"))[:12]})
    e["status"] = e["status"] or "unverified"
    return e


def render_entry(e: dict) -> str:
    lines = ["---"]
    for k in FM_KEYS:
        v = e.get(k)
        if k in LIST_KEYS:
            v = ", ".join(v or [])
        if not v and k not in ("id", "type", "title", "summary", "status", "source", "created"):
            continue
        lines.append(f"{k}: {str(v or '').strip()}")
    lines += ["---", "", (e.get("body") or "").strip(), ""]
    return "\n".join(lines)


def home_dir():
    """Everything kept outside repositories: the user layer and the projects that keep their entries outside."""
    env = os.environ.get("COLLAB_HOME")
    if env is not None:
        if env.strip().lower() in OFF:
            return None
        return Path(env).expanduser()
    return Path.home() / ".ai-collab"


def user_dir():
    env = os.environ.get("COLLAB_USER_MEMORY")
    if env is not None:
        if env.strip().lower() in OFF:
            return None
        return Path(env).expanduser()
    home = home_dir()
    return home / "memory" if home else None


def repo_memory_dir(root: Path) -> Path:
    return C.collab_dir(root) / "memory"


def git_project_id(root: Path) -> str:
    """`<name>-<root commit, 8 characters>`, empty when it cannot be known.

    The root commit of the checked-out history is the same in every worktree and clone of one project and
    different in a project started from a copy of the template; it is what tells projects apart. The name
    (folder of the main checkout) is there for the person who looks at the folders."""
    if C.git(root, "rev-parse", "--is-shallow-repository").strip() == "true":
        return ""
    roots = C.git(root, "rev-list", "--first-parent", "--max-parents=0", "HEAD").split()
    if not roots:
        return ""
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", project_name(root)).strip("-._")[:40] or "project"
    return f"{name}-{roots[-1][:8]}"


def kept_project_id(home, pid: str) -> str:
    """The folder this project already has outside, when the main checkout was renamed or cloned under
    another name: the commit at the end of the id decides, not the name in front of it."""
    base = home / "projects" if home else None
    if not base or (base / pid).is_dir() or not base.is_dir():
        return pid
    same = sorted(d.name for d in base.iterdir() if d.is_dir() and d.name.endswith("-" + pid.rsplit("-", 1)[-1]))
    return same[0] if same else pid


def project_name(root: Path) -> str:
    """Folder name of the main checkout (a worktree's own folder name differs from it)."""
    common = C.git(root, "rev-parse", "--git-common-dir").strip()
    if common:
        p = Path(common)
        p = p if p.is_absolute() else (root / p)
        p = p.resolve()
        return p.parent.name if p.name == ".git" else p.stem
    return root.name


def project_info(root: Path) -> dict:
    """Where this project's entries live: location, dir (None when unusable), id, problem."""
    key = str(root)
    if key in _INFO:
        return _INFO[key]
    repo = repo_memory_dir(root)
    info = {"location": "outside", "dir": None, "id": "", "problem": "", "explicit": False}
    env = os.environ.get("COLLAB_PROJECT_MEMORY")
    setting = C.load_json(repo / LOCATION_FILE, default=None) if (repo / LOCATION_FILE).exists() else {}
    if not isinstance(setting, dict):
        setting, info["problem"] = {}, f"{LOCATION_FILE} is not a JSON object"
    loc = str(setting.get("location") or "outside")
    pid = str(setting.get("project_id") or "")
    info["explicit"] = bool(setting.get("location"))
    if env and env.strip().lower() != "repo":
        info.update({"dir": Path(env).expanduser(), "id": pid, "problem": ""})
        _INFO[key] = info
        return info
    if env:
        loc = "repo"
    if info["problem"]:
        pass
    elif loc not in LOCATIONS:
        info["problem"] = f"{LOCATION_FILE}: location must be one of {', '.join(LOCATIONS)}"
    elif pid and not PROJECT_ID_RE.match(pid):
        info["problem"] = f"{LOCATION_FILE}: project_id must be 3-64 letters, digits, dots, hyphens or underscores"
    else:
        home = home_dir()
        if not pid:
            pid = git_project_id(root)
            pid = kept_project_id(home, pid) if pid else pid
        info.update({"location": loc, "id": pid})
        if loc == "repo":
            info["dir"] = repo
        elif not home:
            info["problem"] = "this project keeps its entries outside the repository and COLLAB_HOME is off"
        elif not pid:
            info["problem"] = ("this project keeps its entries outside the repository and has no project id yet "
                               "(no commit, a shallow clone, or not a git repository): make the first commit, or run "
                               "`memory.py location outside --id <id>` (or `location repo`) and commit the file")
        else:
            info["dir"] = home / "projects" / pid / "memory"
    _INFO[key] = info
    return info


def git_problem(root):
    shallow = C.git(root, "rev-parse", "--is-shallow-repository").strip()
    if shallow == "true":
        return "shallow"
    if shallow == "false":
        return "missing-id"
    return "git-access (check permissions)" if (root / ".git").exists() else "uninitialized"


def sources(root, collected=None):
    states = {}
    for layer in ("project", "user"):
        try:
            folder = project_dir(root) if layer == "project" else user_dir()
            if not folder:
                state = "disabled"
                if layer == "project":
                    state = project_info(root)["problem"]
                    if "no project id" in state:
                        state = git_problem(root)
            else:
                entries = dir_entries(folder, layer)
                next(folder.iterdir(), None)
                if (folder / ARCHIVE).is_dir():
                    next((folder / ARCHIVE).iterdir(), None)
                state = "available" if any(not e["archived"] for e in entries) else "empty"
                if collected is not None:
                    collected.extend(entries)
        except PermissionError:
            state = "permission"
        except FileNotFoundError:
            state = "missing"
        except OSError:
            state = "unreadable"
        states[layer] = state
    return states


def project_dir(root: Path):
    return project_info(root)["dir"]


def register_project(root: Path) -> None:
    """Note the project's name next to its outside folder, so a person can tell the folders apart and
    the user layer can be checked for project names. Never fails the command."""
    info, home = project_info(root), home_dir()
    if not home or not info["id"]:
        return
    f = home / "projects" / info["id"] / "project.json"
    try:
        old = (C.load_json(f, default=None) if f.exists() else None) or {}
        new = {"id": info["id"], "name": project_name(root), "location": info["location"],
               "checkouts": sorted(set(old.get("checkouts") or []) | {root.as_posix()})}
        if new != old:
            write_replace(f, json.dumps(new, ensure_ascii=False, indent=2) + "\n")
    except (OSError, ValueError, AttributeError):
        pass


def known_project_names(root: Path):
    names = {project_name(root)}
    home = home_dir()
    if home and (home / "projects").is_dir():
        for f in (home / "projects").glob("*/project.json"):
            data = C.load_json(f, default=None)
            if isinstance(data, dict) and data.get("name"):
                names.add(str(data["name"]))
    return sorted(n for n in names if len(n) >= 4)


def project_refs(e: dict, root: Path):
    """What ties an entry to one project. Such an entry does not belong in the user layer, which every
    project reads. The source and evidence fields are not checked: they say where the entry came from."""
    blob = "\n".join([e.get("title", ""), e.get("summary", ""), " ".join(e.get("tags") or []), e.get("body", "")])
    low = blob.lower()
    out = [f"names the project {n}" for n in known_project_names(root) if has_term(n, low)]
    ids = sorted(set(LEDGER_ID_RE.findall(blob)))
    if ids:
        out.append("cites ledger ids of one project (" + ", ".join(ids[:4]) + ")")
    return out


def personal_paths(e: dict):
    blob = "\n".join(str(e.get(k, "")) for k in ("title", "summary", "source", "evidence", "body"))
    return sorted({m.group(0) for m in PERSONAL_PATH_RE.finditer(blob) if m.group(1).lower() not in GENERIC_USERS})


def dir_entries(folder, layer: str):
    if not folder or not Path(folder).is_dir():
        return []
    out = []
    for place in (Path(folder), Path(folder) / ARCHIVE):
        for p in sorted(place.glob("*.md")):
            if p.name in SKIP_FILES or p.name.startswith("_"):
                continue
            e = read_entry(p, layer)
            if e:
                out.append(dict(e, archived=place != Path(folder)))
    return out


def add_legacy(root, entries, states=None):
    replaced = {old.lower() for e in entries if e["layer"] == "project" for old in e["supersedes"]}
    for path in (C.collab_dir(root) / "MEMORY.md", C.config_dir(root) / "LESSONS.md"):
        try:
            if path.exists():
                entries.extend(e for e in legacy_entries(path) if e["id"].lower() not in replaced)
        except OSError:
            if states is None:
                raise
            states[path.name] = "unreadable"


def load(root: Path, file=None):
    """Every entry this checkout can see. With `file`, only that legacy lesson file."""
    if file:
        return legacy_entries(Path(file))
    entries = dir_entries(project_dir(root), "project")
    add_legacy(root, entries)
    entries += dir_entries(user_dir(), "user")
    return entries


def active(e: dict) -> bool:
    return e["status"] not in ("obsolete", "superseded") and not e.get("archived")


def archived_refusal(e: dict) -> str:
    return f"memory: {e['id']} is archived ({ARCHIVE}/{e['path'].name}) and is not changed; move the file back first, or add a new entry"


def find(entries, eid: str):
    hits = [e for e in entries if e["id"].lower() == eid.lower()]
    if not hits and LEGACY_ID_RE.match(eid):  # an old lesson ID opens the entry that replaced it
        hits = [e for e in entries if e["store"] == "dir" and eid.lower() in [o.lower() for o in e["supersedes"]]]
    if len(hits) > 1:
        hits.sort(key=lambda e: (not active(e), {"project": 0, "framework": 1, "user": 2}.get(e["layer"], 3)))
    return hits[0] if hits else None


def today() -> str:
    return C.now_local().date().isoformat()


def secrets_in(text: str):
    return [p for p in SECRET_PATTERNS if re.search(p, text)]


def similar(a: str, b: str) -> float:
    a, b = a.strip().lower(), b.strip().lower()
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def near_duplicates(entries, threshold: float = 0.85):
    pairs = []
    for i, a in enumerate(entries):
        for b in entries[i + 1:]:
            if a["id"] == b["id"] and a["layer"] != b["layer"]:
                pairs.append((a, b, "same id in two layers"))
            elif similar(a["title"], b["title"]) > threshold:
                pairs.append((a, b, "near-duplicate titles"))
            elif len(a["summary"]) > 20 and similar(a["summary"], b["summary"]) > threshold:
                pairs.append((a, b, "near-duplicate summaries"))
    return pairs


# ---------------------------------------------------------------- writing (safe for several agents)

class Lock:
    """Exclusive lock file next to an entry; a lock older than two minutes is treated as abandoned."""

    def __init__(self, path: Path):
        self.lock = path.with_suffix(path.suffix + ".lock")

    def __enter__(self):
        for _ in range(50):
            try:
                fd = os.open(str(self.lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    if time.time() - self.lock.stat().st_mtime > 120:
                        os.replace(str(self.lock), str(self.lock) + ".stale")
                        continue
                except OSError:
                    pass
                time.sleep(0.1)
        raise SystemExit(f"memory: {self.lock.name} is held by another process; try again")

    def __exit__(self, *exc):
        for name in (str(self.lock), str(self.lock) + ".stale"):
            try:
                os.remove(name)
            except OSError:
                pass


def write_new(path: Path, text: str) -> None:
    """Create the file; fail if it exists, so two agents cannot both create the same entry."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def write_replace(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def write_user_index() -> None:
    folder = user_dir()
    if not folder or not folder.is_dir():
        return
    with Lock(folder / "INDEX.md"):
        entries = [e for e in dir_entries(folder, "user") if active(e)]
        lines = ["# User memory index", "",
                 "Generated by `memory.py`; do not edit. One line per entry; open the file for the full text.", ""]
        for e in sorted(entries, key=lambda e: (e["type"], e["id"])):
            tags = f" ({', '.join(e['tags'])})" if e["tags"] else ""
            mark = "" if e["status"] == "validated" else " [unverified]"
            lines.append(f"- [{e['title']}]({e['path'].name}) — {e['summary']}{mark}{tags}")
        write_replace(folder / "INDEX.md", "\n".join(lines) + "\n")


def safe_id(value):
    return value if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_][\w.-]{0,127}", value) else ""


def item(eid, entry):
    return {"id": safe_id(eid), "version": (entry.get("sha") or C.sha256_text(entry["body"])[:12]) if entry else ""}


def current_job(root: Path) -> str:
    """The job a lookup or a check belongs to: COLLAB_JOB, else `Current Job` of STATE.md, else empty."""
    if os.environ.get("COLLAB_JOB"):
        return safe_id(os.environ["COLLAB_JOB"])
    try:
        text = C.read_text(C.collab_dir(root) / "STATE.md")
    except OSError:
        return ""
    m = re.search(r"(?m)^## Current Job[ \t]*\n\s*(.*)$", text)
    if not m or m[1].startswith("NO ACTIVE JOB"):
        return ""
    return safe_id(re.match(r"`?([\w.-]*)", m[1])[1])


def log_usage(root: Path, record: dict) -> None:
    """Route evidence to the dispatcher's retained log, even across worktrees."""
    if os.environ.get("COLLAB_MEMORY_NOLOG"):
        return
    context = {k: safe_id(os.environ.get("COLLAB_" + k.upper()))
               for k in ("job", "task", "round", "run", "role", "agent", "contract", "phase")}
    path = Path(os.environ.get("COLLAB_MEMORY_LOG") or C.collab_dir(root) / "logs" / USAGE_LOG)
    if record.get("action") == "task" and not os.environ.get("COLLAB_MEMORY_LOG"):
        try:
            path.parent.mkdir(exist_ok=True)  # the dispatch check needs this record
        except OSError:
            pass  # reported below
    if not context["job"] and not path.parent.is_dir() and not os.environ.get("COLLAB_MEMORY_LOG"):
        return
    row = {**context, "ts": C.iso_now(), "event_id": uuid.uuid4().hex, "action": record["cmd"], **record}
    line = json.dumps(row, ensure_ascii=False)
    if os.environ.get("COLLAB_MEMORY_LOG") == "stderr":
        print(line, file=sys.stderr)
        return
    try:
        if not path.is_absolute() or path.name != USAGE_LOG:
            raise ValueError("expected an absolute memory usage log")
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")
    except (OSError, ValueError) as exc:
        print(f"memory: usage log unavailable ({type(exc).__name__})", file=sys.stderr)
        print(line, file=sys.stderr)


def emit(text):
    # Make the measured UTF-8 bytes include the final newline on Windows too.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(newline="\n")
    print(text)
    return len((text + "\n").encode("utf-8"))


# ---------------------------------------------------------------- retrieval

def has_term(term: str, text: str) -> bool:
    """`text` is lower case. ASCII terms match whole words, other scripts match as substrings."""
    t = term.strip().lower()
    if not t:
        return False
    if re.fullmatch(r"[a-z0-9_.+#/\\ -]+", t):
        return re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])", text) is not None
    return t in text


def glob_prefix(pattern: str) -> str:
    return re.split(r"[*?\[]", pattern)[0]


def path_hit(path: str, pattern: str) -> bool:
    path, pattern = path.replace("\\", "/").lower(), pattern.replace("\\", "/").lower().replace("**", "*")
    if fnmatch.fnmatch(path, pattern):
        return True
    a, b = glob_prefix(path.replace("**", "*")), glob_prefix(pattern)
    if not a or not b:
        return False
    wild = any(c in path for c in "*?[")
    return (wild and b.startswith(a)) or path.rstrip("/").startswith(b.rstrip("/") + "/") or a == b


def task_values(text: str, section: str):
    """Only explicit bullets can supply triggers or category tags."""
    values = []
    inside = fenced = False
    for line in re.sub(r"<!--.*?-->", "", text, flags=re.S).splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        elif not fenced:
            if line.startswith(("# ", "## ")):
                inside = line.rstrip().lower() == "## " + section.lower()
            elif inside:
                bullet = re.fullmatch(r"\s*(?:[-*+]|\d+[.)])\s+\x60?([^\s\x60<>\[\],:]+)\x60?\s*(?::.*)?", line)
                if bullet and bullet[1].lower() != "none" and re.search(r"\w", bullet[1]):
                    values.append(bullet[1])
    return list(dict.fromkeys(values))


def read_hashed(path: Path):
    """(text, SHA-256) of one read, so that the hash belongs to exactly this text."""
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    return text, hashlib.sha256(raw).hexdigest().upper()


def task_query(root: Path, ref: str):
    """(work description for scoring, its paths, the full contract, the file, the hash of exactly that text)."""
    p = Path(ref)
    if not p.is_file():
        folder = C.collab_dir(root) / "tasks"
        exact = folder / f"{ref}.md"  # before TASK-001-notes.md, which sorts first
        hits = [exact] if exact.is_file() else sorted(folder.glob(ref + "*.md"))
        if not hits:
            raise SystemExit(f"memory: no task file for {ref!r} under .ai-collab/tasks/")
        p = hits[0]
    text, digest = read_hashed(p)
    title = text.split("\n", 1)[0]
    kept, paths = [title], allowed_entries(text) if allowed_entries else []
    for part in re.split(r"(?m)^## ", text)[1:]:
        head, _, body = part.partition("\n")
        name = head.strip().lower()
        if name in TASK_SECTIONS or name.startswith("round "):
            body = re.sub(r"<!--.*?-->", "", body, flags=re.S)
            kept.append(body)
            if name == "allowed files" and not allowed_entries:
                for line in body.splitlines():
                    for cand in re.findall(r"`([^`]+)`", line) or [line.strip().lstrip("-* ").split(" ", 1)[0]]:
                        cand = cand.strip()
                        if cand and " " not in cand and not cand.startswith("[") and ("/" in cand or "." in cand):
                            paths.append(cand)
    return "\n".join(kept), paths, text, p, digest


class Corpus:
    """The project's own task contracts, read to tell a term that marks one task from a term every task carries.

    A tag that nearly every contract mentions, or a path pattern that covers the whole code base, matches
    every task and so says nothing about the one at hand. `weight` is 1 for a term found in a single
    contract and falls on a log scale to 0 for a term found in all of them. With fewer than MIN_CORPUS
    contracts nothing is discounted. Only what the caller did not choose is weighed (text of a task or of
    an error, and paths); `--tags` and words given on the command line always count in full."""

    def __init__(self, root: Path):
        self.root, self.docs, self.seen = root, None, {}

    def load(self):
        if self.docs is None:
            self.docs = []
            for p in sorted((C.collab_dir(self.root) / "tasks").glob("TASK-*.md")):
                try:
                    text, paths, *_ = task_query(self.root, str(p))
                except OSError:
                    continue
                self.docs.append((text.lower(), paths))
        return self.docs

    def weight(self, kind: str, value: str) -> float:
        key = (kind, value.lower())
        if key not in self.seen:
            docs = self.load()
            if len(docs) < MIN_CORPUS:
                self.seen[key] = 1.0
            else:
                if kind == "tag":
                    df = sum(1 for text, _ in docs if has_term(value, text))
                else:
                    df = sum(1 for _, paths in docs if any(path_hit(p, value) for p in paths))
                self.seen[key] = math.log(len(docs) / max(df, 1)) / math.log(len(docs))
        return self.seen[key]


def score(e: dict, words, qtags, qpaths, qtext: str, role: str, corpus=None):
    """(score, reasons). The reasons are ordered by what they added, the most specific first."""
    parts = []
    head = " ".join([e["id"], e["title"], e["summary"], " ".join(e["tags"])]).lower()
    body = e["body"].lower()
    for t in e["tags"]:
        if t.lower() in qtags:
            parts.append((6.0, f"tag {t}"))
        elif qtext and has_term(t, qtext):
            parts.append((4.0 * (corpus.weight("tag", t) if corpus else 1.0), f"mentions {t}"))
    hits = sorted(((corpus.weight("path", g) if corpus else 1.0, g) for g in e["paths"]
                   if any(path_hit(p, g) for p in qpaths)), key=lambda h: -h[0])
    parts += [(5.0 * w, f"path {g}") for w, g in hits[:2]]
    for w in words:
        if has_term(w, head):
            parts.append((3.0, f"word {w}"))
        elif w.lower() in body:
            parts.append((1.0, f"text {w}"))
    s = sum(p for p, _ in parts)
    if role and e["roles"]:
        s += 1 if role.upper() in [r.upper() for r in e["roles"]] else -2
    if s > 0 and e["status"] == "unverified":
        s *= 0.8
    parts.sort(key=lambda p: -p[0])
    return s, [text for p, text in parts if p >= 0.5]


def line_of(e: dict, why=None) -> str:
    mark = "" if e["status"] == "validated" else f" {e['status'].upper()}"
    mark += " ARCHIVED" if e.get("archived") else ""
    tail = f"  (why: {', '.join(why[:3])})" if why else ""
    return f"{e['id']} [{e['type']}, {e['layer']}{mark}] {e['summary'] or e['title']}{tail}"


def query_words(given):
    """The words of a lookup. An argument that holds several words ("sqlite timeout", quoted by the caller)
    counts as each of its words and as the phrase: read as one term only, it matches nothing unless an entry
    carries that exact phrase."""
    out = []
    for arg in given:
        parts = arg.split()
        for w in (parts if len(parts) > 1 else []) + [arg.strip()]:
            if w and w.lower() not in [o.lower() for o in out]:
                out.append(w)
    return out


def selected_entries(entries):
    """Resolve collisions exactly as show and dispatch do."""
    grouped = {}
    for entry in entries:
        grouped.setdefault(entry["id"].lower(), []).append(entry)
    return [find(group, eid) for eid, group in grouped.items()]


def rule_scope(path, pattern):
    # A ranking prefix alone cannot establish a requirement.
    path, pattern = (re.sub(r"^\./", "", p.replace("\\", "/").lower()) for p in (path, pattern))
    if entry_regex is None:
        return True if path == pattern else None  # review uncertain scope manually
    if not re.search(r"[*?]", path):
        return bool(entry_regex(pattern).fullmatch(path))
    if not re.search(r"[*?]", pattern):
        return bool(entry_regex(path).fullmatch(pattern))

    # Only enforce overlapping globs with a concrete path matching both.
    for glob in (path, pattern):
        candidate = re.sub(r"[*?]", "x", glob.replace("**/", ""))
        if entry_regex(path).fullmatch(candidate) and entry_regex(pattern).fullmatch(candidate):
            return True
    for a, b in ((path, pattern), (path[::-1], pattern[::-1])):
        left, right = glob_prefix(a), glob_prefix(b)
        if not left.startswith(right) and not right.startswith(left):
            return False
    return None


def rule_plan(entries, triggers, roles, paths=()):
    # Explicit positive actions only.
    entries = selected_entries(entries)
    required, classify, conflicts, scope_review = {}, [], set(), []
    replaced = {(e["layer"], old) for e in entries for old in e["supersedes"]}
    for e in entries:
        eid = e["id"]
        if not active(e) or (e["layer"], eid) in replaced or e["superseded_by"]:
            continue
        readers = sorted(set(roles).intersection(r.upper() for r in e["roles"]))
        matched = sorted(set(triggers).intersection(e.get("triggers", [])))
        if (e["roles"] and not readers) or not matched or not (e.get("enforcement") == "required" and e["status"] == "validated"):
            continue
        if e["paths"]:
            overlaps = {rule_scope(p, g) for p in paths for g in e["paths"]}
            if True not in overlaps:
                if None in overlaps:
                    scope_review.append(eid)
                continue
        if check_entry(e):
            continue
        if not readers:
            classify.append(eid)
            continue
        required[eid] = dict(item(eid, e), layer=e["layer"], roles=readers, triggers=matched)
    for e in entries:
        if e["id"] in required:
            for tag in e["tags"]:
                other = tag.partition("conflicts-")[2]
                if tag.startswith("conflicts-") and other in required:
                    if not set(required[other]["roles"]).isdisjoint(required[e["id"]]["roles"]):
                        conflicts.add(tuple(sorted((other, e["id"]))))
    return dict(required=required, classify=classify, scope_review=scope_review,
                conflicts=[list(pair) for pair in sorted(conflicts)])


def cmd_recall(args, root: Path, entries) -> int:
    words = query_words(args.words)
    qtext, qpaths = "", [p.replace("\\", "/") for p in (args.paths or [])]
    qtags = {t.lower() for t in (args.tags or [])}
    triggers = set(args.trigger)
    if args.task:
        t, p, contract, task_file, digest = task_query(root, args.task)
        triggers.update(task_values(contract, "Memory Triggers"))
        qtags.update(tag.lower() for tag in task_values(contract, "Memory Tags"))
        qtext += "\n" + t
        qpaths += p
    if args.error:
        qtext += "\n" + args.error
    if args.phase:
        qtags.add(args.phase.lower())
    qtext = qtext.lower()
    if args.task or args.trigger:
        entries = selected_entries(entries)
    # A contract's list is read by the agents the task is assigned to: without --role, `--task` leaves out
    # the entries marked for other roles only and names them on one line for whoever writes the contract.
    for_contract = bool(args.task) and not args.role
    ranked, aside, corpus = [], [], Corpus(root)
    readers = [args.role.upper()] if args.role else CONTRACT_READERS
    plan = rule_plan(entries, triggers, readers, qpaths)
    pool = [e for e in entries if active(e) and (e["id"] in plan["required"] or
            ((not args.layer or e["layer"] == args.layer) and (not args.type or e["type"] == args.type)))]
    mandatory = []
    for e in pool:
        if e["id"] in plan["required"]:
            data = plan["required"][e["id"]]
            mandatory.append((0, "", e, ["required " + ",".join(data["roles"]), data["version"],
                                         "trigger " + ",".join(data["triggers"])]))
            continue
        if args.task or triggers:
            if e.get("enforcement") == "required" or (e.get("triggers") and triggers.isdisjoint(e["triggers"])):
                continue
            if (args.role or e.get("triggers")) and e["roles"] and set(readers).isdisjoint(r.upper() for r in e["roles"]):
                continue
        s, why = score(e, words, qtags, qpaths, qtext, args.role or "", corpus)
        if s < args.min_score:
            continue
        row = (s, e["verified"] or e["created"] or "", e, why)
        if for_contract and e["roles"] and not {r.upper() for r in e["roles"]} & set(CONTRACT_READERS):
            aside.append(row)
        else:
            ranked.append(row)
    order = lambda r: (-r[0], r[1] == "", r[2]["id"])  # noqa: E731
    ranked.sort(key=order)
    aside.sort(key=order)
    shown = mandatory + ranked[:args.limit]
    out = [f"memory recall: {len(shown)} of {len(pool)} entries"
           + (f" ({len(ranked) - args.limit} more below the limit)" if len(ranked) > args.limit else "")]
    used = 0
    for s, _, e, why in shown:
        if args.full and used + len(e["body"]) <= args.budget:
            out.append(f"\n### {line_of(e, why)}\n{e['body']}")
            used += len(e["body"])
        else:
            out.append("- " + line_of(e, why))
    if any(e["status"] != "validated" for _, _, e, _ in shown):
        out.append("UNVERIFIED entries are hints from one observation, not rules; check before relying on them.")
    if plan["scope_review"]:
        out.append("Review scope manually: " + ", ".join(plan["scope_review"]))
    classify = plan["classify"]
    if args.task or triggers:
        classify.extend(e["id"] for _, _, e, _ in shown if not e["roles"])
    if classify:
        out.append("Classify roles manually: " + ", ".join(classify))
    for pair in plan["conflicts"]:
        out.append("CONFLICT: pause this action and inspect sources with show " + " ".join(pair))
    if shown and not args.full:
        out.append("Full text: python scripts/collab/memory.py show <id> [<id> ...]")
    if not shown and args.task and not plan["scope_review"] and not classify:
        out.append("No entry is specific to this task (terms that most of the project's contracts carry do not count): "
                   "write `None` under Relevant Memory.")
    # A contract id given as a word is matched against the entries' text, where it never stands.
    for w in words:
        tid = w.upper()
        if (re.fullmatch(r"TASK-\d+", tid) and tid != (args.task or "").upper()
                and sorted((C.collab_dir(root) / "tasks").glob(tid + "*.md"))):
            out.append(f"`{w}` was looked up as a word of the text. For the entries that fit that contract: "
                       f"python scripts/collab/memory.py recall --task {tid}")
    if aside:
        out.append("Not for the contract, marked for other roles: " + ", ".join(r[2]["id"] for r in aside[:5])
                   + (f" and {len(aside) - 5} more" if len(aside) > 5 else "") + " (`--role <ROLE>` lists them).")
    if project_info(root)["problem"] and args.layer in (None, "project"):
        out.append("NOTE: the project's entries were not read: " + project_info(root)["problem"])
    text = "\n".join(out)
    size = emit(text)
    items = [dict(item(e["id"], e), rank=i, reasons=[w.split()[0] for w in why], result="recommended")
             for i, (_, _, e, why) in enumerate(shown, 1)]
    record = {"cmd": "recall", "action": "error" if args.error else "task" if args.task else "general",
              "words": len(words), "paths": len(qpaths), "pool": len(pool), "items": items,
              "hits": [x["id"] for x in items], "bytes": size}
    if args.task:
        # The dispatch check looks for this lookup by job, task and contract text.
        record["task"] = safe_id(task_file.stem)
        record["job"] = current_job(root)
        record["contract"] = digest  # never COLLAB_CONTRACT, which can be left over from another text
    if args.role and not os.environ.get("COLLAB_ROLE"):
        record["role"] = safe_id(args.role)
    if args.phase:
        record["phase"] = safe_id(args.phase)
    log_usage(root, record)
    return 0


def cmd_decisions(args, root: Path) -> int:
    words = [w.lower() for w in args.words]
    rows = []
    for name in ("DECISIONS.md", "UI-DECISIONS.md"):
        p = C.collab_dir(root) / name
        if not p.exists():
            continue
        for line in C.read_text(p).splitlines():
            m = re.match(r"^\|\s*([A-Z]{1,3}-\d+)\s*\|", line)
            if m and all(w in line.lower() for w in words):
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                rows.append((cells, name))
    rows.reverse()
    for cells, name in rows[:args.limit]:
        text = " | ".join(cells[4:]) if len(cells) > 4 else " | ".join(cells[1:])
        if len(text) > args.width:
            text = text[:args.width] + " …"
        meta = " ".join(c for c in cells[1:4] if c)
        print(f"{cells[0]} ({meta}; {name}): {text}")
    print(f"[{min(len(rows), args.limit)} of {len(rows)} matching decision rows; the ledger row is the authority, read it before acting]")
    return 0


# ---------------------------------------------------------------- lifecycle commands

def build_entry(args, existing=None) -> dict:
    e = dict(existing or {k: ([] if k in LIST_KEYS else "") for k in FM_KEYS})
    for k in ("type", "title", "summary", "status", "source", "evidence", "promote", "enforced_by", "enforcement"):
        v = getattr(args, k, None)
        if v is not None:
            e[k] = v.strip()
    for k in ("tags", "paths", "roles", "triggers"):
        v = getattr(args, k, None)
        if v is not None:
            e[k] = split_list(v)
    body = None
    if getattr(args, "body_file", None):
        body = C.read_text(Path(args.body_file))
    elif getattr(args, "body", None) is not None:
        body = args.body
    if body is not None:
        e["body"] = body.strip()
    return e


def check_entry(e: dict):
    problems = []
    for key in FM_KEYS:
        values = e.get(key, []) if key in LIST_KEYS else [e.get(key)]
        if any(value and value.splitlines() != [value] for value in values):
            problems.append(f"{key} must be a single line")
    if not ID_RE.match(e.get("id", "")):
        problems.append("id must be lower-case letters, digits and hyphens (3-64 characters)")
    if e.get("type") in NOT_MEMORY:
        problems.append(f"type '{e['type']}' is not stored in memory: {NOT_MEMORY[e['type']]}")
    elif e.get("type") not in TYPES:
        problems.append(f"type must be one of {', '.join(TYPES)}")
    if e.get("status") not in ENTRY_STATUSES:
        problems.append(f"status must be one of {', '.join(ENTRY_STATUSES)}")
    for k in ("title", "summary", "source"):
        if not e.get(k):
            problems.append(f"missing {k}")
    if len(e.get("summary", "")) > 240 or "\n" in e.get("summary", ""):
        problems.append("summary must be one line of at most 240 characters")
    if not (e.get("body") or "").strip():
        problems.append("empty body")
    if e.get("enforcement") == "required":
        if e.get("status") == "unverified":
            problems.append("required needs validated")
        if not e.get("triggers"):
            problems.append("required needs triggers")
    elif e.get("enforcement") not in ("", None, "hint"):
        problems.append("unknown enforcement")
    human = e.get("source", "").lower().startswith("human")
    if e.get("type") == "user" and e.get("status") == "validated" and not human:
        problems.append("a validated user preference needs a source that starts with 'human' (what the person said, and when); "
                        "an agent's inference stays unverified")
    if e.get("status") == "validated" and not (e.get("evidence") or e.get("enforced_by") or human):
        problems.append("validated needs evidence, an enforcing asset, or a human source")
    if e.get("status") == "superseded" and not e.get("superseded_by"):
        problems.append("superseded needs superseded_by")
    if e.get("promote") and e["promote"] != "framework":
        problems.append("promote can only be 'framework'")
    blob = "\n".join(str(e.get(k, "")) for k in ("title", "summary", "source", "evidence", "body"))
    if secrets_in(blob):
        problems.append("looks like it contains a secret (key, token or password); store where the secret lives, never its value")
    return problems


def import_target(folder: Path, eid: str) -> Path:
    """The file an import would write. An archived entry of that ID counts: it was retired on purpose."""
    old = folder / ARCHIVE / f"{eid}.md"
    return old if old.exists() else folder / f"{eid}.md"


def target_dir(root: Path, layer: str) -> Path:
    if layer == "user":
        folder = user_dir()
        if not folder:
            raise SystemExit("memory: the user layer is disabled (COLLAB_USER_MEMORY=off or COLLAB_HOME=off)")
        return folder
    info = project_info(root)
    if not info["dir"]:
        raise SystemExit(f"memory: {info['problem']}")
    return info["dir"]


def warn_classification(entry, layer, entries, cmd="add"):
    roles = {"HUMAN_OWNER", "ORCHESTRATOR", *CONTRACT_READERS, "SCRIBE"}
    for role in entry["roles"]:
        if role.upper() not in roles:
            print(f"memory {cmd} warning: unknown role '{role}' (see ROLES.md)", file=sys.stderr)
    if not entry["tags"]:
        print(f"memory {cmd} warning: no tags supplied. Consider a task and topic tag.", file=sys.stderr)
        return

    starter = ("bugfix", "build", "test", "docs", "review", "dispatch", "git", "worktree")
    vocabulary = {tag: tag for tag in starter}
    for existing in entries:
        if existing["layer"] in (layer, "framework") and active(existing):
            for tag in existing["tags"]:
                vocabulary.setdefault(tag.casefold(), tag)
    for tag in entry["tags"]:
        key = tag.casefold()
        if key in vocabulary:
            continue
        matches = difflib.get_close_matches(key, vocabulary, n=1, cutoff=0.8)
        if matches:
            suggestion = vocabulary[matches[0]]
            print(f"memory {cmd} warning: tag '{tag}' is close to '{suggestion}'", file=sys.stderr)


def write_problems(args, root, e, layer, entries):
    problems = check_entry(e)
    if layer == "user" and e.get("type") == "project":
        problems.append("project knowledge belongs to the project layer, not the user layer")
    if layer == "user" and not args.allow_project_refs:
        problems += [f"{r}: the user layer is read in every project, so write it without the project's details, "
                     "or add it to the project layer (--allow-project-refs when the reference is meant)"
                     for r in project_refs(e, root)]
    if not args.allow_similar:
        probe = dict(e, layer=layer)
        for a, b, why in near_duplicates([probe] + [x for x in entries if active(x)]):
            if a is probe:
                if args.cmd == "update" and b["id"] == e["id"]:
                    continue  # updating cannot introduce a new ID collision
                other = "a user entry" if layer != "user" and b["layer"] == "user" else f"{b['id']} ({b['layer']})"
                problems.append(f"{why} with {other}: update that entry, or pass --allow-similar")
    return problems


def cmd_add(args, root: Path, entries) -> int:
    e = build_entry(args)
    e["id"] = args.id
    e["status"] = e["status"] or "unverified"
    e["created"] = today()
    if e["status"] == "validated":
        e["verified"] = today()
    problems = write_problems(args, root, e, args.layer, entries)
    known = find([x for x in entries if x["layer"] == args.layer or x["store"] == "file"], args.id)
    if known:
        problems.append(f"{args.id} is the id of an archived entry; choose another id" if known.get("archived") else
                        f"{args.id} already exists; use `update`, or `supersede` it with a new entry")
    if problems:
        print("memory add refused:\n- " + "\n- ".join(problems))
        return 1
    path = target_dir(root, args.layer) / f"{args.id}.md"
    try:
        write_new(path, render_entry(e))
    except FileExistsError:
        print(f"memory add refused: {path} was created by another process; read it, then `update` it")
        return 1
    warn_classification(e, args.layer, entries)
    if args.layer == "user":
        write_user_index()
    else:
        register_project(root)
        if project_info(root)["location"] == "repo" and personal_paths(e):
            print("note: this entry is committed with the repository and contains a personal path ("
                  + ", ".join(personal_paths(e)[:3]) + "); write it relative to the project or to the home folder (~)")
    log_usage(root, {"cmd": "add", "id": args.id, "layer": args.layer, "type": e["type"], "status": e["status"]})
    print(f"added {args.id} ({args.layer}, {e['type']}, {e['status']}) -> {path}")
    return 0


def mutate(root: Path, entries, eid: str, change, if_sha=None, update=None, layer=None) -> int:
    e = find(entries if not layer else [x for x in entries if x["layer"] == layer], eid)
    if not e:
        print(f"memory: no entry {eid}")
        return 1
    if e["store"] != "dir":
        print(f"memory: {eid} lives in {e['path'].name}; edit that file by hand (legacy entry)")
        return 1
    if e.get("archived"):
        print(archived_refusal(e))
        return 1
    with Lock(e["path"]):
        cur = read_entry(e["path"], e["layer"])  # read again inside the lock: never write over a newer version
        if if_sha and cur["sha"] != if_sha:
            print(f"memory: {eid} changed since you read it (sha {cur['sha']}, expected {if_sha}); `show` it again and redo the change")
            return 1
        new = change(dict(cur))
        if cur["superseded_by"] and active(new):
            print("memory: cannot reactivate a superseded entry")
            return 1
        if update:
            others = [x for x in entries if x["path"] != e["path"]]
            problems = write_problems(update, root, new, e["layer"], others)
        else:
            problems = check_entry(new)
        if problems:
            print("memory: change refused:\n- " + "\n- ".join(problems))
            return 1
        write_replace(e["path"], render_entry(new))
    if update:
        warn_classification(new, e["layer"], others, "update")
    if e["layer"] == "user":
        write_user_index()
    print(f"updated {eid} ({e['layer']}, {new['status']})")
    return 0


def cmd_update(args, root: Path, entries) -> int:
    def change(cur):
        new = build_entry(args, cur)
        changed = any(new[k] != cur[k] for k in ("title", "summary", "body", "type", "roles", "triggers",
                                                 "paths", "enforcement", "source"))
        fresh = (any(new[k] and new[k] != cur[k] for k in ("evidence", "enforced_by")) or
                 (new["source"] != cur["source"] and new["source"].lower().startswith("human")))
        if changed and not fresh:
            new.update(verified="", evidence="", enforced_by="")
            if new["status"] == "validated":
                new["status"] = "unverified"
                if new["enforcement"] == "required":
                    new["enforcement"] = "hint"
                print("memory update: no new evidence, reverting to unverified", file=sys.stderr)
        elif new["status"] == "validated" and (args.status or fresh):
            new["verified"] = today()
        return new
    return mutate(root, entries, args.id, change, args.if_sha, update=args, layer=args.layer)


def cmd_verify(args, root: Path, entries) -> int:
    def change(cur):
        cur["status"], cur["verified"] = "validated", today()
        if args.evidence:
            cur["evidence"] = "; ".join(x for x in (cur.get("evidence", ""), args.evidence) if x)
        return cur
    return mutate(root, entries, args.id, change, layer=args.layer)


def cmd_supersede(args, root: Path, entries) -> int:
    old, new = find(entries, args.id), find(entries, args.by)
    if not old or not new or old["store"] != "dir" or new["store"] != "dir" or old["layer"] != new["layer"]:
        print("memory: supersede needs two writable entries in the same layer")
        return 1
    for e in (old, new):
        if e.get("archived"):
            print(archived_refusal(e))
            return 1
    if old["path"] == new["path"]:
        print("memory: cannot supersede an entry with itself")
        return 1

    first, second = sorted((old["path"], new["path"]))
    with Lock(first), Lock(second):
        old, new = (read_entry(e["path"], e["layer"]) for e in (old, new))
        if any(not active(e) or e["superseded_by"] for e in (old, new)):
            print("memory: both entries must be active and unreplaced")
            return 1
        previous = C.read_text(old["path"])
        old["status"], old["superseded_by"] = "superseded", new["id"]
        note = f"> Superseded {today()} by [[{new['id']}]]" + (f": {args.reason}" if args.reason else "")
        old["body"] += "\n\n" + note
        new["supersedes"] = sorted(set(new["supersedes"]) | {old["id"]})
        problems = check_entry(old) + check_entry(new)
        if problems:
            print("memory: change refused:\n- " + "\n- ".join(problems))
            return 1
        write_replace(old["path"], render_entry(old))
        try:
            write_replace(new["path"], render_entry(new))
        except OSError as exc:
            try:
                write_replace(old["path"], previous)
            except OSError:
                print(f"memory: restore {old['path']} from backup and rebuild the index")
                return 1
            if old["layer"] == "user":
                write_user_index()  # a concurrent rebuild may have seen the temporary supersession
            print(f"memory: replacement failed, old entry restored: {exc}")
            return 1
    if old["layer"] == "user":
        write_user_index()
    print(f"superseded {old['id']} by {new['id']}")
    return 0


def cmd_archive(args, root: Path, entries) -> int:
    def change(cur):
        cur["status"] = "obsolete"
        cur["body"] = cur["body"].rstrip() + f"\n\n> Archived {today()}: {args.reason}"
        return cur
    return mutate(root, entries, args.id, change, layer=args.layer)


def cmd_feedback(args, root: Path, entries) -> int:
    if not find(entries, args.id):
        print(f"memory: no entry {args.id}")
        return 1
    log_usage(root, {"cmd": "feedback", "id": args.id, "verdict": args.verdict})
    print(f"recorded: {args.id} {args.verdict}")
    if args.verdict == "wrong":
        print("A wrong entry must not stay active: `update` it, `supersede` it with the corrected entry, or `archive` it.")
    return 0


# ---------------------------------------------------------------- checks

def lint_legacy(entries, stale_days: int):
    problems = []
    now = C.now_local().date()
    for e in entries:
        raw = e["legacy"]
        missing = [f for f in REQUIRED if f not in raw["fields"]]
        if missing:
            problems.append(f"{e['id']}: missing {missing}")
        if raw["status"] not in STATUSES:
            problems.append(f"{e['id']}: unknown status '{raw['status']}'")
        if raw["status"].startswith("validated") and not raw["fields"].get("Enforced by"):
            problems.append(f"{e['id']}: validated but no 'Enforced by' asset (a prose-only lesson does not prevent recurrence)")
        lv = raw["fields"].get("Last validated")
        if raw["status"] == "unverified" and lv:
            try:
                if (now - dt.date.fromisoformat(lv[:10])).days > stale_days:
                    problems.append(f"{e['id']}: unverified for more than {stale_days} days; validate or mark obsolete")
            except ValueError:
                problems.append(f"{e['id']}: bad 'Last validated' date {lv!r}")
    return problems


def age_days(value: str):
    try:
        return (C.now_local().date() - dt.date.fromisoformat(value[:10])).days
    except (ValueError, TypeError):
        return None


def stale(e: dict, stale_days: int, validated_days: int = 180) -> bool:
    if e["store"] != "dir" or not active(e):
        return False
    if e["status"] == "unverified":
        age = age_days(e["created"])
        return age is not None and age > stale_days
    age = age_days(e["verified"] or e["created"])
    return age is not None and age > validated_days


def cmd_lint(args, root: Path, entries) -> int:
    legacy = [e for e in entries if e["store"] == "file"]
    files = [e for e in entries if e["store"] == "dir"]
    problems = lint_legacy(legacy, args.stale_days)
    ids = {e["id"] for e in entries}
    for (layer, eid), n in collections.Counter((e["layer"], e["id"]) for e in files).items():
        if n > 1:
            problems.append(f"{eid} ({layer}): {n} files have this id ({ARCHIVE}/ included); keep one")
    for e in files:
        tag = f"{e['id']} ({e['layer']})"
        if e["path"].stem != e["id"]:
            problems.append(f"{tag}: id does not match the file name {e['path'].name}")
        problems += [f"{tag}: {p}" for p in check_entry(e)]
        if e["archived"] and e["status"] not in ("obsolete", "superseded"):
            problems.append(f"{tag}: is in {ARCHIVE}/ but its status is {e['status']}; move the file back and run `archive` or "
                            "`supersede` first")
        if e["superseded_by"] and e["superseded_by"] not in ids:
            problems.append(f"{tag}: superseded_by {e['superseded_by']} does not exist")
        for old in e["supersedes"]:
            if old not in ids and not LEGACY_ID_RE.match(old):
                problems.append(f"{tag}: supersedes {old}, which does not exist")
        if e["status"] == "unverified" and stale(e, args.stale_days):
            problems.append(f"{tag}: unverified for more than {args.stale_days} days; verify it, or archive it")
    for a, b, why in near_duplicates([e for e in entries if active(e)]):
        if "user" in (a["layer"], b["layer"]) and a["layer"] != b["layer"]:
            problems.append(f"{why} across layers (user entry hidden)")
        else:
            problems.append(f"{a['id']} and {b['id']}: {why}")
    warnings = []
    info = project_info(root)
    if not args.file:
        if info["problem"]:
            problems.append(f"project layer: {info['problem']}")
        stray = dir_entries(repo_memory_dir(root), "project") if info["location"] != "repo" else []
        if stray:
            problems.append(f"project layer: {len(stray)} entry file(s) in .ai-collab/memory/ although this project keeps its "
                            "entries outside the repository; they are not read. Move them to the folder `memory.py location` "
                            "prints, or run `memory.py location repo`")
        left = [e for e in legacy if e["path"].name == "MEMORY.md"]
        if left:
            warnings.append(f"{len(left)} lesson(s) still in MEMORY.md, which the framework no longer uses: convert them with "
                            "`memory.py import-legacy --draft <plan>`, then `--plan <plan> --apply --retire`")
        for e in files:
            if not active(e):
                continue
            if e["layer"] == "user":
                warnings += [f"{e['id']} (user): {r}; the user layer is read in every project" for r in project_refs(e, root)]
            elif e["layer"] == "project" and info["location"] == "repo" and personal_paths(e):
                warnings.append(f"{e['id']} (project): personal path in an entry committed with the repository ("
                                + ", ".join(personal_paths(e)[:3]) + ")")
    folder = user_dir()
    if not args.file and folder and folder.is_dir():
        idx = folder / "INDEX.md"
        want = {e["path"].name for e in dir_entries(folder, "user") if active(e)}
        have = set(re.findall(r"\]\(([^)]+\.md)\)", C.read_text(idx))) if idx.exists() else set()
        if want != have:
            problems.append("user layer: INDEX.md is out of date (run `memory.py index --write-user-index`)")
    for p in problems:
        print(p)
    for w in warnings:
        print("warning: " + w)
    print(f"memory lint: {len(entries)} entries, {len(problems)} problem(s)"
          + (f", {len(warnings)} warning(s)" if warnings else ""))
    return 1 if problems else 0


def cmd_location(args, root: Path) -> int:
    repo = repo_memory_dir(root)
    if args.where:
        if args.id and not PROJECT_ID_RE.match(args.id):
            print("memory: --id must be 3-64 letters, digits, dots, hyphens or underscores")
            return 1
        data = {"location": args.where}
        if args.id:
            data["project_id"] = args.id
        write_replace(repo / LOCATION_FILE, json.dumps(data, indent=2) + "\n")
        _INFO.clear()
        register_project(root)
        print(f"wrote {(repo / LOCATION_FILE).as_posix()}; commit it so every worktree and clone uses the same place")
    info = project_info(root)
    where = info["dir"].as_posix() if info["dir"] else "UNAVAILABLE"
    kind = {"repo": "in the repository: versioned, shared with everyone who has the repository",
            "outside": "outside the repository: private to this machine, shared by every worktree at once"}[info["location"]]
    chosen = "" if info["explicit"] or os.environ.get("COLLAB_PROJECT_MEMORY") else " (default; no location.json)"
    print(f"project  {where}\n         {kind}{chosen}" + (f"\n         project id {info['id']}" if info["id"] else ""))
    if info["problem"]:
        print(f"         PROBLEM: {info['problem']}")
    elif args.create:
        folder = info["dir"]
        if folder.is_dir():
            print("         found project memory folder")
        else:
            try:
                folder.mkdir(parents=True, exist_ok=True)
                print("         created project memory folder")
            except OSError as e:
                info["problem"] = f"the project memory folder cannot be created ({e.strerror})"
                print(f"         PROBLEM: {info['problem']}")
    print(f"user     {user_dir().as_posix() if user_dir() else 'disabled'}")
    print(f"framework {(C.config_dir(root) / 'LESSONS.md').as_posix()}")
    if (C.collab_dir(root) / "MEMORY.md").exists():
        print(f"legacy   {(C.collab_dir(root) / 'MEMORY.md').as_posix()} (no longer used by the framework: `memory.py import-legacy`)")
    other = repo if info["location"] != "repo" else None
    if info["location"] == "repo" and info["id"] and home_dir():
        other = home_dir() / "projects" / info["id"] / "memory"
    left = dir_entries(other, "project") if other else []
    if left:
        print(f"NOTE: {len(left)} entry file(s) are still in {other.as_posix()} and are not read; move the files to the "
              "project folder above (they are plain Markdown), then run `memory.py lint`")
    return 1 if info["problem"] else 0


def job_stats(root, job):
    """Only explicit dispatch identities join evidence. No temporal matching."""
    base = C.collab_dir(root)
    counts = dict(total=0, ended=0, denied=0, running=0, not_started=0, unattributed=0)
    runs, states, operations, seen = {}, {}, {}, set()
    terminal = {"agent.exited", "agent.failed", "agent.completed"}
    incomplete = set()
    incomplete_dispatches = set()
    legacy = orphan = invalid = unscoped = duplicates = 0
    excluded = dict(missing=0, conflict=0, empty=0)
    queries = []

    def records(path):
        nonlocal invalid
        if path.exists():
            for _, row in C.iter_jsonl(path):
                if not row:
                    invalid += 1
                    continue
                if row.get("job") and row["job"] != job:
                    continue
                uid = safe_id(row.get("event_id")) if row.get("job") else ""
                if uid and uid in seen:
                    continue
                if uid:
                    seen.add(uid)
                yield row

    def identity(row):
        return tuple(safe_id(str(row.get(k) or "")) for k in ("task", "round", "run", "role"))

    for row in records(base / "events.ndjson"):
        key, kind = identity(row), safe_id(row.get("type"))
        if kind == "note" and row.get("started") in (True, "true"):
            kind = "agent.started"
        if row.get("job") != job:
            if kind in terminal or kind in ("agent.dispatched", "agent.started", "agent.denied"):
                unscoped += 1
            continue
        if kind == "agent.dispatched":
            if key in runs:
                duplicates += 1
                continue
            if not all(key) and not row.get("event_id"):
                # Without an identity, collapse only identical copies of the entire record.
                fingerprint = C.sha256_text(json.dumps(row, sort_keys=True))
                if fingerprint in incomplete_dispatches:
                    duplicates += 1
                    continue
                incomplete_dispatches.add(fingerprint)
            counts["total"] += 1
            if not all(key):
                counts["unattributed"] += 1
                continue
            runs[key] = dict(zip(("task", "round", "run", "role"), key))
        if all(key):
            states.setdefault(key, set()).add(kind)
        elif key[2] and kind in terminal:
            incomplete.add(key[2])

    # Lifecycle events and memory operations have independent ID namespaces.
    seen.clear()
    logs = base / "logs"
    sources = [logs / USAGE_LOG, *sorted(logs.glob("memory-evidence-*.ndjson"))]
    for row in (entry for path in sources for entry in records(path)):
        if not row.get("job"):
            legacy += 1
            continue
        items = row.get("items", [])
        if (not safe_id(row.get("cmd")) or not isinstance(items, list)
                or any(not isinstance(i, dict) or not safe_id(i.get("id")) or not isinstance(i.get("version"), str)
                       or (row["cmd"] == "show" and not safe_id(i.get("result"))) for i in items)
                or (row["cmd"] == "dispatch" and "items" not in row)
                or not isinstance(row.get("hits", []), list)):
            invalid += 1
            continue
        if "bytes" in row and (type(row["bytes"]) is not int or row["bytes"] < 0):
            invalid += 1
            row = {k: v for k, v in row.items() if k != "bytes"}
        key = identity(row)
        if (row.get("run") in (None, "") and row["cmd"] == "recall"
                and safe_id(row.get("phase")) and safe_id(row.get("event_id"))):
            queries.append(dict(task=key[0], role=key[3], phase=safe_id(row["phase"]),
                                agent=safe_id(row.get("agent")), contract=safe_id(row.get("contract")),
                                event_id=safe_id(row["event_id"]), action=safe_id(row.get("action")),
                                bytes=row.get("bytes"),
                                recommended=[safe_id(i) for i in row.get("hits", [])]))
        elif key not in runs or not all(safe_id(row.get(k)) for k in ("agent", "contract", "event_id")):
            orphan += 1
        else:
            operations.setdefault(key, []).append(row)

    complete = eligible = 0
    for key, run in runs.items():
        rows = operations.get(key, [])
        snapshots = [x for x in rows if x["cmd"] == "dispatch"]
        # A retransmission can have a new event ID or a different list order.
        signatures = {(x["agent"], x["contract"], frozenset((i["id"], i["version"]) for i in x["items"]))
                      for x in snapshots}
        snapshot = {}
        if len(signatures) == 1:
            _, _, pairs = signatures.pop()
            if len(dict(pairs)) == len(pairs):  # one version per ID
                snapshot = snapshots[0]
        actions = [x for x in rows if x["cmd"] != "dispatch"]
        owners = {(x["contract"], x["agent"]) for x in rows}
        if snapshot:
            owners = {(snapshot["contract"], snapshot["agent"])}
        matched = [x for x in actions if owners == {(x["contract"], x["agent"])}]
        orphan += len(actions) - len(matched)
        actions = matched
        events = states[key]
        started = bool(actions) or "agent.started" in events
        if terminal & events and (started or "agent.denied" not in events):
            status = "ended"
        elif key[2] in incomplete:
            status = "unattributed"
        elif "agent.denied" in events and not started:
            status = "denied"
        elif started:
            status = "running"
        else:
            status = "not_started"
        counts[status] += 1
        assigned = {safe_id(i["id"]): i["version"] for i in snapshot.get("items", [])}
        if snapshot:
            assignment_status = "known" if assigned else "empty"
        else:
            assignment_status = "conflict" if snapshots else "missing"
        if status == "ended" and not assigned:
            excluded[assignment_status] += 1
        recommended, extra = [], set()
        successes, failures = set(), set()
        for x in actions:
            if x["cmd"] == "recall":
                recommended.extend(safe_id(i) for i in x.get("hits", []))
            if x["cmd"] != "show":
                continue
            for i in x.get("items", []):
                eid = safe_id(i["id"])
                if eid not in assigned:
                    if snapshot:
                        extra.add(eid)
                elif i["result"] == "ok" and i["version"] and assigned[eid] == i["version"]:
                    successes.add(eid)
                elif i["result"] in ("missing", "unavailable"):
                    failures.add(eid)
        obtained = [i for i in assigned if i in successes]
        failed = [i for i in assigned if i in failures and i not in successes]
        unknown = [i for i in assigned if i not in successes and i not in failures]
        if status == "ended" and assigned:
            eligible += 1
            complete += int(len(obtained) == len(assigned))
        details = []
        for x in actions:
            details.append(dict(event_id=safe_id(x["event_id"]), cmd=x["cmd"], action=safe_id(x.get("action")),
                                bytes=x.get("bytes"), items=[dict(id=i["id"], version=safe_id(i["version"]),
                                result=safe_id(i.get("result"))) for i in x.get("items", [])]))
        source = snapshot or (actions[0] if actions else {})
        run.update(status=status, denial_recorded="agent.denied" in events, agent=safe_id(source.get("agent")), contract=safe_id(source.get("contract")),
                   operations=details, versions={k: safe_id(v) for k, v in assigned.items()},
                   assignment_status=assignment_status, extra_reads=sorted(extra),
                   assigned=list(assigned) if snapshot else None, recommended=recommended, obtained=obtained,
                   failed=failed, unknown=unknown, bytes=sum(x["bytes"] for x in actions) if actions and all("bytes" in x for x in actions) else None)
    assessed = f"{complete}/{eligible}" if eligible else "n/a"
    uncertain = excluded["conflict"] or (eligible and excluded["missing"])
    return dict(job=job, dispatches=counts, legacy_unscoped=legacy, unattributed_operations=orphan,
                duplicate_dispatches=duplicates, unscoped_events=unscoped, excluded_assignments=excluded,
                invalid_records=invalid, assessed_runs=assessed, complete_runs="unknown" if uncertain else assessed,
                compliance="unknown", required_recall="unknown", required_retrieval="unknown",
                contract_coverage="unknown", irrelevant_rate="unknown", queries=queries, runs=list(runs.values()))


def usage_stats(root: Path, known_ids, job=None) -> dict:
    if job:
        return job_stats(root, job)
    log = C.collab_dir(root) / "logs" / USAGE_LOG
    out = {"recalls": 0, "recalls_with_hits": 0, "mean_hits": 0, "mean_bytes": 0, "adds": 0,
           "feedback": {"helped": 0, "irrelevant": 0, "wrong": 0}, "entries_never_recalled": None}
    if not log.exists():
        return out
    hits, sizes, seen = [], [], set()
    for _, rec in C.iter_jsonl(log):
        if not rec:
            continue
        if rec.get("cmd") == "recall":
            out["recalls"] += 1
            h = rec.get("hits") or []
            hits.append(len(h))
            size = rec.get("bytes")
            if type(size) is int and size >= 0:
                sizes.append(size)
            seen.update(h)
            out["recalls_with_hits"] += 1 if h else 0
        elif rec.get("cmd") == "add":
            out["adds"] += 1
        elif rec.get("cmd") == "feedback" and rec.get("verdict") in out["feedback"]:
            out["feedback"][rec["verdict"]] += 1
    if hits:
        out["mean_hits"] = round(sum(hits) / len(hits), 2)
        if sizes:
            out["mean_bytes"] = round(sum(sizes) / len(sizes))
        out["entries_never_recalled"] = len(set(known_ids) - seen)
    return out


def cmd_stats(args, root: Path, entries) -> int:
    if args.job:
        data = usage_stats(root, (), args.job)
        if args.json:
            print(json.dumps(data, ensure_ascii=False))
        else:
            for key, value in data.items():
                if key in ("runs", "queries"):
                    for row in value:
                        print(" ".join(f"{k}={v if v is not None else 'unknown'}"
                                       for k, v in row.items() if k not in ("operations", "versions")))
                else:
                    print(f"{key}: {value}")
        return 0
    act = [e for e in entries if active(e)]
    by = {}
    for e in entries:
        key = f"{e['layer']}/{e['type']}/{e['status']}"
        by[key] = by.get(key, 0) + 1
    stale_n = sum(1 for e in act if stale(e, args.stale_days))
    dup = len(near_duplicates(act))
    data = {
        "entries": len(entries), "active": len(act), "by_layer_type_status": dict(sorted(by.items())),
        "unverified": sum(1 for e in act if e["status"] == "unverified"),
        "stale": stale_n, "stale_rate": round(stale_n / len(act), 3) if act else 0,
        "duplicate_pairs": dup, "duplicate_rate": round(dup / len(act), 3) if act else 0,
        "index_bytes": sum(len(line_of(e).encode("utf-8")) + 1 for e in act),
        "body_bytes": sum(len(e["body"].encode("utf-8")) for e in act),
        "usage": usage_stats(root, [e["id"] for e in act]),
    }
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    print(f"entries {data['entries']} (active {data['active']}, unverified {data['unverified']})")
    for k, v in data["by_layer_type_status"].items():
        print(f"  {k}: {v}")
    print(f"stale {data['stale']} ({data['stale_rate']:.1%}); near-duplicate pairs {dup} ({data['duplicate_rate']:.1%})")
    print(f"size: index {data['index_bytes']} bytes, all bodies {data['body_bytes']} bytes")
    u = data["usage"]
    print(f"usage log: {u['recalls']} recalls ({u['recalls_with_hits']} with hits, mean {u['mean_hits']} hits, "
          f"{u['mean_bytes']} bytes), {u['adds']} adds, feedback {u['feedback']}, never recalled {u['entries_never_recalled']}")
    return 0


# ---------------------------------------------------------------- migration from Claude Code's own memory

def claude_meta(text: str):
    meta, body = {}, text
    if text.startswith("---"):
        head, sep, rest = text[3:].partition("\n---")
        if sep:
            body = rest
            for line in head.splitlines():
                m = re.match(r"^\s*([A-Za-z_]+):\s*(.*)$", line)
                if m and m.group(2).strip():
                    meta.setdefault(m.group(1), m.group(2).strip().strip("\"'"))
    return meta, body.strip()


def source_ref(path: Path) -> str:
    parts = path.resolve().parts
    return "claude-memory:" + "/".join(parts[-3:-2] + parts[-1:]) if len(parts) >= 3 else "claude-memory:" + path.name


CLAUDE_TYPE = {"user": "user", "feedback": "workflow", "project": "project", "reference": "environment"}


def draft_plan(sources) -> dict:
    items = []
    for src in sources:
        folder = Path(src)
        titles = {}
        idx = folder / "MEMORY.md"
        if idx.exists():
            for m in re.finditer(r"(?m)^- \[(.+?)\]\(([^)]+)\)", C.read_text(idx)):
                titles[m.group(2)] = m.group(1)
        for p in sorted(folder.glob("*.md")):
            if p.name == "MEMORY.md":
                continue
            meta, _ = claude_meta(C.read_text(p))
            items.append({
                "source": p.as_posix(), "action": "migrate", "id": meta.get("name") or p.stem, "layer": "project",
                "type": CLAUDE_TYPE.get(meta.get("type", ""), "project"), "title": titles.get(p.name, p.stem),
                "summary": meta.get("description", "")[:240], "tags": [], "paths": [], "roles": [],
                "status": "unverified", "origin": "", "evidence": "", "note": "", "confirm": ""})
    return {"version": 1, "note": "Review every item: action migrate | merge (into) | exclude (reason). "
                                   "status validated needs origin 'human <date>' or evidence.", "items": items}


def cmd_import_claude(args, root: Path, entries) -> int:
    if args.draft:
        if not args.source:
            print("memory: --draft needs at least one --source DIR")
            return 1
        C.write_json(Path(args.draft), draft_plan(args.source))
        print(f"wrote draft plan {args.draft}; review it, then run with --plan")
        return 0
    if not args.plan:
        print("memory: give --draft PLAN.json (with --source) or --plan PLAN.json")
        return 1
    plan = C.load_json(Path(args.plan), default={}) or {}
    rows = {k: [] for k in ("migrated", "unchanged", "changed", "merged", "excluded", "conflict", "refused", "confirm")}
    for item in plan.get("items", []):
        src = Path(item["source"])
        ref = source_ref(src)
        action = item.get("action", "migrate")
        if action == "exclude":
            rows["excluded"].append((ref, item.get("reason", "")))
            continue
        if action == "merge":
            rows["merged"].append((ref, item.get("into", ""), item.get("reason", "")))
            continue
        if not src.is_file():
            rows["refused"].append((ref, "source file not found"))
            continue
        raw = C.read_text(src)
        meta, body = claude_meta(raw)
        sha = C.sha256_text(raw.replace("\r\n", "\n"))[:12]
        layer = item.get("layer", "project")
        if item.get("note"):
            body += f"\n\n> Migration note ({today()}): {item['note']}"
        origin = item.get("origin", "")
        e = {k: ([] if k in LIST_KEYS else "") for k in FM_KEYS}
        e.update({"id": item["id"], "type": item.get("type", "project"), "title": item.get("title") or item["id"],
                  "summary": item.get("summary") or meta.get("description", "")[:240],
                  "tags": item.get("tags", []), "paths": item.get("paths", []), "roles": item.get("roles", []),
                  "status": item.get("status", "unverified"), "source": "; ".join(x for x in (origin, ref) if x),
                  "source_sha": sha, "created": (meta.get("modified", "") or today())[:10],
                  "evidence": item.get("evidence", ""), "body": body})
        if e["status"] == "validated":
            e["verified"] = item.get("verified") or e["created"]
        if item.get("superseded_by"):
            e["superseded_by"] = item["superseded_by"]
        problems = check_entry(e)
        if problems:
            rows["refused"].append((ref, "; ".join(problems)))
            continue
        if item.get("confirm"):
            rows["confirm"].append((item["id"], item["confirm"]))
        path = import_target(target_dir(root, layer), item["id"])
        if path.exists():
            cur = read_entry(path, layer)
            if cur and ref in cur["source"]:
                rows["unchanged" if cur["source_sha"] == sha else "changed"].append((ref, item["id"], layer))
            else:
                rows["conflict"].append((ref, item["id"], f"{path.name} exists and came from another source"))
            continue
        if args.apply:
            write_new(path, render_entry(e))
        rows["migrated"].append((ref, item["id"], layer, e["type"], e["status"]))
    if args.apply:
        write_user_index()
    mode = "applied" if args.apply else "dry run"
    print(f"import-claude ({mode}): " + ", ".join(f"{k} {len(v)}" for k, v in rows.items()))
    for ref, why in rows["refused"]:
        print(f"  refused {ref}: {why}")
    for row in rows["changed"]:
        print(f"  source changed since the import, entry left as it is: {row[0]} -> {row[1]}")
    for row in rows["conflict"]:
        print(f"  conflict {row[0]} -> {row[1]}: {row[2]}")
    if args.report:
        write_replace(Path(args.report), import_report(plan, rows, mode))
        print(f"report: {args.report}")
    return 1 if rows["refused"] or rows["conflict"] else 0


def import_report(plan: dict, rows: dict, mode: str) -> str:
    def table(head, data):
        if not data:
            return ["None.", ""]
        out = ["| " + " | ".join(head) + " |", "| " + " | ".join("---" for _ in head) + " |"]
        out += ["| " + " | ".join(str(c).replace("|", "\\|").replace("\n", " ") for c in r) + " |" for r in data]
        return out + [""]
    sources = sorted({str(Path(i["source"]).parent) for i in plan.get("items", [])})
    lines = [f"# Memory import report ({mode}, {C.iso_now()})", "",
             "Written by `memory.py import-claude`. Source files were read, never changed. Running the same plan "
             "again creates nothing new: an entry whose source is unchanged is listed under Unchanged.", "",
             "## Sources", ""] + [f"- `{s}`" for s in sources] + ["",
             f"Items in the plan: {len(plan.get('items', []))}", "",
             "## Migrated", ""] + table(["Source", "Entry", "Layer", "Type", "Status"], rows["migrated"]) + [
             "## Unchanged (already imported, source identical)", ""] + table(["Source", "Entry", "Layer"], rows["unchanged"]) + [
             "## Source changed after the import (entry left as it is; review by hand)", ""] + table(["Source", "Entry", "Layer"], rows["changed"]) + [
             "## Merged into another entry", ""] + table(["Source", "Into", "Reason"], rows["merged"]) + [
             "## Excluded", ""] + table(["Source", "Reason"], rows["excluded"]) + [
             "## Conflicts", ""] + table(["Source", "Entry", "Problem"], rows["conflict"]) + [
             "## Refused", ""] + table(["Source", "Problem"], rows["refused"]) + [
             "## To be confirmed by the human owner", ""] + table(["Entry", "Question"], rows["confirm"])
    return "\n".join(lines)


# ---------------------------------------------------------------- conversion of the older lessons file

def slug(text: str, fallback: str) -> str:
    out = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60].strip("-")
    return out if ID_RE.match(out) else fallback


def cmd_import_legacy(args, root: Path, entries) -> int:
    default = C.collab_dir(root) / "MEMORY.md"
    if args.draft:
        path = Path(args.legacy_file) if args.legacy_file else default
        items = []
        for e in legacy_entries(path):
            f = e["legacy"]["fields"]
            proven = e["status"] == "validated" and (f.get("Enforced by") or f.get("Evidence"))
            items.append({"legacy": e["id"], "action": "migrate", "id": slug(e["title"], "lesson-" + e["id"].lower()),
                          "type": "experience", "title": e["title"], "summary": e["title"][:240],
                          "tags": [], "paths": [], "roles": [],
                          "status": "validated" if proven else ("obsolete" if e["status"] == "obsolete" else "unverified"),
                          "note": ""})
        C.write_json(Path(args.draft), {
            "version": 1, "file": path.as_posix(),
            "note": "Review every item: a short id made of words, tags and path globs (recall matches on them), "
                    "action migrate | exclude (reason). The text of the lesson is copied unchanged.", "items": items})
        print(f"wrote draft plan {args.draft} ({len(items)} lessons); review it, then run with --plan")
        return 0
    if not args.plan:
        print("memory: give --draft PLAN.json or --plan PLAN.json")
        return 1
    plan = C.load_json(Path(args.plan), default={}) or {}
    path = Path(args.legacy_file or plan.get("file") or default)
    legacy = {e["id"]: e for e in legacy_entries(path)} if path.exists() else {}
    rows = {k: [] for k in ("migrated", "unchanged", "excluded", "conflict", "refused")}
    table = []
    for item in plan.get("items", []):
        lid = item["legacy"]
        ref = f"legacy:{path.name}#{lid}"
        if item.get("action") == "exclude":
            rows["excluded"].append((lid, item.get("reason", "")))
            table.append((lid, "not kept", item.get("reason", "")))
            continue
        target = import_target(target_dir(root, "project"), item["id"])
        if target.exists():
            cur = read_entry(target, "project")
            if cur and ref in cur["source"]:
                rows["unchanged"].append((lid, item["id"]))
                table.append((lid, f"`{item['id']}`", cur["title"]))
            else:
                rows["conflict"].append((lid, f"{target.name} exists and came from another source"))
            continue
        old = legacy.get(lid)
        if not old:
            rows["refused"].append((lid, f"not found in {path.name}"))
            continue
        f = old["legacy"]["fields"]
        day = (f.get("Last validated") or today())[:10]
        e = {k: ([] if k in LIST_KEYS else "") for k in FM_KEYS}
        e.update({"id": item["id"], "type": item.get("type", "experience"), "title": item.get("title") or old["title"],
                  "summary": item.get("summary") or old["title"][:240], "tags": item.get("tags", []),
                  "paths": item.get("paths", []), "roles": item.get("roles", []),
                  "status": item.get("status", "unverified"),
                  "source": "; ".join(x for x in (f.get("Source", ""), ref) if x),
                  "source_sha": C.sha256_text(old["body"])[:12], "created": day if age_days(day) is not None else today(),
                  "evidence": f.get("Evidence", ""), "enforced_by": f.get("Enforced by", ""), "supersedes": [lid],
                  "body": old["body"] + (f"\n\n> Conversion note ({today()}): {item['note']}" if item.get("note") else "")})
        if e["status"] == "validated":
            e["verified"] = e["created"]
        problems = check_entry(e)
        if problems:
            rows["refused"].append((lid, "; ".join(problems)))
            continue
        if args.apply:
            write_new(target, render_entry(e))
        rows["migrated"].append((lid, item["id"]))
        table.append((lid, f"`{item['id']}`", e["title"]))
    mode = "applied" if args.apply else "dry run"
    print(f"import-legacy ({mode}): " + ", ".join(f"{k} {len(v)}" for k, v in rows.items()))
    for kind in ("refused", "conflict"):
        for lid, why in rows[kind]:
            print(f"  {kind} {lid}: {why}")
    bad = bool(rows["refused"] or rows["conflict"])
    if args.retire:
        missing = sorted(set(legacy) - {i["legacy"] for i in plan.get("items", [])})
        if not args.apply or bad or missing:
            print("not retired: " + ("lessons missing from the plan: " + ", ".join(missing) if missing else
                                     "run with --apply and with nothing refused or in conflict"))
            return 1
        if legacy:
            lines = ["# MEMORY", "",
                     "The lessons once kept in this file (`M-###`) are entries of the shared memory now, one file per entry. "
                     "Rules: [memory/README.md](memory/README.md).", "",
                     "- Find them: `python scripts/collab/memory.py recall <words>`; `memory.py show M-001` opens the entry "
                     "that replaced M-001.",
                     "- New lessons: `python scripts/collab/memory.py add`. Nothing is added to this file.",
                     "- Lessons about the framework itself: [improve/LESSONS.md](improve/LESSONS.md) (`F-###`).", "",
                     f"Converted {today()}; the earlier text is in the git history of this file. The framework no longer "
                     "uses this file: delete it when nothing needs the table below.", "",
                     "| Old ID | Entry | Title |", "| --- | --- | --- |"]
            lines += ["| " + " | ".join(str(c).replace("|", "\\|") for c in row) + " |" for row in sorted(table)]
            write_replace(path, "\n".join(lines) + "\n")
            print(f"retired {path.as_posix()}: {len(table)} lessons listed with the entry that replaced each")
    if args.apply:
        register_project(root)
    return 1 if bad else 0


# ---------------------------------------------------------------- command line

def add_field_options(p, required: bool) -> None:
    p.add_argument("--type", required=required)
    p.add_argument("--title", required=required)
    p.add_argument("--summary", required=required)
    p.add_argument("--source", required=required, help="where this comes from: 'human 2026-01-31', a task, a report path")
    p.add_argument("--tags")
    p.add_argument("--paths")
    p.add_argument("--roles")
    p.add_argument("--triggers")
    p.add_argument("--enforcement", choices=("required", "hint"))
    p.add_argument("--status", choices=ENTRY_STATUSES)
    p.add_argument("--evidence")
    p.add_argument("--enforced-by", dest="enforced_by")
    p.add_argument("--promote")
    p.add_argument("--body")
    p.add_argument("--body-file", dest="body_file")


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", help="project checkout (default: the git top level of the current folder)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("sources")
    r = sub.add_parser("recall")
    r.add_argument("words", nargs="*")
    r.add_argument("--task")
    r.add_argument("--paths", nargs="*")
    r.add_argument("--tags", nargs="*")
    r.add_argument("--role")
    r.add_argument("--trigger", action="append", default=[])
    r.add_argument("--phase")
    r.add_argument("--error")
    r.add_argument("--type", choices=TYPES)
    r.add_argument("--layer", choices=("project", "user", "framework"))
    r.add_argument("--limit", type=int, default=8)
    r.add_argument("--min-score", dest="min_score", type=float, default=2.0)
    r.add_argument("--full", action="store_true")
    r.add_argument("--budget", type=int, default=6000)

    sh = sub.add_parser("show")
    sh.add_argument("ids", nargs="+")

    for name in ("index", "list"):
        i = sub.add_parser(name)
        i.add_argument("--type", choices=TYPES)
        i.add_argument("--layer", choices=("project", "user", "framework"))
        i.add_argument("--role")
        i.add_argument("--tags", nargs="+", default=[])
        i.add_argument("--all", action="store_true")
        i.add_argument("--write-user-index", dest="write_user_index", action="store_true")
        i.add_argument("--file")

    s = sub.add_parser("search")
    s.add_argument("words", nargs="+")
    s.add_argument("--all", action="store_true")
    s.add_argument("--file")

    d = sub.add_parser("decisions")
    d.add_argument("words", nargs="+")
    d.add_argument("--limit", type=int, default=8)
    d.add_argument("--width", type=int, default=300)

    a = sub.add_parser("add")
    a.add_argument("--id", required=True)
    a.add_argument("--layer", choices=("project", "user"), default="project")
    a.add_argument("--allow-similar", dest="allow_similar", action="store_true")
    a.add_argument("--allow-project-refs", dest="allow_project_refs", action="store_true")
    add_field_options(a, required=True)

    u = sub.add_parser("update")
    u.add_argument("id")
    u.add_argument("--if-sha", dest="if_sha")
    u.add_argument("--allow-similar", action="store_true")
    u.add_argument("--allow-project-refs", dest="allow_project_refs", action="store_true")
    add_field_options(u, required=False)

    v = sub.add_parser("verify")
    v.add_argument("id")
    v.add_argument("--evidence")

    sp = sub.add_parser("supersede")
    sp.add_argument("id")
    sp.add_argument("--by", required=True)
    sp.add_argument("--reason")

    ar = sub.add_parser("archive")
    ar.add_argument("id")
    ar.add_argument("--reason", required=True)

    fb = sub.add_parser("feedback")
    fb.add_argument("id")
    fb.add_argument("verdict", choices=("helped", "irrelevant", "wrong"))
    fb.add_argument("--note")

    for parser in (sh, u, v, sp, ar):
        parser.add_argument("--layer", choices=("project", "user", "framework"))

    lo = sub.add_parser("location")
    lo.add_argument("--create", action="store_true", help="create the selected project memory folder if missing")
    lo.add_argument("where", nargs="?", choices=LOCATIONS)
    lo.add_argument("--id", help="a fixed project id for the outside folder (default: the name of the main checkout and the first commit)")

    t = sub.add_parser("lint")
    t.add_argument("--stale-days", type=int, default=60)
    t.add_argument("--file")

    dispatch = sub.add_parser("dispatch", help="snapshot the role's assigned IDs before launch")
    dispatch.add_argument("ids", nargs="*")
    st = sub.add_parser("stats")
    st.add_argument("--job")
    st.add_argument("--json", action="store_true")
    st.add_argument("--stale-days", type=int, default=60)

    sub.add_parser("candidates")

    ic = sub.add_parser("import-claude")
    ic.add_argument("--source", action="append")
    ic.add_argument("--draft")
    ic.add_argument("--plan")
    ic.add_argument("--apply", action="store_true")
    ic.add_argument("--report")

    il = sub.add_parser("import-legacy")
    il.add_argument("--file", dest="legacy_file")
    il.add_argument("--draft")
    il.add_argument("--plan")
    il.add_argument("--apply", action="store_true")
    il.add_argument("--retire", action="store_true")

    args = ap.parse_args(argv)
    root = Path(args.root).resolve() if args.root else C.repo_root()
    _INFO.clear()
    if args.cmd == "sources":
        print(json.dumps(sources(root)))
        return 0
    if args.cmd == "location":
        return cmd_location(args, root)
    if args.cmd == "stats" and args.job:
        return cmd_stats(args, root, [])
    entries = load(root, getattr(args, "file", None))
    if args.cmd in ("show", "supersede") and args.layer:
        entries = [e for e in entries if e["layer"] == args.layer]
    if args.cmd in ("update", "verify", "supersede", "archive") and not args.layer:
        for eid in ([args.id, args.by] if args.cmd == "supersede" else [args.id]):
            if sum(e["id"].lower() == eid.lower() for e in entries) > 1:
                print(f"memory: ambiguous id {eid}, specify --layer")
                return 1

    if args.cmd == "recall":
        return cmd_recall(args, root, entries)
    if args.cmd == "decisions":
        return cmd_decisions(args, root)
    if args.cmd == "dispatch":
        log_usage(root, {"cmd": "dispatch", "items": [item(i, find(entries, i)) for i in args.ids]})
        return 0
    if args.cmd == "show":
        rc = size = 0
        items = []
        for eid in args.ids:
            e = find(entries, eid)
            result = "ok" if e else "unavailable" if project_info(root)["problem"] else "missing"
            items.append(dict(item(eid, e), result=result))
            if not e:
                size += emit(f"memory: no entry {eid}")
                rc = 1
                continue
            name = f"{ARCHIVE}/{e['path'].name}" if e.get("archived") else e["path"].name
            where = f"{e['layer']}, {name}" + (f", sha {e['sha']}" if e.get("sha") else "")
            state = f"{e['id']} is {e['status']}" + (f"; use {e['superseded_by']} instead" if e["superseded_by"] else "")
            if e.get("archived"):  # before the text, so that nobody takes history for a rule
                size += emit(f"ARCHIVED: {state}")
            meta = "; ".join(f"{k}: {', '.join(e[k]) if k in LIST_KEYS else e[k]}" for k in
                             ("type", "status", "tags", "source", "verified", "evidence", "enforced_by", "superseded_by") if e.get(k))
            size += emit(f"### {e['id']} — {e['title']} ({where})\n{meta}\n\n{e['body']}\n")
            if not active(e) and not e.get("archived"):
                size += emit(f"NOTE: {state}\n")
        log_usage(root, {"cmd": "show", "ids": [x["id"] for x in items], "items": items, "bytes": size})
        return rc
    if args.cmd in ("index", "list"):
        if args.write_user_index:
            write_user_index()
        tags = {tag.casefold() for tag in args.tags}
        rows = [e for e in entries if (args.all or active(e)) and (not args.type or e["type"] == args.type)
                and (not args.layer or e["layer"] == args.layer)
                and (not args.role or not e["roles"] or args.role.upper() in (r.upper() for r in e["roles"]))
                and tags.issubset(t.casefold() for t in e["tags"])]
        size = 0
        for e in sorted(rows, key=lambda e: (e["layer"], e["type"], e["id"])):
            roles = "  @" + ",".join(e["roles"]) if e["roles"] else ""
            size += emit(line_of(e) + roles + (f"  #{' #'.join(e['tags'])}" if e["tags"] else ""))
        size += emit(f"[{len(rows)} of {len(entries)} entries]")
        log_usage(root, {"cmd": args.cmd, "type": safe_id(args.type), "layer": safe_id(args.layer),
                         "listed": len(rows), "bytes": size})
        return 0
    if args.cmd == "search":
        words = [w.lower() for w in args.words]
        hits = [e for e in entries if (args.all or active(e))
                and all(w in " ".join([e["id"], e["title"], e["summary"], " ".join(e["tags"]), e["body"]]).lower() for w in words)]
        for e in hits:
            old = "" if not e.get("archived") else f" (ARCHIVED: {e['status']}" + (
                f"; use {e['superseded_by']} instead)" if e["superseded_by"] else ")")
            print(f"### {e['id']} {e['title']}{old}\n{e['body']}\n")
        print(f"[{len(hits)} of {len(entries)} entries matched]")
        return 0
    if args.cmd == "candidates":
        rows = [e for e in entries if active(e) and e.get("promote") == "framework"]
        for e in rows:
            print(line_of(e) + (f"  evidence: {e['evidence']}" if e["evidence"] else "  evidence: NONE"))
        print(f"[{len(rows)} framework improvement candidate(s). A candidate is an observation, not an approved change: "
              "open a proposal for it (improve/README.md); only a released proposal changes the framework.]")
        return 0
    if args.cmd == "lint":
        return cmd_lint(args, root, entries)
    if args.cmd == "stats":
        return cmd_stats(args, root, entries)
    handlers = {"add": cmd_add, "update": cmd_update, "verify": cmd_verify, "supersede": cmd_supersede,
                "archive": cmd_archive, "feedback": cmd_feedback, "import-claude": cmd_import_claude,
                "import-legacy": cmd_import_legacy}
    return handlers[args.cmd](args, root, entries)


if __name__ == "__main__":
    sys.exit(main())
