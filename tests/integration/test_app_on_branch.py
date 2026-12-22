"""Integration test: the real app, real pool, against a THROWAWAY Lakebase branch.

Skipped unless ANDON_IT_BRANCH names a branch (for example fb-wp5). Refuses
production and dev. Runs as the caller's own login, so it proves the app's SQL
and pool against the real schema, not the app role's grants (the live apps and
docs/SETUP.md cover those).

    ANDON_IT_BRANCH=fb-wp5 ANDON_IT_PROFILE=<profile> python -m pytest tests/integration/test_app_on_branch.py -q
"""
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "app"))

BRANCH = os.environ.get("ANDON_IT_BRANCH")
pytestmark = pytest.mark.skipif(not BRANCH, reason="set ANDON_IT_BRANCH to a throwaway branch")
PROJECT = os.environ.get("ANDON_IT_PROJECT", "andon-live")


@pytest.fixture(scope="module")
def client():
    from databricks.sdk import WorkspaceClient
    from fastapi.testclient import TestClient

    from andon_lakebase import lakebase_conn, migrate_lib

    assert BRANCH not in ("production", "dev"), "use a throwaway branch"
    migrate_lib.validate_target(BRANCH)
    profile = os.environ.get("ANDON_IT_PROFILE")
    if profile:
        os.environ["DATABRICKS_CONFIG_PROFILE"] = profile
    w = WorkspaceClient(profile=profile)
    os.environ["LAKEBASE_ENDPOINT"] = lakebase_conn.primary_endpoint(w, PROJECT, BRANCH).name
    for k in ("PGHOST", "PGUSER"):
        os.environ.pop(k, None)
    import app as andon_app

    with TestClient(andon_app.app) as c:  # runs the lifespan: opens the real pool
        yield c


def _ack(client, stop_id):
    # Since migration 002 a stop must be acknowledged before it can be closed.
    assert client.post(f"/api/stops/{stop_id}/ack", json={"acknowledged_by": "it-test"}).status_code == 200


def test_info_names_the_branch_it_is_bound_to(client):
    assert client.get("/api/info").json()["branch"] == BRANCH


def test_dimensions_are_readable(client):
    assert len(client.get("/api/stations").json()) >= 1
    assert len(client.get("/api/reasons").json()) >= 1


def test_raise_then_see_then_close(client):
    st = client.get("/api/stations").json()[0]["station_id"]
    rs = client.get("/api/reasons").json()[0]["reason_code"]
    created = client.post("/api/stops", json={"station_id": st, "reason_code": rs, "raised_by": "it-test"})
    assert created.status_code == 201
    stop_id = created.json()["stop_id"]
    assert stop_id in [s["stop_id"] for s in client.get("/api/stops").json()]
    _ack(client, stop_id)
    closed = client.post(f"/api/stops/{stop_id}/close")
    assert closed.status_code == 200 and closed.json()["status"] == "CLOSED"
    assert stop_id not in [s["stop_id"] for s in client.get("/api/stops").json()]


def test_closing_twice_is_a_404(client):
    st = client.get("/api/stations").json()[0]["station_id"]
    rs = client.get("/api/reasons").json()[0]["reason_code"]
    stop_id = client.post("/api/stops", json={"station_id": st, "reason_code": rs}).json()["stop_id"]
    _ack(client, stop_id)
    assert client.post(f"/api/stops/{stop_id}/close").status_code == 200
    assert client.post(f"/api/stops/{stop_id}/close").status_code == 404


def test_quote_characters_are_stored_as_data(client):
    evil = "O'Brien\"; DROP TABLE andon.line_stops; --"
    row = client.post("/api/stops", json={"station_id": "ST-X", "reason_code": "R-X", "raised_by": evil}).json()
    assert row["raised_by"] == evil
    _ack(client, row["stop_id"])
    client.post(f"/api/stops/{row['stop_id']}/close")
    assert client.get("/api/stops").status_code == 200  # the table is still there


def test_raise_appears_within_the_board_refresh_window(client):
    st = client.get("/api/stations").json()[0]["station_id"]
    rs = client.get("/api/reasons").json()[0]["reason_code"]
    t0 = time.time()
    stop_id = client.post("/api/stops", json={"station_id": st, "reason_code": rs}).json()["stop_id"]
    assert stop_id in [s["stop_id"] for s in client.get("/api/stops").json()]
    assert time.time() - t0 < 3
    _ack(client, stop_id)
    client.post(f"/api/stops/{stop_id}/close")
