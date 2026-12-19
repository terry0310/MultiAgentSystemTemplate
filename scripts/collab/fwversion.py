#!/usr/bin/env python3
"""Framework version, drift and upgrade between the template and a project.

Usage:
  python scripts/collab/fwversion.py show
  python scripts/collab/fwversion.py manifest            (template repo only)
      Rewrite .ai-collab/framework-manifest.json: sha256 of every framework-owned file.
  python scripts/collab/fwversion.py status --template PATH
      Compare this project with a template checkout. Per file:
        same        unchanged since the project's recorded version, and current
        outdated    template changed it, project did not   -> safe to upgrade
        local       project changed it, template did not   -> upstream feedback candidate
        conflict    both changed                           -> merge by hand
        missing     absent in the project
  python scripts/collab/fwversion.py upgrade --template PATH [--apply]
      Dry run by default. --apply copies `outdated` and `missing` framework
      files, adds `seed` files only when absent, never touches `local` or
      `conflict` files, then writes FRAMEWORK.json and the manifest. Commit
      the result as one commit, so `git revert` is the rollback.

Ownership:
  framework  shipped and upgraded (protocol prompts, templates, skills, scripts, improve config)
  seed       copied once, then owned by the project (STATE, BOARD, DECISIONS, RUNBOOK, ...)
  Ledgers under .ai-collab/improve/{proposals,experiments,metrics} are project data, never shipped.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True  # never leave __pycache__ in a project worktree (framework trial 1, finding 4)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _collab as C  # noqa: E402

FRAMEWORK_GLOBS = [
    ".ai-collab/README.md", ".ai-collab/ROLES.md", ".ai-collab/INTAKE.md", ".ai-collab/ONBOARDING.md",
    ".ai-collab/*_PROMPT.md", ".ai-collab/AGENT_REGISTRY.md", ".ai-collab/MODELS.md", ".ai-collab/UI-POLICY.md",
    ".ai-collab/WORKFLOW_ROUTING.md",
    ".ai-collab/templates/*", ".ai-collab/skills/*", ".ai-collab/improve/*.json", ".ai-collab/improve/*.md",
    ".ai-collab/improve/templates/*",
    ".ai-collab/memory/README.md",  # the rules are shipped; the entries next to it are project data, never shipped
    "scripts/*", ".gitattributes",
]
SEED_GLOBS = [
    ".ai-collab/STATE.md", ".ai-collab/BOARD.md", ".ai-collab/CONTEXT.md", ".ai-collab/JOB.md",
    ".ai-collab/DECISIONS.md", ".ai-collab/UI-DECISIONS.md", ".ai-collab/ASSIGNMENT.md",
    ".ai-collab/RUNBOOK.md", ".ai-collab/WORKTREES.md", ".ai-collab/events.ndjson", ".ai-collab/context-limits.json",
    "CLAUDE.md", "AGENTS.md", "GEMINI.md", ".claude/settings.json", ".codex/hooks.json", ".gemini/settings.json",
    # Git ignores what is in the logs folder, so this file is the only thing that makes the folder exist in a new
    # checkout or worktree; the scripts that log there (memory usage) write nothing when the folder is absent.
    ".ai-collab/logs/.gitkeep",
]
EXCLUDE = ["scripts/vm/vm-ui.config.json", "*/__pycache__/*", "*.pyc", ".ai-collab/improve/proposals/*",
           ".ai-collab/improve/experiments/*", ".ai-collab/improve/metrics/*", ".ai-collab/improve/signals.ndjson",
           ".ai-collab/improve/loop-state.json"]
MANIFEST = ".ai-collab/framework-manifest.json"


def matches(rel: str, globs) -> bool:
    return any(fnmatch.fnmatch(rel, g) or (g.endswith("/*") and rel.startswith(g[:-1])) for g in globs)


def owned_files(root: Path):
    out = {}
    for p in root.rglob("*"):
        if not p.is_file() or ".git" in p.parts:
            continue
        rel = p.relative_to(root).as_posix()
        if matches(rel, EXCLUDE) or rel == MANIFEST:
            continue
        if matches(rel, SEED_GLOBS):
            out[rel] = "seed"
        elif matches(rel, FRAMEWORK_GLOBS):
            out[rel] = "framework"
    return out


def build_manifest(root: Path) -> dict:
    info = C.load_json(root / ".ai-collab" / "FRAMEWORK.json", default={}) or {}
    files = {rel: {"owner": own, "sha256": C.sha256_file(root / rel)} for rel, own in sorted(owned_files(root).items())}
    return {"version": info.get("version", "unversioned"), "files": files}


def history_hashes(template: Path, rel: str) -> set:
    """Normalised hashes of every committed version of `rel` in the template's git history.

    Lets a project that never recorded a manifest (installed by copying) be
    classified: a file equal to any earlier template version was not changed
    by the project.
    """
    out = set()
    for commit in C.git(template, "log", "--format=%H", "--", rel).split():
        try:
            data = subprocess.run(["git", "-C", str(template), "show", f"{commit}:{rel}"],
                                  capture_output=True, check=True).stdout
        except subprocess.CalledProcessError:
            continue
        data = data.replace(b"\r\n", b"\n")
        if data.startswith(b"\xef\xbb\xbf"):
            data = data[3:]
        out.add(hashlib.sha256(data).hexdigest())
    return out


def classify(project: Path, template: Path):
    tman = build_manifest(template)
    pman = C.load_json(project / MANIFEST, default=None)
    recorded = (pman or {}).get("files", {})
    rows = []
    for rel, meta in tman["files"].items():
        p = project / rel
        if not p.exists():
            rows.append((rel, meta["owner"], "missing"))
            continue
        cur = C.sha256_file(p)
        if cur == meta["sha256"]:
            rows.append((rel, meta["owner"], "same"))
            continue
        base = recorded.get(rel, {}).get("sha256")
        if meta["owner"] == "seed":
            rows.append((rel, "seed", "project-owned"))
        elif base is None:
            # No manifest in the project: fall back to the template's git history.
            rows.append((rel, meta["owner"], "outdated" if cur in history_hashes(template, rel) else "unknown-base"))
        elif cur == base:
            rows.append((rel, meta["owner"], "outdated"))
        elif meta["sha256"] == base:
            rows.append((rel, meta["owner"], "local"))
        else:
            rows.append((rel, meta["owner"], "conflict"))
    for rel in sorted(set(owned_files(project)) - set(tman["files"])):
        if owned_files(project)[rel] == "framework":
            rows.append((rel, "framework", "project-only"))
    return tman, rows


def upgrade_plan(rows):
    """(files an upgrade copies, files it leaves for a person) from the rows of classify()."""
    todo = [(rel, own, st) for rel, own, st in rows
            if (own == "framework" and st in ("outdated", "missing")) or (own == "seed" and st == "missing")]
    blocked = [(rel, st) for rel, _, st in rows if st in ("conflict", "unknown-base", "local")]
    return todo, blocked


def main(argv=None) -> int:
    C.force_utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show")
    sub.add_parser("manifest")
    for name in ("status", "upgrade"):
        p = sub.add_parser(name)
        p.add_argument("--template", required=True)
        p.add_argument("--project", default=None)
        if name == "upgrade":
            p.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    root = C.repo_root()
    if args.cmd == "show":
        info = C.load_json(root / ".ai-collab" / "FRAMEWORK.json", default=None)
        print(info or "unversioned (no .ai-collab/FRAMEWORK.json)")
        return 0
    if args.cmd == "manifest":
        C.write_json(root / MANIFEST, build_manifest(root))
        print(f"wrote {MANIFEST}")
        return 0
    project = C.repo_root(args.project) if args.project else root
    template = Path(args.template).resolve()
    tman, rows = classify(project, template)
    counts = {}
    for _, _, st in rows:
        counts[st] = counts.get(st, 0) + 1
    pinfo = C.load_json(project / ".ai-collab" / "FRAMEWORK.json", default={}) or {}
    print(f"project {project.name} framework {pinfo.get('version', 'unversioned')} -> template {tman['version']}: {counts}")
    for rel, own, st in rows:
        if st not in ("same", "project-owned"):
            print(f"  {st:13} {own:9} {rel}")
    if args.cmd == "status":
        return 0
    todo, blocked = upgrade_plan(rows)
    print(f"upgrade plan: copy {len(todo)} file(s); leave {len(blocked)} for review (local/conflict/unknown-base)")
    if not args.apply:
        print("dry run; pass --apply to copy")
        return 0
    for rel, _, _ in todo:
        dst = project / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(template / rel, dst)
    tinfo = C.load_json(template / ".ai-collab" / "FRAMEWORK.json", default={}) or {}
    C.write_json(project / ".ai-collab" / "FRAMEWORK.json", dict(tinfo, installed_at=C.iso_now(),
                                                                  left_for_review=[r for r, _ in blocked]))
    C.write_json(project / MANIFEST, tman)
    print(f"applied; commit with: git commit -m \"collab: framework {tinfo.get('version')}\" (rollback = git revert)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
