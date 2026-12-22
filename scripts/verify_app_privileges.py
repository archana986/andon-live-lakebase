"""Read-only check of what each app's Postgres role may do on one branch.

Usage: python scripts/verify_app_privileges.py <branch> [--profile <cli-profile>]

Prints has_table_privilege / has_schema_privilege for the prod app and the dev app
roles against andon.line_stops, plus read on the ledger and execute on the Undo function. Opens a READ ONLY transaction, so it is safe to
point at production. This is the isolation proof: on production the dev app's role
exists but every privilege is false.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from databricks.sdk import WorkspaceClient  # noqa: E402

from andon_lakebase import lakebase_conn, migrate_lib  # noqa: E402

APPS = [("andon-live (prod app)", migrate_lib.PROD_APP), ("andon-live-dev (dev app)", migrate_lib.DEV_APP)]
TABLE = "andon.line_stops"
PRIVS = ["SELECT", "INSERT", "UPDATE", "DELETE"]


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
        for label, app in APPS:
            role = w.apps.get(app).service_principal_client_id
            cur.execute("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s)", (role,))
            exists = cur.fetchone()[0]
            print(f"{label}: role exists = {exists}")
            if not exists:
                continue
            for priv in PRIVS:
                cur.execute("SELECT has_table_privilege(%s, %s, %s)", (role, TABLE, priv))
                print(f"  has_table_privilege(<{app} role>, '{TABLE}', '{priv}') = {cur.fetchone()[0]}")
            cur.execute("SELECT has_schema_privilege(%s, 'andon', 'USAGE')", (role,))
            print(f"  has_schema_privilege(<{app} role>, 'andon', 'USAGE') = {cur.fetchone()[0]}")
            cur.execute("SELECT has_table_privilege(%s, 'andon.schema_migrations', 'SELECT')", (role,))
            print(f"  has_table_privilege(<{app} role>, 'andon.schema_migrations', 'SELECT') = {cur.fetchone()[0]}")
            cur.execute("SELECT to_regprocedure('andon.withdraw_stop(bigint)') IS NOT NULL")
            if cur.fetchone()[0]:
                cur.execute("SELECT has_function_privilege(%s, 'andon.withdraw_stop(bigint)', 'EXECUTE')", (role,))
                print(f"  has_function_privilege(<{app} role>, 'andon.withdraw_stop(bigint)', 'EXECUTE') = {cur.fetchone()[0]}")
            else:
                print("  andon.withdraw_stop(bigint) does not exist on this branch yet")
    conn.rollback()
    conn.close()


if __name__ == "__main__":
    main()
