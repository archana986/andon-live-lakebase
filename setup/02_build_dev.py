# Databricks notebook source
# /// script
# [tool.databricks.environment]
# environment_version = "6"
# ///
# MAGIC %md
# MAGIC # Andon Live setup 2: build dev
# MAGIC
# MAGIC Creates the `andon` database on `dev` (you are the owner) and loads the two lookup lists the app shows: stations and reason codes. It also creates an **empty** `andon` database on `production` (Lakebase made the branch with the project), so the promotion can bind the prod app and the synced lookup lists to it. Production gets the lists later, as synced tables from Unity Catalog.
# MAGIC
# MAGIC **Next:** **Deploy dev** again. It should end with `0 failed`.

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

step("3 Lakebase branch dev (made by Deploy dev)")
setup_lib.require_branches(w, names=("dev",), deploy_hint="dev")
ok("dev exists")

step("4 database andon on dev")
ok(setup_lib.ensure_database(w, "dev"))

step("5 lookup lists on dev")
ok(setup_lib.load_dev_lookup_lists(w))

step("5b empty andon database on production, ready for the promotion")
ok(setup_lib.ensure_database(w, "production"))

print("\nDone. Next: Deployments > dev > Deploy again (0 failed). Then setup/03_finish_dev.")
