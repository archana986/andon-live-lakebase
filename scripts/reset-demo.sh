#!/usr/bin/env bash
# DEMO ONLY. Reset the Andon Live demo to its starting state, or check it.
#
#   scripts/reset-demo.sh              dry run: shows what would change, changes nothing
#   scripts/reset-demo.sh --yes        do it (about 5 minutes)
#   scripts/reset-demo.sh --check      read-only; prints "Starting state OK" or what differs
#   scripts/reset-demo.sh --check-branch feat-x     read-only; OK only when feat-x equals main
#   scripts/reset-demo.sh --check-promotion dev     read-only; STOP when the app predates the last bundle deploy
#
# Profile: DATABRICKS_PROFILE (default DEFAULT), or pass --profile <name>.
# Never resets dev or production, never rewrites git history. See scripts/reset_demo.py.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
[ -x "$PY" ] || PY="$(command -v python3)"
cd "$ROOT"
exec env PYTHONDONTWRITEBYTECODE=1 "$PY" scripts/reset_demo.py "$@"
