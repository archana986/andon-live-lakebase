"""Integration test for 002_ack: acknowledge a stop before closing it.

Runs the real app routes against a FEATURE Lakebase branch that already has
002_ack applied. Every test runs inside one transaction that is rolled back,
so the branch is left exactly as it was. Refuses production and dev.

    ANDON_IT_BRANCH=feat-ack python -m pytest tests/integration/test_ack_on_branch.py \
        -p no:cacheprovider --basetemp=/tmp/andon-pytest -q
"""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "app"))

BRANCH = os.environ.get("ANDON_IT_BRANCH")
pytestmark = pytest.mark.skipif(not BRANCH, reason="set ANDON_IT_BRANCH to a feature branch")
PROJECT = os.environ.get("ANDON_IT_PROJECT", "andon-live")


@pytest.fixture(scope="module")
def real_conn():
    from databricks.sdk import WorkspaceClient
    from psycopg.rows import dict_row

    from andon_lakebase import lakebase_conn, migrate_lib

    assert BRANCH not in ("production", "dev"), "run on a feature branch only"
    migrate_lib.validate_target(BRANCH)
    w = WorkspaceClient(profile=os.environ.get("ANDON_IT_PROFILE"))
    ep = lakebase_conn.primary_endpoint(w, PROJECT, BRANCH)
    assert f"/branches/{BRANCH}/" in ep.name, ep.name
    print("test target:", ep.name)
    c = lakebase_conn.connect(w, ep)
    c.row_factory = dict_row  # the app reads rows by column name
    yield c
    c.rollback()
    c.close()


@pytest.fixture
def conn(real_conn):
    """One transaction per test, always rolled back."""
    real_conn.rollback()
    assert not real_conn.autocommit
    real_conn.execute("SET ROLE app_schema_owner")  # undone by the rollback below
    yield real_conn
    real_conn.rollback()


@pytest.fixture
def client(conn, monkeypatch):
    from fastapi.testclient import TestClient

    import app as andon_app

    andon_app.app.dependency_overrides[andon_app.get_conn] = lambda: conn  # no pool, no commit
    yield TestClient(andon_app.app)  # no lifespan: the pool is never opened
    andon_app.app.dependency_overrides.clear()


def _raise(client):
    res = client.post("/api/stops", json={"station_id": "IT-ACK", "reason_code": "IT-ACK", "raised_by": "it-test"})
    assert res.status_code == 201, res.text
    return res.json()["stop_id"]


def _one(conn, sql, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


# ---- schema -----------------------------------------------------------------

def test_002_is_applied_with_the_right_constraints(conn):
    assert _one(conn, "SELECT count(*) AS n FROM andon.schema_migrations WHERE version = '002_ack'")["n"] == 1
    with conn.cursor() as cur:
        cur.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'andon' AND table_name = 'line_stops' AND column_name LIKE 'acknowledged%'"
        )
        cols = {r["column_name"]: r["data_type"] for r in cur.fetchall()}
        cur.execute(
            "SELECT conname, convalidated FROM pg_constraint "
            "WHERE conrelid = 'andon.line_stops'::regclass AND contype = 'c'"
        )
        cons = {r["conname"]: r["convalidated"] for r in cur.fetchall()}
    assert cols == {"acknowledged_by": "text", "acknowledged_at": "timestamp with time zone"}
    assert cons["line_stops_close_requires_ack_chk"] is False  # NOT VALID: old closed rows are skipped
    assert cons["line_stops_ack_pair_chk"] is True


# ---- happy path -------------------------------------------------------------

