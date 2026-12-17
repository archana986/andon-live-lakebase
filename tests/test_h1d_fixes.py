"""H1d fixes: ensure_postgres_role_and_db against SDK >=0.170.0 live behavior.

Fakes only: no network, no live workspace.
"""
import importlib.util
import sys
from pathlib import Path

from databricks.sdk.service.postgres import (
    Database,
    DatabaseDatabaseSpec,
    DatabaseDatabaseStatus,
    Role,
    RoleAttributes,
    RoleAuthMethod,
    RoleIdentityType,
    RoleMembershipRole,
    RoleRoleSpec,
    RoleRoleStatus,
)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _load_pr_dry_run():
    spec = importlib.util.spec_from_file_location("pr_dry_run", ROOT / "scripts" / "ci" / "pr_dry_run.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["pr_dry_run"] = mod
    spec.loader.exec_module(mod)
    return mod


class _DoneOp:
    def __init__(self, result):
        self._result = result

    def wait(self):
        return self._result


class _FakePostgres:
    def __init__(self, roles, databases):
        self._roles = list(roles)
        self._databases = list(databases)
        self.created_roles = []
        self.created_databases = []

    def list_roles(self, parent):
        return list(self._roles)

    def create_role(self, parent, role, *, role_id=None, replace_existing=None):
        self.created_roles.append((parent, role_id, role))
        created = Role(
            name=f"{parent}/roles/{role_id}",
            role_id=role_id,
            spec=role.spec,
            status=RoleRoleStatus(
                postgres_role=role.spec.postgres_role,
                identity_type=role.spec.identity_type,
                auth_method=role.spec.auth_method,
                role_id=role_id,
            ),
        )
        self._roles.append(created)
        return _DoneOp(created)

    def list_databases(self, parent):
        return list(self._databases)

    def create_database(self, parent, database, *, database_id=None, replace_existing=None):
        self.created_databases.append((parent, database_id, database))
        created = Database(
            name=f"{parent}/databases/{database_id}",
            database_id=database_id,
            spec=database.spec,
            status=DatabaseDatabaseStatus(
                database_id=database_id,
                postgres_database=database.spec.postgres_database,
                role=database.spec.role,
            ),
        )
        self._databases.append(created)
        return _DoneOp(created)


def _fake_workspace(identity: str, pg: _FakePostgres):
    me = type("Me", (), {"user_name": identity})()
    current_user = type("CU", (), {"me": lambda self: me})()
    return type("W", (), {"current_user": current_user, "postgres": pg})()


def test_ensure_postgres_role_and_db_reuses_auto_sp_role_and_creates_andon_db():
    pr = _load_pr_dry_run()
    app_id = "00000000-0000-0000-0000-0000000000c1"
    branch_res = "projects/andon-live-ci/branches/production"
    sp_role_name = f"{branch_res}/roles/sp-{app_id}"

    existing_role = Role(
        name=sp_role_name,
        role_id=f"sp-{app_id}",
        status=RoleRoleStatus(
            postgres_role=app_id,
            identity_type=RoleIdentityType.SERVICE_PRINCIPAL,
            auth_method=RoleAuthMethod.LAKEBASE_OAUTH_V1,
            role_id=f"sp-{app_id}",
        ),
    )
    default_db = Database(
        name=f"{branch_res}/databases/databricks-postgres",
        database_id="databricks-postgres",
        status=DatabaseDatabaseStatus(
            database_id="databricks-postgres",
            postgres_database="databricks_postgres",
            role=sp_role_name,
        ),
    )
    pg = _FakePostgres(roles=[existing_role], databases=[default_db])
    w = _fake_workspace(app_id, pg)

    role_res = pr.ensure_postgres_role_and_db(w, "andon-live-ci", "production")

    assert role_res == sp_role_name
    assert pg.created_roles == []
    assert len(pg.created_databases) == 1
    parent, db_id, db_obj = pg.created_databases[0]
    assert parent == branch_res
    assert db_id == "andon"
    assert isinstance(db_obj, Database)
    assert isinstance(db_obj.spec, DatabaseDatabaseSpec)
    assert db_obj.spec.postgres_database == "andon"
    assert db_obj.spec.role == sp_role_name


def test_ensure_postgres_role_and_db_falls_back_to_spec_and_skips_existing_db():
    pr = _load_pr_dry_run()
    app_id = "00000000-0000-0000-0000-0000000000c2"
    branch_res = "projects/andon-live-ci/branches/production"
    sp_role_name = f"{branch_res}/roles/sp-{app_id}"

    role_spec_only = Role(
        name=sp_role_name,
        spec=RoleRoleSpec(postgres_role=app_id),
        status=None,
    )
    andon_db = Database(
        name=f"{branch_res}/databases/andon",
        status=DatabaseDatabaseStatus(postgres_database="andon", role=sp_role_name),
    )
    pg = _FakePostgres(roles=[role_spec_only], databases=[andon_db])
    w = _fake_workspace(app_id, pg)

    role_res = pr.ensure_postgres_role_and_db(w, "andon-live-ci", "production")

    assert role_res == sp_role_name
    assert pg.created_roles == []
    assert pg.created_databases == []


def test_ensure_postgres_role_and_db_creates_role_when_none_matches():
    pr = _load_pr_dry_run()
    app_id = "00000000-0000-0000-0000-0000000000c3"
    branch_res = "projects/andon-live-ci/branches/production"

    other_role = Role(
        name=f"{branch_res}/roles/someone-else",
        status=RoleRoleStatus(postgres_role="other@example.com"),
    )
    pg = _FakePostgres(roles=[other_role], databases=[])
    w = _fake_workspace(app_id, pg)

    role_res = pr.ensure_postgres_role_and_db(w, "andon-live-ci", "production")

    assert role_res == f"{branch_res}/roles/ci-owner"
    assert len(pg.created_roles) == 1
    parent, role_id, role_obj = pg.created_roles[0]
    assert parent == branch_res
    assert role_id == "ci-owner"
    assert isinstance(role_obj, Role)
    assert isinstance(role_obj.spec, RoleRoleSpec)
    assert role_obj.spec.postgres_role == app_id
    assert role_obj.spec.identity_type == RoleIdentityType.SERVICE_PRINCIPAL
    assert role_obj.spec.auth_method == RoleAuthMethod.LAKEBASE_OAUTH_V1
    assert len(pg.created_databases) == 1
    assert pg.created_databases[0][2].spec.role == role_res


def test_sdk_postgres_types_and_version_pins():
    # Confirm real SDK >=0.170.0 types exist and pins are updated.
    assert RoleAttributes is not None
    assert RoleMembershipRole.DATABRICKS_SUPERUSER is not None

    req_dev = (ROOT / "requirements-dev.txt").read_text()
    assert "databricks-sdk>=0.170.0" in req_dev
    assert "databricks-sdk>=0.81.0" not in req_dev

    wf = (ROOT / ".github" / "workflows" / "pr-dry-run.yml").read_text()
    assert wf.count("databricks-sdk>=0.170.0") == 2
    assert "databricks-sdk>=0.81.0" not in wf


def test_setup_doc_states_ci_visibility_caveat():
    setup = (ROOT / "docs" / "SETUP.md").read_text()
    assert "get_project(\"projects/andon-live\")" in setup
    assert (
        "it can see the project's metadata and table definitions, like every workspace user, "
        "but can't connect or change anything"
    ) in setup
