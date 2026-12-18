"""Andon Live: raise a line stop, watch the board, close it.

Small on purpose. The Close handler (close_stop) and the board card
(static/board.html, function renderCard) are each one obvious block, because
Genie Code edits them live during the demo.
"""
import os
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import branches as branch_view
import db

STATIC_DIR = Path(__file__).parent / "static"

# Plant settings. Defaults suit the demo; each can be overridden by an environment variable.
PLANT_NAME = os.environ.get("PLANT_NAME", "Plant 1")
PLANT_TZ = os.environ.get("PLANT_TZ", "America/Chicago")
TARGET_MINUTES = int(os.environ.get("OLDEST_TARGET_MIN", "15"))  # an open stop should be handled within this
NEW_BADGE_MINUTES = int(os.environ.get("NEW_BADGE_MINUTES", str(24 * 60)))  # how long a freshly migrated feature wears a NEW badge
# Shifts are worked out from the clock: A 06:00 to 14:00, B 14:00 to 22:00, C 22:00 to 06:00.
SHIFTS = (("A", 6), ("B", 14), ("C", 22))


def current_shift(now: datetime | None = None, tz_name: str | None = None) -> tuple[str, datetime]:
    """Return (shift name, shift start as an aware datetime) for the plant clock."""
    tz = ZoneInfo(tz_name or PLANT_TZ)
    local = (now or datetime.now(timezone.utc)).astimezone(tz)
    name, start_hour = "C", 22
    for shift_name, hour in SHIFTS:
        if local.hour >= hour:
            name, start_hour = shift_name, hour
    day: date = local.date()
    if local.hour < SHIFTS[0][1]:  # after midnight, before 06:00: shift C started yesterday at 22:00
        day -= timedelta(days=1)
    return name, datetime.combine(day, time(start_hour), tzinfo=tz)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pool = db.make_pool()
    app.state.pool.open(wait=False)  # the compute may be waking up; connect on first request
    yield
    app.state.pool.close()


app = FastAPI(title="Andon Live", lifespan=lifespan)


def get_conn():
    with app.state.pool.connection(timeout=15) as conn:
        yield conn


class NewStop(BaseModel):
    station_id: str = Field(min_length=1, max_length=64)
    reason_code: str = Field(min_length=1, max_length=64)
    raised_by: str = Field(default="Operator", max_length=64)


class Ack(BaseModel):
    acknowledged_by: str = Field(default="Supervisor", min_length=1, max_length=64)


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/api/info")
def info():
    endpoint = db.endpoint_name()
    return {"branch": db.branch_id(endpoint), "branch_resource": db.branch_resource(endpoint)}


@app.get("/api/status")
def status(conn=Depends(get_conn)):
    """What the header and the status bar show: branch, schema version, Postgres version, plant and shift."""
    endpoint = db.endpoint_name()
    shift_name, _ = current_shift()
    out = {
        "branch": db.branch_id(endpoint),
        "schema_version": None,
        "schema_applied_at": None,
        "schema_age_minutes": None,
        "postgres_version": None,
        "auth": "OAuth",
        "plant": PLANT_NAME,
        "shift": shift_name,
        "timezone": PLANT_TZ,
        "target_minutes": TARGET_MINUTES,
        "new_badge_minutes": NEW_BADGE_MINUTES,
    }
    with conn.cursor() as cur:
        cur.execute("SELECT current_setting('server_version') AS postgres_version")
        out["postgres_version"] = cur.fetchone()["postgres_version"]
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT version, applied_at, EXTRACT(EPOCH FROM now() - applied_at) / 60 AS age_minutes "
                "FROM andon.schema_migrations ORDER BY version DESC LIMIT 1"
            )
            row = cur.fetchone()
        if row:
            out.update(schema_version=row["version"], schema_applied_at=row["applied_at"], schema_age_minutes=float(row["age_minutes"]))
    except psycopg.errors.InsufficientPrivilege:
        conn.rollback()  # the role cannot read the ledger yet (grants not applied): show the board anyway
    return out


@app.get("/api/summary")
def summary(conn=Depends(get_conn)):
    """The numbers in the KPI strip, all computed in one query so they agree with each other."""
    shift_name, shift_start = current_shift()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FILTER (WHERE l.status = 'OPEN') AS open_count, "
            "COALESCE(FLOOR(EXTRACT(EPOCH FROM now() - min(l.raised_at) FILTER (WHERE l.status = 'OPEN')) / 60), 0)::int "
            "AS oldest_open_minutes, "
            # acknowledged_at exists only after migration 002; to_jsonb keeps this query valid before and after it.
            "count(*) FILTER (WHERE l.status = 'OPEN' AND to_jsonb(l) ->> 'acknowledged_at' IS NOT NULL) AS acknowledged, "
            "count(*) FILTER (WHERE l.status = 'CLOSED' AND l.closed_at >= %s) AS closed_this_shift, "
            "now() AS computed_at "
            "FROM andon.line_stops l",
            (shift_start,),
        )
        row = cur.fetchone()
        cur.execute(
            "SELECT station_id FROM andon.line_stops WHERE status = 'OPEN' ORDER BY raised_at ASC LIMIT 1"
        )
        oldest = cur.fetchone()
    return {
        "open": row["open_count"],
        "oldest_open_minutes": row["oldest_open_minutes"],
        "oldest_open_station_id": oldest["station_id"] if oldest else None,
        "target_minutes": TARGET_MINUTES,
        "acknowledged": row["acknowledged"],
        "closed_this_shift": row["closed_this_shift"],
        "shift": shift_name,
        "shift_started_at": shift_start,
        "computed_at": row["computed_at"],
    }


