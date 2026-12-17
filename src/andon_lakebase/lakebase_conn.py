"""Connect to a Lakebase branch with a short-lived OAuth token (no passwords).

Same pattern as the app (see app/): a psycopg Connection subclass that asks the
SDK for a fresh credential every time it connects. Tokens last one hour.
"""
from __future__ import annotations

from .migrate_lib import assert_endpoint_on_branch, branch_resource


def primary_endpoint(w, project_id: str, branch: str):
    """Return the primary compute of the named branch, after checking it belongs to that branch."""
    parent = branch_resource(project_id, branch)
    for ep in w.postgres.list_endpoints(parent=parent):
        if ep.name.endswith("/primary"):
            assert_endpoint_on_branch(ep.name, project_id, branch)
            return ep
    raise RuntimeError(f"No primary endpoint found on {parent}")


def current_identity(w) -> str:
    """The Postgres role name for whoever runs this: the user's email, or a service principal's client id."""
    return w.current_user.me().user_name


def connect(w, endpoint, dbname: str = "andon", user: str | None = None):
    import psycopg

    endpoint_name = endpoint.name

    class OAuthConnection(psycopg.Connection):
        @classmethod
        def connect(cls, conninfo="", **kwargs):
            credential = w.postgres.generate_database_credential(endpoint=endpoint_name)
            kwargs["password"] = credential.token
            return super().connect(conninfo, **kwargs)

    return OAuthConnection.connect(
        host=endpoint.status.hosts.host,
        port=5432,
        dbname=dbname,
        user=user or current_identity(w),
        sslmode="require",
        autocommit=False,
    )
