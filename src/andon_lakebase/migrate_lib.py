"""Migration logic: target checks, ordered apply, per-branch grants, demo reset.

Kept free of network and driver imports so it can be unit tested with a fake
connection. The notebook passes in a real psycopg connection.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, List

PROD_BRANCH = "production"
OWNER_ROLE = "app_schema_owner"
PROD_APP = "andon-live"
DEV_APP = "andon-live-dev"
DEPLOYER_NAME = "andon-live-deployer"

_BRANCH_RE = re.compile(r"^[a-z][a-z0-9-]{0,62}$")
_MIGRATION_RE = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")
# Service principal client IDs are UUIDs, user roles are email addresses.
_ROLE_RE = re.compile(r"^[A-Za-z0-9_.@-]{1,128}$")


class TargetError(ValueError):
    """The requested target or input is not allowed."""


@dataclass(frozen=True)
class Migration:
    version: str
    path: Path

    @property
    def sql(self) -> str:
        return self.path.read_text()


def validate_target(branch: str, confirm_prod: str = "") -> str:
    """Return the branch id if it is safe to run against. Production needs confirm_prod=yes."""
    if not isinstance(branch, str) or not _BRANCH_RE.match(branch):
        raise TargetError(f"Invalid branch id: {branch!r}")
    if branch == PROD_BRANCH and confirm_prod != "yes":
        raise TargetError("Refusing to run against production without confirm_prod=yes")
    return branch


def deployer_application_id(w, display_name: str = DEPLOYER_NAME) -> str:
    """Look up the deployer service principal by name and return its application ID.

    The ID is never taken from a job parameter, because a parameter can be
    overridden when a run is started. It is resolved here, from the workspace.
    Fails closed: no match, more than one match, or any lookup error raises.
    """
    try:
        found = [
            sp
            for sp in w.service_principals.list(filter=f'displayName eq "{display_name}"')
            if getattr(sp, "display_name", None) == display_name and getattr(sp, "active", True) is not False
        ]
    except Exception as e:
        raise TargetError(
            f"Could not look up the service principal {display_name!r}: {type(e).__name__}"
        ) from e
    if len(found) != 1:
        raise TargetError(
            f"Expected exactly one active service principal named {display_name!r}, found {len(found)}"
        )
    app_id = (getattr(found[0], "application_id", None) or "").strip()
    if not app_id:
        raise TargetError(f"Service principal {display_name!r} has no application ID")
    return app_id


def assert_runner_allowed(branch: str, runner: str, deployer_id: str = "") -> None:
    """Production migrations run only as the deployer service principal.

    deployer_id comes from deployer_application_id(), not from a job parameter.
    Pass an empty string when it could not be resolved: production is then
    refused. Other branches are not restricted.
    """
    if branch != PROD_BRANCH:
        return
    expected = (deployer_id or "").strip().lower()
    if not expected:
        raise TargetError(
            "Refusing to run against production: the deployer service principal "
            "could not be resolved."
        )
    if (runner or "").strip().lower() != expected:
        raise TargetError(
            "Refusing to run against production: this run is not the deployer service "
            "principal. Production migrations run only as the deployer."
        )


def branch_resource(project_id: str, branch: str) -> str:
    return f"projects/{project_id}/branches/{branch}"


def assert_endpoint_on_branch(endpoint_name: str, project_id: str, branch: str) -> None:
    """Guard: the compute we are about to connect to must belong to the named branch."""
    prefix = branch_resource(project_id, branch) + "/endpoints/"
    if not endpoint_name.startswith(prefix):
        raise TargetError(f"Endpoint {endpoint_name} does not belong to branch {branch}")


def app_names_for_branch(branch: str) -> List[str]:
    """Production only ever serves the prod app. Every other branch serves the dev app."""
    return [PROD_APP] if branch == PROD_BRANCH else [DEV_APP]


def list_migrations(folder: Path) -> List[Migration]:
    folder = Path(folder)
    found: List[Migration] = []
    seen = {}
    for p in sorted(folder.glob("*.sql")):
        match = _MIGRATION_RE.match(p.name)
        if not match:
            raise TargetError(f"Migration file {p.name} must be named NNN_name.sql")
        number = match.group(1)
        if number in seen:
            raise TargetError(f"duplicate migration number {number}: {seen[number]} and {p.name}")
        seen[number] = p.name
        found.append(Migration(version=p.stem, path=p))
    return found


def _ledger_exists(cur) -> bool:
    cur.execute("SELECT to_regclass('andon.schema_migrations') IS NOT NULL")
    return bool(cur.fetchone()[0])


def _owner_exists(cur) -> bool:
    cur.execute("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_schema_owner')")
    return bool(cur.fetchone()[0])


def applied_versions(conn) -> set:
    with conn.cursor() as cur:
        if not _ledger_exists(cur):
            return set()
        cur.execute("SELECT version FROM andon.schema_migrations")
        return {row[0] for row in cur.fetchall()}


def apply_pending(conn, migrations: Iterable[Migration], log: Callable = print) -> List[str]:
    """Apply migrations not yet in andon.schema_migrations, in order. Returns the versions applied."""
    done = applied_versions(conn)
    applied: List[str] = []
    for mig in migrations:
        if mig.version in done:
            log(f"skip   {mig.version} (already applied)")
            continue
        log(f"apply  {mig.version}")
        try:
            with conn.cursor() as cur:
                if _owner_exists(cur):
                    cur.execute("SET ROLE app_schema_owner")
                cur.execute(mig.sql)
                cur.execute(
                    "INSERT INTO andon.schema_migrations (version) VALUES (%s) ON CONFLICT DO NOTHING",
                    (mig.version,),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        applied.append(mig.version)
    with conn.cursor() as cur:
        cur.execute("RESET ROLE")
    conn.commit()
    if not applied:
        log("nothing to apply")
    return applied


def _quote_role(name: str) -> str:
    if not isinstance(name, str) or not _ROLE_RE.match(name):
        raise TargetError(f"Unsafe role name: {name!r}")
    return '"' + name.replace('"', '""') + '"'


# The operator's Undo. The app role has no DELETE on the table: it may only call this
# function, which removes ONE stop that is still OPEN, unacknowledged and under 30
# seconds old. SECURITY DEFINER runs it as the table owner. to_jsonb keeps it valid
# before and after migration 002 (acknowledged_at does not exist before it).
# Created here, not in a numbered migration, so the first feature stays migration 002.
WITHDRAW_STOP_FUNCTION = """
CREATE OR REPLACE FUNCTION andon.withdraw_stop(p_stop_id bigint)
RETURNS boolean
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, andon
AS $fn$
DECLARE
  n integer;
