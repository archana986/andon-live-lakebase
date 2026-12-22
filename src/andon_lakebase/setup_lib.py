"""Setup from inside the workspace: the steps of scripts/setup.sh as Python functions.

Used by setup/andon_live_setup.ipynb, which runs in the workspace as the signed-in user
(WorkspaceClient() with no profile). Every function is safe to run again: it checks first
and only creates what is missing. Each one returns a short "ok: ..." line, or raises
SetupStop with what the person has to do next.

The two bundle deploys are not here: the person clicks Deploy in the Git folder's
Deployments panel (prod after part 1, dev after part 2).
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Iterable, List, Optional

from . import lakebase_conn, migrate_lib

PROJECT_ID = "andon-live"
DEPLOYER_NAME = "andon-live-deployer"
DEV_APP_ROLE_ID = "andon-live-dev-app"
MIGRATE_JOBS = {"production": "andon-live-migrate", "dev": "andon-live-migrate-dev"}
APPS = {"dev": "andon-live-dev", "prod": "andon-live"}
SKILLS = ("andon-lakebase-dev", "andon-live-guardrails")


class SetupStop(RuntimeError):
    """A step can't continue. The message says what the person does next."""


def branch(name: str) -> str:
    return migrate_lib.branch_resource(PROJECT_ID, name)


# ---------- part 1 ----------

def find_deployer(w) -> str:
    """Application id of the one active andon-live-deployer service principal."""
    sps = [s for s in w.service_principals.list(filter=f'displayName eq "{DEPLOYER_NAME}"')
           if s.display_name == DEPLOYER_NAME and s.active is not False]
    if not sps:
        raise SetupStop(
            f"No service principal named {DEPLOYER_NAME}. Do step A2 (Settings > Identity and access > "
            "Service principals > Add service principal), give yourself Use on it, then run this cell again.")
    if len(sps) > 1:
        raise SetupStop(f"More than one active service principal is named {DEPLOYER_NAME}. Delete the extra one.")
    return sps[0].application_id


def overrides_json(catalog: str) -> str:
    """Body of .databricks/bundle/<target>/variable-overrides.json. deployer_sp is looked up by name in databricks.yml."""
    return json.dumps({"catalog": catalog}, indent=2) + "\n"


def write_bundle_overrides(repo_root: Path, catalog: str, targets: Iterable[str] = ("prod", "dev")) -> List[Path]:
    """Write the git-ignored override files, so the UI Deploy needs no typing."""
    written = []
    for t in targets:
        p = Path(repo_root) / ".databricks" / "bundle" / t / "variable-overrides.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(overrides_json(catalog))
        written.append(p)
    return written


# ---------- part 2 ----------

def require_branches(w, names=("production", "dev")) -> None:
    have = {b.name.rsplit("/", 1)[-1] for b in w.postgres.list_branches(parent=f"projects/{PROJECT_ID}")}
    missing = [n for n in names if n not in have]
    if missing:
        raise SetupStop(
            f"The Lakebase project {PROJECT_ID} has no branch {', '.join(missing)} yet. "
            "Deploy the prod target first (Git folder > Deployments > prod > Deploy), then run this cell again.")


def own_role_name(w, br: str) -> str:
    """Full name of the signed-in user's own Postgres role on a branch (projects/.../roles/<id>)."""
    me = w.current_user.me().user_name
    for r in w.postgres.list_roles(parent=branch(br)):
        names = {getattr(r.spec, "postgres_role", None), getattr(r.status, "postgres_role", None)}
        if me in names:
            return r.name
    raise SetupStop(f"No Postgres role for {me} on {br}. Only the project owner can do this step.")


def has_database(w, br: str, db: str = "andon") -> bool:
    for d in w.postgres.list_databases(parent=branch(br)):
        pg = getattr(d.spec, "postgres_database", None) if d.spec else None
        if d.name.endswith(f"/databases/{db}") or pg == db:
            return True
    return False


def ensure_database(w, br: str, db: str = "andon") -> str:
    from databricks.sdk.service.postgres import Database, DatabaseDatabaseSpec

    if has_database(w, br, db):
        return f"{br} has the {db} database"
    role = own_role_name(w, br)
    op = w.postgres.create_database(
        parent=branch(br),
        database=Database(spec=DatabaseDatabaseSpec(postgres_database=db, role=role)),
        database_id=db,
    )
    _wait(op)
    return f"created the {db} database on {br} (owner {role.rsplit('/', 1)[-1]})"


