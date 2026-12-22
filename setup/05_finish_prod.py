# Databricks notebook source
# /// script
# [tool.databricks.environment]
# environment_version = "6"
# ///
# MAGIC %md
# MAGIC # Andon Live setup 5: finish prod and check the starting state
# MAGIC
# MAGIC Runs the migrations on production as the deployer, adds the same 200 sample stops, gives both apps their access, starts the prod app, installs the Genie Code skills in your user folder and checks the starting state.
# MAGIC
# MAGIC **Next:** open both apps once (Apps → `andon-live-dev`, then `andon-live`) and accept the consent page. Then chapter 01, part B.

# COMMAND ----------

# MAGIC %md
# MAGIC ## Install the Postgres driver
# MAGIC
# MAGIC The serverless runtime does not ship `psycopg`. The SDK needs 0.81.0 or later for the Lakebase API.

# COMMAND ----------

# MAGIC %pip install "psycopg[binary,pool]" "databricks-sdk>=0.81.0" --upgrade --quiet

# COMMAND ----------

dbutils.library.restartPython()

# COMMAND ----------

# MAGIC %md
# MAGIC ## Connect and read your settings
# MAGIC
# MAGIC Runs as you. The settings come from `00_settings` (saved in this Git folder, not committed).

# COMMAND ----------

import os
import sys
from pathlib import Path

from databricks.sdk import WorkspaceClient

ROOT = Path(os.getcwd()).parent
sys.path.insert(0, str(ROOT / "src"))
from andon_lakebase import setup_lib  # noqa: E402
from andon_lakebase.setup_lib import SetupStop  # noqa: E402

w = WorkspaceClient()
ME = w.current_user.me().user_name
SETTINGS = setup_lib.load_settings(ROOT)
CATALOG, SOURCE_SCHEMA = SETTINGS["catalog"], SETTINGS["source_schema"]


def step(title):
    print(f"\n== {title}")


def ok(msg):
    print(f"   ok: {msg}")


def stop(msg):
    raise SetupStop(f"STOP: {msg}")


print(f"catalog {CATALOG}, source schema {SOURCE_SCHEMA}")

# COMMAND ----------

step("12 dev app role on production (zero grants: the dev app must not read production)")
ok(setup_lib.ensure_dev_app_role(w))

step("13 migrations on production, as the deployer (andon-live-migrate)")
ok(setup_lib.run_migrate(w, "production"))

step("13b 200 sample stops on production (notebooks/seed, as you, once)")
dbutils.notebook.run("../notebooks/seed", 1800,
                     {"branch": "production", "confirm_prod": "yes", "catalog": CATALOG, "source_schema": SOURCE_SCHEMA})
ok("production has the sample stops")
ok(setup_lib.record_baseline(w, ROOT))

step("14 the prod app can read the synced lookup lists")
ok(setup_lib.grant_synced_reads(w, "production"))

step("15 start the prod app")
ok(setup_lib.start_and_deploy_app(w, "prod"))

step("16 Genie Code skills in your user folder")
for path in setup_lib.install_skills(ROOT, ME):
    ok(f"installed {path}")

step("17 starting state")
problems = setup_lib.starting_state(w, ROOT)
if problems:
    for p in problems:
        print("   problem:", p)
    stop("the starting state is not right yet (see above). Fix it, then run this notebook again.")
ok("Starting state OK")
print("\nSetup finished. Open both apps once (Apps > andon-live-dev, then andon-live) and accept the consent page.")
