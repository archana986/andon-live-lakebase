#!/usr/bin/env python3
"""One setup step for scripts/setup.sh (the CLI route). Same code as the setup notebooks (src/andon_lakebase/setup_lib.py).

Usage: python scripts/setup_step.py <step> --profile P [--catalog C] [--source-schema S]
Steps: build-dev, finish-dev, owner-sql-show, owner-sql, finish-prod, check
Exit codes: 0 ok, 3 a person step is needed (the message says which), 1 a step failed.
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from databricks.sdk import WorkspaceClient  # noqa: E402

from andon_lakebase import setup_lib  # noqa: E402
from andon_lakebase.setup_lib import SetupStop  # noqa: E402


def ok(msg):
    print(f"   ok: {msg}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["build-dev", "finish-dev", "owner-sql-show", "owner-sql", "finish-prod", "check"])
    ap.add_argument("--profile", required=True)
    ap.add_argument("--catalog", default="")
    ap.add_argument("--source-schema", default="andon_demo")
    a = ap.parse_args()
    w = WorkspaceClient(profile=a.profile)
    me = w.current_user.me().user_name
    try:
        if a.step == "build-dev":
            setup_lib.require_branches(w, names=("dev",), deploy_hint="dev")
            ok(setup_lib.ensure_database(w, "dev"))
            ok(setup_lib.load_dev_lookup_lists(w))
            ok(setup_lib.ensure_database(w, "production"))
        elif a.step == "finish-dev":
            ok(setup_lib.run_migrate(w, "dev"))
            ok(setup_lib.run_seed(w, "dev", a.catalog, a.source_schema))
            ok(setup_lib.grant_synced_reads(w, "dev"))
            ok(setup_lib.start_and_deploy_app(w, "dev"))
            print(f"   check the dev app: {setup_lib.app_url(w, 'dev')}")
        elif a.step == "owner-sql-show":
            print(setup_lib.owner_sql(ROOT, setup_lib.find_deployer(w)))
        elif a.step == "owner-sql":
            ok(setup_lib.run_owner_sql(w, ROOT, setup_lib.find_deployer(w)))
        elif a.step == "finish-prod":
            ok(setup_lib.ensure_dev_app_role(w))
            ok(setup_lib.run_migrate(w, "production"))
            ok(setup_lib.run_seed(w, "production", a.catalog, a.source_schema))
            ok(setup_lib.record_baseline(w, ROOT))
            ok(setup_lib.grant_synced_reads(w, "production"))
            ok(setup_lib.start_and_deploy_app(w, "prod"))
            for p in setup_lib.install_skills_remote(w, ROOT, me):
                ok(f"installed {p}")
        elif a.step == "check":
            problems = setup_lib.starting_state(w, ROOT, skills_remote=True)
            for p in problems:
                print("   problem:", p)
            if problems:
                return 1
            ok("Starting state OK")
    except SetupStop as e:
        print(f"   STOP: {e}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
