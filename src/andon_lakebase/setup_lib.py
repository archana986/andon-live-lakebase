"""Setup from inside the workspace: build the original app on dev, then promote it to prod.

Used by setup/andon_live_setup.ipynb, which runs in the workspace as the signed-in user
(WorkspaceClient() with no profile). Every function is safe to run again: it checks first
and only creates what is missing. Each one returns a short "ok: ..." line, or raises
SetupStop with what the person has to do next.

The bundle deploys are not here: the person clicks Deploy in the Git folder's
Deployments panel (dev, then prod: the promotion).
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Iterable, List, Optional

from . import lakebase_conn, migrate_lib, reset_lib, synth_data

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


# ---------- prepare ----------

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


SETTINGS_FILE = Path(".databricks") / "andon_settings.json"


def _name_ok(v: str) -> bool:
    return bool(v) and v.replace("_", "").isalnum()


def save_settings(repo_root: Path, catalog: str, source_schema: str = "andon_demo") -> List[Path]:
    """Save the one-time settings in the Git folder (git-ignored), plus the deploy settings the Deployments panel reads."""
    for label, v in (("catalog", catalog), ("source_schema", source_schema)):
        if not _name_ok(v):
            raise SetupStop(f"{label} {v!r} must be letters, digits and underscores.")
    settings = {"catalog": catalog, "source_schema": source_schema}
    out = Path(repo_root) / SETTINGS_FILE
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(settings, indent=2) + "\n")
    written = [out]
    for t in ("dev", "prod"):
        p = Path(repo_root) / ".databricks" / "bundle" / t / "variable-overrides.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(settings, indent=2) + "\n")
        written.append(p)
    return written


def _stop_state(w, br: str) -> dict:
    ep = lakebase_conn.primary_endpoint(w, PROJECT_ID, br)
    conn = lakebase_conn.connect(w, ep)
    try:
        return reset_lib.stop_state(conn)
    finally:
        conn.close()


def record_baseline(w, repo_root: Path) -> str:
    """After seeding both branches: save this installation's fingerprint of the 200 sample stops.

    The seed comes from your own synthetic source data, so the fingerprint is yours, not the one in reset_lib
    (recorded on the original demo workspace). dev and production must match each other."""
    fps = {br: _stop_state(w, br)["fingerprint"] for br in ("dev", "production")}
    if fps["dev"] != fps["production"]:
        raise SetupStop("the sample stops on dev and production differ. Run setup/06_reset_or_remove with mode = reset.")
    ep = lakebase_conn.primary_endpoint(w, PROJECT_ID, "dev")
    conn = lakebase_conn.connect(w, ep)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT stop_id, station_id, reason_code FROM andon.line_stops "
                        "WHERE stop_id <= %s AND status = 'OPEN' ORDER BY stop_id", (reset_lib.BASELINE_MAX_ID,))
            open_stops = {str(r[0]): [r[1], r[2]] for r in cur.fetchall()}
        conn.rollback()
    finally:
        conn.close()
    p = Path(repo_root) / SETTINGS_FILE
    settings = json.loads(p.read_text()) if p.exists() else {}
    settings["baseline_fingerprint"] = fps["dev"]
    settings["baseline_open"] = open_stops
    p.write_text(json.dumps(settings, indent=2) + "\n")
    return "recorded the sample-stop baseline (dev and production match)"


def load_settings(repo_root: Path) -> dict:
    p = Path(repo_root) / SETTINGS_FILE
    if not p.exists():
        raise SetupStop("No settings yet. Run setup/00_settings first (once).")
    return json.loads(p.read_text())


# ---------- build dev ----------

def require_branches(w, names=("production", "dev"), deploy_hint: str = "dev") -> None:
    try:
        have = {b.name.rsplit("/", 1)[-1] for b in w.postgres.list_branches(parent=f"projects/{PROJECT_ID}")}
    except Exception:
        have = set()
    missing = [n for n in names if n not in have]
    if missing:
        raise SetupStop(
            f"The Lakebase project {PROJECT_ID} has no branch {', '.join(missing)} yet. "
            f"Deploy the {deploy_hint} target first (Deployments > {deploy_hint} > Deploy), then run this part again.")


def own_role_name(w, br: str) -> str:
    """Full name of the signed-in user's own Postgres role on a branch (projects/.../roles/<id>)."""
    me = w.current_user.me().user_name
    for r in w.postgres.list_roles(parent=branch(br)):
        names = {getattr(r.spec, "postgres_role", None), getattr(r.status, "postgres_role", None)}
        if me in names:
            return r.name
    raise SetupStop(f"No Postgres role for {me} on {br}. Only the project owner can do this step.")


