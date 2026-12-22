"""Integration test for migration 002 (acknowledge before close) on a THROWAWAY Lakebase branch.

Skipped unless ANDON_IT_BRANCH names a branch (for example feat-ack). Refuses production and dev.
Everything runs on ONE connection inside one transaction that is rolled back at the end, so the
branch is left exactly as it was. The teardown proves that with a second, fresh connection.

    ANDON_IT_BRANCH=feat-ack python -m pytest tests/integration/test_ack_on_branch.py -q \
        -p no:cacheprovider --basetemp=/tmp/andon-pytest
"""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "app"))

BRANCH = os.environ.get("ANDON_IT_BRANCH")
pytestmark = pytest.mark.skipif(not BRANCH, reason="set ANDON_IT_BRANCH to a throwaway branch")
PROJECT = os.environ.get("ANDON_IT_PROJECT", "andon-live")
MARK = "it-ack-test"  # raised_by for every row this test writes


@pytest.fixture(scope="module")
def env():
    import psycopg
    from databricks.sdk import WorkspaceClient
    from fastapi.testclient import TestClient
    from psycopg.rows import dict_row

    from andon_lakebase import lakebase_conn, migrate_lib

    assert BRANCH not in ("production", "dev"), "use a throwaway branch"
    migrate_lib.validate_target(BRANCH)
    w = WorkspaceClient(profile=os.environ.get("ANDON_IT_PROFILE"))
    endpoint = lakebase_conn.primary_endpoint(w, PROJECT, BRANCH)
    print("test target:", endpoint.name)
    os.environ["LAKEBASE_ENDPOINT"] = endpoint.name

    conn = lakebase_conn.connect(w, endpoint)  # autocommit=False: one open transaction
    conn.row_factory = dict_row
    import app as andon_app

    def _one_conn():
        yield conn

    andon_app.app.dependency_overrides[andon_app.get_conn] = _one_conn
    client = TestClient(andon_app.app)  # not a context manager: the lifespan pool is never opened
    try:
        yield client, conn, psycopg
    finally:
        andon_app.app.dependency_overrides.clear()
        conn.rollback()
        conn.close()
        check = lakebase_conn.connect(w, endpoint)
        try:
            with check.cursor() as cur:
                cur.execute("SELECT count(*) FROM andon.line_stops WHERE raised_by = %s", (MARK,))
                left = cur.fetchone()[0]
            check.rollback()
        finally:
            check.close()
        assert left == 0, f"rollback left {left} test rows behind"


def _raise(client):
    res = client.post("/api/stops", json={"station_id": "ST-IT", "reason_code": "R-IT", "raised_by": MARK})
    assert res.status_code == 201
    return res.json()["stop_id"]


def _open(client, stop_id):
    return next((s for s in client.get("/api/stops").json() if s["stop_id"] == stop_id), None)


# ---- schema -------------------------------------------------------------

def test_columns_and_constraints_exist(env):
    _, conn, _ = env
    with conn.cursor() as cur:
        cur.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'andon' AND table_name = 'line_stops' AND column_name LIKE 'acknowledged%%'"
        )
        cols = {r["column_name"]: r["data_type"] for r in cur.fetchall()}
        cur.execute(
            "SELECT conname, convalidated FROM pg_constraint "
            "WHERE conrelid = 'andon.line_stops'::regclass AND conname LIKE 'line_stops_%%_chk'"
        )
        cons = {r["conname"]: r["convalidated"] for r in cur.fetchall()}
    assert cols == {"acknowledged_by": "text", "acknowledged_at": "timestamp with time zone"}
    # Old closed rows were never acknowledged: the close rule is NOT VALID, the pair rule is plain.
    assert cons == {"line_stops_close_requires_ack_chk": False, "line_stops_ack_pair_chk": True}


# ---- happy path ---------------------------------------------------------

def test_raise_ack_then_close(env):
    client, _, _ = env
    stop_id = _raise(client)
    card = _open(client, stop_id)
    assert card["acknowledged_by"] is None and card["acknowledged_at"] is None

    acked = client.post(f"/api/stops/{stop_id}/ack", json={"acknowledged_by": "Supervisor"})
    assert acked.status_code == 200 and acked.json()["acknowledged_by"] == "Supervisor"
    card = _open(client, stop_id)
    assert card["acknowledged_by"] == "Supervisor" and card["acknowledged_at"] is not None

    closed = client.post(f"/api/stops/{stop_id}/close")
    assert closed.status_code == 200 and closed.json()["status"] == "CLOSED"
    assert _open(client, stop_id) is None


# ---- edge cases ---------------------------------------------------------

def test_acking_twice_is_a_409_and_keeps_the_first_ack(env):
    client, _, _ = env
    stop_id = _raise(client)
    first = client.post(f"/api/stops/{stop_id}/ack", json={"acknowledged_by": "First"}).json()
    again = client.post(f"/api/stops/{stop_id}/ack", json={"acknowledged_by": "Second"})
    assert again.status_code == 409
    card = _open(client, stop_id)
    assert card["acknowledged_by"] == "First"
    assert card["acknowledged_at"].startswith(first["acknowledged_at"][:19])


def test_closed_or_missing_stops(env):
    client, _, _ = env
    stop_id = _raise(client)
    client.post(f"/api/stops/{stop_id}/ack", json={})
    assert client.post(f"/api/stops/{stop_id}/close").status_code == 200
    assert client.post(f"/api/stops/{stop_id}/ack", json={}).status_code == 409  # closed: cannot ack
    assert client.post(f"/api/stops/{stop_id}/close").status_code == 404  # not open any more
    assert client.post("/api/stops/999999999/close").status_code == 404
    assert client.post("/api/stops/999999999/ack", json={}).status_code == 409


def test_ack_rejects_an_empty_name(env):
    client, _, _ = env
    stop_id = _raise(client)
    assert client.post(f"/api/stops/{stop_id}/ack", json={"acknowledged_by": ""}).status_code == 422
    assert _open(client, stop_id)["acknowledged_at"] is None


# ---- failure path -------------------------------------------------------

def test_close_before_ack_is_a_409_and_the_stop_stays_open(env):
    client, _, _ = env
    stop_id = _raise(client)
    res = client.post(f"/api/stops/{stop_id}/close")
    assert res.status_code == 409 and "Acknowledge" in res.json()["detail"]
    assert _open(client, stop_id) is not None


def test_database_refuses_close_without_ack_even_bypassing_the_api(env):
    client, conn, psycopg = env
    stop_id = _raise(client)
    with pytest.raises(psycopg.errors.CheckViolation, match="line_stops_close_requires_ack_chk"):
        with conn.transaction():  # savepoint: the outer test transaction survives
            with conn.cursor() as cur:
                cur.execute("UPDATE andon.line_stops SET status = 'CLOSED', closed_at = now() WHERE stop_id = %s", (stop_id,))
    assert _open(client, stop_id) is not None


def test_database_refuses_half_an_ack(env):
    client, conn, psycopg = env
    stop_id = _raise(client)
    with pytest.raises(psycopg.errors.CheckViolation, match="line_stops_ack_pair_chk"):
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("UPDATE andon.line_stops SET acknowledged_by = 'x' WHERE stop_id = %s", (stop_id,))
