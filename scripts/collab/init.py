#!/usr/bin/env python3
"""Set a project up for the framework.

  cd <your repo>
  python <template>/scripts/collab/init.py

It shows what it will change, asks once, then does it. Run it again at any time: what is already done is
left alone. No option is needed.

What it does: installs the framework files; adds the protocol after the text of an entry file you already
have (CLAUDE.md, AGENTS.md, GEMINI.md); adds the framework's hooks to a settings file you already have
(.claude/settings.json, .codex/hooks.json, .gemini/settings.json) without replacing anything in it; adds
the ignore entries; creates the project's memory folder (by default an empty folder under
~/.ai-collab/projects, part of the main question); runs the checks. Other files outside the repository
(your own memory folder and your agent tools' global instruction files; the root checkout of a linked
worktree) are changed only when you answer yes to a question of their own.

Options, for scripts and agents:
  PATH           the repository, when it is not the current folder
  --yes          do it without asking. With no terminal and no --yes, only the plan is printed.
  --user-layer   yes in advance to "set up your own memory folder" (each file is copied to a backup first;
                 only in a framework version that has the shared memory)
  --root-hooks   yes in advance to "add the Codex hook to the root checkout" (linked worktree only)

Exit: 0 done or nothing to do, 1 a check failed.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _collab as C  # noqa: E402
import fwversion  # noqa: E402
import memory  # noqa: E402

ENTRY_FILES = ("AGENTS.md", "CLAUDE.md", "GEMINI.md")
PROTOCOL_MARK = ".ai-collab/STATE.md"  # an entry file that names it already routes the agent into the protocol
HOOK_FILES = (".claude/settings.json", ".codex/hooks.json", ".gemini/settings.json")
CODEX_HOOKS = ".codex/hooks.json"
AGENT_TOOLS = ("claude", "codex", "gemini", "cursor-agent", "ollama")
# tool: (VS Code extension that ships it, where the program is inside the extension)
EXTENSIONS = {"claude": ("anthropic.claude-code", "resources/native-binary/claude"),
              "codex": ("openai.chatgpt", "bin/*/codex")}
BACKUP_SUFFIX = ".before-collab-init"
IGNORE_HEAD = "# Multi-agent collaboration framework (added by scripts/collab/init.py)"
IGNORE_LINES = (".claude/settings.local.json", ".ai-collab/logs/*", "!.ai-collab/logs/.gitkeep",
                "scripts/vm/vm-ui.config.json", "__pycache__/", "*.pyc", ".worktrees/")
POINTER_MARK = "## Shared memory across projects (every agent, every project)"
POINTER = POINTER_MARK + """