def _databases(w, br: str):
    return list(w.postgres.list_databases(parent=branch(br)))


def has_database(w, br: str, db: str = "andon") -> bool:
    """True when the branch has the database with resource id `db` (the id the apps bind to)."""
    return any(d.name.endswith(f"/databases/{db}") for d in _databases(w, br))


def ensure_database(w, br: str, db: str = "andon") -> str:
    from databricks.sdk.service.postgres import Database, DatabaseDatabaseSpec

    if has_database(w, br, db):
        return f"{br} has the {db} database"
    other = [d.name for d in _databases(w, br) if getattr(d.status, "postgres_database", None) == db]
    if other:
        raise SetupStop(
            f"{br} has a Postgres database named {db} under another id ({other[0].rsplit('/', 1)[-1]}), so the app "
            f"can't bind to it. It is made when the synced lookup lists are deployed before setup creates the database. "
            f"Delete the synced tables and that database, then run this notebook again.")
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


# ---------- finish dev, promote, finish prod ----------

def load_dev_lookup_lists(w) -> str:
    """The two lookup lists (stations, reason codes) on dev, as plain tables with the synced tables' names.

    Production gets them as synced tables from Unity Catalog (deploy -t prod). Dev is built first, from an
    empty production, so it gets the same synthetic rows directly. Same table names, so the app needs no change.
    """
    ep = lakebase_conn.primary_endpoint(w, PROJECT_ID, "dev")
    conn = lakebase_conn.connect(w, ep)
    try:
        synth_data.seed_ci_dimensions(conn, log=lambda *_: None)
    finally:
        conn.close()
    return f"dev has the lookup lists ({len(synth_data.STATIONS)} stations, {len(synth_data.REASONS)} reason codes)"


def app_url(w, target: str) -> str:
    return w.apps.get(APPS[target]).url or ""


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


def run_migrate(w, br: str, mode: str = "apply") -> str:
    """Run the deployed migrate job on one branch. mode=reset undoes 002 (demo reset only)."""
    params = {"branch": br, "mode": mode}
    if br == "production":
        params["confirm_prod"] = "yes"
    run = w.jobs.run_now(job_id=job_id(w, MIGRATE_JOBS[br]), job_parameters=params).result()
    state = run.state.result_state.value if run.state and run.state.result_state else "UNKNOWN"
    if state != "SUCCESS":
        raise SetupStop(f"{MIGRATE_JOBS[br]} ({mode}) ended with {state}. Open the run: {run.run_page_url}")
    return f"{'migrations applied' if mode == 'apply' else '002 undone'} on {br} ({MIGRATE_JOBS[br]})"


def run_seed(w, br: str, catalog: str, source_schema: str = "andon_demo") -> str:
    """CLI route: the 200 sample stops through the deployed seed notebook (the notebooks call it directly)."""
    from databricks.sdk.service.jobs import NotebookTask, SubmitTask

    me = w.current_user.me().user_name
    target = "prod" if br == "production" else "dev"
    params = {"branch": br, "catalog": catalog, "source_schema": source_schema}
    if br == "production":
        params["confirm_prod"] = "yes"
    path = f"/Workspace/Users/{me}/.bundle/andon-live/{target}/files/notebooks/seed"
    run = w.jobs.submit(run_name=f"andon-live setup: seed {br}",
                        tasks=[SubmitTask(task_key="seed", notebook_task=NotebookTask(notebook_path=path, base_parameters=params))]).result()
    state = run.state.result_state.value if run.state and run.state.result_state else "UNKNOWN"
    if state != "SUCCESS":
        raise SetupStop(f"the seed run on {br} ended with {state}: {run.run_page_url}")
    return f"{br} has the sample stops"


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