def owner_sql(repo_root: Path, deployer_id: str) -> str:
    init = (Path(repo_root) / "migrations" / "001_init.sql").read_text()
    grant = f'GRANT app_schema_owner TO "{deployer_id}" WITH SET TRUE, INHERIT TRUE;'
    # 001 ends inside SET ROLE app_schema_owner. Record it in the ledger there (so the migrate job
    # doesn't apply it a second time), then go back to you, the owner, for the GRANT.
    ledger = "INSERT INTO andon.schema_migrations (version) VALUES ('001_init') ON CONFLICT DO NOTHING;"
    return (init + "\n\n-- Record 001 so the migrate job skips it.\n" + ledger
            + "\n\nRESET ROLE;\n-- Lets the deployer run migrations as app_schema_owner.\n" + grant + "\n")


def run_owner_sql(w, repo_root: Path, deployer_id: str) -> str:
    """Run 001_init.sql and the GRANT on production as the signed-in user (the project owner)."""
    ep = lakebase_conn.primary_endpoint(w, PROJECT_ID, "production")
    conn = lakebase_conn.connect(w, ep)
    try:
        with conn.cursor() as cur:
            cur.execute(owner_sql(repo_root, deployer_id))
        conn.commit()
    finally:
        conn.close()
    return "001_init.sql applied on production and the deployer can SET ROLE app_schema_owner"


# ---------- part 3 ----------

def require_dev_copy(w) -> str:
    """dev is made by Deploy dev as a copy of the finished production. Check it has the database and the synced tables."""
    try:
        require_branches(w, names=("dev",))
    except SetupStop:
        raise SetupStop("There is no dev branch yet. Deploy the dev target (Deployments > dev > Deploy), then run part 3 again.")
    if not has_database(w, "dev"):
        raise SetupStop("dev has no andon database: it was copied before production was finished. "
                        "Lakebase > Andon Live > Branches > dev > Reset from parent, then run part 3 again.")
    ep = lakebase_conn.primary_endpoint(w, PROJECT_ID, "dev")
    conn = lakebase_conn.connect(w, ep)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('andon_live.dim_station_synced') IS NOT NULL")
            synced = bool(cur.fetchone()[0])
    finally:
        conn.close()
    if not synced:
        raise SetupStop("dev has no synced reference tables: it was copied before the second prod deploy. "
                        "Lakebase > Andon Live > Branches > dev > Reset from parent, then run part 3 again.")
    return "dev is a copy of production (andon database, schema, synced tables)"


def ensure_dev_app_role(w) -> str:
    """Postgres role for the dev app's service principal on production, with no grants (the dev app must not read production)."""
    from databricks.sdk.service.postgres import Role, RoleAuthMethod, RoleIdentityType, RoleRoleSpec

    name = f"{branch('production')}/roles/{DEV_APP_ROLE_ID}"
    try:
        w.postgres.get_role(name)
        return f"role {DEV_APP_ROLE_ID} already exists on production"
    except Exception:
        pass
    client_id = w.apps.get(APPS["dev"]).service_principal_client_id
    if not client_id:
        raise SetupStop(f"App {APPS['dev']} has no service principal yet. Deploy the dev target first.")
    op = w.postgres.create_role(
        parent=branch("production"),
        role=Role(spec=RoleRoleSpec(identity_type=RoleIdentityType.SERVICE_PRINCIPAL, postgres_role=client_id,
                                    auth_method=RoleAuthMethod.LAKEBASE_OAUTH_V1)),
        role_id=DEV_APP_ROLE_ID,
    )
    _wait(op)
    return f"created role {DEV_APP_ROLE_ID} on production (no grants)"


def job_id(w, name: str) -> int:
    ids = [j.job_id for j in w.jobs.list(name=name)]
    if len(ids) != 1:
        raise SetupStop(f"Expected one job named {name}, found {len(ids)}. Deploy the bundle first.")
    return ids[0]


