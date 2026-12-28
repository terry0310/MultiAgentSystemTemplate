#!/usr/bin/env bash
# Consistency lint for .ai-collab bookkeeping files.
#
# Catches the failure modes that manual string-editing produced in practice:
#   - a task row left behind in its old BOARD.md section after a move
#   - malformed table rows (wrong cell count for the section's header)
#   - corrupt / non-JSON lines or missing required fields in events.ndjson
#   - STATE.md phase or overall status outside the allowed value lists
#   - entry files (AGENTS.md, CLAUDE.md, GEMINI.md) that no longer hold the same text
#   - a git worktree outside the allowed locations (worktree_location.py)
#
# Usage: scripts/collab-lint.sh [folder] (default: git rev-parse --show-toplevel)
# Exit:  0 clean (warnings allowed), 1 on any error.
set -euo pipefail

ROOT="${1:-$(git rev-parse --show-toplevel)}"
cd "$ROOT"

ERRORS=0
err()  { echo "ERROR: $*"; ERRORS=$((ERRORS + 1)); }
warn() { echo "warn:  $*"; }
PY=""
for c in python3 python py; do
  if "$c" -c "import sys; sys.exit(sys.version_info < (3,))" >/dev/null 2>&1; then PY="$c"; break; fi
done

# ---------- BOARD.md ----------
BOARD=".ai-collab/BOARD.md"
if [ -f "$BOARD" ]; then
  # section + first-cell task id for every data row (skip header/separator)
  BOARD_TASKS=$(awk '
    /^## /   { section = substr($0, 4); next }
    /^\| *-/ { next }                       # separator row
    /^\| Task \|/ || /^\| Job \|/ { next }  # header row
    /^\|/ {
      line = $0
      gsub(/^\| */, "", line); gsub(/ *\|.*$/, "", line)
      if (line ~ /^TASK-[0-9]+/) {
        id = line
        sub(/ .*/, "", id)                  # "TASK-004 (+FIX-001)" -> TASK-004
        print id "\t" section
      }
    }
  ' "$BOARD" | sort -u)

  # duplicate: same task id in more than one section
  DUPS=$(printf '%s\n' "$BOARD_TASKS" | cut -f1 | sort | uniq -d)
  if [ -n "$DUPS" ]; then
    printf '%s\n' "$DUPS" | while read -r dup; do
      secs=$(printf '%s\n' "$BOARD_TASKS" | awk -F '\t' -v id="$dup" '$1 == id {print $2}' | paste -sd ", " -)
      echo "ERROR: BOARD.md: ${dup} appears in multiple sections: ${secs}"
    done
    ERRORS=$((ERRORS + $(printf '%s\n' "$DUPS" | wc -l)))
  fi

  # malformed rows: pipe count differs from the section header's pipe count
  ROW_ERRORS=$(awk '
    /^## /  { header = "" ; next }
    /^\|/ {
      n = gsub(/\|/, "|")
      if ($0 ~ /^\| *-/) next
      if (header == "") { header = n; next }
      if (n != header)
        printf "ERROR: BOARD.md line %d: %d cells but section header has %d\n", NR, n-1, header-1
    }
  ' "$BOARD")
  if [ -n "$ROW_ERRORS" ]; then
    printf '%s\n' "$ROW_ERRORS"
    ERRORS=$((ERRORS + $(printf '%s\n' "$ROW_ERRORS" | wc -l)))
  fi

  # leftover placeholder rows (all-empty first cell) — template residue
  awk '/^\| *\|/ {printf "%d:%s\n", NR, $0}' "$BOARD" | while read -r line; do
    warn "BOARD.md placeholder row (template residue?): ${line}"
  done
else
  warn "$BOARD not found"
fi

# ---------- events.ndjson ----------
EVENTS=".ai-collab/events.ndjson"
if [ -z "$PY" ]; then
  err "$EVENTS not checked: no Python 3 (python3, python or py) on PATH"
elif [ -f "$EVENTS" ]; then
  BAD=$("$PY" -c '
import json, re, sys
def refuse(name):
    raise ValueError(name)
bad = 0
with open(sys.argv[1], encoding="utf-8-sig", errors="replace", newline="") as fh:
    lines = re.split(r"\r?\n", fh.read())
for n, line in enumerate(lines, 1):
    if not line.strip():
        continue
    try:
        event = json.loads(line, parse_constant=refuse)
    except ValueError:
        event = None
    if not isinstance(event, dict):
        print("ERROR: events.ndjson line %d: not a JSON object" % n)
        bad += 1
        continue
    for field in ("ts", "type", "actor", "summary"):
        if field not in event:
            print("ERROR: events.ndjson line %d: missing field \"%s\"" % (n, field))
            bad += 1
sys.stdout.write("COUNT:%d" % bad)
' "$EVENTS")
  echo "${BAD%COUNT:*}"
  ERRORS=$((ERRORS + ${BAD##*COUNT:}))
else
  warn "$EVENTS not found"
fi

# ---------- STATE.md ----------
STATE=".ai-collab/STATE.md"
if [ -f "$STATE" ]; then
  PHASE=$(awk '/^## Current Phase/{getline; getline; print; exit}' "$STATE" | tr -d ' \r')
  STATUS=$(awk '/^## Overall Status/{getline; getline; print; exit}' "$STATE" | tr -d ' \r')
  case "$PHASE" in
    INTAKE|PLANNING|EXECUTION|REVIEW|ARBITRATION|VERIFICATION|CLOSE_CHECK|DONE|BLOCKED) ;;
    *) err "STATE.md: invalid phase '$PHASE'" ;;
  esac
  case "$STATUS" in
    TODO|RUNNING|BLOCKED|NEEDS_REVIEW|NEEDS_FIX|READY_TO_CLOSE|DONE) ;;
    *) err "STATE.md: invalid overall status '$STATUS'" ;;
  esac
else
  err "$STATE not found"
fi

# ---------- entry files ----------
# Each agent tool loads only its own entry file, so a rule missing from one
# file is a rule that agent never sees. The files that exist must be equal.
ENTRY_REF=""
for f in AGENTS.md CLAUDE.md GEMINI.md; do
  [ -f "$f" ] || continue
  if [ -z "$ENTRY_REF" ]; then ENTRY_REF="$f"; continue; fi
  if ! diff -q <(tr -d '\r' < "$ENTRY_REF") <(tr -d '\r' < "$f") >/dev/null; then
    err "$f differs from $ENTRY_REF: the entry files must hold the same text (diff $ENTRY_REF $f)"
  fi
done
# ---------- worktree locations ----------
if git rev-parse --git-dir >/dev/null 2>&1; then
  if [ -z "$PY" ] || [ ! -f scripts/collab/worktree_location.py ]; then
    warn "worktree location check skipped (no python or scripts/collab/worktree_location.py)"
  else
    WT_RC=0
    WT_OUT=$("$PY" scripts/collab/worktree_location.py check-all --repo . 2>&1) || WT_RC=$?
    if [ "$WT_RC" -eq 1 ]; then
      while IFS= read -r wt_line; do
        [ -n "$wt_line" ] && err "worktree location: $wt_line"
      done <<< "$WT_OUT"
    elif [ "$WT_RC" -ne 0 ]; then
      warn "worktree location check failed to run: $WT_OUT"
    fi
  fi
fi

echo
if [ "$ERRORS" -gt 0 ]; then
  echo "collab-lint: $ERRORS error(s)."
  exit 1
fi
echo "collab-lint: clean."
