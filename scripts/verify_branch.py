"""Read-only check of one Lakebase branch: row counts, ledger, owner role, dims.

Usage: python scripts/verify_branch.py <branch> [--profile <cli-profile>]

Opens a READ ONLY transaction, so it is safe to point at production.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from databricks.sdk import WorkspaceClient  # noqa: E402

from andon_lakebase import lakebase_conn, migrate_lib  # noqa: E402

QUERIES = [
    ("line_stops", "SELECT status, count(*) FROM andon.line_stops GROUP BY status ORDER BY status"),
    ("line_stops total", "SELECT count(*) FROM andon.line_stops"),
    ("ledger", "SELECT version FROM andon.schema_migrations ORDER BY version"),
    ("dim_station_synced", "SELECT count(*) FROM andon_live.dim_station_synced"),
    ("dim_reason_code_synced", "SELECT count(*) FROM andon_live.dim_reason_code_synced"),
    (
        "owner role members (can SET)",
        "SELECT count(*) FROM pg_auth_members m JOIN pg_roles g ON g.oid = m.roleid "
        "WHERE g.rolname = 'app_schema_owner' AND m.set_option",
    ),
    ("owner role can log in", "SELECT rolcanlogin FROM pg_roles WHERE rolname = 'app_schema_owner'"),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("branch")
    ap.add_argument("--profile", default=None)
    ap.add_argument("--project", default="andon-live")
    args = ap.parse_args()

    migrate_lib.validate_target(args.branch, "yes")  # read-only, so production is allowed
    w = WorkspaceClient(profile=args.profile)
    ep = lakebase_conn.primary_endpoint(w, args.project, args.branch)
    conn = lakebase_conn.connect(w, ep)
    print(f"branch: {args.branch}")
    with conn.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        for label, sql in QUERIES:
            try:
                cur.execute(sql)
                print(f"{label}: {cur.fetchall()}")
            except Exception as e:  # missing table on a branch that predates it
                conn.rollback()
                cur.execute("SET TRANSACTION READ ONLY")
                print(f"{label}: ERROR {type(e).__name__}: {str(e).splitlines()[0]}")
    conn.rollback()
    conn.close()


if __name__ == "__main__":
    main()