def install_skills_remote(w, repo_root: Path, user: str) -> List[str]:
    """CLI route: copy the skills into the workspace with the API (the notebooks write the files directly)."""
    import base64

    from databricks.sdk.service.workspace import ImportFormat

    done = []
    for s in SKILLS:
        dst = f"/Workspace/Users/{user}/.assistant/skills/{s}"
        w.workspace.mkdirs(dst)
        content = (Path(repo_root) / "skills" / s / "SKILL.md").read_bytes()
        w.workspace.import_(f"{dst}/SKILL.md", content=base64.b64encode(content).decode(), format=ImportFormat.RAW,
                            overwrite=True)
        done.append(f"{dst}/SKILL.md")
    return done


def _saved_fingerprint(repo_root: Path) -> str:
    p = Path(repo_root) / SETTINGS_FILE
    return json.loads(p.read_text()).get("baseline_fingerprint", "") if p.exists() else ""


def stage_only(br: str, problem: str) -> bool:
    """True for the two rules that only matter on stage (a presenter), not for a learner: old sample-stop
    times, and extra stops on production (the learner raises #201 in step 1.3; chapter 02 starts from it)."""
    return problem.startswith("seed stop times are stale") or (br == "production" and "stops above id" in problem)


def starting_state(w, repo_root: Path, skills_remote: bool = False, learner: bool = True) -> List[str]:
    """Problems with the starting state (empty list = OK). The workspace version of `reset_demo.py --check`
    for a first setup: branches, databases, schema at 001 on both, both apps running, skills installed.

    learner=True (the tutorial): no presenter, so the two stage-only rules do not apply. Stops a learner raised
    on production (step 1.3 raises #201) are allowed, and old sample-stop times are fine (a first run takes more
    than an hour). The presenter's strict check is `scripts/reset_demo.py --check`."""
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
        try:
            state = _stop_state(w, br)
            saved = _saved_fingerprint(repo_root)
            for p in reset_lib.stop_problems(state):
                if p.startswith("baseline stop rows differ") and saved and state["fingerprint"] == saved:
                    continue  # matches this installation's own baseline (setup/05_finish_prod)
                if learner and stage_only(br, p):
                    continue
                problems.append(f"{br}: {p}")
        except Exception as e:  # noqa: BLE001
            problems.append(f"{br}: cannot read andon.line_stops ({type(e).__name__})")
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
        src = (Path(repo_root) / "skills" / s / "SKILL.md").read_bytes()
        path = f"/Workspace/Users/{me}/.assistant/skills/{s}/SKILL.md"
        try:
            if skills_remote:
                import base64

                from databricks.sdk.service.workspace import ExportFormat

                got = base64.b64decode(w.workspace.export(path, format=ExportFormat.SOURCE).content or "")
            else:
                got = Path(path).read_bytes()
        except Exception:  # noqa: BLE001
            problems.append(f"skill {s} is not installed")
            continue
        if got != src:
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


# ---------- chapter 06: reset or remove ----------

KEEP_BRANCHES = ("production", "dev")


def extra_branches(w) -> List[str]:
    """Branches the demo made (feat-*, recover-*, fb-*, try-*): everything except dev and production."""
    return sorted(b.name.rsplit("/", 1)[-1] for b in w.postgres.list_branches(parent=f"projects/{PROJECT_ID}")
                  if b.name.rsplit("/", 1)[-1] not in KEEP_BRANCHES)


def delete_extra_branches(w) -> List[str]:
    done = []
    for name in extra_branches(w):
        _wait(w.postgres.delete_branch(name=branch(name)))
        done.append(name)
    return done


