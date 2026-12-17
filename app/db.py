"""Database access for Andon Live: one connection pool, a fresh OAuth token per connection.

No passwords anywhere. Databricks injects PGHOST, PGDATABASE, PGPORT, PGSSLMODE
and PGUSER for the bound postgres resource, and LAKEBASE_ENDPOINT (valueFrom:
postgres) names the compute. The branch is derived from that name, never
hard-coded. Tokens last one hour, so every new connection asks for a new one.
"""
import os

import psycopg
from databricks.sdk import WorkspaceClient
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

_workspace = None


def workspace() -> WorkspaceClient:
    global _workspace
    if _workspace is None:
        _workspace = WorkspaceClient()  # inside the app this is the app service principal
    return _workspace


def endpoint_name() -> str:
    name = os.environ.get("LAKEBASE_ENDPOINT", "")
    if not name:
        raise RuntimeError("LAKEBASE_ENDPOINT is not set (app.yaml: valueFrom: postgres)")
    return name


def branch_resource(endpoint: str) -> str:
    """projects/<p>/branches/<b>/endpoints/<e>  ->  projects/<p>/branches/<b>"""
    return endpoint.split("/endpoints/")[0]


def branch_id(endpoint: str) -> str:
    return branch_resource(endpoint).rsplit("/", 1)[-1]


class OAuthConnection(psycopg.Connection):
    """Asks for a fresh database token every time a connection is opened."""

    @classmethod
    def connect(cls, conninfo="", **kwargs):
        kwargs["password"] = workspace().postgres.generate_database_credential(endpoint=endpoint_name()).token
        return super().connect(conninfo, **kwargs)


def connection_settings() -> dict:
    endpoint = endpoint_name()
    host = os.environ.get("PGHOST")
    if not host:  # local runs: look the host up from the endpoint
        host = workspace().postgres.get_endpoint(name=endpoint).status.hosts.host
    user = os.environ.get("PGUSER") or workspace().current_user.me().user_name
    return dict(
        host=host,
        port=int(os.environ.get("PGPORT", "5432")),
        dbname=os.environ.get("PGDATABASE", "andon"),
        user=user,
        sslmode=os.environ.get("PGSSLMODE", "require"),
        row_factory=dict_row,
    )


def make_pool() -> ConnectionPool:
    return ConnectionPool(
        conninfo="",
        kwargs=connection_settings(),
        connection_class=OAuthConnection,
        min_size=1,
        max_size=5,
        max_lifetime=1800,
        # The Lakebase compute suspends when idle, which kills pooled connections.
        # Test each connection on checkout and replace a dead one.
        check=ConnectionPool.check_connection,
        open=False,
    )


def parent_of(branch_resource: str):
    """The branch this one was created from, as a resource name, or None. Read with the app's own identity."""
    branch = workspace().postgres.get_branch(name=branch_resource)
    status = getattr(branch, "status", None)
    return getattr(status, "source_branch", None) or None


def connect_branch(branch_resource: str):
    """A connection to the primary compute of another branch, with a fresh token. Used only for the read-only diff.

    Reading pg_catalog needs only CONNECT on the database (no table or schema grants on `andon`), so the dev
    app can compare against `production` while keeping zero grants on production tables. If a role cannot
    connect to the parent at all, the caller shows `diff_error` instead of failing.
    """
    endpoints = list(workspace().postgres.list_endpoints(parent=branch_resource))
    primary = next((ep for ep in endpoints if ep.name.endswith("/primary")), None)
    if primary is None:
        raise RuntimeError(f"no primary endpoint on {branch_resource}")
    token = workspace().postgres.generate_database_credential(endpoint=primary.name).token
    user = os.environ.get("PGUSER") or workspace().current_user.me().user_name
    return psycopg.connect(
        host=primary.status.hosts.host,
        port=5432,
        dbname=os.environ.get("PGDATABASE", "andon"),
        user=user,
        password=token,
        sslmode="require",
        row_factory=dict_row,
        connect_timeout=10,
    )
