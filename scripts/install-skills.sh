#!/usr/bin/env bash
# Install the Andon Live Genie Code skills into the workspace.
#
# Copies every folder under skills/ (andon-lakebase-dev, andon-live-guardrails) to
#   1. your user folder:   /Users/<you>/.assistant/skills/<skill>/SKILL.md
#   2. the workspace-wide: /Workspace/.assistant/skills/<skill>/SKILL.md
# The workspace-wide copy is visible to everyone in the workspace. Both skills
# are scoped by their description to the andon-live project only.
#
# Usage:
#   scripts/install-skills.sh -p <cli-profile> [--dry-run] [--user-only]
#
#   --dry-run    print what would be copied, change nothing
#   --user-only  skip the workspace-wide copy
#
# Needs the Databricks CLI, signed in with the profile. The workspace-wide
# folder needs permission to write under /Workspace/.assistant (workspace admin).
set -euo pipefail

PROFILE=""
DRY_RUN=0
USER_ONLY=0
while [ $# -gt 0 ]; do
  case "$1" in
    -p|--profile) PROFILE="${2:?missing profile name}"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    --user-only) USER_ONLY=1; shift ;;
    -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SKILLS_DIR="$REPO_ROOT/skills"
[ -d "$SKILLS_DIR" ] || { echo "No skills folder at $SKILLS_DIR" >&2; exit 1; }

db() {
  if [ -n "$PROFILE" ]; then databricks "$@" -p "$PROFILE"; else databricks "$@"; fi
}

ME="$(db current-user me -o json | python3 -c 'import json,sys; print(json.load(sys.stdin)["userName"])')"
[ -n "$ME" ] || { echo "Could not resolve the current user" >&2; exit 1; }

TARGETS=("/Users/$ME/.assistant/skills")
[ "$USER_ONLY" -eq 1 ] || TARGETS+=("/Workspace/.assistant/skills")

for skill_path in "$SKILLS_DIR"/*/; do
  skill="$(basename "$skill_path")"
  file="${skill_path%/}/SKILL.md"
  [ -f "$file" ] || { echo "skip $skill: no SKILL.md"; continue; }
  for base in "${TARGETS[@]}"; do
    target="$base/$skill"
    if [ "$DRY_RUN" -eq 1 ]; then
      echo "[dry-run] $file -> $target/SKILL.md"
      continue
    fi
    echo "install $skill -> $target"
    db workspace mkdirs "$target"
    db workspace import "$target/SKILL.md" --file "$file" --format AUTO --overwrite
  done
done

echo "done. Check with: databricks workspace list <folder>"