- What I want in every project, and the traps of this machine, are kept in `{dir}/`: one Markdown file per entry, shared by every agent tool.
- Before starting work, read the index `{dir}/INDEX.md` (one line per entry) and open only the entries that matter for the task at hand. Do not read the whole folder.
- In a project that has `scripts/collab/memory.py`, use the script instead of opening the index; it reads the project's memory and this layer together. Once per session, before the first question or report to me: `python scripts/collab/memory.py index --type user` (what I want in every conversation, one line each). For the work at hand: `python scripts/collab/memory.py recall <words>`.
- An entry marked `[unverified]` in the index is a hint, not a rule. What I say in the conversation comes before the memory.
- To remember a new preference that holds in every project, write it into this folder (`memory.py add --layer user` in a project that has the script; the source is my own words and the date), not only into one tool's own memory.
"""


class Report:
    """Prints the plan line by line and keeps what is left for a person."""

    def __init__(self, apply: bool, quiet: bool = False):
        self.apply, self.quiet, self.failed, self.changes, self.hand = apply, quiet, 0, 0, []
        self.offers = {}  # what a person may still say yes to: files outside the project
        self.version = ""

    def head(self, title: str) -> None:
        if not self.quiet:
            print(f"\n{title}")

    def ok(self, text: str) -> None:
        if not self.quiet:
            print(f"  ok     {text}")

    def do(self, text: str) -> None:
        self.changes += 1
        print(f"  {'done ' if self.apply else 'would'}  {text}")

    def note(self, text: str) -> None:
        if not self.quiet:
            print(f"  note   {text}")

    def fail(self, text: str) -> None:
        self.failed += 1
        print(f"  FAIL   {text}")

    def by_hand(self, text: str) -> None:
        if text not in self.hand:
            self.hand.append(text)


def user_home() -> Path:
    return Path.home()


def read_raw(path: Path) -> str:
    """Text with its own line endings (so a file is written back the way the project keeps it)."""
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as fh:
        return fh.read()


def write_raw(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def git_ok(root: Path, *args: str) -> bool:
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True).returncode == 0
    except OSError:
        return False


def git_bash():
    """The bash that ships with Git. On Windows a bare `bash` may be WSL, which cannot read Windows paths."""
    if sys.platform.startswith("win"):
        try:
            exec_path = subprocess.run(["git", "--exec-path"], capture_output=True, text=True, check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None
        cand = Path(exec_path).parents[2] / "bin" / "bash.exe"  # <Git>/mingw64/libexec/git-core -> <Git>
        return str(cand) if cand.exists() else None
    return shutil.which("bash")


def extension_tools() -> dict:
    """{tool: program} for the agent tools inside installed VS Code extensions. They are never on PATH."""
    root = user_home() / ".vscode" / "extensions"
    try:
        # The list names the version in use. Folders of older versions can stay behind.
        rows = json.loads((root / "extensions.json").read_text(encoding="utf-8-sig"))
        used = {row["identifier"]["id"].lower(): row["relativeLocation"] for row in rows
                if isinstance(row, dict) and isinstance(row.get("identifier"), dict)
                and isinstance(row["identifier"].get("id"), str) and isinstance(row.get("relativeLocation"), str)}
    except (OSError, ValueError, TypeError):
        return {}
    out = {}
    for tool, (name, program) in EXTENSIONS.items():
        if name in used:
            hits = sorted((root / used[name]).glob(program + (".exe" if os.name == "nt" else "")))
            if hits:
                out[tool] = hits[0]
    return out


def find_project(path: str, rep: Report):
    if not shutil.which("git"):
        rep.fail("git is not on PATH")
        return None
    folder = Path(path).resolve()
    if not folder.is_dir():
        rep.fail(f"{folder} is not a folder")
        return None
    try:
        p = subprocess.run(["git", "-C", str(folder), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    except OSError:
        p = None
    if p is None or p.returncode != 0 or not p.stdout.strip():
        rep.fail(f"{folder} is not a git repository: run `git init` there first")
        return None
    return Path(p.stdout.strip()).resolve()


def root_checkout(project: Path):
    """The main checkout when `project` is a linked worktree of it, else None."""
    own = C.git(project, "rev-parse", "--absolute-git-dir").strip()
    common = C.git(project, "rev-parse", "--git-common-dir").strip()
    if not own or not common:
        return None
    common_dir = Path(common) if Path(common).is_absolute() else project / common
    common_dir = common_dir.resolve()
    if Path(own).resolve() == common_dir or common_dir.name != ".git":
        return None
    return common_dir.parent


# ---------- entry files ----------

def plan_entry_files(project: Path, protocol: str):
    """({name: text to write}, whether the project's own entry files agree with each other)."""
    protocol = protocol.replace("\r\n", "\n")
    have = {n: read_raw(project / n) for n in ENTRY_FILES if (project / n).is_file()}
    out, merged = {}, {}
    for name, text in have.items():
        if PROTOCOL_MARK in text:
            merged[name] = text
            continue
        nl = "\r\n" if "\r\n" in text else "\n"
        body = protocol.replace("\n", nl)
        merged[name] = out[name] = (text.rstrip("\r\n") + nl + nl + body) if text.strip() else body
    texts = {t.replace("\r\n", "\n") for t in merged.values()}
    if len(texts) == 1 and texts != {protocol}:  # the project has rules of its own: every tool must load them
        source = next(iter(merged.values()))
        out.update({n: source for n in ENTRY_FILES if n not in have})
    return out, len(texts) <= 1


def entry_step(rep: Report, project: Path, template: Path) -> None:
    rep.head("Entry files")
    writes, agree = plan_entry_files(project, C.read_text(template / "CLAUDE.md"))
    present = [n for n in ENTRY_FILES if (project / n).is_file()]
    for name in ENTRY_FILES:
        if name in writes and name in present:
            rep.do(f"{name}: your text stays, the protocol is added after it")
        elif name in writes:
            rep.do(f"{name}: created with the same text as the project's other entry file")
        elif name in present:
            rep.ok(f"{name} routes the agent into the protocol")
        else:
            rep.ok(f"{name}: absent, created with the framework files")
        if name in writes and rep.apply:
            write_raw(project / name, writes[name])
    if not agree:
        rep.by_hand("The entry files (AGENTS.md, CLAUDE.md, GEMINI.md) hold different text. Each agent tool loads only "
                    "its own file: make the three equal, project rules included.")


# ---------- hooks ----------

def hook_id(command: str) -> str:
    """What tells one hook from another: the script it runs, else the whole command."""
    names = re.findall(r"[\w.-]+\.(?:py|sh|ps1|js|cmd|bat)\b", command or "")
    return names[-1] if names else (command or "").strip()


def merge_hooks(have: dict, want: dict):
    """(a copy of `have` with the hooks of `want` it lacks, [what was added]). Nothing is replaced or removed."""
    out, added = json.loads(json.dumps(have)), []
    hooks = out.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError("`hooks` is not an object")
    for event, groups in (want.get("hooks") or {}).items():
        mine = hooks.setdefault(event, [])
        if not isinstance(mine, list):
            raise ValueError(f"`hooks.{event}` is not a list")
        present = {hook_id(h.get("command")) for g in mine if isinstance(g, dict)
                   for h in (g.get("hooks") or []) if isinstance(h, dict)}
        for group in groups:
            new = [h for h in group.get("hooks") or [] if hook_id(h.get("command")) not in present]
            if new:
                mine.append(dict(group, hooks=new))
                added += [f"{event} -> {hook_id(h.get('command'))}" for h in new]
    return out, added


def install_hooks(rep: Report, folder: Path, rel: str, source: Path, create: bool, label=None) -> None:
    label = label or rel
    path = folder / rel
    if not source.is_file():
        return
    want = json.loads(C.read_text(source))
    if not path.exists():
        if create:
            rep.do(f"{label}: created")
            if rep.apply:
                C.write_json(path, want)
        else:
            rep.ok(f"{label}: absent, created with the framework files")
        return
    try:
        have = json.loads(C.read_text(path))
        if not isinstance(have, dict):
            raise ValueError("not a JSON object")
        merged, added = merge_hooks(have, want)
    except ValueError as exc:
        rep.note(f"{label}: left alone, it could not be read as JSON ({exc})")
        rep.by_hand(f"{label} could not be read as JSON. Add the hooks of {source.as_posix()} to it yourself.")
        return
    if not added:
        rep.ok(f"{label}: the framework's hooks are there")
        return
    tracked = git_ok(folder, "ls-files", "--error-unmatch", "--", rel)
    backup = path.with_name(path.name + BACKUP_SUFFIX)
    keep = not tracked and not backup.exists()
    rep.do(f"{label}: add {', '.join(added)}" + (f" (your file is copied to {backup.name} first)" if keep else ""))
    if rep.apply:
        if keep:
            shutil.copyfile(path, backup)
        C.write_json(path, merged)


def hooks_step(rep: Report, project: Path, template: Path, root_hooks: bool) -> None:
    rep.head("Hooks")
    for rel in HOOK_FILES:
        install_hooks(rep, project, rel, template / rel, create=False)
        if (project / rel).exists() and git_ok(project, "check-ignore", "-q", "--", rel):
            rep.note(f"{rel} is ignored by git here: it stays on this machine, and every other clone needs this script run again")
    main = root_checkout(project)
    if main is None:
        return
    there = main / CODEX_HOOKS
    wired = False
    if there.is_file():
        try:
            wired = not merge_hooks(json.loads(C.read_text(there)), json.loads(C.read_text(template / CODEX_HOOKS)))[1]
        except (ValueError, OSError):
            wired = False
    if wired:
        rep.ok(f"root checkout {there.as_posix()}: the hook Codex reads for this worktree is there")
    elif root_hooks:
        install_hooks(rep, main, CODEX_HOOKS, template / CODEX_HOOKS, create=True, label=f"root checkout {there.as_posix()}")
    else:
        rep.offers["root_hooks"] = there.as_posix()
        rep.note(f"this is a linked worktree: Codex reads hooks from the root checkout ({there.as_posix()}), not from here")
        rep.by_hand("Codex in this worktree gets no reminder from the context guard until the root checkout has the hook: "
                    "run this script again and answer yes to that question (or pass `--root-hooks`), or have the "
                    "orchestrator run `python scripts/collab/context_guard.py --check` after every `collab` commit. "
                    "The command says whether the hook runs in the session.")


# ---------- framework files ----------

def framework_step(rep: Report, project: Path, template: Path) -> str:
    rep.head("Framework files")
    tman, rows = fwversion.classify(project, template)
    todo, blocked = fwversion.upgrade_plan(rows)
    version = tman["version"]
    have = (C.load_json(project / ".ai-collab" / "FRAMEWORK.json", default={}) or {}).get("version")
    if not todo and have == version and (project / fwversion.MANIFEST).exists():
        rep.ok(f"framework {version} is installed")
    else:
        seeds = sum(1 for _, own, _ in todo if own == "seed")
        rep.do(f"framework {have or 'not installed'} -> {version}: copy {len(todo) - seeds} framework file(s) "
               f"and {seeds} starting file(s) the project does not have")
        if rep.apply:
            with contextlib.redirect_stdout(io.StringIO()):
                fwversion.main(["upgrade", "--template", str(template), "--project", str(project), "--apply"])
    if blocked:
        rep.note(f"{len(blocked)} framework file(s) differ from the template and are left as they are: "
                 + ", ".join(rel for rel, _ in blocked[:5]) + (" ..." if len(blocked) > 5 else ""))
        rep.by_hand(f"{len(blocked)} framework file(s) were changed in this project and were not upgraded: "
                    f"`python {(template / 'scripts' / 'collab' / 'fwversion.py').as_posix()} status --template "
                    f"{template.as_posix()} --project {project.as_posix()}` lists them; merge them by hand.")
    if (project / C.TEMPLATE_LEDGER).is_dir():
        rep.note("framework/improvements/ is the template's own history (the repository was created with \"Use this "
                 "template\"): the improvement scripts stop until it is removed or COLLAB_IMPROVE_DIR is set")
        rep.by_hand("Remove framework/ from the project (it is the template's history, not yours), or set COLLAB_IMPROVE_DIR.")
    readmes = [name for name in ("README.md", "README.zh-TW.md")
               if (project / name).is_file() and "](framework/" in read_raw(project / name)]
    if readmes:
        rep.by_hand(f"{', '.join(readmes)}: still the template's own text, with links into framework/ that a project does not "
                    "have. Write your project's README instead.")
    return version


# ---------- shared memory ----------

HAS_MEMORY = hasattr(memory, "project_info")  # the shared memory comes with a later framework version


def memory_step(rep: Report, project: Path) -> None:
    if not HAS_MEMORY:
        return
    rep.head("Shared memory")
    memory._INFO.clear()
    info = memory.project_info(project)
    place = info["dir"].as_posix() if info["dir"] else "not usable yet"
    kind = ("in the repository, versioned and shared with everyone who has it" if info["location"] == "repo"
            else "outside the repository, private to this machine, seen by every worktree")
    chosen = "" if info["explicit"] else " (the default; `python scripts/collab/memory.py location repo` keeps them in the repository)"
    rep.ok(f"project entries: {place} ({kind}){chosen}")
    if info["problem"]:
        rep.note(info["problem"])
    elif not info["dir"].exists():
        rep.do(f"{place}: created")
        if rep.apply:
            info["dir"].mkdir(parents=True, exist_ok=True)


def points_to_user_layer(text: str) -> bool:
    return bool(re.search(r"\.ai-collab[\\/]+memory", text))


def global_files():
    """(tool, its global instruction file) for the agent tools this person has a settings folder for."""
    home = user_home()
    places = (("Claude Code", Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude"), "CLAUDE.md"),
              ("Codex", Path(os.environ.get("CODEX_HOME") or home / ".codex"), "AGENTS.md"),
              ("Gemini CLI", home / ".gemini", "GEMINI.md"))
    return [(tool, folder / name) for tool, folder, name in places if folder.is_dir()]


def user_layer_step(rep: Report, wanted: bool) -> None:
    if not HAS_MEMORY:
        if wanted:
            rep.note("--user-layer: this framework version has no shared memory, so there is nothing to set up")
        return
    rep.head("User layer (your own files, outside the project)")
    folder = memory.user_dir()
    if folder is None:
        rep.note("disabled by COLLAB_USER_MEMORY or COLLAB_HOME")
        return
    files = global_files()
    missing = [f for _, f in files if not (f.is_file() and points_to_user_layer(read_raw(f)))]
    if not wanted:
        if folder.is_dir() and not missing:
            rep.ok(f"{folder.as_posix()} exists and your agent tools' global instruction files point to it")
        else:
            rep.offers["user_layer"] = (f"create {folder.as_posix()}" if not folder.is_dir() else f"use {folder.as_posix()}") \
                + (" and add a pointer to it to " + ", ".join(f.as_posix() for f in missing) if missing else "")
            rep.note("not set up, and not touched unless you say yes: your own memory folder and a pointer to it in your "
                     "agent tools' global instruction files")
        return
    if not folder.is_dir():
        rep.do(f"{folder.as_posix()}: created")
        if rep.apply:
            folder.mkdir(parents=True, exist_ok=True)
    else:
        rep.ok(f"{folder.as_posix()} exists")
    if not (folder / "INDEX.md").is_file():
        rep.do(f"{(folder / 'INDEX.md').as_posix()}: written")
        if rep.apply:
            memory.write_user_index()
    backups = (memory.home_dir() or folder.parent) / "backups" / C.now_local().strftime("%Y%m%d-%H%M%S")
    for tool, f in files:
        if f not in missing:
            rep.ok(f"{f.as_posix()} points to the user layer")
            continue
        old = read_raw(f) if f.is_file() else ""
        nl = "\r\n" if "\r\n" in old else "\n"
        block = POINTER.format(dir=folder.as_posix()).replace("\n", nl)
        rep.do(f"{f.as_posix()} ({tool}): pointer to the user layer added at the end"
               + (f"; copy kept in {backups.as_posix()}" if old else " (new file)"))
        if rep.apply:
            if old:
                backups.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, backups / f"{f.parent.name.lstrip('.')}-{f.name}")
            write_raw(f, (old.rstrip("\r\n") + nl + nl + block) if old.strip() else block)


# ---------- project settings ----------

def settings_step(rep: Report, project: Path, found) -> None:
    rep.head("Project settings")
    path = project / ".gitignore"
    text = read_raw(path) if path.is_file() else ""
    have = {line.strip() for line in text.splitlines()}
    missing = [line for line in IGNORE_LINES if line not in have]
    if missing:
        rep.do(f".gitignore: add {', '.join(missing)}")
        if rep.apply:
            nl = "\r\n" if "\r\n" in text else "\n"
            lines = text.splitlines(keepends=True)
            heads = [i for i, line in enumerate(lines) if line.strip() == IGNORE_HEAD]
            if heads:
                # The framework block exists: add the missing entries right after its last line, no second header.
                end = heads[0] + 1
                while end < len(lines) and lines[end].strip() in IGNORE_LINES:
                    end += 1
                if not lines[end - 1].endswith(("\n", "\r")):
                    lines[end - 1] += nl
                lines[end:end] = [line + nl for line in missing]
                write_raw(path, "".join(lines))
            else:
                lead = (text.rstrip("\r\n") + nl + nl) if text.strip() else ""
                write_raw(path, lead + nl.join([IGNORE_HEAD, *missing]) + nl)
    else:
        rep.ok(".gitignore has the framework's entries")
    tier1 = [t for t in found if t != "ollama"]
    presets = ["solo"] + (["standard"] if len(tier1) > 1 or (tier1 and "ollama" in found) else []) + (["offline"] if "ollama" in found else [])
    rep.ok("role presets this machine can serve (name one at intake, `solo` when you say nothing): " + ", ".join(presets))


# ---------- checks ----------

def checks_step(rep: Report, project: Path):
    rep.head("Checks")
    rep.ok(f"project {project.as_posix()}")
    if not C.git(project, "rev-list", "-n", "1", "HEAD").strip():
        rep.note("no commit yet: a project that keeps its memory outside the repository is told apart by its first commit, "
                 "so make one before the first entry is written")
    if sys.version_info < (3, 8):
        rep.fail(f"Python {sys.version_info[0]}.{sys.version_info[1]}: the scripts need 3.8 or later")
    if not all(git_ok(project, "var", name) for name in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT")):
        rep.note("git has no name and e-mail for commits on this machine")
        rep.by_hand("Tell git who you are before the first commit: `git config --global user.name \"<name>\"` and "
                    "`git config --global user.email \"<e-mail>\"`. The protocol commits at every phase change.")
    if not shutil.which("python"):
        rep.note("`python` is not a command on this machine (this script runs under another name): the hook commands call `python`")
        rep.by_hand("The hook commands call `python`. Make that name start Python 3.8 or later (an alias, a link or a "
                    "virtual environment), or write the name you use into the hook commands of .claude/settings.json, "
                    ".codex/hooks.json and .gemini/settings.json.")
    if not git_bash():
        rep.note("bash was not found: scripts/collab-lint.sh, scripts/codex-preflight.sh and the Claude Code "
                 "permission log need it (Git for Windows ships it)")
    found = [t for t in AGENT_TOOLS if shutil.which(t)]
    rep.ok("agent tools on PATH: " + (", ".join(found) or "none")
           + ("" if len(found) == len(AGENT_TOOLS) else "; not on PATH: " + ", ".join(t for t in AGENT_TOOLS if t not in found)))
    inside = {t: p for t, p in extension_tools().items() if t not in found}
    for tool, path in inside.items():
        rep.note(f"{tool} is inside a VS Code extension: {path.as_posix()}. Record this path in .ai-collab/ASSIGNMENT.md "
                 "at intake; it changes when the extension is updated")
    found += inside
    if not found:
        rep.note("no agent tool was found on PATH. One that is installed elsewhere still works: record its path in "
                 ".ai-collab/ASSIGNMENT.md at intake")
    return found


def lint_step(rep: Report, project: Path) -> None:
    if not rep.apply:
        return
    rep.quiet = False
    rep.head("Checks after the changes")
    bash, script = git_bash(), project / "scripts" / "collab-lint.sh"
    if bash and script.is_file():
        p = subprocess.run([bash, "scripts/collab-lint.sh"], cwd=str(project), capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        if p.returncode == 0:
            rep.ok("collab-lint: clean")
        else:
            errors = [line for line in p.stdout.splitlines() if line.startswith("ERROR")]
            rep.fail("collab-lint: " + ("; ".join(errors) or (p.stderr.strip().splitlines() or ["failed"])[-1]))
    else:
        rep.note("collab-lint not run (no bash, or the script is not installed)")
    if not HAS_MEMORY:
        return
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = memory.main(["--root", str(project), "lint"])
    last = (buf.getvalue().strip().splitlines() or ["no output"])[-1]
    (rep.ok if rc == 0 else rep.fail)(last if last.startswith("memory lint") else f"memory lint: {last}")


def interactive() -> bool:
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


def ask(question: str) -> bool:
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def run(project: Path, template: Path, apply: bool, quiet: bool, root_hooks: bool, user_layer: bool) -> Report:
    """One pass over every step: the plan (apply False) or the changes themselves."""
    rep = Report(apply, quiet)
    found = checks_step(rep, project)
    if rep.failed:
        return rep
    entry_step(rep, project, template)
    hooks_step(rep, project, template, root_hooks)
    rep.version = framework_step(rep, project, template)
    memory_step(rep, project)
    user_layer_step(rep, user_layer)
    settings_step(rep, project, found)
    lint_step(rep, project)
    if "codex" in found and rep.changes:
        rep.by_hand("Codex runs a hook only after you trust it: start Codex in the project once and review its hooks (`/hooks`).")
    if rep.changes and rep.apply:
        rep.by_hand(f"Look at `git status`, then commit the result as one commit (`collab: framework {rep.version}`), "
                    "so `git revert` is the way back.")
    return rep


def finish(rep: Report) -> int:
    if rep.hand:
        print("\nLeft for you")
        for n, text in enumerate(rep.hand, 1):
            print(f"  {n}. {text}")
    if rep.apply:
        print(f"\n{rep.changes} change(s) made" if rep.changes else "\nnothing to change")
        if not rep.failed:
            print("Next: open your agent tool in the project and say what you want built; the entry file routes it into the protocol.")
    elif rep.changes:
        print(f"\n{rep.changes} change(s) planned, nothing was changed. Run this in a terminal to be asked, or add --yes.")
    else:
        print("\nnothing to change")
    return 1 if rep.failed else 0


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", nargs="?", default=".", help="the repository to set up (default: the current folder)")
    ap.add_argument("--yes", action="store_true", help="make the changes without asking")
    ap.add_argument("--user-layer", action="store_true", help="also set up your own memory folder and point your agent tools to it")
    ap.add_argument("--root-hooks", action="store_true", help="linked worktree: also add the Codex hook to the root checkout")
    args = ap.parse_args(argv)

    template = C.FRAMEWORK_ROOT
    first = Report(False)
    project = find_project(args.path, first)
    if project is not None and project == template:
        first.fail("this copy of the script belongs to the project itself. Run the copy in a checkout of the template: "
                   "`python <template>/scripts/collab/init.py` from this folder")
        project = None
    if project is None:
        return 1
    print(f"Setting up {project.as_posix()} from the template in {template.as_posix()}")
    if args.yes:
        return finish(run(project, template, True, False, args.root_hooks, args.user_layer))

    plan = run(project, template, False, False, args.root_hooks, args.user_layer)
    if plan.failed or not interactive():
        return finish(plan)
    if plan.changes and not ask(f"\nMake these {plan.changes} change(s)?"):
        print("nothing was changed")
        return 0
    root_hooks = args.root_hooks or ("root_hooks" in plan.offers and ask(
        f"Outside this folder: add the Codex hook to the root checkout ({plan.offers['root_hooks']})?"))
    user_layer = args.user_layer or ("user_layer" in plan.offers and ask(
        f"Your own files: {plan.offers['user_layer']}? Each file is copied to a backup first."))
    if not plan.changes and (root_hooks, user_layer) == (args.root_hooks, args.user_layer):
        return finish(plan)
    print()
    return finish(run(project, template, True, True, root_hooks, user_layer))


if __name__ == "__main__":
    sys.exit(main())
