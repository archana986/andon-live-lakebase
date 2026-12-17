"""Read-only branch view (F2): the bound branch, its applied version, and its schema diff against the parent.

There is no schema-diff API, so the diff reads the catalog directly. It uses pg_catalog (pg_attribute,
pg_constraint), which PostgreSQL lets every role read, so the app role needs no new grants.
Information_schema is not used: it only lists the tables a role has privileges on.

Everything here is read-only. The SQL runs in a READ ONLY transaction and is rolled back.
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Tuple

SCHEMA = "andon"

READ_ONLY = "SET TRANSACTION READ ONLY"

COLUMNS_SQL = (
    "SELECT c.relname AS table_name, a.attname AS column_name, "
    "format_type(a.atttypid, a.atttypmod) AS data_type, a.attnotnull AS not_null "
    "FROM pg_attribute a "
    "JOIN pg_class c ON c.oid = a.attrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = %s AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped "
    "ORDER BY 1, 2"
)

CONSTRAINTS_SQL = (
    "SELECT c.relname AS table_name, k.conname AS constraint_name, k.contype AS kind "
    "FROM pg_constraint k "
    "JOIN pg_class c ON c.oid = k.conrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = %s "
    "ORDER BY 1, 2"
)

VERSION_SQL = f"SELECT version FROM {SCHEMA}.schema_migrations ORDER BY version DESC LIMIT 1"

KIND_NAMES = {"p": "primary key", "u": "unique", "c": "check", "f": "foreign key", "x": "exclusion"}


def _kind(code: str) -> str:
    return KIND_NAMES.get(code, code)


def _as_tuple(row) -> Tuple:
    """Rows come back as tuples from a plain cursor and as dicts from the app's dict_row connections."""
    return tuple(row.values()) if isinstance(row, dict) else tuple(row)


def build_snapshot(column_rows: Iterable[Tuple], constraint_rows: Iterable[Tuple]) -> Dict[str, List[str]]:
    """Turn catalog rows into comparable strings, e.g. "line_stops.status text NOT NULL" and "line_stops.line_stops_close_requires_ack_chk (check)"."""
    columns = [
        f"{t}.{c} {dtype}{' NOT NULL' if not_null else ''}"
        for t, c, dtype, not_null in column_rows
    ]
    constraints = [f"{t}.{name} ({_kind(kind)})" for t, name, kind in constraint_rows]
    return {"columns": sorted(columns), "constraints": sorted(constraints)}


def schema_diff(parent: Dict[str, List[str]], bound: Dict[str, List[str]]) -> Dict[str, List[str]]:
    """What the bound branch has that the parent does not (added), and the reverse (removed)."""
    return {
        "columns_added": sorted(set(bound["columns"]) - set(parent["columns"])),
        "columns_removed": sorted(set(parent["columns"]) - set(bound["columns"])),
        "constraints_added": sorted(set(bound["constraints"]) - set(parent["constraints"])),
        "constraints_removed": sorted(set(parent["constraints"]) - set(bound["constraints"])),
    }


def read_snapshot(conn) -> Dict[str, List[str]]:
    """Read the andon schema of one branch. Read only: READ ONLY transaction, always rolled back."""
    with conn.cursor() as cur:
        cur.execute(READ_ONLY)
        cur.execute(COLUMNS_SQL, (SCHEMA,))
        column_rows = [_as_tuple(r) for r in cur.fetchall()]
        cur.execute(CONSTRAINTS_SQL, (SCHEMA,))
        constraint_rows = [_as_tuple(r) for r in cur.fetchall()]
    conn.rollback()
    return build_snapshot(column_rows, constraint_rows)


def applied_version(conn) -> Optional[str]:
    """The newest row of the migrations ledger, or None if the role cannot read it yet (grants not applied)."""
    with conn.cursor() as cur:
        cur.execute(READ_ONLY)
        cur.execute(VERSION_SQL)
        row = cur.fetchone()
    conn.rollback()
    if not row:
        return None
    return _as_tuple(row)[0]