BEGIN
  DELETE FROM andon.line_stops AS l
   WHERE l.stop_id = p_stop_id
     AND l.status = 'OPEN'
     AND l.raised_at > now() - interval '30 seconds'
     AND to_jsonb(l) ->> 'acknowledged_at' IS NULL;
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n = 1;
END
$fn$
"""
WITHDRAW_STOP_REVOKE = "REVOKE ALL ON FUNCTION andon.withdraw_stop(bigint) FROM PUBLIC"


def grant_app_roles(conn, role_names: Iterable[str], log: Callable = print) -> List[str]:
    """Grant app access to the roles that exist on this branch. Returns the roles granted.

    Least privilege: no table DELETE (Undo goes through andon.withdraw_stop), and
    read-only on the migration ledger (the status bar shows the schema version).
    Roles are per branch, so a role that does not exist here is skipped, never created.
    """
    names = list(role_names)
    quoted = {n: _quote_role(n) for n in names}
    with conn.cursor() as cur:
        cur.execute("SELECT rolname FROM pg_roles WHERE rolname = ANY(%s)", (names,))
        present = {row[0] for row in cur.fetchall()}
        granted: List[str] = []
        function_ready = False
        for n in names:
            if n not in present:
                log(f"skip grants for {n}: role not present on this branch")
                continue
            q = quoted[n]
            cur.execute("SET ROLE app_schema_owner")
            if not function_ready:
                cur.execute(WITHDRAW_STOP_FUNCTION)
                cur.execute(WITHDRAW_STOP_REVOKE)
                function_ready = True
            cur.execute(f"GRANT USAGE ON SCHEMA andon TO {q}")
            cur.execute(f"GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA andon TO {q}")
            cur.execute(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA andon TO {q}")
            cur.execute(f"REVOKE ALL ON andon.schema_migrations FROM {q}")
            cur.execute(f"GRANT SELECT ON andon.schema_migrations TO {q}")
            cur.execute(f"GRANT EXECUTE ON FUNCTION andon.withdraw_stop(bigint) TO {q}")
            cur.execute(
                "ALTER DEFAULT PRIVILEGES FOR ROLE app_schema_owner IN SCHEMA andon "
                f"GRANT SELECT, INSERT, UPDATE ON TABLES TO {q}"
            )
            cur.execute(
                "ALTER DEFAULT PRIVILEGES FOR ROLE app_schema_owner IN SCHEMA andon "
                f"GRANT USAGE ON SEQUENCES TO {q}"
            )
            cur.execute("RESET ROLE")
            granted.append(n)
            log(f"granted app access to {n}")
    conn.commit()
    return granted


SYNCED_SCHEMA = "andon_live"
SYNCED_TABLES = ("dim_station_synced", "dim_reason_code_synced")


def grant_synced_reads(conn, role_names: Iterable[str], log: Callable = print) -> List[str]:
    """Let app roles READ the synced reference tables. Returns the roles granted.

    Synced tables are owned by a Databricks-managed writer role, so only a
    member of databricks_superuser (a person, not the deployer service
    principal) can grant on them. This is a labelled bootstrap step, run by
    scripts/bootstrap/grant_synced_reads.py. SELECT only: the tables are read-only.
    """
    names = list(role_names)
    quoted = {n: _quote_role(n) for n in names}
    with conn.cursor() as cur:
        cur.execute("SELECT rolname FROM pg_roles WHERE rolname = ANY(%s)", (names,))
        present = {row[0] for row in cur.fetchall()}
        granted: List[str] = []
        for n in names:
            if n not in present:
                log(f"skip synced-table grants for {n}: role not present on this branch")
                continue
            cur.execute(f"GRANT USAGE ON SCHEMA {SYNCED_SCHEMA} TO {quoted[n]}")
            for table in SYNCED_TABLES:
                cur.execute(f"GRANT SELECT ON {SYNCED_SCHEMA}.{table} TO {quoted[n]}")
            granted.append(n)
            log(f"granted read on synced tables to {n}")
    conn.commit()
    return granted


def grant_owner_membership(conn, role_name: str, log: Callable = print) -> bool:
    """Let a role (the deployer service principal) run migrations as app_schema_owner.

    Needs the caller to hold ADMIN on app_schema_owner, which the creator of the
    role has. Returns False, and does nothing, if the role is not on this branch.
    """
    quoted = _quote_role(role_name)
    with conn.cursor() as cur:
        cur.execute("SELECT rolname FROM pg_roles WHERE rolname = ANY(%s)", ([role_name],))
        if not cur.fetchall():
            log(f"skip owner membership for {role_name}: role not present on this branch")
            return False
        cur.execute(f"GRANT app_schema_owner TO {quoted} WITH SET TRUE, INHERIT TRUE")
    conn.commit()
    log(f"granted app_schema_owner membership to {role_name}")
    return True


def run_reset(conn, sql_text: str, log: Callable = print) -> None:
    """Run the demo-only undo script. Callers must have validated the target first."""
    log("reset  running demo-only undo script")
    try:
        with conn.cursor() as cur:
            cur.execute(sql_text)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