@app.get("/api/stations")
def stations(conn=Depends(get_conn)):
    with conn.cursor() as cur:
        cur.execute("SELECT station_id, station_name, line FROM andon_live.dim_station_synced ORDER BY station_id")
        return cur.fetchall()


@app.get("/api/reasons")
def reasons(conn=Depends(get_conn)):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT reason_code, reason_desc, category FROM andon_live.dim_reason_code_synced "
            "ORDER BY category, reason_code"
        )
        return cur.fetchall()


@app.get("/api/stops")
def open_stops(conn=Depends(get_conn)):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT stop_id, station_id, reason_code, raised_by, raised_at, status, "
            "acknowledged_by, acknowledged_at "
            "FROM andon.line_stops WHERE status = 'OPEN' ORDER BY raised_at DESC"
        )
        return cur.fetchall()


@app.post("/api/stops", status_code=201)
def raise_stop(stop: NewStop, conn=Depends(get_conn)):
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO andon.line_stops (station_id, reason_code, raised_by) VALUES (%s, %s, %s) "
            "RETURNING stop_id, station_id, reason_code, raised_by, raised_at, status",
            (stop.station_id, stop.reason_code, stop.raised_by),
        )
        return cur.fetchone()


@app.delete("/api/stops/{stop_id}")
def withdraw_stop(stop_id: int, conn=Depends(get_conn)):
    """Undo for the operator: remove the stop they just raised.

    The app role has no DELETE on the table. It may only call andon.withdraw_stop,
    which deletes one stop that is still OPEN, unacknowledged and under 30 seconds old.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT andon.withdraw_stop(%s) AS withdrawn", (stop_id,))
        row = cur.fetchone()
    if not row or not row["withdrawn"]:
        raise HTTPException(409, "Too late to undo: only a stop raised in the last 30 seconds, still open and unacknowledged, can be withdrawn")
    return {"stop_id": stop_id, "withdrawn": True}


@app.post("/api/stops/{stop_id}/ack")
def ack_stop(stop_id: int, ack: Ack | None = None, conn=Depends(get_conn)):
    who = (ack or Ack()).acknowledged_by
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE andon.line_stops SET acknowledged_by = %s, acknowledged_at = now() "
            "WHERE stop_id = %s AND status = 'OPEN' AND acknowledged_at IS NULL "
            "RETURNING stop_id, status, acknowledged_by, acknowledged_at",
            (who, stop_id),
        )
        row = cur.fetchone()
    if row is None:
        raise HTTPException(409, "Only an open, unacknowledged stop can be acknowledged")
    return row


@app.post("/api/stops/{stop_id}/close")
def close_stop(stop_id: int, conn=Depends(get_conn)):
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE andon.line_stops SET status = 'CLOSED', closed_at = now() "
            "WHERE stop_id = %s AND status = 'OPEN' AND acknowledged_at IS NOT NULL "
            "RETURNING stop_id, status, closed_at",
            (stop_id,),
        )
        row = cur.fetchone()
        if row is None:
            cur.execute("SELECT 1 FROM andon.line_stops WHERE stop_id = %s AND status = 'OPEN'", (stop_id,))
            still_open = cur.fetchone() is not None
    if row is None:
        if still_open:
            raise HTTPException(409, "Acknowledge the stop before closing it")
        raise HTTPException(404, "Open stop not found")
    return row


@app.get("/api/branches")
def branches_info(conn=Depends(get_conn)):
    """Read-only (F2): the bound branch, its schema version, and what it adds compared with its parent.

    The diff reads pg_catalog, so it needs no table grants. Reading the parent needs this app's role to
    log in there; when it cannot, diff_error says so and the rest of the page still works.
    """
    endpoint = db.endpoint_name()
    bound_resource = db.branch_resource(endpoint)
    out = {"branch": db.branch_id(endpoint), "branch_resource": bound_resource, "parent": None,
           "parent_error": None, "applied_version": None, "diff": None, "diff_error": None}
    try:
        out["applied_version"] = branch_view.applied_version(conn)
    except psycopg.errors.InsufficientPrivilege:
        conn.rollback()  # the ledger is not readable yet (grants not applied)
    try:
        parent = db.parent_of(bound_resource)
    except Exception as e:  # noqa: BLE001 - show the failure on the page instead of a 500
        out["parent_error"] = f"{type(e).__name__}: this app cannot read the branch's parent"
        parent = None
    if parent:
        out["parent"] = parent.rsplit("/", 1)[-1]
        try:
            parent_conn = db.connect_branch(parent)
            try:
                parent_snapshot = branch_view.read_snapshot(parent_conn)
            finally:
                parent_conn.close()
            out["diff"] = branch_view.schema_diff(parent_snapshot, branch_view.read_snapshot(conn))
        except Exception:  # noqa: BLE001 - parent may be unreachable or lack a role for this app
            out["diff_error"] = f"Comparison not available (this app cannot read {out['parent']})."
    return out


@app.get("/branches")
def branches_page():
    return FileResponse(STATIC_DIR / "branches.html")


@app.get("/")
def operator_page():
    return FileResponse(STATIC_DIR / "operator.html")


@app.get("/board")
def board_page():
    return FileResponse(STATIC_DIR / "board.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
