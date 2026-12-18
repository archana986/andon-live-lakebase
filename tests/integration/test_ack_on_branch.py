"""Integration test for migration 002_ack and the Acknowledge / Close handlers.

Runs against a feature branch (never dev or production) and rolls back every
test, so the branch data is left as it was. Skipped unless ANDON_IT_BRANCH is set.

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
pytestmark = pytest.mark.skipif(not BRANCH, reason="set ANDON_IT_BRANCH to a feature branch")
PROJECT = os.environ.get("ANDON_IT_PROJECT", "andon-live")


@pytest.fixture(scope="module")
def conn():
    from databricks.sdk import WorkspaceClient
    from psycopg.rows import dict_row

    from andon_lakebase import lakebase_conn, migrate_lib

    assert BRANCH not in ("production", "dev"), "run on a feature branch only"
    migrate_lib.validate_target(BRANCH)
    w = WorkspaceClient(profile=os.environ.get("ANDON_IT_PROFILE"))
    ep = lakebase_conn.primary_endpoint(w, PROJECT, BRANCH)
    c = lakebase_conn.connect(w, ep)
    c.row_factory = dict_row
    yield c
    c.rollback()
    c.close()


@pytest.fixture
def tx(conn):
    """One transaction per test, always rolled back."""
    with conn.cursor() as cur:
        cur.execute("SET LOCAL ROLE app_schema_owner")
    yield conn
    conn.rollback()


@pytest.fixture(scope="module")
def app_mod():
    import app as app_mod  # app/app.py

    return app_mod


def _new_open_stop(conn) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO andon.line_stops (station_id, reason_code, raised_by) "
            "VALUES ('IT-ACK', 'IT', 'pytest') RETURNING stop_id"
        )
        return cur.fetchone()["stop_id"]


def _status(conn, stop_id):
    with conn.cursor() as cur:
        cur.execute("SELECT status, acknowledged_by, acknowledged_at FROM andon.line_stops WHERE stop_id = %s", (stop_id,))
        return cur.fetchone()


def test_migration_shape(tx):
    with tx.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'andon' AND table_name = 'line_stops' AND column_name LIKE 'acknowledged%'"
        )
        assert {r["column_name"] for r in cur.fetchall()} == {"acknowledged_by", "acknowledged_at"}
        cur.execute(
            "SELECT conname, convalidated FROM pg_constraint "
            "WHERE conrelid = 'andon.line_stops'::regclass AND contype = 'c'"
        )
        cons = {r["conname"]: r["convalidated"] for r in cur.fetchall()}
        cur.execute("SELECT count(*) AS n FROM andon.schema_migrations WHERE version = '002_ack'")
        assert cur.fetchone()["n"] == 1
    assert cons["line_stops_close_requires_ack_chk"] is False  # NOT VALID: old closed rows kept as they are
    assert cons["line_stops_ack_pair_chk"] is True


def test_happy_path_ack_then_close(tx, app_mod):
    sid = _new_open_stop(tx)
    listed = {s["stop_id"]: s for s in app_mod.open_stops(conn=tx)}
    assert "acknowledged_at" in listed[sid] and listed[sid]["acknowledged_at"] is None

    acked = app_mod.ack_stop(sid, app_mod.Ack(acknowledged_by="Supervisor 1"), conn=tx)
    assert acked["acknowledged_by"] == "Supervisor 1" and acked["acknowledged_at"] is not None
    assert app_mod.open_stops(conn=tx) and next(s for s in app_mod.open_stops(conn=tx) if s["stop_id"] == sid)["acknowledged_at"]

    closed = app_mod.close_stop(sid, conn=tx)
    assert closed["status"] == "CLOSED" and closed["closed_at"] is not None


def test_edge_cases(tx, app_mod):
    from fastapi import HTTPException

    sid = _new_open_stop(tx)
    app_mod.ack_stop(sid, app_mod.Ack(), conn=tx)
    first = _status(tx, sid)["acknowledged_at"]
    with pytest.raises(HTTPException) as e:  # acknowledging twice is refused and keeps the first time
        app_mod.ack_stop(sid, app_mod.Ack(acknowledged_by="Someone else"), conn=tx)
    assert e.value.status_code == 409
    assert _status(tx, sid)["acknowledged_at"] == first and _status(tx, sid)["acknowledged_by"] == "Supervisor"

    app_mod.close_stop(sid, conn=tx)
    with pytest.raises(HTTPException) as e:  # closing a stop that is no longer open: 404
        app_mod.close_stop(sid, conn=tx)
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:  # acknowledging a closed stop: 409
        app_mod.ack_stop(sid, app_mod.Ack(), conn=tx)
    assert e.value.status_code == 409
    with pytest.raises(HTTPException) as e:  # unknown stop: 404
        app_mod.close_stop(-1, conn=tx)
    assert e.value.status_code == 404


def test_close_blocked_until_acknowledged(tx, app_mod):
    from fastapi import HTTPException

    sid = _new_open_stop(tx)
    with pytest.raises(HTTPException) as e:
        app_mod.close_stop(sid, conn=tx)
    assert e.value.status_code == 409 and "Acknowledge" in e.value.detail
    assert _status(tx, sid)["status"] == "OPEN"


def test_database_rejects_close_without_ack(tx):
    import psycopg

    sid = _new_open_stop(tx)
    with tx.cursor() as cur, pytest.raises(psycopg.errors.CheckViolation):
        cur.execute("UPDATE andon.line_stops SET status = 'CLOSED', closed_at = now() WHERE stop_id = %s", (sid,))


def test_database_rejects_half_acknowledgement(tx):
    import psycopg

    sid = _new_open_stop(tx)
    with tx.cursor() as cur, pytest.raises(psycopg.errors.CheckViolation):
        cur.execute("UPDATE andon.line_stops SET acknowledged_at = now() WHERE stop_id = %s", (sid,))
