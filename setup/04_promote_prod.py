# Databricks notebook source
# /// script
# [tool.databricks.environment]
# environment_version = "6"
# ///
# MAGIC %md
# MAGIC # Andon Live setup 4: promote to prod, the first time
# MAGIC
# MAGIC Production is protected and, after this, only the deployer service principal changes it. This notebook does the one-time bootstrap a person does once per project, the **owner SQL**: `migrations/001_init.sql`, a line that records 001, and one `GRANT` that lets the deployer run migrations as `app_schema_owner`.
# MAGIC
# MAGIC It is a checkpoint: the first run only **shows** the SQL and stops with a red **SetupStop** box (the cell says *Last execution failed*). **That is the checkpoint, not an error: don't click Fix error or Debug.** **Read the SQL first.** Then set `confirm_owner_sql` to `yes` in **Parameters** (the `{ }` icon). **Choosing yes applies it right away** (the notebook re-runs by itself); if it doesn't, click **Run all**.
# MAGIC
# MAGIC **Next:** `05_finish_prod`.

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

dbutils.widgets.dropdown("confirm_owner_sql", "no", ["no", "yes"])

step("9 Lakebase branch production (adopted by Deploy prod)")
setup_lib.require_branches(w, names=("production",), deploy_hint="prod")
ok("production exists")

step("10 database andon on production (made by 02_build_dev)")
ok(setup_lib.ensure_database(w, "production"))

step("11 owner role on production (once per project)")
DEPLOYER_ID = setup_lib.find_deployer(w)
if dbutils.widgets.get("confirm_owner_sql") != "yes":
    print(setup_lib.owner_sql(ROOT, DEPLOYER_ID))
    stop("read the SQL above. It runs on the production branch as you. To run it, set confirm_owner_sql to yes and Run all again. (This red box is the checkpoint, not an error: do not click Fix error.)")
ok(setup_lib.run_owner_sql(w, ROOT, DEPLOYER_ID))

print("\nDone. Next: setup/05_finish_prod.")
