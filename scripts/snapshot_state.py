"""Read-only snapshot of the demo state, to prove two starting states are identical.

Usage: python scripts/snapshot_state.py [--profile P] > state.txt
Compare two snapshots with `diff`, ignoring the last two lines (git commit ids change with each revert).
Every query runs in a READ ONLY transaction.
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from databricks.sdk import WorkspaceClient  # noqa: E402

from andon_lakebase import lakebase_conn, pitr_lib, reset_lib  # noqa: E402

QUERIES = [
    ("columns", "SELECT column_name FROM information_schema.columns WHERE table_schema='andon' AND table_name='line_stops' ORDER BY ordinal_position"),
    ("ledger", "SELECT version FROM andon.schema_migrations ORDER BY 1"),
    ("stops<=200", "SELECT status, count(*) FROM andon.line_stops WHERE stop_id <= 200 GROUP BY 1 ORDER BY 1"),
    ("stops>200", "SELECT count(*) FROM andon.line_stops WHERE stop_id > 200"),
    ("last id", "SELECT last_value FROM andon.line_stops_stop_id_seq"),
    ("open", "SELECT stop_id, station_id, reason_code FROM andon.line_stops WHERE status = 'OPEN' ORDER BY 1"),
    ("constraints", "SELECT conname FROM pg_constraint WHERE conrelid = 'andon.line_stops'::regclass ORDER BY 1"),
    ("withdraw_stop", "SELECT count(*) FROM pg_proc WHERE proname = 'withdraw_stop'"),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default=os.environ.get("DATABRICKS_PROFILE", "DEFAULT"))
    args = ap.parse_args()
    w = WorkspaceClient(profile=args.profile)
    for branch in ("dev", "production"):
        conn = lakebase_conn.connect(w, lakebase_conn.primary_endpoint(w, "andon-live", branch))
        try:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                for label, sql in QUERIES:
                    cur.execute(sql)
                    rows = [r[0] if len(r) == 1 else tuple(r) for r in cur.fetchall()]
                    print(f"{branch} {label}: {rows}")
            conn.rollback()
        finally:
            conn.close()
    print("lakebase branches:", sorted(b.name.rsplit("/", 1)[-1] for b in w.postgres.list_branches(parent="projects/andon-live")))
    print("dev app bound:", pitr_lib.bound_branch(w))
    me = w.current_user.me().user_name
    r = reset_lib.find_git_folder(w, me)
    print("git folder:", [(r.branch, str(r.head_commit_id)[:7])] if r is not None else [])
    heads = subprocess.run(["git", "ls-remote", "--heads", "origin"], cwd=ROOT, capture_output=True, text=True).stdout
    print("origin heads:", " | ".join(" ".join(line.split()[::-1][:1]) for line in heads.splitlines()))


if __name__ == "__main__":
    main()
