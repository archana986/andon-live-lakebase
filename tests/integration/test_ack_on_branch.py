"""Integration test for migration 002 (acknowledge before close) on a THROWAWAY branch.

Everything runs on ONE connection inside ONE transaction that is rolled back after
each test, so the branch keeps no test rows. The app's get_conn dependency is
overridden to hand out that connection, so the real endpoint SQL runs against the
real schema and constraints. Refuses production and dev.

    ANDON_IT_BRANCH=feat-ack python -m pytest tests/integration/test_ack_on_branch.py -q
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


@pytest.fixture(scope="module")
def conn():
    from databricks.sdk import WorkspaceClient
    from psycopg.rows import dict_row

    from andon_lakebase import lakebase_conn, migrate_lib

    assert BRANCH not in ("production", "dev"), "use a throwaway branch"
    migrate_lib.validate_target(BRANCH)
    w = WorkspaceClient(profile=os.environ.get("ANDON_IT_PROFILE"))
    endpoint = lakebase_conn.primary_endpoint(w, PROJECT, BRANCH)
    os.environ["LAKEBASE_ENDPOINT"] = endpoint.name
    c = lakebase_conn.connect(w, endpoint)
    c.row_factory = dict_row
    yield c
    c.rollback()
    c.close()


@pytest.fixture()
def client(conn):
    from fastapi.testclient import TestClient

    import app as andon_app

    def same_conn():
        yield conn

    andon_app.app.dependency_overrides[andon_app.get_conn] = same_conn
    c = TestClient(andon_app.app)  # no `with`: the lifespan pool is not opened
    try:
        yield c
    finally:
        andon_app.app.dependency_overrides.clear()
        conn.rollback()  # nothing a test did is kept


def _raise(client, who="it-ack"):
    r = client.post("/api/stops", json={"station_id": "ST-IT", "reason_code": "R-IT", "raised_by": who})
    assert r.status_code == 201
    return r.json()["stop_id"]


def _open(client, stop_id):
    return next((s for s in client.get("/api/stops").json() if s["stop_id"] == stop_id), None)


# ---- schema ----

def test_migration_002_is_applied_with_both_constraints(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM andon.schema_migrations WHERE version = '002_ack'")
        assert cur.fetchone() is not None
        cur.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'andon' AND table_name = 'line_stops' AND column_name LIKE 'acknowledged%%'"
        )
        cols = {r["column_name"]: r["data_type"] for r in cur.fetchall()}
        cur.execute(
            "SELECT conname, convalidated FROM pg_constraint WHERE conrelid = 'andon.line_stops'::regclass "
            "AND conname IN ('line_stops_close_requires_ack_chk', 'line_stops_ack_pair_chk')"
        )
        cons = {r["conname"]: r["convalidated"] for r in cur.fetchall()}
    assert cols == {"acknowledged_by": "text", "acknowledged_at": "timestamp with time zone"}
    assert cons == {"line_stops_close_requires_ack_chk": False, "line_stops_ack_pair_chk": True}


# ---- happy path ----

def test_raise_ack_close(client):
    stop_id = _raise(client)
    s = _open(client, stop_id)
    assert s["acknowledged_by"] is None and s["acknowledged_at"] is None  # API exposes the new columns

    acked = client.post(f"/api/stops/{stop_id}/ack", json={"acknowledged_by": "Supervisor"})
    assert acked.status_code == 200
    assert acked.json()["acknowledged_by"] == "Supervisor" and acked.json()["acknowledged_at"]
    s = _open(client, stop_id)
    assert s["acknowledged_by"] == "Supervisor" and s["acknowledged_at"]

    closed = client.post(f"/api/stops/{stop_id}/close")
    assert closed.status_code == 200 and closed.json()["status"] == "CLOSED"
    assert _open(client, stop_id) is None


# ---- edge cases ----

def test_ack_without_body_defaults_to_supervisor(client):
    stop_id = _raise(client)
    r = client.post(f"/api/stops/{stop_id}/ack")
    assert r.status_code == 200 and r.json()["acknowledged_by"] == "Supervisor"


def test_ack_twice_is_409_and_keeps_first_ack(client):
    stop_id = _raise(client)
    first = client.post(f"/api/stops/{stop_id}/ack", json={"acknowledged_by": "Ana"}).json()
    again = client.post(f"/api/stops/{stop_id}/ack", json={"acknowledged_by": "Bob"})
    assert again.status_code == 409
    s = _open(client, stop_id)
    assert s["acknowledged_by"] == "Ana" and s["acknowledged_at"] == first["acknowledged_at"]


def test_ack_closed_or_missing_stop_is_409(client):
    stop_id = _raise(client)
    client.post(f"/api/stops/{stop_id}/ack")
    client.post(f"/api/stops/{stop_id}/close")
    assert client.post(f"/api/stops/{stop_id}/ack").status_code == 409
    assert client.post("/api/stops/999999999/ack").status_code == 409


def test_quote_characters_in_ack_name_are_data(client):
    evil = "O'Brien\"; DROP TABLE andon.line_stops; --"
    stop_id = _raise(client)
    assert client.post(f"/api/stops/{stop_id}/ack", json={"acknowledged_by": evil}).json()["acknowledged_by"] == evil


# ---- failure paths ----

def test_close_before_ack_is_409_and_stop_stays_open(client):
    stop_id = _raise(client)
    r = client.post(f"/api/stops/{stop_id}/close")
    assert r.status_code == 409 and r.json()["detail"] == "Acknowledge the stop before closing it"
    assert _open(client, stop_id) is not None


def test_close_missing_or_closed_stop_is_still_404(client):
    assert client.post("/api/stops/999999999/close").status_code == 404
    stop_id = _raise(client)
    client.post(f"/api/stops/{stop_id}/ack")
    assert client.post(f"/api/stops/{stop_id}/close").status_code == 200
    assert client.post(f"/api/stops/{stop_id}/close").status_code == 404


def test_database_refuses_close_without_ack(client, conn):
    import psycopg

    stop_id = _raise(client)
    with pytest.raises(psycopg.errors.CheckViolation, match="line_stops_close_requires_ack_chk"):
        with conn.transaction():  # savepoint inside the test transaction
            conn.execute("UPDATE andon.line_stops SET status = 'CLOSED', closed_at = now() WHERE stop_id = %s", (stop_id,))


def test_database_refuses_half_an_ack(client, conn):
    import psycopg

    stop_id = _raise(client)
    with pytest.raises(psycopg.errors.CheckViolation, match="line_stops_ack_pair_chk"):
        with conn.transaction():
            conn.execute("UPDATE andon.line_stops SET acknowledged_by = 'x' WHERE stop_id = %s", (stop_id,))


def test_old_closed_rows_are_untouched(conn):
    # NOT VALID: historical closed stops without an ack are still there, unchanged.
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM andon.line_stops WHERE status = 'CLOSED' AND acknowledged_at IS NULL")
        assert cur.fetchone()["n"] > 0
    conn.rollback()
