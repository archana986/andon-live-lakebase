"""Deterministic synthetic source data shared by notebooks/00_create_source_data.ipynb and CI.

All rows are synthetic: made-up station names, fixed reason codes, and fixed event templates.
Nothing is read from Unity Catalog or copied from a real plant. CI uses this module directly so the
CI service principal needs zero Unity Catalog permissions.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Dict, List, Tuple

from . import seed_lib

STATIONS: List[Tuple[str, str, str, Decimal]] = [
    ("BS-01", "Body Shop Station 1", "Body Shop", Decimal("41.50")),
    ("BS-02", "Body Shop Station 2", "Body Shop", Decimal("38.00")),
    ("BS-03", "Body Shop Station 3", "Body Shop", Decimal("52.25")),
    ("BS-04", "Body Shop Station 4", "Body Shop", Decimal("44.75")),
    ("GA-01", "General Assembly Station 1", "General Assembly", Decimal("33.10")),
    ("GA-02", "General Assembly Station 2", "General Assembly", Decimal("36.40")),
    ("GA-03", "General Assembly Station 3", "General Assembly", Decimal("47.90")),
    ("GA-04", "General Assembly Station 4", "General Assembly", Decimal("29.60")),
]

REASONS: List[Tuple[str, str, str, str]] = [
    ("CHANGEOVER", "Planned changeover", "Other", "Production"),
    ("MAT-SEQ", "Sequencing error", "Material", "Material Handling"),
    ("MAT-STARVE", "Part starvation", "Material", "Material Handling"),
    ("MAT-WRONG", "Wrong or defective part delivered", "Material", "Material Handling"),
    ("MECH-HYD", "Hydraulic or pneumatic fault", "Mechanical", "Maintenance"),
    ("MECH-JAM", "Conveyor or fixture jam", "Mechanical", "Maintenance"),
    ("MECH-ROBOT", "Robot fault or E-stop", "Mechanical", "Controls"),
    ("MECH-TOOL", "Tooling or weld-tip change", "Mechanical", "Maintenance"),
    ("OPER-PROC", "Process or procedure issue", "Operator", "Production"),
    ("OPER-STAFF", "Operator not available", "Operator", "Production"),
    ("OPER-TRAIN", "Training or new operator", "Operator", "Production"),
    ("QUAL-HOLD", "Quality hold or containment", "Quality", "Quality"),
    ("QUAL-INSPECT", "In-line inspection stop", "Quality", "Quality"),
    ("QUAL-REWORK", "Rework at station", "Quality", "Quality"),
    ("SAFE-STOP", "Safety stop or andon pull", "Other", "EHS"),
    ("UNKNOWN", "Unclassified", "Other", "Triage"),
]

# (station_id, reason_code, downtime_min or None, severity). Fixed order, fixed values.
EVENTS: List[Tuple[str, str, float | None, str]] = [
    ("BS-01", "MECH-JAM", None, "Medium"), ("BS-01", "MECH-JAM", 5.0, "Medium"),
    ("BS-01", "MECH-JAM", None, "Medium"), ("BS-01", "MECH-JAM", None, "High"),
    ("BS-01", "MECH-ROBOT", None, "High"), ("BS-01", "MECH-ROBOT", None, "Low"),
    ("BS-01", "MECH-ROBOT", None, "High"), ("BS-01", "MECH-ROBOT", None, "High"),
    ("BS-01", "MECH-ROBOT", None, "High"), ("BS-01", "MECH-TOOL", None, "High"),
    ("BS-02", "MECH-JAM", None, "High"), ("BS-02", "MECH-JAM", None, "High"),
    ("BS-02", "MECH-TOOL", 4.0, "Low"), ("BS-03", "MECH-JAM", None, "Medium"),
    ("BS-03", "MECH-ROBOT", 8.0, "High"), ("BS-03", "MECH-ROBOT", None, "High"),
    ("BS-04", "MAT-STARVE", None, "High"), ("BS-04", "QUAL-HOLD", None, "High"),
    ("GA-01", "MAT-STARVE", 3.0, "High"), ("GA-02", "MAT-WRONG", 7.0, "High"),
    ("GA-03", "QUAL-HOLD", 6.0, "Medium"),
]

SYNTH_TS = datetime(2026, 1, 1, 6, 0, tzinfo=timezone.utc)  # fixed, so re-runs write identical rows


def station_ids() -> List[str]:
    return [s[0] for s in STATIONS]


def reason_codes() -> List[str]:
    return [r[0] for r in REASONS]


def event_templates() -> List[Dict]:
    return [
        {"station_id": s, "reason_code": r, "downtime_min": d}
        for s, r, d, _ in EVENTS
    ]


def generate_seed_stops(
    now: datetime | None = None,
    n: int = 200,
    seed: int = 7,
    open_count: int = 6,
    days: int = 7,
) -> List[Dict]:
    """Generate the deterministic 200-stop baseline directly in Python (no Unity Catalog needed)."""
    return seed_lib.generate_stops(
        event_templates(),
        station_ids(),
        reason_codes(),
        now=now or SYNTH_TS,
        n=n,
        seed=seed,
        open_count=open_count,
        days=days,
    )


def seed_ci_dimensions(conn, log=print) -> None:
    """Create and populate the synced-table equivalents in Postgres for the standalone CI project (no UC)."""
    with conn.cursor() as cur:
        cur.execute("CREATE SCHEMA IF NOT EXISTS andon_live")
        cur.execute(
            "CREATE TABLE IF NOT EXISTS andon_live.dim_station_synced ("
            "station_id text PRIMARY KEY, station_name text NOT NULL, "
            "line text NOT NULL, cost_per_min numeric(10, 2) NOT NULL)"
        )
        cur.execute(
            "CREATE TABLE IF NOT EXISTS andon_live.dim_reason_code_synced ("
            "reason_code text PRIMARY KEY, reason_desc text NOT NULL, "
            "category text NOT NULL, owning_team text NOT NULL)"
        )
        cur.executemany(
            "INSERT INTO andon_live.dim_station_synced (station_id, station_name, line, cost_per_min) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT (station_id) DO NOTHING",
            STATIONS,
        )
        cur.executemany(
            "INSERT INTO andon_live.dim_reason_code_synced (reason_code, reason_desc, category, owning_team) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT (reason_code) DO NOTHING",
            REASONS,
        )
    conn.commit()
    log(f"dimensions: ensured {len(STATIONS)} stations and {len(REASONS)} reason codes in andon_live")
