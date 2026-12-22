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

The step-by-step tutorial is in `tutorial/`. Follow the chapters in order. Each one ends with a check:

- [00 Overview](tutorial/00_overview.md)
- [01 Setup](tutorial/01_setup.md)
- [02 Branch the code and the data](tutorial/02_branch_code_and_data.md)
- [03 The agent builds the feature](tutorial/03_agent_builds_the_feature.md)
- [04 Review and promote](tutorial/04_review_and_promote.md)
- [05 Recover point in time](tutorial/05_recover_point_in_time.md)
- [06 Reset and cleanup](tutorial/06_reset_and_cleanup.md)

To run it in Databricks, import the `.ipynb` of the same name.

The slides are in [docs/deck.pdf](docs/deck.pdf).

Two values, and nothing else is yours to invent. `<profile>` is the Databricks CLI profile you sign in with. `<catalog>` is a Unity Catalog catalog you can create schemas in. Project and app names stay `andon-live`.

```bash
git clone https://github.com/<you>/andon-live-lakebase.git
cd andon-live-lakebase
databricks auth login --profile <profile>

python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest tests -q --ignore=tests/integration

scripts/setup.sh -p <profile> --catalog <catalog> --dry-run
scripts/setup.sh -p <profile> --catalog <catalog>
```

Deploying from the workspace UI instead of the CLI? Set `catalog` once under **Configure variable overrides** in the Deploy dialog. See [Ship a change](docs/SETUP.md#5-ship-a-change).

The script stops at the first failure and tells you what to do. A service principal, the database, and the owner role are person steps: the script prints the exact command and stops. Run it again after each one. The full notes are in [`docs/SETUP.md`](docs/SETUP.md).

Branch limits: [500 branches, 20 computes, 1 protected branch, restore window 2 to 30 days](docs/SETUP.md#7-branch-limits).

## One change

This is the path to prove: a Git branch and a Lakebase branch with the same name, one migration, a pull request, and the CI dry run.

Before using Genie Code on a feature branch, run the pre-flight in [`docs/SETUP.md`](docs/SETUP.md#before-you-paste-the-genie-code-prompt): Genie Code settings, Actions = **Ask first**, no tool marked *Always allow*, do not pick *Only auto-approve this chat*, re-run `scripts/install-skills.sh`, and never run this flow as a job or scheduled task.

```bash
git checkout main && git pull
git checkout -b feat-ack

databricks postgres create-branch projects/andon-live feat-ack \
  --ttl 1d \
  --json '{"spec":{"source_branch":"projects/andon-live/branches/dev"}}' \
  -p <profile>
```

Create `migrations/002_ack.sql` on that branch only. Do not put it on `main`. For the full walk-through (Genie Code, the board UI, and the close-gate constraint), see [Chapter 03](tutorial/03_agent_builds_the_feature.md).

```sql
ALTER TABLE andon.line_stops
  ADD COLUMN IF NOT EXISTS acknowledged_by text,
  ADD COLUMN IF NOT EXISTS acknowledged_at timestamptz;
```

Apply it to the Lakebase branch, then open the pull request:

```bash
databricks bundle run migrate -t dev -p <profile> --params branch=feat-ack
git add migrations/002_ack.sql
git commit -m "002: acknowledge before close"
git push -u origin feat-ack
```

Open a pull request from `feat-ack` into `main`. The workflow `.github/workflows/pr-dry-run.yml` creates Lakebase branch `ci-pr-<number>` in the CI project `andon-live-ci`, applies the migration, runs the branch tests, and posts one comment. It deletes that branch when the pull request closes. Forks with no CI secrets skip the job and stay green. The three secrets and the CI service principal are in [`docs/SETUP.md`](docs/SETUP.md#8-pull-request-dry-run-ci-service-principal).

Check the Git branch before you build on it. It must equal `main`:

```bash
scripts/reset_demo.py --check-branch feat-ack --profile <profile>
```

`OK` means the branch is `main`. `STOP` means an old `feat-ack` was reused. Delete it and create it from `main` again.

## Targets

| Target | App | Lakebase branch |
|---|---|---|
| `dev` | `andon-live-dev` | `dev` |
| `prod` | `andon-live` | `production` (protected) |

Migrations are **forward only**: numbered files, never edited after they run, and no down migrations. The migrate job keeps a ledger (`andon.schema_migrations`), so running it again is safe.

## Who connects as whom

- **No passwords anywhere.** Each app and each job has its own service principal, and the platform gives it a short-lived OAuth token (see `app/db.py`).
- **The protected branch stops deletes, and grants stop writes.** Production is written only by the deployer service principal. The dev app role has zero grants on production.
- **Genie Code is kept on feature branches.** Its skills and `AGENTS.md` forbid production, and the database grants enforce it. In our runs (Dec 2026) Genie Code didn't always show approval cards, even with Ask first. The human gate is the two checkpoints in the skill (review, Accept all, reply `apply`; then check the raw output), plus Accept all for file edits and the database grants for production. The skill on its own is not a security control.

## What can go wrong

| Symptom | Cause | Fix |
|---|---|---|
| The Git folder shows the wrong feature, or Genie Code wrote only part of the change | An old `feat-*` branch was picked from the list. | Create the branch from `main`, then run `scripts/reset_demo.py --check-branch feat-<name>`. See [Feature branches](docs/SETUP.md#6-feature-branches). |
| The board still shows the old behaviour after a deploy | The bundle uploads files, but the app runs its old code until you click Deploy. | Click **Deploy** on the app (one click, no confirmation; the page shows "Last deploy completed N hours ago" until you click it), then run `scripts/reset_demo.py --check-promotion dev`. See [Ship a change](docs/SETUP.md#5-ship-a-change). |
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
tutorial/             step-by-step tutorial notebooks, 00 to 06, with screenshots in tutorial/images/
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

**In real use:** keep production in its own Lakebase project. Anything that can create branches in a project needs `CAN_MANAGE` on the whole project, which can also change that project's protected branch. This demo uses one project (`andon-live`) so branching from production data is visible in a live demo; CI runs in its own isolated project (`andon-live-ci`) with zero permissions on `andon-live`.

## What we simplified

- **One workspace** holds both dev and prod. Best practice is a workspace per environment.
- **The production deploy runs from a laptop** for this demo. See the list above.
- **Polling, not streaming.** The board polls every 2 seconds.
- **Feature status changes.** Check the current status of Lakebase features in the Databricks documentation before you build on them.
