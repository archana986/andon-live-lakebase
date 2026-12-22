# Andon Live: tutorial overview

This tutorial walks you through one real change to a small plant-floor app on Databricks. You build it in your own workspace, step by step, with nobody else at your side.

The change: **a stop must be acknowledged before it can be closed.** Operators raise a line stop from a tablet. Supervisors acknowledge it and then close it on a live board. The database is Lakebase, serverless Postgres that branches like Git.

Read the chapters in order. Each one ends with **Check yourself**. Do not start the next chapter until the check passes.

## What you build

1. **Branch** the database in seconds (copy-on-write), next to a Git branch with the same name.
2. **Build** the change with a coding agent (Genie Code), kept off production by its skills and by the database grants.
3. **Review** the schema diff and the pull request.
4. **Ship** the same numbered migration to dev, then to production.
5. **Recover** from a bad update by branching from a minute before it happened.

The architecture, in one picture:

![Architecture: the plant floor, the two apps, the Lakebase project with its branches, the jobs, Unity Catalog, the identities, and the Git and deploy path](../docs/images/architecture.png)

Slides for the same story are in [docs/deck.pdf](../docs/deck.pdf). They are optional.

## Who it's for

You have this repository and nothing else. You do not need a walkthrough from anyone. Every chapter gives you:

- **Do**: the click path or the exact command.
- **You should see**: the text you should read on the screen.
- **If not**: what to do when the screen differs.

Commands use placeholders, never real values:

- `<profile>`: your Databricks CLI profile, only for the optional "Prefer the CLI?" lines.
- `<catalog>`: a Unity Catalog catalog you can create schemas in.
- `<you>`: your user name in the workspace, as it appears in the path `/Workspace/Users/<you>/`.

Run every command from the root of the repository (the folder that contains `databricks.yml`).

## Before you start

- Optional, for the "Prefer the CLI?" lines: Databricks CLI 1.17.0 or later.
- A workspace with Lakebase (Autoscaling) enabled, and permission to create a Lakebase project.
- A Unity Catalog catalog you can create schemas in.
- Permission to create service principals in the workspace.
- A GitHub repository for your copy of this code (a fork or a new repository), and a fine-grained GitHub token that can read it.
- Python 3 with `venv`, and `git`.

Nothing in this tutorial changes real data. All data is synthetic. The source tables come from `notebooks/00_create_source_data.ipynb` with a fixed seed.

## The four identities

You will meet these identities. Knowing which one does what makes the errors make sense.

- **You.** Your Databricks user. You click in the UI and run the setup notebooks.
- **The deployer service principal, `andon-live-deployer`.** It runs the production migration. You create it once and give yourself the **Use** permission on it.
- **The app service principals.** Each app and each job has its own. The bundle creates them. The dev app's role has **zero grants on production**, so the dev app cannot write to production.
- **The CI service principal.** Only for the pull-request dry run. It is optional. Chapter 03 mentions it.

## The chapters

| Chapter | What you do |
|---|---|
| [01 Setup](01_setup.md) | Build the infrastructure and the original app on dev, check it, promote to prod, all from the setup notebooks. It ends with `Starting state OK`. |
| [02 Branch the code and the data](02_branch_code_and_data.md) | One name, two branches: `feat-ack` in Git and in Lakebase, and proof that it is isolated. |
| [03 The agent builds the feature](03_agent_builds_the_feature.md) | Genie Code writes the migration and the app change. Two checkpoints stop it before anything is applied. |
| [04 Review and promote](04_review_and_promote.md) | Schema diff, pull request, merge, then dev, then production as a service principal. |
| [05 Recover point in time](05_recover_point_in_time.md) | Break dev on purpose, recover it into a new branch, and point the app at it. |
| [06 Reset or remove](06_reset_and_cleanup.md) | Put the demo back to its starting state, and clean up what you created. |

To run it in Databricks, import the notebook of the same name from `tutorial/databricks/`.
