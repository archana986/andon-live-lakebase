#!/usr/bin/env bash
# One ordered setup path for Andon Live. Runs each step, prints its name and result,
# and stops at the first failure. Steps that need a person print the exact click path and stop.
#
#   scripts/setup.sh -p <profile> --catalog <catalog>                  do it
#   scripts/setup.sh -p <profile> --catalog <catalog> --dry-run        print the steps, change nothing
#   scripts/setup.sh -p <profile> --catalog <catalog> --owner-role-ready
#                                                                      after the owner-role SQL has run (step 6)
#
# Why this order (it differs from a flat list, on purpose):
#   * The prod bundle needs the deployer service principal, so it comes after the SP check.
#   * The synced tables read <catalog>.andon_demo, so the source data is created BEFORE the prod deploy.
#     The source-data job only exists after a deploy, so the notebook is imported and run as a one-time job.
#   * The dev bundle needs the prod project and its dev branch, so it comes after the prod deploy.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PROFILE=""
CATALOG=""
DRY_RUN=0
OWNER_READY=0
while [ $# -gt 0 ]; do
  case "$1" in
    -p|--profile) PROFILE="${2:?missing profile name}"; shift 2 ;;
    --catalog) CATALOG="${2:?missing catalog name}"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    --owner-role-ready) OWNER_READY=1; shift ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

[ -n "$PROFILE" ] || { echo "Missing -p <profile>. Pass the Databricks CLI profile you signed in with." >&2; exit 2; }
[ -n "$CATALOG" ] || { echo "Missing --catalog <catalog>. Use a Unity Catalog catalog you can create schemas in." >&2; exit 2; }
case "$CATALOG" in *[!A-Za-z0-9_]*) echo "The catalog name may contain only letters, digits and underscores." >&2; exit 2 ;; esac

export BUNDLE_VAR_catalog="$CATALOG"
db() { databricks "$@" -p "$PROFILE"; }
json() { python3 -c "import json,sys; d=json.load(sys.stdin); $1"; }

step() { echo; echo "== $1"; }
ok() { echo "   ok: $1"; }
stop() { echo "   STOP: $1" >&2; exit "${2:-1}"; }

if [ "$DRY_RUN" -eq 1 ]; then
  cat <<EOF
[dry-run] 1 auth check                 databricks current-user me -p $PROFILE
[dry-run] 2 deployer service principal lookup (andon-live-deployer; a person creates it first)
[dry-run] 3 source data (andon_demo in $CATALOG): import notebooks/00_create_source_data.ipynb, run once
[dry-run] 4 bundle deploy -t prod      (project, production branch, jobs; the synced tables and prod app wait for step 5)
[dry-run] 5 database andon on production (checked; a person creates it once if missing)
[dry-run] 6 owner role (SQL, a person): migrations/001_init.sql on production, record 001, then GRANT app_schema_owner to the deployer
[dry-run] 7 bundle deploy -t prod again (synced tables, prod app): production is complete
[dry-run] 8 bundle deploy -t dev       (dev branch = a copy of the finished production, dev app, dev jobs)
[dry-run] 9 dev app role on production with zero grants (scripts/bootstrap/create_dev_app_role_on_production.sh)
[dry-run] 10 migrate jobs: prod (as the deployer, confirm_prod=yes) and dev
[dry-run] 11 synced-table read grants (scripts/bootstrap/grant_synced_reads.py, needs databricks_superuser)
[dry-run] 12 start the apps: bundle run andon_live -t dev, then -t prod
[dry-run] 13 scripts/reset_demo.py --check (needs the Git folder on main, a person creates it first)
Nothing was changed.
EOF
  exit 0
fi

step "1 auth check"
ME="$(db current-user me -o json 2>/dev/null | json "print(d['userName'])" 2>/dev/null)" \
  || { echo "Log in first: databricks auth login --profile $PROFILE" >&2; exit 2; }
ok "signed in as $ME"

step "2 deployer service principal (andon-live-deployer)"
DEPLOYER_ID="$(db service-principals list -o json 2>/dev/null | json "
m=[s for s in (d if isinstance(d,list) else d.get('Resources',[])) if s.get('displayName')=='andon-live-deployer' and s.get('active',True) is not False]
print(m[0]['applicationId'] if len(m)==1 else ('' if not m else 'MANY'))
")"
if [ -z "$DEPLOYER_ID" ]; then
  cat >&2 <<EOF
   The deployer service principal does not exist yet. A person creates it once:
     databricks service-principals create --display-name andon-live-deployer -p $PROFILE
   Then give yourself the Use permission on it: Settings, Identity and access, Service principals,
   andon-live-deployer, Permissions (being a workspace admin is not enough). Then run this script again.
EOF
  exit 3
fi
[ "$DEPLOYER_ID" = "MANY" ] && stop "more than one active service principal is named andon-live-deployer; delete the extra one"
export BUNDLE_VAR_deployer_sp="$DEPLOYER_ID"
ok "found it (application id ends ${DEPLOYER_ID: -4})"

step "3 source data: $CATALOG.andon_demo (synthetic, idempotent)"
NB_DIR="/Workspace/Users/$ME/andon-live-setup"
NB="$NB_DIR/00_create_source_data"
db workspace mkdirs "$NB_DIR" >/dev/null 2>&1 || true
db workspace import "$NB" --file notebooks/00_create_source_data.ipynb --format JUPYTER --language PYTHON --overwrite >/dev/null \
  || stop "could not import the source-data notebook"