def test_acknowledge_then_close(client):
    stop_id = _raise(client)
    card = next(s for s in client.get("/api/stops").json() if s["stop_id"] == stop_id)
    assert card["acknowledged_at"] is None and card["acknowledged_by"] is None  # the board gets the columns

    acked = client.post(f"/api/stops/{stop_id}/ack", json={"acknowledged_by": "Supervisor 1"})
    assert acked.status_code == 200, acked.text
    assert acked.json()["acknowledged_by"] == "Supervisor 1" and acked.json()["acknowledged_at"]

    card = next(s for s in client.get("/api/stops").json() if s["stop_id"] == stop_id)
    assert card["acknowledged_by"] == "Supervisor 1" and card["acknowledged_at"]

    closed = client.post(f"/api/stops/{stop_id}/close")
    assert closed.status_code == 200 and closed.json()["status"] == "CLOSED"
    assert stop_id not in [s["stop_id"] for s in client.get("/api/stops").json()]


# ---- edge cases -------------------------------------------------------------

def test_ack_without_a_body_defaults_to_supervisor(client):
    stop_id = _raise(client)
    res = client.post(f"/api/stops/{stop_id}/ack")
    assert res.status_code == 200 and res.json()["acknowledged_by"] == "Supervisor"


def test_acknowledging_twice_is_a_409_and_keeps_the_first_ack(client, conn):
    stop_id = _raise(client)
    assert client.post(f"/api/stops/{stop_id}/ack", json={"acknowledged_by": "First"}).status_code == 200
    second = client.post(f"/api/stops/{stop_id}/ack", json={"acknowledged_by": "Second"})
    assert second.status_code == 409
    row = _one(conn, "SELECT acknowledged_by, acknowledged_at FROM andon.line_stops WHERE stop_id = %s", (stop_id,))
    assert row["acknowledged_by"] == "First" and row["acknowledged_at"] is not None


def test_closing_twice_is_a_404(client):
    stop_id = _raise(client)
    client.post(f"/api/stops/{stop_id}/ack")
    assert client.post(f"/api/stops/{stop_id}/close").status_code == 200
    assert client.post(f"/api/stops/{stop_id}/close").status_code == 404
    assert client.post(f"/api/stops/{stop_id}/ack").status_code == 409  # a closed stop cannot be acknowledged


def test_old_closed_rows_are_untouched(conn):
    # rows closed before 002 have no ack; NOT VALID keeps them as they are
    assert _one(conn, "SELECT count(*) AS n FROM andon.line_stops WHERE status = 'CLOSED' AND acknowledged_at IS NULL")["n"] > 0


# ---- failure paths ----------------------------------------------------------

def test_close_before_ack_is_a_409_and_the_stop_stays_open(client, conn):
    stop_id = _raise(client)
    res = client.post(f"/api/stops/{stop_id}/close")
    assert res.status_code == 409
    assert res.json()["detail"] == "Acknowledge the stop before closing it"
    assert _one(conn, "SELECT status FROM andon.line_stops WHERE stop_id = %s", (stop_id,))["status"] == "OPEN"


def test_unknown_stop_is_404_on_close_and_409_on_ack(client):
    assert client.post("/api/stops/999999999/close").status_code == 404
    assert client.post("/api/stops/999999999/ack").status_code == 409


def test_database_rejects_closing_an_unacknowledged_stop(client, conn):
    import psycopg

    stop_id = _raise(client)
    conn.execute("SAVEPOINT s")
    with pytest.raises(psycopg.errors.CheckViolation, match="line_stops_close_requires_ack_chk"):
        conn.execute("UPDATE andon.line_stops SET status = 'CLOSED', closed_at = now() WHERE stop_id = %s", (stop_id,))
    conn.execute("ROLLBACK TO SAVEPOINT s")


def test_database_rejects_half_an_ack(client, conn):
    import psycopg

    stop_id = _raise(client)
    conn.execute("SAVEPOINT s")
    with pytest.raises(psycopg.errors.CheckViolation, match="line_stops_ack_pair_chk"):
        conn.execute("UPDATE andon.line_stops SET acknowledged_by = 'x' WHERE stop_id = %s", (stop_id,))
    conn.execute("ROLLBACK TO SAVEPOINT s")


def test_ack_rejects_an_empty_name(client):
    stop_id = _raise(client)
    assert client.post(f"/api/stops/{stop_id}/ack", json={"acknowledged_by": ""}).status_code == 422
