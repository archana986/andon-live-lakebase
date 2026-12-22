# Databricks notebook source
# /// script
# [tool.databricks.environment]
# environment_version = "6"
# ///
# MAGIC %md
# MAGIC # Andon Live setup 3: finish dev and check it
# MAGIC
# MAGIC Applies `migrations/001_init.sql` to `dev` with the dev migrate job, adds the 200 sample line stops (six open), lets the dev app read the lookup lists, and starts the dev app. Then **open the dev app** (the link it prints) and check that the board loads.
# MAGIC
# MAGIC **Next: promote.** **Deploy prod**. It should end with `0 failed`.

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

step("6 schema 001 on dev (andon-live-migrate-dev)")
ok(setup_lib.run_migrate(w, "dev"))

step("6b 200 sample stops on dev (notebooks/seed)")
dbutils.notebook.run("../notebooks/seed", 1800, {"branch": "dev", "catalog": CATALOG, "source_schema": SOURCE_SCHEMA})
ok("dev has the sample stops (the seed only fills an empty table)")

step("7 the dev app can read the lookup lists")
ok(setup_lib.grant_synced_reads(w, "dev"))

step("8 start the dev app")
ok(setup_lib.start_and_deploy_app(w, "dev"))
print(f"\nCheck the dev app now: {setup_lib.app_url(w, 'dev')}")
print("Then promote: Deployments > prod > Deploy (0 failed). Then setup/04_promote_prod.")