def run_migrate(w, br: str) -> str:
    params = {"branch": br}
    if br == "production":
        params["confirm_prod"] = "yes"
    run = w.jobs.run_now(job_id=job_id(w, MIGRATE_JOBS[br]), job_parameters=params).result()
    state = run.state.result_state.value if run.state and run.state.result_state else "UNKNOWN"
    if state != "SUCCESS":
        raise SetupStop(f"{MIGRATE_JOBS[br]} ended with {state}. Open the run: {run.run_page_url}")
    return f"migrations applied on {br} ({MIGRATE_JOBS[br]})"


def grant_synced_reads(w, br: str) -> str:
    roles = [w.apps.get(n).service_principal_client_id for n in migrate_lib.app_names_for_branch(br)]
    ep = lakebase_conn.primary_endpoint(w, PROJECT_ID, br)
    conn = lakebase_conn.connect(w, ep)
    try:
        migrate_lib.grant_synced_reads(conn, roles)
    finally:
        conn.close()
    return f"app role can read the synced tables on {br}"


def start_and_deploy_app(w, target: str) -> str:
    """Same as `databricks bundle run andon_live -t <target>`: start the compute, deploy the bundle's app source."""
    from databricks.sdk.service.apps import AppDeployment

    name = APPS[target]
    me = w.current_user.me().user_name
    source = f"/Workspace/Users/{me}/.bundle/andon-live/{target}/files/app"
    app = w.apps.get(name)
    compute = app.compute_status.state.value if app.compute_status and app.compute_status.state else ""
    if compute not in ("ACTIVE", "STARTING"):
        w.apps.start(name).result()
    w.apps.deploy(name, AppDeployment(source_code_path=source)).result()
    return f"{name} is running the code from {source}"


def install_skills(repo_root: Path, user: str, workspace_wide: bool = False) -> List[str]:
    bases = [Path(f"/Workspace/Users/{user}/.assistant/skills")]
    if workspace_wide:
        bases.append(Path("/Workspace/.assistant/skills"))
    done = []
    for s in SKILLS:
        src = Path(repo_root) / "skills" / s / "SKILL.md"
        for base in bases:
            dst = base / s / "SKILL.md"
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.read_bytes())
            done.append(str(dst))
    return done


def starting_state(w, repo_root: Path) -> List[str]:
    """Problems with the starting state (empty list = OK). The workspace version of `reset_demo.py --check`
    for a first setup: branches, databases, schema at 001 on both, both apps running, skills installed."""
    problems = []
    try:
        require_branches(w)
    except SetupStop as e:
        return [str(e)]
    for br in ("production", "dev"):
        if not has_database(w, br):
            problems.append(f"{br}: no andon database")
            continue
        ep = lakebase_conn.primary_endpoint(w, PROJECT_ID, br)
        conn = lakebase_conn.connect(w, ep)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT version FROM andon.schema_migrations ORDER BY version")
                versions = [r[0] for r in cur.fetchall()]
        except Exception as e:  # noqa: BLE001
            versions = []
            problems.append(f"{br}: cannot read andon.schema_migrations ({type(e).__name__})")
        finally:
            conn.close()
        if versions and [v.split("_")[0] for v in versions] != ["001"]:
            problems.append(f"{br}: expected only migration 001, found {versions}")
        elif not versions:
            problems.append(f"{br}: no migration applied yet")
    for name in APPS.values():
        app = w.apps.get(name)
        state = app.app_status.state.value if app.app_status and app.app_status.state else "UNKNOWN"
        if state != "RUNNING":
            problems.append(f"app {name} is {state}, not RUNNING")
    me = w.current_user.me().user_name
    for s in SKILLS:
        installed = Path(f"/Workspace/Users/{me}/.assistant/skills/{s}/SKILL.md")
        src = Path(repo_root) / "skills" / s / "SKILL.md"
        if not installed.exists():
            problems.append(f"skill {s} is not installed")
        elif installed.read_bytes() != src.read_bytes():
            problems.append(f"skill {s} differs from the repo copy")
    return problems


def _wait(op, timeout_s: int = 600):
    """Long-running Lakebase operations: wait when the SDK gives a waiter."""
    if hasattr(op, "wait"):
        return op.wait()
    if hasattr(op, "result"):
        return op.result()
    deadline = time.time() + timeout_s
    while time.time() < deadline and getattr(op, "done", True) is False:
        time.sleep(5)
    return op