RUN_JSON="$(python3 -c '
import json,sys
print(json.dumps({"run_name":"andon-live setup: source data","tasks":[{"task_key":"create_source_data",
  "notebook_task":{"notebook_path":sys.argv[1],"base_parameters":{"catalog":sys.argv[2],"overwrite":"no"}}}]}))' "$NB" "$CATALOG")"
RESULT="$(db jobs submit --json "$RUN_JSON" -o json 2>&1)" || { echo "$RESULT" >&2; stop "the source-data run failed"; }
STATE="$(echo "$RESULT" | json "print((d.get('state') or {}).get('result_state',''))" 2>/dev/null)"
[ "$STATE" = "SUCCESS" ] || { echo "$RESULT" | tail -20 >&2; stop "the source-data run ended with ${STATE:-no result}"; }
ok "source data created (or kept, if it already had rows)"

step "4 bundle deploy -t prod (project, production branch, jobs)"
if db bundle deploy -t prod >/dev/null 2>&1; then
  ok "prod deployed"
else
  ok "prod deployed in part: the synced tables and the prod app wait for the andon database (step 5), then step 7 deploys them"
fi

step "5 database andon on production (the bundle cannot create it yet)"
has_andon_db() {
  python3 -c 'import json,sys; s=json.dumps(json.load(sys.stdin)); sys.exit(0 if ("\"andon\"" in s or "/databases/andon\"" in s) else 1)'
}
for BR in production; do
  if db postgres list-databases "projects/andon-live/branches/$BR" -o json 2>/dev/null | has_andon_db; then
    ok "$BR has the andon database"
  else
    cat >&2 <<DBHELP
   The andon database is missing on $BR. A person creates it once (the bundle cannot create it yet):
     1. Find your owner role id (the last part of the name of your own user's role):
          databricks postgres list-roles projects/andon-live/branches/$BR -p $PROFILE
     2. Create the database, with that id in place of <owner-role-id>:
          databricks postgres create-database projects/andon-live/branches/$BR --database-id andon \\
            --json '{"spec":{"postgres_database":"andon","role":"projects/andon-live/branches/$BR/roles/<owner-role-id>"}}' -p $PROFILE
     Then run this script again. It skips the steps that are already done.
DBHELP
    exit 3
  fi
done

step "6 owner role (a person, once per project)"
if [ "$OWNER_READY" -ne 1 ]; then
  cat >&2 <<EOF
   In the Lakebase SQL editor, on the production branch, as the project owner, run migrations/001_init.sql.
   Then run these statements (record 001 so the migrate job skips it, then let the deployer run migrations as app_schema_owner):

     INSERT INTO andon.schema_migrations (version) VALUES ('001_init') ON CONFLICT DO NOTHING;
     RESET ROLE;
     GRANT app_schema_owner TO "$DEPLOYER_ID" WITH SET TRUE, INHERIT TRUE;

   Then run this script again with --owner-role-ready.
EOF
  exit 3
fi
ok "owner role confirmed by the person who ran the SQL"

step "7 bundle deploy -t prod again (synced tables, prod app)"
db bundle deploy -t prod >/dev/null || stop "bundle deploy -t prod failed; fix the error above, then run this script again (a re-run is safe)"
ok "production is complete"

step "8 bundle deploy -t dev (dev branch = a copy of the finished production, dev app, dev jobs)"
db bundle deploy -t dev >/dev/null || stop "bundle deploy -t dev failed"
ok "dev deployed"

step "9 dev app role on production (zero grants)"
scripts/bootstrap/create_dev_app_role_on_production.sh -p "$PROFILE" || stop "could not create the dev app role on production"
ok "dev app role exists on production with no grants"

step "10 migrate jobs (prod as the deployer, dev)"
db bundle run migrate -t prod --params confirm_prod=yes >/dev/null || stop "prod migrate failed"
db bundle run migrate -t dev >/dev/null || stop "dev migrate failed"
ok "schema at 001 on production and dev; app roles granted"

step "11 synced-table read grants (needs databricks_superuser)"
for BR in dev production; do
  "$ROOT/.venv/bin/python" scripts/bootstrap/grant_synced_reads.py "$BR" --profile "$PROFILE" >/dev/null 2>&1 \
    || stop "grant_synced_reads failed for $BR; you need to be a databricks_superuser member (run it by hand to see the error)"
done
ok "app roles can read the synced tables"

step "12 start the apps"
db bundle run andon_live -t dev >/dev/null || stop "could not start andon-live-dev"
db bundle run andon_live -t prod >/dev/null || stop "could not start andon-live"
ok "both apps started"

step "13 check the starting state"
PY="$ROOT/.venv/bin/python"; [ -x "$PY" ] || PY="python3"
"$PY" scripts/reset_demo.py --check --profile "$PROFILE" || stop "the check reports problems (see above). A missing Git folder is a person step: create it at /Workspace/Users/$ME/andon-live-lakebase on main"
echo
echo "Setup finished. Open both apps once, then Cmd+Shift+R on the board after every app Deploy."
