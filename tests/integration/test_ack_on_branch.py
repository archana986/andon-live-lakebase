"""Integration test for migration 002_ack: acknowledge before close.

Runs against a FEATURE branch that already has 002_ack applied (for example feat-ack).
Every test runs inside one transaction that is rolled back, so the branch is left as
it was. Refuses production and dev.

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
pytestmark = pytest.mark.skipif(not BRANCH, reason="set ANDON_IT_BRANCH to a feature branch")
PROJECT = os.environ.get("ANDON_IT_PROJECT", "andon-live")


@pytest.fixture(scope="module")
def endpoint():
    from databricks.sdk import WorkspaceClient

    from andon_lakebase import lakebase_conn, migrate_lib

    assert BRANCH not in ("production", "dev"), "use a feature branch"
    migrate_lib.validate_target(BRANCH)
    w = WorkspaceClient(profile=os.environ.get("ANDON_IT_PROFILE"))
    ep = lakebase_conn.primary_endpoint(w, PROJECT, BRANCH)
    migrate_lib.assert_endpoint_on_branch(ep.name, PROJECT, BRANCH)
    return w, ep


@pytest.fixture()
def conn(endpoint):
    """One connection per test, one transaction, always rolled back."""
    from psycopg.rows import dict_row

    from andon_lakebase import lakebase_conn

    w, ep = endpoint
    c = lakebase_conn.connect(w, ep)
    c.row_factory = dict_row  # the app reads rows as dicts
    with c.cursor() as cur:
        cur.execute("SET LOCAL ROLE app_schema_owner")
    try:
        yield c
    finally:
        c.rollback()
        c.close()


@pytest.fixture(scope="module")
def andon_app():
    import app as andon_app  # import only: no pool is opened, we pass our own connection

    return andon_app


def _new_stop(conn, raised_by="it-ack"):
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO andon.line_stops (station_id, reason_code, raised_by) "
            "VALUES ('IT-ACK', 'IT-ACK', %s) RETURNING stop_id",
            (raised_by,),
        )
        return cur.fetchone()["stop_id"]


def _row(conn, stop_id):
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM andon.line_stops WHERE stop_id = %s", (stop_id,))
        return cur.fetchone()


# ---------- schema ----------

def test_002_is_applied_with_expected_constraints(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM andon.schema_migrations WHERE version = '002_ack'")
        assert cur.fetchone()["n"] == 1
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
    assert cons["line_stops_close_requires_ack_chk"] is False  # NOT VALID: old rows skipped
    assert cons["line_stops_ack_pair_chk"] is True


# ---------- happy path ----------

def test_ack_then_close(conn, andon_app):
    stop_id = _new_stop(conn)
    listed = {s["stop_id"]: s for s in andon_app.open_stops(conn=conn)}
    assert listed[stop_id]["acknowledged_at"] is None and "acknowledged_by" in listed[stop_id]

    acked = andon_app.ack_stop(stop_id, andon_app.Ack(acknowledged_by="Supervisor 1"), conn=conn)
    assert acked["acknowledged_by"] == "Supervisor 1" and acked["acknowledged_at"] is not None
    listed = {s["stop_id"]: s for s in andon_app.open_stops(conn=conn)}
    assert listed[stop_id]["acknowledged_at"] is not None  # the board sees it as acked

    closed = andon_app.close_stop(stop_id, conn=conn)
    assert closed["status"] == "CLOSED" and closed["closed_at"] is not None
    assert stop_id not in {s["stop_id"] for s in andon_app.open_stops(conn=conn)}


# ---------- edge cases ----------

def test_ack_twice_is_409_and_keeps_first_ack(conn, andon_app):
    from fastapi import HTTPException

    stop_id = _new_stop(conn)
    first = andon_app.ack_stop(stop_id, andon_app.Ack(acknowledged_by="First"), conn=conn)
    with pytest.raises(HTTPException) as e:
        andon_app.ack_stop(stop_id, andon_app.Ack(acknowledged_by="Second"), conn=conn)
    assert e.value.status_code == 409
    row = _row(conn, stop_id)
    assert row["acknowledged_by"] == "First" and row["acknowledged_at"] == first["acknowledged_at"]


def test_ack_closed_or_missing_stop_is_409(conn, andon_app):
    from fastapi import HTTPException

    stop_id = _new_stop(conn)
    andon_app.ack_stop(stop_id, andon_app.Ack(), conn=conn)
    andon_app.close_stop(stop_id, conn=conn)
    for target in (stop_id, -1):
        with pytest.raises(HTTPException) as e:
            andon_app.ack_stop(target, andon_app.Ack(), conn=conn)
        assert e.value.status_code == 409


def test_close_not_open_is_still_404(conn, andon_app):
    from fastapi import HTTPException

    stop_id = _new_stop(conn)
    andon_app.ack_stop(stop_id, andon_app.Ack(), conn=conn)
    andon_app.close_stop(stop_id, conn=conn)
    for target in (stop_id, -1):
        with pytest.raises(HTTPException) as e:
            andon_app.close_stop(target, conn=conn)
        assert e.value.status_code == 404


def test_quote_characters_in_ack_name_are_data(conn, andon_app):
    evil = "O'Brien\"; DROP TABLE andon.line_stops; --"
    stop_id = _new_stop(conn)
    assert andon_app.ack_stop(stop_id, andon_app.Ack(acknowledged_by=evil), conn=conn)["acknowledged_by"] == evil


def test_default_acker_is_supervisor(conn, andon_app):
    stop_id = _new_stop(conn)
    assert andon_app.ack_stop(stop_id, andon_app.Ack(), conn=conn)["acknowledged_by"] == "Supervisor"


# ---------- failure paths ----------

def test_close_unacknowledged_is_409_and_stays_open(conn, andon_app):
    from fastapi import HTTPException

    stop_id = _new_stop(conn)
    with pytest.raises(HTTPException) as e:
        andon_app.close_stop(stop_id, conn=conn)
    assert e.value.status_code == 409
    assert e.value.detail == "Acknowledge the stop before closing it"
    row = _row(conn, stop_id)
    assert row["status"] == "OPEN" and row["closed_at"] is None


def test_database_rejects_close_without_ack(conn):
    """The rule holds even if something bypasses the app."""
    import psycopg

    stop_id = _new_stop(conn)
    with pytest.raises(psycopg.errors.CheckViolation):
        with conn.transaction():  # savepoint, so the outer transaction survives
            with conn.cursor() as cur:
                cur.execute("UPDATE andon.line_stops SET status = 'CLOSED', closed_at = now() WHERE stop_id = %s", (stop_id,))
    with pytest.raises(psycopg.errors.CheckViolation):
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO andon.line_stops (station_id, reason_code, status, closed_at) "
                    "VALUES ('IT-ACK', 'IT-ACK', 'CLOSED', now())"
                )
    assert _row(conn, stop_id)["status"] == "OPEN"


def test_database_rejects_half_an_ack(conn):
    import psycopg

    stop_id = _new_stop(conn)
    for sql in (
        "UPDATE andon.line_stops SET acknowledged_by = 'x' WHERE stop_id = %s",
        "UPDATE andon.line_stops SET acknowledged_at = now() WHERE stop_id = %s",
    ):
        with pytest.raises(psycopg.errors.CheckViolation):
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(sql, (stop_id,))
