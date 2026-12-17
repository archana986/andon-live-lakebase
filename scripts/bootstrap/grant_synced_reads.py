"""BOOTSTRAP, run by a person: let the app's Postgres role read the synced tables.

Synced tables are owned by a Databricks-managed writer role, so only a member of
databricks_superuser can grant on them. The deployer service principal is not
one, so the migrate job cannot do this. Run it once per branch after the app is
deployed (the app deploy creates the app's Postgres role on its bound branch).

Usage:
  python scripts/bootstrap/grant_synced_reads.py <branch> --profile <cli-profile>

Roles granted: the app that belongs to that branch (andon-live for production,
andon-live-dev for every other branch). Roles missing on the branch are skipped.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "src"))

from databricks.sdk import WorkspaceClient  # noqa: E402

from andon_lakebase import lakebase_conn, migrate_lib  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("branch")
    ap.add_argument("--profile", default=None)
    ap.add_argument("--project", default="andon-live")
    args = ap.parse_args()

    w = WorkspaceClient(profile=args.profile)
    roles = [w.apps.get(name).service_principal_client_id for name in migrate_lib.app_names_for_branch(args.branch)]
    ep = lakebase_conn.primary_endpoint(w, args.project, args.branch)
    print(f"BOOTSTRAP: granting read on synced tables, branch={args.branch}, as {lakebase_conn.current_identity(w)}")
    conn = lakebase_conn.connect(w, ep)
    try:
        migrate_lib.grant_synced_reads(conn, roles)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
