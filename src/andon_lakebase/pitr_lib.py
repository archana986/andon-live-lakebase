"""Point-in-time recovery helpers: the bad update, the recovery branch and the app repoint.

Everything here refuses production. Guards run before any connection is used.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from .migrate_lib import DEV_APP, PROD_BRANCH, TargetError, branch_resource

PROJECT_ID = "andon-live"
DEV_BRANCH = "dev"
RECOVER_PREFIX = "recover-"
_RECOVER_RE = re.compile(r"^recover-\d{4}$")
BAD_STATION = "GA-04"  # Roll Test, which has no open stops, so every stop visibly lands on one odd station


def recover_branch_id(now: datetime) -> str:
    """recover-<hhmm> in UTC, for example recover-2215."""
    return f"{RECOVER_PREFIX}{now.astimezone(timezone.utc):%H%M}"


def assert_recover_branch(branch: str) -> str:
    if not _RECOVER_RE.match(branch or ""):
        raise TargetError(f"Not a recovery branch name: {branch!r} (expected recover-HHMM)")
    return branch


def assert_bad_update_target(branch: str, app_name: str = DEV_APP) -> str:
    """The bad update runs on the branch the DEV app serves. Never production."""
    if branch == PROD_BRANCH:
        raise TargetError("Refusing to run the bad update against production")
    if app_name != DEV_APP:
        raise TargetError(f"The bad update only targets the dev app, not {app_name!r}")
    if branch != DEV_BRANCH and not _RECOVER_RE.match(branch or ""):
        raise TargetError(f"Unexpected branch for the bad update: {branch!r}")
    return branch


def restore_point(now: datetime, bad_update_at: Optional[datetime], minutes_ago: float = 1.0) -> datetime:
    """The time to recover to: one minute ago, or 5 seconds before the bad update if that is earlier."""
    if minutes_ago <= 0:
        raise ValueError("minutes_ago must be positive")
    point = now - timedelta(minutes=minutes_ago)
    if bad_update_at is not None:
        point = min(point, bad_update_at - timedelta(seconds=5))
    return point


def bad_update(conn, station_id: str = BAD_STATION, log: Callable = print) -> int:
    """Move every OPEN stop to one station. Returns the number of rows changed."""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE andon.line_stops SET station_id = %s WHERE status = 'OPEN' AND station_id <> %s",
            (station_id, station_id),
        )
        n = cur.rowcount
    conn.commit()
    log(f"bad update: {n} open stops moved to {station_id}")
    return n


def restore_stations(target_conn, source_conn, log: Callable = print) -> int:
    """Copy station_id for the OPEN stops back from a recovery branch. Reset helper, never for production."""
    with source_conn.cursor() as cur:
        cur.execute("SELECT stop_id, station_id FROM andon.line_stops WHERE status = 'OPEN'")
        good = {r[0]: r[1] for r in cur.fetchall()}
    changed = 0
    with target_conn.cursor() as cur:
        for stop_id, station_id in good.items():
            cur.execute(
                "UPDATE andon.line_stops SET station_id = %s WHERE stop_id = %s AND station_id <> %s",
                (station_id, stop_id, station_id),
            )
            changed += cur.rowcount
    target_conn.commit()
    log(f"restored station_id on {changed} stops")
    return changed


def create_recover_branch(w, branch_id: str, at: datetime, ttl_hours: int = 24, source: str = DEV_BRANCH):
    """Create a CHILD branch of dev at a past point in time. Not UI Backup and Restore (that makes root branches)."""
    from databricks.sdk.service.postgres import Branch, BranchSpec
    from google.protobuf.duration_pb2 import Duration
    from google.protobuf.timestamp_pb2 import Timestamp

    assert_recover_branch(branch_id)
    if source == PROD_BRANCH:
        raise TargetError("Recover from dev or a recovery branch, never branch off production here")
    ts = Timestamp()
    ts.FromDatetime(at.astimezone(timezone.utc).replace(tzinfo=None))
    parent = f"projects/{PROJECT_ID}"
    return w.postgres.create_branch(
        parent=parent,
        branch_id=branch_id,
        branch=Branch(
            spec=BranchSpec(
                source_branch=branch_resource(PROJECT_ID, source),
                source_branch_time=ts,
                ttl=Duration(seconds=ttl_hours * 3600),
            )
        ),
    ).wait()


def bound_branch(w, app_name: str = DEV_APP) -> str:
    """The branch id the app's postgres resource points at."""
    app = w.apps.get(app_name)
    for r in app.resources or []:
        if r.postgres is not None:
            return r.postgres.branch.rsplit("/", 1)[-1]
    raise TargetError(f"{app_name} has no postgres resource")