def has_002(w, br: str) -> bool:
    ep = lakebase_conn.primary_endpoint(w, PROJECT_ID, br)
    conn = lakebase_conn.connect(w, ep)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM andon.schema_migrations WHERE version LIKE '002%%'")
            return cur.fetchone()[0] > 0
    finally:
        conn.close()


def restore_stops(w, br: str, repo_root: Path = None) -> str:
    ep = lakebase_conn.primary_endpoint(w, PROJECT_ID, br)
    conn = lakebase_conn.connect(w, ep)
    try:
        saved = {}
        p = Path(repo_root) / SETTINGS_FILE if repo_root else None
        if p and p.exists():
            saved = {int(k): tuple(v) for k, v in json.loads(p.read_text()).get("baseline_open", {}).items()}
        changed = reset_lib.restore_stops(conn, log=lambda *_: None, baseline_open=saved or None)
        reset_lib.refresh_times(conn, log=lambda *_: None)
    finally:
        conn.close()
    return f"{br}: the 200 sample stops are back (deleted {changed['deleted']}, reopened {changed['reopened']})"


def remove_everything(w, catalog: str, source_schema: str, user: str, repo_root: Path) -> List[str]:
    """Delete what setup made: apps, jobs, synced tables, the Lakebase project, the two schemas, the bundle state,
    the saved settings and the two Genie Code skills in your user folder. Keeps the Git folder, its Git credential
    and the deployer service principal."""
    done = []
    for name in APPS.values():
        try:
            w.apps.delete(name)
            done.append(f"app {name}")
        except Exception:  # noqa: BLE001
            pass
    for j in w.jobs.list():
        if j.settings and (j.settings.name or "").startswith("andon-live"):
            w.jobs.delete(j.job_id)
            done.append(f"job {j.settings.name}")
    for t in ("dim_station_synced", "dim_reason_code_synced"):
        try:
            _wait(w.postgres.delete_synced_table(name=f"synced_tables/{catalog}.andon_live.{t}"))
            done.append(f"synced table {t}")
        except Exception:  # noqa: BLE001
            pass
    # A synced table's pipeline can outlive the table: delete the leftovers.
    prefix = f"Synced table: {catalog}.andon_live."
    for pl in w.pipelines.list_pipelines():
        if (pl.name or "").startswith(prefix):
            try:
                w.pipelines.delete(pl.pipeline_id)
                done.append(f"pipeline {pl.name}")
            except Exception:  # noqa: BLE001
                pass
    try:
        from databricks.sdk.common.types.fieldmask import FieldMask
        from databricks.sdk.service.postgres import Branch, BranchSpec

        _wait(w.postgres.update_branch(name=branch("production"), branch=Branch(spec=BranchSpec(is_protected=False)),
                                       update_mask=FieldMask(field_mask=["spec.is_protected"])))
    except Exception:  # noqa: BLE001
        pass
    try:
        _wait(w.postgres.delete_project(name=f"projects/{PROJECT_ID}", purge=True))
        done.append(f"Lakebase project {PROJECT_ID} (purged, so the name is free again)")
    except Exception as e:  # noqa: BLE001
        done.append(f"Lakebase project {PROJECT_ID}: not deleted ({type(e).__name__})")
    for sch in ("andon_live", source_schema):
        try:
            w.schemas.delete(f"{catalog}.{sch}", force=True)
            done.append(f"schema {catalog}.{sch}")
        except Exception:  # noqa: BLE001
            pass
    skill_dirs = [f"/Workspace/Users/{user}/.assistant/skills/{sk}" for sk in SKILLS]
    for path in (f"/Workspace/Users/{user}/.bundle/andon-live", str(Path(repo_root) / ".databricks"), *skill_dirs):
        try:
            w.workspace.delete(path, recursive=True)
            done.append(f"folder {path}")
        except Exception:  # noqa: BLE001
            pass
    return done
