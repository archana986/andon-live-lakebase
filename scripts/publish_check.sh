#!/usr/bin/env bash
# Read-only check before the repo goes public. Changes nothing on GitHub.
#
#   scripts/publish_check.sh [owner/repo]     exit 0 when every check passes, 1 with one line per failure
#
# The repo comes from the argument, or from the origin remote. Nothing is hard-coded.
# Checks (each one prints a reason when it fails):
#   1. no GitHub Actions workflow runs (their logs print the workspace id and account id from the IP ACL error)
#   2. exactly one commit on main (no history to leak)
#   3. exactly one branch, main
#   4. scripts/scan_private.sh reports 0 hits
# Deleting runs or squashing history is done by hand at publish time, with the owner's OK. This script never does it.
set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ $# -gt 0 ]; then
  REPO="$1"
else
  url="$(git remote get-url origin 2>/dev/null)" || { echo "FAIL: no origin remote and no owner/repo argument" >&2; exit 1; }
  REPO="$(printf '%s' "$url" | sed -E 's#^(https://github\.com/|git@github\.com:)##; s#\.git$##; s#/$##')"
fi
case "$REPO" in
  */*) ;;
  *) echo "FAIL: '$REPO' is not owner/repo" >&2; exit 1 ;;
esac

if ! command -v gh >/dev/null 2>&1; then
  echo "FAIL: the gh CLI is not installed" >&2
  exit 1
fi

failures=0
fail() { echo "FAIL: $1"; failures=$((failures + 1)); }

# 1. Actions runs: the count of every page must add up to zero.
runs="$(gh api --method GET --paginate "repos/$REPO/actions/runs?per_page=100" --jq '.workflow_runs | length' 2>/dev/null)" \
  || { fail "cannot list Actions runs for $REPO (gh api failed)"; runs=""; }
if [ -n "$runs" ]; then
  total="$(printf '%s\n' "$runs" | awk '{ s += $1 } END { print s + 0 }')"
  if [ "$total" -ne 0 ]; then
    fail "$REPO has $total Actions workflow run(s); their logs can print the workspace and account ids. Delete them by hand before publishing"
  fi
fi

# 2. Commits on main: exactly one.
commits="$(gh api --method GET --paginate --slurp "repos/$REPO/commits?sha=main&per_page=100" --jq 'map(length) | add // 0' 2>/dev/null)" \
  || { fail "cannot list commits on main for $REPO (gh api failed)"; commits=""; }
if [ -n "$commits" ] && [ "$commits" -ne 1 ]; then
  fail "main has $commits commits; it must have exactly 1 before publishing (squash by hand)"
fi

# 3. Branches: exactly main.
branches_ok=1
branches="$(gh api --method GET --paginate "repos/$REPO/branches?per_page=100" --jq '.[].name' 2>/dev/null)" \
  || { fail "cannot list branches for $REPO (gh api failed)"; branches_ok=0; }
if [ "$branches_ok" -eq 1 ]; then
  has_main=0
  while IFS= read -r b; do
    [ -z "$b" ] && continue
    if [ "$b" = "main" ]; then has_main=1; else fail "branch '$b' exists besides main; delete it by hand before publishing"; fi
  done <<< "$branches"
  [ "$has_main" -eq 1 ] || fail "$REPO has no main branch"
fi

# 4. Private-value scan on the local tracked tree.
if ! bash "$SCRIPT_DIR/scan_private.sh" >/dev/null 2>&1; then
  fail "scripts/scan_private.sh reported private-value hits"
fi

if [ "$failures" -eq 0 ]; then
  echo "OK: $REPO has no Actions runs, one commit on main, and only the main branch"
  exit 0
fi
echo "$failures check(s) failed for $REPO"
exit 1
