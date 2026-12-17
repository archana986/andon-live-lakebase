"""Build realistic demo line stops from a handful of real event templates.

The source table has only a few events, so templates give the station and reason
patterns and typical durations, and the generator fans them out over the last
seven days. People's names and emails in the source are never copied.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Sequence


def _pick_pair(rng, templates, stations, reasons):
    """60 percent of stops follow a template pair, 40 percent are any station and reason."""
    usable = [t for t in templates if t["station_id"] in stations and t["reason_code"] in reasons]
    if usable and rng.random() < 0.6:
        t = rng.choice(usable)
        return t["station_id"], t["reason_code"], t.get("downtime_min")
    return rng.choice(list(stations)), rng.choice(list(reasons)), None


def generate_stops(
    templates: Sequence[Dict],
    stations: Sequence[str],
    reasons: Sequence[str],
    now: datetime,
    n: int = 200,
    seed: int = 7,
    open_count: int = 6,
    days: int = 7,
) -> List[Dict]:
    if now.tzinfo is None:
        raise ValueError("now must be timezone aware")
    if not stations or not reasons:
        raise ValueError("stations and reasons must not be empty")
    if open_count > n:
        raise ValueError("open_count cannot exceed n")

    rng = random.Random(seed)
    rows: List[Dict] = []
    closed_n = n - open_count

    for _ in range(closed_n):
        station, reason, base = _pick_pair(rng, templates, stations, reasons)
        minutes = max(1.0, (base or rng.uniform(3, 25)) * rng.uniform(0.6, 1.6))
        raised = now - timedelta(seconds=rng.randint(int(minutes * 60) + 60, days * 24 * 3600))
        raised = raised.replace(microsecond=0)
        closed = raised + timedelta(minutes=round(minutes, 1))
        rows.append(
            dict(
                station_id=station,
                reason_code=reason,
                raised_by=f"Operator {rng.randint(1, 12)}",
                raised_at=raised,
                status="CLOSED",
                closed_at=closed.replace(microsecond=0),
            )
        )

    for _ in range(open_count):
        station, reason, _base = _pick_pair(rng, templates, stations, reasons)
        raised = (now - timedelta(seconds=rng.randint(60, 40 * 60))).replace(microsecond=0)
        rows.append(
            dict(
                station_id=station,
                reason_code=reason,
                raised_by=f"Operator {rng.randint(1, 12)}",
                raised_at=raised,
                status="OPEN",
                closed_at=None,
            )
        )

    rows.sort(key=lambda r: r["raised_at"])
    return rows


def insert_stops(conn, rows: Sequence[Dict], log=print) -> int:
    """Insert only into an empty line_stops, so running the seed twice never doubles the data."""
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM andon.line_stops")
        existing = cur.fetchone()[0]
        if existing:
            log(f"skip   line_stops already has {existing} rows")
            return 0
        cur.execute("SET ROLE app_schema_owner")
        cur.executemany(
            "INSERT INTO andon.line_stops (station_id, reason_code, raised_by, raised_at, status, closed_at) "
            "VALUES (%(station_id)s, %(reason_code)s, %(raised_by)s, %(raised_at)s, %(status)s, %(closed_at)s)",
            list(rows),
        )
        cur.execute("RESET ROLE")
    conn.commit()
    log(f"insert {len(rows)} rows into andon.line_stops")
    return len(rows)
