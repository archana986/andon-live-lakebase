"""Pull-request dry run (F3): an isolated Lakebase project owned by the CI service principal.

    python scripts/ci/pr_dry_run.py ensure-base       create andon-live-ci (if missing), apply 001 only, seed synthetic data
    python scripts/ci/pr_dry_run.py run    --pr 12    create ci-pr-12 from base, apply 002+, run branch tests, comment
    python scripts/ci/pr_dry_run.py delete --pr 12    delete ci-pr-12 when the PR closes

Isolation: Lakebase branch management requires CAN_MANAGE on the whole project, so the CI service
principal gets ZERO permissions on `andon-live` and owns its own project (`ANDON_CI_PROJECT`, default
`andon-live-ci`). The script refuses to run if the project id equals `andon-live`.

Auth: the SDK reads DATABRICKS_HOST, DATABRICKS_CLIENT_ID and DATABRICKS_CLIENT_SECRET (OAuth M2M).
Nothing is read from a file. Only ci-pr-<number> is ever created or deleted (ci_lib.assert_ci_branch).
The PR comment uses GITHUB_REPOSITORY and GITHUB_TOKEN, which GitHub Actions provides.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from andon_lakebase import ci_lib, lakebase_conn, migrate_lib, seed_lib, synth_data  # noqa: E402

PG_VERSION = 17  # same major version as andon-live (see resources/lakebase.yml)
CI_DATABASE = "andon"
CI_MIN_CU = 0.5
CI_MAX_CU = 1.0
CI_SUSPEND_SECONDS = 300
COLUMN_SQL = (
    "SELECT table_name, column_name FROM information_schema.columns "
    "WHERE table_schema = 'andon' AND table_name = 'line_stops'"
)


def _workspace():
    from databricks.sdk import WorkspaceClient

    return WorkspaceClient()


def _project_id(override: Optional[str] = None) -> str:
    return ci_lib.resolve_ci_project(override)


def _project_resource(project: str) -> str:
    return f"projects/{project}"


def _default_branch(w, project: str) -> str:
    """Return the default branch id of the CI project (usually `production`)."""
    branches = list(w.postgres.list_branches(parent=_project_resource(project)))
    if not branches:
        raise RuntimeError(f"No branches found in project {project}")
    for b in branches:
        status = getattr(b, "status", None)
        if getattr(status, "default", False) or getattr(b, "is_default", False):
            return b.name.rsplit("/", 1)[-1]
    return branches[0].name.rsplit("/", 1)[-1]


def _ensure_small_endpoint(w, project: str, branch: str) -> None:
    """Ensure the base branch has a minimal scale-to-zero read/write primary compute."""
    from databricks.sdk.service.postgres import Endpoint, EndpointSpec, EndpointType
    from google.protobuf.duration_pb2 import Duration

    branch_res = migrate_lib.branch_resource(project, branch)
    existing = list(w.postgres.list_endpoints(parent=branch_res))
    if any(ep.name.endswith("/primary") for ep in existing):
        return
    w.postgres.create_endpoint(
        parent=branch_res,
        endpoint_id="primary",
        endpoint=Endpoint(
            spec=EndpointSpec(
                endpoint_type=EndpointType.ENDPOINT_TYPE_READ_WRITE,
                autoscaling_limit_min_cu=CI_MIN_CU,
                autoscaling_limit_max_cu=CI_MAX_CU,
                suspend_timeout_duration=Duration(seconds=CI_SUSPEND_SECONDS),
            )
        ),
    ).wait()
    print(f"created primary endpoint on {branch_res} ({CI_MIN_CU}-{CI_MAX_CU} CU, suspend {CI_SUSPEND_SECONDS}s)")


def ensure_postgres_role_and_db(w, project: str, base_branch: str, dbname: str = CI_DATABASE) -> str:
    """Ensure the CI service principal has a Postgres login role and owns the `andon` database on base_branch.

    Kept as a single isolated function so the exact role behavior for an SP-created Lakebase project
    can be verified and adjusted in one place.
    """
    from databricks.sdk.service.postgres import (
        Database,
        DatabaseDatabaseSpec,
        Role,
        RoleAuthMethod,
        RoleIdentityType,
        RoleRoleSpec,
    )

    branch_res = migrate_lib.branch_resource(project, base_branch)
    identity = lakebase_conn.current_identity(w)

    roles = list(w.postgres.list_roles(parent=branch_res))
    role_res = None
    for role in roles:
        status = getattr(role, "status", None)
        spec = getattr(role, "spec", None)
        pg_role = getattr(status, "postgres_role", None) or getattr(spec, "postgres_role", None)
        if pg_role == identity:
            role_res = role.name
            break

    if role_res is None:
        created = w.postgres.create_role(
            parent=branch_res,
            role_id="ci-owner",
            role=Role(
                spec=RoleRoleSpec(
                    postgres_role=identity,
                    identity_type=RoleIdentityType.SERVICE_PRINCIPAL,
                    auth_method=RoleAuthMethod.LAKEBASE_OAUTH_V1,
                )
            ),
        ).wait()
        role_res = created.name
        print(f"created Postgres role {role_res} for {identity}")

    dbs = list(w.postgres.list_databases(parent=branch_res))
    has_db = any(
        (d.name or "").endswith(f"/databases/{dbname}")
        or getattr(getattr(d, "status", None), "postgres_database", None) == dbname
        or getattr(getattr(d, "spec", None), "postgres_database", None) == dbname
        for d in dbs
    )
    if not has_db:
        w.postgres.create_database(
            parent=branch_res,
            database_id=dbname,
            database=Database(spec=DatabaseDatabaseSpec(postgres_database=dbname, role=role_res)),
        ).wait()
        print(f"created database {dbname} on {branch_res} (owner {role_res})")

    return role_res


def ensure_base_project(w, project: str) -> str:
    """Create the CI project if missing, ensure its base branch stays at 001 + synthetic seed (no UC)."""
    from databricks.sdk.errors import NotFound
    from databricks.sdk.service.postgres import Project, ProjectSpec

    project = _project_id(project)
    proj_res = _project_resource(project)
    try:
        w.postgres.get_project(name=proj_res)
        print(f"CI project {project} exists")
    except NotFound:
        w.postgres.create_project(
            project_id=project,
            project=Project(spec=ProjectSpec(display_name="Andon Live CI", pg_version=PG_VERSION)),
        ).wait()
        print(f"created CI project {project} (pg {PG_VERSION})")

    base_branch = _default_branch(w, project)
    _ensure_small_endpoint(w, project, base_branch)
    ensure_postgres_role_and_db(w, project, base_branch, dbname=CI_DATABASE)

    # Apply 001_init.sql ONLY; the base branch stays at 001 for good so every PR tests 002+.
    all_migs = migrate_lib.list_migrations(ROOT / "migrations")
    init_only = [m for m in all_migs if m.version == "001_init"]
    if not init_only:
        raise RuntimeError("migrations/001_init.sql not found")

    endpoint = lakebase_conn.primary_endpoint(w, project, base_branch)
    conn = lakebase_conn.connect(w, endpoint, dbname=CI_DATABASE)
    try:
        applied = migrate_lib.apply_pending(conn, init_only)
        synth_data.seed_ci_dimensions(conn)
        seed_lib.insert_stops(conn, synth_data.generate_seed_stops())
    finally:
        conn.close()

    print(f"base ready: {project}/{base_branch} (001 applied: {applied or 'already at 001'})")
    return base_branch


def create_branch(w, project: str, base_branch: str, name: str) -> None:
    from databricks.sdk.service.postgres import Branch, BranchSpec
    from google.protobuf.duration_pb2 import Duration

    project = _project_id(project)
    ci_lib.assert_ci_branch(name)
    proj_res = _project_resource(project)
    source = migrate_lib.branch_resource(project, base_branch)
    if f"{proj_res}/branches/{name}" in [b.name for b in w.postgres.list_branches(parent=proj_res)]:
        print(f"branch {name} exists in {project}, reusing it")
        return
    w.postgres.create_branch(
        parent=proj_res,
        branch_id=name,
        branch=Branch(spec=BranchSpec(source_branch=source, ttl=Duration(seconds=ci_lib.CI_TTL_SECONDS))),
    ).wait()
    print(f"created {name} from {project}/{base_branch} (ttl {ci_lib.CI_TTL_SECONDS // 3600} h)")


def columns(w, project: str, branch: str) -> set:
    conn = lakebase_conn.connect(w, lakebase_conn.primary_endpoint(w, project, branch), dbname=CI_DATABASE)
    try:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute(COLUMN_SQL)
            return {(r[0], r[1]) for r in cur.fetchall()}
    finally:
        conn.close()


def migrate(w, project: str, branch: str) -> list:
    project = _project_id(project)
    ci_lib.assert_ci_branch(branch)
    conn = lakebase_conn.connect(w, lakebase_conn.primary_endpoint(w, project, branch), dbname=CI_DATABASE)
    try:
        return migrate_lib.apply_pending(conn, migrate_lib.list_migrations(ROOT / "migrations"))
    finally:
        conn.close()


def run_branch_tests(project: str, branch: str) -> tuple[bool, str]:
    env = dict(os.environ, ANDON_IT_BRANCH=branch, ANDON_IT_PROJECT=project, PGDATABASE=CI_DATABASE)
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/integration", "-k", "branch", "-q", "-p", "no:cacheprovider",
         "--basetemp=/tmp/andon-ci-pytest"],
        cwd=ROOT, env=env, capture_output=True, text=True,
    )
    return proc.returncode == 0, (proc.stdout + proc.stderr)


def post_comment(pr: int, body: str) -> None:
    """One comment per PR: update the existing one (found by the marker) or create it."""
    repo = os.environ["GITHUB_REPOSITORY"]
    listing = subprocess.run(["gh", "api", f"repos/{repo}/issues/{pr}/comments", "--paginate"],
                             capture_output=True, text=True, check=True).stdout
    existing = [c["id"] for c in json.loads(listing) if ci_lib.COMMENT_MARKER in c.get("body", "")]
    payload = json.dumps({"body": body})
    if existing:
        subprocess.run(["gh", "api", "-X", "PATCH", f"repos/{repo}/issues/comments/{existing[0]}", "--input", "-"],
                       input=payload, text=True, check=True, capture_output=True)
    else:
        subprocess.run(["gh", "api", "-X", "POST", f"repos/{repo}/issues/{pr}/comments", "--input", "-"],
                       input=payload, text=True, check=True, capture_output=True)


def cmd_ensure_base(project_override: Optional[str] = None) -> int:
    project = _project_id(project_override)
    w = _workspace()
    ensure_base_project(w, project)
    return 0


def cmd_run(pr: int, project_override: Optional[str] = None) -> int:
    project = _project_id(project_override)
    name = ci_lib.ci_branch_name(pr)
    w = _workspace()
    base_branch = _default_branch(w, project)
    create_branch(w, project, base_branch, name)
    applied = migrate(w, project, name)
    added = ci_lib.columns_added(columns(w, project, base_branch), columns(w, project, name))
    passed, output = run_branch_tests(project, name)
    post_comment(pr, ci_lib.comment_body(
        branch=name,
        migrations_applied=applied,
        columns_added_list=added,
        test_passed=passed,
        test_summary=output,
        project=project,
        base_branch=base_branch,
    ))
    print(f"dry run for PR {pr} in {project}: migrations {applied or 'none'}; columns added {added or 'none'}; tests {'passed' if passed else 'FAILED'}")
    return 0 if passed else 1


def cmd_delete(pr: int, project_override: Optional[str] = None) -> int:
    project = _project_id(project_override)
    name = ci_lib.assert_ci_branch(ci_lib.ci_branch_name(pr))
    w = _workspace()
    proj_res = _project_resource(project)
    full = f"{proj_res}/branches/{name}"
    if full not in [b.name for b in w.postgres.list_branches(parent=proj_res)]:
        print(f"{name} does not exist in {project}; nothing to delete")
        return 0
    w.postgres.delete_branch(name=full).wait()
    print(f"deleted {name} from {project}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["ensure-base", "run", "delete"])
    ap.add_argument("--pr", type=int, help="pull request number (required for run and delete)")
    ap.add_argument("--project", default=None, help="override ANDON_CI_PROJECT (default andon-live-ci; refuses andon-live)")
    args = ap.parse_args(argv)
    try:
        if args.command == "ensure-base":
            return cmd_ensure_base(args.project)
        if args.pr is None:
            ap.error(f"--pr is required for {args.command}")
        return cmd_run(args.pr, args.project) if args.command == "run" else cmd_delete(args.pr, args.project)
    except ValueError as e:
        print(f"STOP: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
