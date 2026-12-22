# Databricks notebook source
# /// script
# [tool.databricks.environment]
# environment_version = "6"
# ///
# MAGIC %md
# MAGIC # Andon Live setup 0: your settings (once)
# MAGIC
# MAGIC Setup builds all the infrastructure and the original app the way the rest of the tutorial works: **build on dev first, check it, then promote to prod.** No laptop and no CLI are needed.
# MAGIC
# MAGIC **Setup, in order** (each notebook ends by telling you the next step):
# MAGIC
# MAGIC | # | Notebook / action | What it does |
# MAGIC |---|---|---|
# MAGIC | 0 | `00_settings` | Your settings, once: catalog and source schema |
# MAGIC | 1 | `01_prepare` | Checks the deployer service principal, creates the synthetic source data |
# MAGIC | | **Deploy dev** | Lakebase project, `dev` branch, dev app (the app waits for the database) |
# MAGIC | 2 | `02_build_dev` | The `andon` database and the lookup lists on dev, and an empty `andon` database on production, ready for the promotion |
# MAGIC | | **Deploy dev** again | The dev app |
# MAGIC | 3 | `03_finish_dev` | Schema `001` on dev, 200 sample stops, the dev app's access, starts the dev app. **You check the dev app** |
# MAGIC | | **Deploy prod** (promote) | Production's compute, deployer role, snapshots, synced lookup lists, prod app |
# MAGIC | 4 | `04_promote_prod` | First-time bootstrap of production: the owner SQL, after you confirm |
# MAGIC | 5 | `05_finish_prod` | Migrations as the deployer, 200 sample stops, access, starts the prod app, Genie Code skills, starting-state check |
# MAGIC
# MAGIC Later, to run the demo again or to remove everything: `06_reset_or_remove` (chapter 06).
# MAGIC
# MAGIC **Deploy** = **Deployments** (the rocket icon on the left) → **Target** → **Deploy** → check the list → **Deploy**.
# MAGIC Run each notebook with **Serverless** and **Run all**. Running one again is safe: every step checks first.

# COMMAND ----------

# MAGIC %md
# MAGIC ## Settings
# MAGIC
# MAGIC Check the values in **Parameters** (the `{ }` icon on the left), change them if you need to, then **Run all**. You only do this once: the other notebooks read what this one saves.
# MAGIC
# MAGIC - `catalog`: a Unity Catalog catalog where you can create schemas. It starts as your workspace's default catalog.
# MAGIC - `source_schema`: the schema for the synthetic source tables. Keep `andon_demo` unless you need another name.

# COMMAND ----------

import os
import sys
from pathlib import Path

ROOT = Path(os.getcwd()).parent
sys.path.insert(0, str(ROOT / "src"))
from andon_lakebase import setup_lib  # noqa: E402

try:
    _default_catalog = spark.sql("SELECT current_catalog()").first()[0]
except Exception:  # noqa: BLE001
    _default_catalog = ""
dbutils.widgets.text("catalog", _default_catalog)
dbutils.widgets.text("source_schema", "andon_demo")

for p in setup_lib.save_settings(ROOT, dbutils.widgets.get("catalog").strip(), dbutils.widgets.get("source_schema").strip()):
    print("saved", p.relative_to(ROOT))
print("\nSettings saved. Next: open setup/01_prepare and Run all.")
