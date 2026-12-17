# Andon Live: branch, build, ship on Lakebase

**Treat your database like code.** Andon Live is a small plant-floor app on Databricks. Operators raise a line stop from a tablet, and supervisors acknowledge and close it on a live board. The database is **Lakebase**, serverless Postgres that branches like Git.

The repo shows one full change loop on a real feature, "a stop must be acknowledged before it can be closed":

1. **Branch** the database in seconds (copy-on-write), next to a Git branch with the same name.
2. **Build** the change with a coding agent (Genie Code) that is kept off production.
3. **Review** the schema diff and the pull request.
4. **Ship** the same numbered migration to dev, then to production.
5. **Recover** from a bad update by branching from a minute before it happened.

![Architecture: the plant floor, the two apps, the Lakebase project with its branches, the jobs, Unity Catalog, the identities, and the Git and deploy path](docs/images/architecture.png)

## Prerequisites

- Databricks CLI 1.17.0 or later, and a workspace with Lakebase (Autoscaling).
- Permission to create a Lakebase project, service principals and a Git folder.
- Python 3 with `venv`, and `git`.
- Your CLI profile. Pass it on every command with `-p <profile>`. The workspace host is never stored in this repo.

## Run it yourself

[`docs/SETUP.md`](docs/SETUP.md) is the one ordered path. The setup script runs it:

```bash
scripts/setup.sh -p <profile> --catalog <catalog> --dry-run    # print the steps, change nothing
scripts/setup.sh -p <profile> --catalog <catalog>              # do it
```

The script stops at the first failure and tells you what to do. The steps that need a person (a service principal, the database, the owner role) print the exact click path or command and stop. Running it again is safe.

Before you start, read the [branch limits](docs/SETUP.md#7-branch-limits): 500 branches per project, 20 active computes, 1 protected branch, and a restore window of 2 to 30 days.

## The demo, in five chapters

Each chapter shows one step of the loop above. The step-by-step text for each chapter is in [`tutorial/`](tutorial/).

| # | Chapter | What you see |
|---|---|---|
| 1 | Branch | A Lakebase branch is ready in seconds, with the same name as the Git branch. |
| 2 | Build | Genie Code writes migration 002 on the feature branch only. Every step needs a person to approve it. |
| 3 | Review | The schema diff between the feature branch and `dev`, next to the pull request. |
| 4 | Ship | The same migration goes to `dev`, then to `production`, through the bundle and the migrate job. |
| 5 | Recover | A bad update on `dev` is undone by a point-in-time branch. Nothing is overwritten. |

The deck is in [`docs/deck.pdf`](docs/deck.pdf).

## Targets

| Target | App | Lakebase branch |
|---|---|---|
| `dev` | `andon-live-dev` | `dev` |
| `prod` | `andon-live` | `production` (protected) |

Migrations are **forward only**: numbered files, never edited after they run, and no down migrations. The migrate job keeps a ledger (`andon.schema_migrations`), so running it again is safe.

## Who connects as whom

- **No passwords anywhere.** Each app and each job has its own service principal, and the platform gives it a short-lived OAuth token (see `app/db.py`).
- **The protected branch stops deletes, and grants stop writes.** Production is written only by the deployer service principal. The dev app role has zero grants on production.
- **Genie Code is kept on feature branches.** Its skills and `AGENTS.md` forbid production, and the database grants enforce it.

## What can go wrong

| Symptom | Cause | Fix |
|---|---|---|
| The Git folder shows the wrong feature, or Genie Code wrote only part of the change | An old `feat-*` branch was picked from the list. | Create the branch from `main`, then run `scripts/reset_demo.py --check-branch feat-<name>`. See [Feature branches](docs/SETUP.md#6-feature-branches). |
| The board still shows the old behaviour after a deploy | The bundle uploads files, but the app runs its old code until you click Deploy. | Click **Deploy** on the app, then run `scripts/reset_demo.py --check-promotion dev`. See [Ship a change](docs/SETUP.md#5-ship-a-change). |
| The board looks stale or half-updated | The browser cached the old JavaScript. | Press **Cmd+Shift+R** (Ctrl+Shift+R on Windows and Linux). |
| A command prints `Log in first` | Your CLI login has expired. | Run `databricks auth login --profile <profile>`, then start again. |
| The board returns 500 `permission denied for schema andon` | The app moved to another branch, and its role there has no grants. | Run the migrate job and `scripts/bootstrap/grant_synced_reads.py` for that branch. |

## Cleanup

Delete the feature, recovery and `ci-pr-*` branches when you are done. Never delete `production` or `dev` this way. The full cleanup order is in [`docs/SETUP.md`](docs/SETUP.md#11-cleanup).

## Synthetic data only

All data in this repo is synthetic. The source tables are created by `notebooks/00_create_source_data.ipynb` with a fixed seed. Nothing here comes from a real plant or customer.

## Repository layout

```
databricks.yml        bundle: variables and the dev / prod targets
resources/            Lakebase project, branches, computes, synced tables, jobs, apps
app/                  FastAPI app: operator view, supervisor board, branches view, db.py (OAuth tokens)
migrations/           numbered, forward-only SQL (001_init.sql, 002_ack.sql on feature branches)
notebooks/            source data, migrate, seed, point-in-time recovery (.ipynb)
src/andon_lakebase/   shared helpers: connections, migrate runner, seed, recovery, reset, CI checks
skills/               Genie Code skills (also in .agents/skills/ for local agents)
AGENTS.md             rules for any coding agent in this repo
scripts/              setup.sh, reset_demo.py, bootstrap steps, PR dry run, private-value scan
tests/                unit tests; tests/integration needs a throwaway branch
docs/                 SETUP.md (the one setup path), images/architecture.png, deck.pdf
.github/workflows/    pull-request dry run on a Lakebase branch
```

## Going to production

This demo runs each step by hand so you can see it. A production setup keeps the same shape and automates it: a pull request creates a branch for the change, the migrations run on that branch, the tests run against it, and the branch is deleted when the pull request closes. The deploy to production runs from CI as a service principal, and the migrate job runs as the deployer. The repo already has the pull-request dry run in `.github/workflows/pr-dry-run.yml`.

**In real use:** keep production in its own Lakebase project. Anything that can create branches in a project needs `CAN_MANAGE` on the whole project, which can also change that project's protected branch. This demo uses one project (`andon-live`) so branching from production data is visible on stage; CI runs in its own isolated project (`andon-live-ci`) with zero permissions on `andon-live`.

## What we simplified

- **One workspace** holds both dev and prod. Best practice is a workspace per environment.
- **The production deploy runs from a laptop** for this demo. See the list above.
- **Polling, not streaming.** The board polls every 2 seconds.
- **Feature status changes.** Check the current status of Lakebase features in the Databricks documentation before you build on them.
