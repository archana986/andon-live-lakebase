# Databricks notebook source
# /// script
# [tool.databricks.environment]
# environment_version = "6"
# ///
# MAGIC %md
# MAGIC # Andon Live 6: reset the demo, or remove everything
# MAGIC
# MAGIC **Demo only.** A real project never resets like this.
# MAGIC
# MAGIC Pick a `mode` in **Parameters** (the `{ }` icon), type the same word (`reset` or `remove`) in `confirm`, then **Run all**:
# MAGIC
# MAGIC | mode | What it does |
# MAGIC |---|---|
# MAGIC | `check` | Read only. Says whether the demo is at its starting state (the default) |
# MAGIC | `reset` | Back to the end of setup, to run the demo again: deletes the feature and recovery branches, undoes `002` on dev and production, puts the 200 sample stops back |
# MAGIC | `remove` | Deletes everything setup made: both apps, the jobs, the synced tables, the Lakebase project (purged, so you can run setup again), the two schemas, the deploy state, your saved settings, the two Genie Code skills in your user folder. Keeps this Git folder, its Git credential and the deployer service principal. CLI: `scripts/reset_demo.py --remove <catalog> --profile <profile>` |
# MAGIC
# MAGIC **Before `reset`** (the code part, in GitHub and the Git folder): on GitHub, open the merged `feat-ack` pull request and click **Revert**, merge the revert, and delete the `feat-ack` branch. Then in this Git folder switch to `main` and **Pull**.
# MAGIC
# MAGIC **After `reset`:** **Deploy dev**, then **Deploy prod** (the apps go back to the code on `main`, and the prod app back to the `production` branch after chapter 05). Then run this notebook with `mode` = `check`.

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

dbutils.widgets.dropdown("mode", "check", ["check", "reset", "remove"])
dbutils.widgets.text("confirm", "")
MODE = dbutils.widgets.get("mode")
# Type the mode's name to confirm, so an old confirmation never runs a different mode
# (changing a parameter re-runs this cell right away).
if MODE != "check" and dbutils.widgets.get("confirm").strip() != MODE:
    stop(f"mode {MODE} changes things. Type {MODE} in the confirm parameter, then Run all again.")

if MODE == "reset":
    step("R1 feature and recovery branches")
    gone = setup_lib.delete_extra_branches(w)
    ok(f"deleted {', '.join(gone)}" if gone else "none to delete")

    step("R2 undo 002 (the Acknowledge feature) on dev and production")
    for br in ("dev", "production"):
        ok(setup_lib.run_migrate(w, br, mode="reset") if setup_lib.has_002(w, br) else f"{br} has no 002")

    step("R3 the 200 sample stops")
    for br in ("dev", "production"):
        ok(setup_lib.restore_stops(w, br, ROOT))
    print("\nReset done. Next: Deployments > dev > Deploy, then Deployments > prod > Deploy. Then run this notebook with mode = check.")

elif MODE == "remove":
    step("X1 remove everything setup made")
    for item in setup_lib.remove_everything(w, CATALOG, SOURCE_SCHEMA, ME, ROOT):
        ok(f"deleted {item}")
    print("\nRemoved. The Git folder and andon-live-deployer are still there: delete them by hand if you are done.")

step("C starting state")
if MODE == "remove":
    print("   skipped (everything was removed)")
else:
    problems = setup_lib.starting_state(w, ROOT)
    for p in problems:
        print("   problem:", p)
    if extra := setup_lib.extra_branches(w):
        print("   problem: extra branches:", ", ".join(extra))
    if problems or extra:
        stop("not at the starting state yet (see above).")
    ok("Starting state OK")
