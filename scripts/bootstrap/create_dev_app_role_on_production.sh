#!/usr/bin/env bash
# BOOTSTRAP for the isolation proof: give the dev app's service principal a Postgres
# role on the PRODUCTION branch with ZERO grants.
#
# The role can log in but owns nothing and has no rights on any table, so
#   SELECT has_table_privilege('<dev app client id>', 'andon.line_stops', 'INSERT')
# run on production returns false. GRANTs keep it out, not branch protection.
#
# This creates one role on the production branch (no data, no schema change). It
# is run by a person, once, and is recorded in docs/SETUP.md. Idempotent: if the
# role already exists it does nothing.
#
# Usage:
#   scripts/bootstrap/create_dev_app_role_on_production.sh -p <cli-profile> [--dry-run]
set -euo pipefail

PROFILE=""
DRY_RUN=0
while [ $# -gt 0 ]; do
  case "$1" in
    -p|--profile) PROFILE="${2:?missing profile name}"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

PROJECT="projects/andon-live"
PARENT="$PROJECT/branches/production"
ROLE_ID="andon-live-dev-app"
APP="andon-live-dev"

db() {
  if [ -n "$PROFILE" ]; then databricks "$@" -p "$PROFILE"; else databricks "$@"; fi
}

CLIENT_ID="$(db apps get "$APP" -o json | python3 -c 'import json,sys; print(json.load(sys.stdin).get("service_principal_client_id") or "")')"
[ -n "$CLIENT_ID" ] || { echo "Could not resolve the client id of app $APP (is it deployed?)" >&2; exit 1; }

BODY="$(python3 -c 'import json,sys; print(json.dumps({"spec": {"identity_type": "SERVICE_PRINCIPAL", "postgres_role": sys.argv[1], "auth_method": "LAKEBASE_OAUTH_V1"}}))' "$CLIENT_ID")"

if [ "$DRY_RUN" -eq 1 ]; then
  echo "[dry-run] databricks postgres create-role $PARENT --role-id $ROLE_ID --json <spec for the $APP service principal; no membership_roles>"
  exit 0
fi

if db postgres get-role "$PARENT/roles/$ROLE_ID" -o json >/dev/null 2>&1; then
  echo "role $ROLE_ID already exists on $PARENT, nothing to do"
  exit 0
fi

echo "creating role $ROLE_ID on $PARENT (no grants)"
db postgres create-role "$PARENT" --role-id "$ROLE_ID" --json "$BODY"
