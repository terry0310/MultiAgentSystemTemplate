"""Shared helpers for the collab scripts (Python 3.8+, standard library only).

Every script in this folder is deterministic: it reads files, counts, compares
and writes small JSON/Markdown files. None of them calls a model. They keep
content out of their output on purpose: metrics carry counts and IDs, never
prompt text, file contents or secrets.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable, Iterator, Optional

COLLAB = ".ai-collab"


def force_utf8_stdout() -> None:
    """Windows consoles default to a legacy code page; keep output readable."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def repo_root(start: Optional[str] = None) -> Path:
    """Return the git top level of `start` (default: CWD), or CWD if not a repo."""
    cwd = Path(start or os.getcwd()).resolve()
    try:
        out = subprocess.run(
            ["git", "-C", str(cwd), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        return Path(out).resolve()
    except Exception:
        return cwd


def collab_dir(root: Path) -> Path:
    return root / COLLAB


def config_dir(root: Path) -> Path:
    """Improvement-loop configuration (shipped with the framework)."""
    return root / COLLAB / "improve"


FRAMEWORK_ROOT = Path(__file__).resolve().parents[2]


def config_file(root: Path, name: str) -> Path:
    """A config file from the measured repo, else from the framework checkout running this script."""
    p = config_dir(root) / name
    return p if p.exists() else config_dir(FRAMEWORK_ROOT) / name


def ledger_dir(root: Path) -> Path:
    """Where proposals, experiments, signals, metrics and loop state live.

    Projects use .ai-collab/improve/. The template repository points
    COLLAB_IMPROVE_DIR at framework/improvements so its own history is not
    copied into projects together with .ai-collab/.
    """
    env = os.environ.get("COLLAB_IMPROVE_DIR")
    if env:
        p = Path(env)
        return p if p.is_absolute() else root / p
    if (root / TEMPLATE_LEDGER).is_dir():
        # Either the template itself with the variable forgotten (its proposals would land in the
        # shipped .ai-collab/improve/), or a project created with "Use this template" that still
        # carries the template's history. Both must be resolved by a person, so stop here.
        raise SystemExit(LEDGER_AMBIGUOUS.format(root=root))
    return config_dir(root)


TEMPLATE_LEDGER = Path("framework") / "improvements"
LEDGER_AMBIGUOUS = (
    "collab: {root} contains framework/improvements/ (the template's own improvement ledger) "
    "and COLLAB_IMPROVE_DIR is not set.\n"
    "  - In the MultiAgentSystemTemplate repository: set COLLAB_IMPROVE_DIR=framework/improvements.\n"
    "  - In a project created from the template: framework/ is the template's history, not yours; "
    "remove it (send it to the recycle bin), then run again. Your project's ledger is .ai-collab/improve/.\n"
    "  - To use .ai-collab/improve/ anyway: set COLLAB_IMPROVE_DIR=.ai-collab/improve.")


def now_local() -> _dt.datetime:
    return _dt.datetime.now().astimezone()


def iso_now() -> str:
    return now_local().isoformat(timespec="seconds")


def parse_ts(value: object) -> Optional[_dt.datetime]:
    """Parse an ISO 8601 timestamp; return None for placeholders or garbage."""
    if not isinstance(value, str) or not value or value.startswith("YYYY"):
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    # PowerShell `Get-Date -Format o` writes 7 fractional digits; Python < 3.11 takes 3 or 6.
    text = re.sub(r"(\.\d{1,6})\d*", lambda m: m.group(1).ljust(7, "0"), text, count=1)
    if " " in text[:11] and "T" not in text:
        text = text.replace(" ", "T", 1)
    try:
        ts = _dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=_dt.timezone.utc)
    return ts


def parse_day(text) -> Optional[_dt.datetime]:
    """--since/--until values: YYYY-MM-DD (local midnight) or an ISO timestamp; None when empty."""
    if not text:
        return None
    ts = parse_ts(text if "T" in text else text + "T00:00:00")
    if ts and ts.tzinfo == _dt.timezone.utc and "T" not in text:
        ts = ts.replace(tzinfo=now_local().tzinfo)
    return ts


def in_window(ts, since=None, until=None) -> bool:
    """since inclusive, until exclusive; an unknown time is outside any bounded window."""
    if since is None and until is None:
        return True
    if ts is None:
        return False
    return (since is None or ts >= since) and (until is None or ts < until)


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace")


def iter_jsonl(path: Path) -> Iterator[tuple[int, Optional[dict]]]:
    """Yield (line_number, obj-or-None) for every non-blank line."""
    with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
        for n, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                yield n, None
                continue
            yield n, obj if isinstance(obj, dict) else None


def load_json(path: Path, default=None):
    if not path.exists():
        return default
    return json.loads(read_text(path))


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def sha256_file(path: Path) -> str:
    """Hash with line endings normalised, so CRLF checkouts match LF ones."""
    data = path.read_bytes().replace(b"\r\n", b"\n")
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def git(root: Path, *args: str) -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True,
            encoding="utf-8", errors="replace", check=True,
        ).stdout
    except Exception:
        return ""


def median(values: Iterable[float]) -> float:
    vals = sorted(values)
    if not vals:
        return 0
    mid = len(vals) // 2
    return vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2


def percentile(values: Iterable[float], pct: float) -> float:
    vals = sorted(values)
    if not vals:
        return 0
    k = max(0, min(len(vals) - 1, int(round((pct / 100.0) * (len(vals) - 1)))))
    return vals[k]


def framework_info(root: Path) -> dict:
    data = load_json(collab_dir(root) / "FRAMEWORK.json", default=None)
    if not isinstance(data, dict):
        return {"version": "unversioned", "channel": "unknown"}
    return {"version": data.get("version", "unversioned"), "channel": data.get("channel", "unknown")}


def next_id(existing: Iterable[str], prefix: str, width: int = 4) -> str:
    nums = [int(m.group(1)) for s in existing for m in [re.match(re.escape(prefix) + r"(\d+)", s)] if m]
    return f"{prefix}{(max(nums) + 1) if nums else 1:0{width}d}"