def repoint_app(w, branch_id: str, app_name: str = DEV_APP, database: str = "andon") -> None:
    """Point the DEV app's postgres resource at another branch. Keeps the other resource settings."""
    from databricks.sdk.service.apps import App, AppResource, AppResourcePostgres, AppResourcePostgresPostgresPermission

    if app_name != DEV_APP:
        raise TargetError(f"Only {DEV_APP} can be repointed, not {app_name!r}")
    if branch_id == PROD_BRANCH:
        raise TargetError("Refusing to point the dev app at production")
    branch = branch_resource(PROJECT_ID, branch_id)
    app = w.apps.get(app_name)
    kept = [r for r in (app.resources or []) if r.postgres is None]
    kept.append(
        AppResource(
            name="postgres",
            postgres=AppResourcePostgres(
                branch=branch,
                database=f"{branch}/databases/{database}",
                permission=AppResourcePostgresPostgresPermission.CAN_CONNECT_AND_CREATE,
            ),
        )
    )
    # Send only the resources: the update API rejects a whole App object (compute size is not updatable here).
    w.apps.update(name=app_name, app=App(name=app_name, resources=kept))


def regrant_dev_app(w, branch_id: str, log: Callable = print, tries: int = 10, wait: float = 6.0) -> None:
    """Give the dev app's role on a branch its table and synced-table rights (as the signed-in person).

    Moving the dev app to another branch and back recreates its role on the branch it returns to,
    with only CONNECT and CREATE. Call this after any repoint. Never on production.
    """
    import time

    from . import lakebase_conn, migrate_lib

    if branch_id == PROD_BRANCH:
        raise TargetError("regrant_dev_app never touches production")
    role = w.apps.get(DEV_APP).service_principal_client_id
    conn = lakebase_conn.connect(w, lakebase_conn.primary_endpoint(w, PROJECT_ID, branch_id))
    try:
        for _ in range(tries):
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
                found = cur.fetchone() is not None
            conn.rollback()
            if found:
                break
            log("waiting for the app role to appear ...")
            time.sleep(wait)
        else:
            raise TargetError(f"The dev app role never appeared on {branch_id}")
        migrate_lib.grant_app_roles(conn, [role], log=log)
        migrate_lib.grant_synced_reads(conn, [role], log=log)
    finally:
        conn.close()


def redeploy_app(w, app_name: str = DEV_APP, log: Callable = print) -> None:
    """Restart the app process on its current source so it re-reads its bound branch (about 15 seconds).

    Stopping and starting the app instead takes minutes and asks for the sign-in consent again.
    """
    from databricks.sdk.service.apps import AppDeployment

    if app_name != DEV_APP:
        raise TargetError(f"Only {DEV_APP} is redeployed here, not {app_name!r}")
    app = w.apps.get(app_name)
    path = app.default_source_code_path
    if not path:
        raise TargetError(f"{app_name} has no default source code path to redeploy")
    log(f"redeploying {app_name} from {path}")
    w.apps.deploy(app_name=app_name, app_deployment=AppDeployment(source_code_path=path)).result()


def return_to_dev(w, log: Callable = print) -> list:
    """Reset helper: move the dev app back to `dev`, re-grant its role, put the stations back, delete recover-*.

    Never resets or deletes `dev`. Deletes only branches named exactly recover-HHMM.
    Returns the recovery branches that were deleted.
    """
    from . import lakebase_conn

    bound = bound_branch(w)
    recovers = sorted(
        b.name.rsplit("/", 1)[-1]
        for b in w.postgres.list_branches(parent=f"projects/{PROJECT_ID}")
        if _RECOVER_RE.match(b.name.rsplit("/", 1)[-1])
    )
    if bound != DEV_BRANCH:
        assert_recover_branch(bound)
        repoint_app(w, DEV_BRANCH)
        redeploy_app(w, log=log)
        regrant_dev_app(w, DEV_BRANCH, log=log)
        # the recovery branch the app served has the good station values
        src = lakebase_conn.connect(w, lakebase_conn.primary_endpoint(w, PROJECT_ID, bound))
        dst = lakebase_conn.connect(w, lakebase_conn.primary_endpoint(w, PROJECT_ID, DEV_BRANCH))
        try:
            restore_stations(dst, src, log=log)
        finally:
            src.close()
            dst.close()
    else:
        log("dev app already serves dev")
    for name in recovers:
        assert_recover_branch(name)
        log(f"deleting {name}")
        w.postgres.delete_branch(name=branch_resource(PROJECT_ID, name)).wait()
    return recovers
