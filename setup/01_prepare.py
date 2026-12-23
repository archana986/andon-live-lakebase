# Databricks notebook source
# /// script
# [tool.databricks.environment]
# environment_version = "6"
# ///
# MAGIC %md
# MAGIC # Andon Live setup 1: prepare
# MAGIC
# MAGIC Checks the deployer service principal and creates the synthetic source data in your catalog.
# MAGIC
# MAGIC **Next:** **Deploy dev**. It creates the Lakebase project (Lakebase makes its first branch, `production`, empty), the `dev` branch and its compute, the dev jobs and the dev app. The dev app is expected to **fail** this first time: it waits for the `andon` database that `02_build_dev` creates. The panel shows `7 created ... 1 failed` and a red **Error deploying bundle** message: close it and **don't click Diagnose error**.
# MAGIC
# MAGIC Prefer the CLI? `scripts/setup.sh` runs the same steps from your computer.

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

step("1 deployer service principal (andon-live-deployer)")
ok(f"found it (application id ends {setup_lib.find_deployer(w)[-4:]})")

step(f"2 source data: {CATALOG}.{SOURCE_SCHEMA} (synthetic, kept if it already has rows)")
dbutils.notebook.run("../notebooks/00_create_source_data", 1800,
                     {"catalog": CATALOG, "source_schema": SOURCE_SCHEMA, "overwrite": "no"})
ok("source data ready")

print("\nDone. Next: Deployments > dev > Deploy.")
print("The deploy ends '7 created ... 1 failed' with a red 'Error deploying bundle' message: EXPECTED.")
print("The one failure is the dev app (database andon does not exist yet). Don't click Diagnose error.")
print("Then open setup/02_build_dev.")
