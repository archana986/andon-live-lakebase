#!/usr/bin/env bash
# One ordered setup path for Andon Live. Runs each step, prints its name and result,
# and stops at the first failure. Steps that need a person print the exact click path and stop.
#
#   scripts/setup.sh -p <profile> --catalog <catalog>                  do it
#   scripts/setup.sh -p <profile> --catalog <catalog> --dry-run        print the steps, change nothing
#   scripts/setup.sh -p <profile> --catalog <catalog> --owner-role-ready
#                                                                      after the owner-role SQL has run (step 6)
#
# The order is the tutorial's (chapter 01): build the original app on dev first, check it, then promote to prod.
#   * The source data (<catalog>.andon_demo) comes first: the prod synced tables read it.
#   * deploy -t dev creates the Lakebase project and dev; the dev app waits for the database (step 5).
#   * deploy -t prod is the promotion; the owner SQL (step 9) is the one-time production bootstrap.
# The workspace route is the same steps in setup/00_settings ... setup/05_finish_prod.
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
[dry-run] 4 bundle deploy -t dev        (Lakebase project, dev branch, dev jobs; the dev app waits for step 5)
[dry-run] 5 build dev                   (andon database + lookup lists on dev, empty andon database on production)
[dry-run] 6 bundle deploy -t dev again  (the dev app)
[dry-run] 7 finish dev                  (schema 001 + sample stops on dev, the dev app's access, start it; check it)
[dry-run] 8 bundle deploy -t prod       (the promotion)
[dry-run] 9 owner role (once, a person confirms): 001 on production, record it, GRANT app_schema_owner to the deployer
[dry-run] 10 finish prod                (migrations as the deployer, sample stops, access, start the prod app, skills)
[dry-run] 11 check the starting state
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

PY="$ROOT/.venv/bin/python"; [ -x "$PY" ] || PY="python3"
setup_step() { "$PY" scripts/setup_step.py "$1" --profile "$PROFILE" --catalog "$CATALOG"; }
run_step() { setup_step "$1"; rc=$?; [ $rc -eq 0 ] || exit $rc; }

step "4 bundle deploy -t dev (Lakebase project, dev branch, dev jobs)"
if db bundle deploy -t dev >/dev/null 2>&1; then ok "dev deployed"; else ok "dev deployed in part: the dev app waits for the andon database (step 5), then step 6 deploys it"; fi

step "5 build dev (database and lookup lists on dev, empty database on production)"
run_step build-dev

step "6 bundle deploy -t dev again (the dev app)"
db bundle deploy -t dev >/dev/null || stop "bundle deploy -t dev failed; fix the error above, then run this script again (a re-run is safe)"
ok "dev deployed"

step "7 finish dev (schema 001, sample stops, access, start the dev app)"
run_step finish-dev

step "8 bundle deploy -t prod (the promotion)"
db bundle deploy -t prod >/dev/null || stop "bundle deploy -t prod failed; fix the error above, then run this script again"
ok "promoted"

step "9 owner role on production (once per project)"
if [ "$OWNER_READY" -ne 1 ]; then
  setup_step owner-sql-show
  echo "   STOP: read the SQL above. It runs on production as you. To run it, run this script again with --owner-role-ready." >&2
  exit 3
fi
run_step owner-sql

step "10 finish prod (migrations as the deployer, sample stops, access, start the prod app, skills)"
run_step finish-prod

step "11 check the starting state"
run_step check
echo
echo "Setup finished. Open both apps once (Apps > andon-live-dev, then andon-live) and accept the consent page."
