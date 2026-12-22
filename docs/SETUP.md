# Setup

This is the one ordered path from an empty Databricks workspace to a running Andon Live. Follow it top to bottom. Every command takes your CLI profile with `-p <profile>` and your catalog with `--catalog <catalog>`. The workspace host is never stored in this repo. After setup, the one-change exercise (a `feat-ack` branch, one migration, a pull request, and the CI dry run) is in the README.

`scripts/setup.sh` runs the automated steps in order and stops at the first failure. Steps that need a person print the exact click path or SQL and stop. Running the script again is safe.

## Prerequisites

- Databricks CLI 1.17.0 or later (`databricks --version`).
- A workspace with Lakebase (Autoscaling) enabled, and permission to create a Lakebase project.
- A Unity Catalog catalog you can create schemas in. Pick its name now; it is `<catalog>` below.
- Permission to create service principals in the workspace.
- A GitHub repository for your copy of this code (a fork or a new repo), and a fine-grained GitHub token that can read it.
- Python 3 with `venv`.

## 1. Clone and sign in

```
git clone https://github.com/<you>/andon-live-lakebase.git
cd andon-live-lakebase
databricks auth login --profile <profile>
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest tests -q --ignore=tests/integration
```

The last command runs the unit tests. They need no workspace.

If any command later prints `Log in first: databricks auth login --profile <profile>`, your login has expired. Run that command and start again.

## 2. Create the Git folder (a person, once)

The reset and check scripts read the code from a Git folder in the workspace. Create it before the setup script:

1. In the workspace, choose **Create**, then **Git folder**.
2. Git repository URL: your GitHub repository. Provider: GitHub.
3. Path: `/Workspace/Users/<you>/andon-live-lakebase`.
4. Branch: `main`.

If the workspace cannot read the private repository, save a fine-grained token that includes the repo as the default credential for GitHub:

```
databricks git-credentials update <id> gitHub --is-default-for-provider -p <profile>
```

## 3. Run the setup script

Preview first, then run it:

```
scripts/setup.sh -p <profile> --catalog <catalog> --dry-run
scripts/setup.sh -p <profile> --catalog <catalog>
```

The script prints each step's name and result. Its steps are:

| # | Step | Who |
|---|---|---|
| 1 | Check the login | script |
| 2 | Find the deployer service principal `andon-live-deployer` | script (a person creates it, see below) |
| 3 | Create the synthetic source data in `<catalog>.andon_demo` | script |
| 4 | `bundle deploy -t prod`: the Lakebase project, the `production` and `dev` branches, the prod app, the synced tables, the jobs | script |
| 5 | Create the `andon` database on `production` and `dev` if it is missing | script checks, a person creates it |
| 6 | `bundle deploy -t dev`: the dev app and the dev jobs | script |
| 7 | Create the owner role and the schema on production | a person, in the SQL editor |
| 8 | Give the dev app role on production zero grants | script |
| 9 | Run the migrate job on `dev` and on `production` | script |
| 10 | Let the app roles read the synced tables | script (needs `databricks_superuser`) |
| 11 | Start both apps | script |
| 12 | Check the starting state | script |

### The steps a person does

**Step 2, the deployer service principal (once).** Create it with no secret, then give yourself the Use permission on it:

```
databricks service-principals create --display-name andon-live-deployer -p <profile>
```

Then go to **Settings**, **Identity and access**, **Service principals**, `andon-live-deployer`, **Permissions**, and give yourself **Use**. Being a workspace admin is not enough. Run the script again.

**Step 5, the `andon` database (once per branch).** The bundle cannot create it yet. Find your owner role id, then create the database on each branch the script names:

```
databricks postgres list-roles projects/andon-live/branches/production -p <profile>
databricks postgres create-database projects/andon-live/branches/production --database-id andon \
  --json '{"spec":{"postgres_database":"andon","role":"projects/andon-live/branches/production/roles/<owner-role-id>"}}' \
  -p <profile>
```

Do the same for `dev`. Use the id of the role for your own user, the last part of its name.

**Step 7, the owner role and schema (once).** In the Lakebase SQL editor, on the `production` branch, as the project owner, run `migrations/001_init.sql`. Then run these statements in the same session. The first records 001 so the migrate job doesn't apply it again; the last lets the deployer run migrations as the owner role:

```
INSERT INTO andon.schema_migrations (version) VALUES ('001_init') ON CONFLICT DO NOTHING;
RESET ROLE;
GRANT app_schema_owner TO "<deployer application id>" WITH SET TRUE, INHERIT TRUE;
```

The setup notebook (`setup/andon_live_setup.ipynb`, part 2) runs all of this for you.

The script prints the deployer application id. Then run the script with `--owner-role-ready`:

```
scripts/setup.sh -p <profile> --catalog <catalog> --owner-role-ready
```

Step 10 needs a member of `databricks_superuser`. If it fails, run `python scripts/bootstrap/grant_synced_reads.py dev --profile <profile>` (and `production`) by hand to see the error.

**Step 12, the Git folder check.** The final check needs the Git folder from step 2 on `main`. If it reports a missing Git folder, create it and run the script again.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Every step passed |
| 2 | Wrong arguments, or the login is missing or expired |
| 3 | A person step is needed. The script prints what to do |
| 1 | A step failed. The message says which one and why |

## 4. Open the apps once

Open `andon-live-dev` and `andon-live` once each from the Apps page. The browser shows an OAuth consent page the first time. Accept it, then open the operator page and the board.

## 5. Ship a change

Use this order after a pull request is merged to `main`. It is the same order for dev and for production:

1. **Git folder.** Switch it to `main` and choose **Pull**. If the dialog asks *Switch to the main branch?*, click **Switch branch anyway**. If it asks *Proceed with pulling?*, click **Pull anyway**.
2. **Bundle deploy.** `databricks bundle deploy -t dev -p <profile>`, then `-t prod` for production. This uploads the files and the jobs. The running app still serves the old code. From the workspace UI, see the note below.
3. **Migrate job.** Run it now: `databricks bundle run migrate -t dev -p <profile>`. For production: `databricks bundle run migrate -t prod -p <profile> --params confirm_prod=yes`. Production runs as the deployer service principal. In the UI: **Run now ▾**, then **Run now with different settings**, click the pencil next to `confirm_prod`, type `yes`, and click **Run**. The run's creator is the deployer service principal, not you.
4. **App Deploy.** On the app's page, click Deploy. It has no confirmation dialog: one click. The page shows *Last deploy completed N hours ago* until you click it. Or run `databricks bundle run andon_live -t dev -p <profile>` (and `-t prod`). Until you do this, the app keeps running the old code.
5. **Board.** Open the board and press **Cmd+Shift+R** (Ctrl+Shift+R on Windows and Linux). This reloads the page without the browser cache.

**UI deploys need the catalog once.** If you deploy from the workspace UI (`databricks.yml`, then Deployments, then Deploy), the Deploy dialog shows **Variable overrides enabled · Configure variable overrides**. Open it and set `catalog` to your catalog. Without it the deploy fails with `no value assigned to required variable catalog`. `scripts/reset_demo.py --yes` writes the same value to `.databricks/bundle/dev/variable-overrides.json` and `.databricks/bundle/prod/variable-overrides.json` in the Git folder, so after a reset there is nothing to set. The UI reads that file; the CLI documentation does not describe it.

Check it:

```
scripts/reset_demo.py --check-promotion dev --profile <profile>
scripts/reset_demo.py --check-promotion prod --profile <profile>
```

Each prints `OK` when the app was deployed after the last bundle deploy. Otherwise it prints `STOP: <app> runs code from before the last bundle deploy; open the app and click Deploy`.

## 6. Feature branches

A feature has one name in Git and in Lakebase, for example `feat-ack`.

1. In the Git folder, create the branch **from `main`**. Never pick an existing `feat-*` branch from the list. An old branch can still carry code from a previous attempt.
2. In Lakebase, create a branch from `dev` with a time-to-live, for example 1 day. In the Lakebase UI, **New Branch** sets the parent to **production** by default. Change it to **dev**. A *Connection details for your new branch* pop-up appears; click **Close**.
3. Check the Git folder before you write code:

   ```
   scripts/reset_demo.py --check-branch feat-ack --profile <profile>
   ```

   It prints `OK: feat-ack = main (<sha7>)`, or `STOP: feat-ack is at <sha7>, main is at <sha7>; delete the branch and create it again`.

Rules for the coding agent live in `AGENTS.md` and `skills/andon-lakebase-dev`. A new feature must start from `main`. If `app/app.py` already has the `/ack` route or `migrations/002_ack.sql` exists, the branch already has the feature and is not a fresh start.

If **Commit & Push** fails once with `Error pushing changes … returned error: 503`, click **Commit & Push** again.

### Before you paste the Genie Code prompt

- Genie Code settings, **Actions**: choose **Ask first**. No tool is marked *Always allow*. On an approval card, do not pick *Only auto-approve this chat*.
- Re-run `scripts/install-skills.sh -p <profile>`. The installed skills in your user folder must match the repo; `scripts/reset_demo.py --check` reports them.
- Never run this flow as a Genie Code job or a scheduled task. Those always auto-approve.

The skills and `AGENTS.md` keep the agent on track. They are guidance, not a security control. In our runs (Dec 2026) Genie Code didn't always show approval cards, even with Ask first. The human gate is the two checkpoints in the skill (review, Accept all, reply `apply`; then check the raw output), plus Accept all for file edits and the database grants for production.

After the agent writes the migration and the app, `scripts/reset_demo.py --check-feature feat-<name>` (read only) confirms the feature branch has the new columns and that `dev` and production do not.

## 7. Branch limits

| Limit | Value |
|---|---|
| Branches per Lakebase project | 500 branches |
| Active computes at once | 20 computes (the default branch does not count) |
| Protected branches | 1 protected branch (`production`) |
| Restore window (point-in-time recovery) | 2 to 30 days (default 7) |
| Branch time-to-live | 1 hour, 1 day, 7 days, a custom value up to 30 days, or never |

Keep feature and recovery branches short-lived. Delete them when you are done.

## 8. Pull-request dry run (CI service principal)

The workflow `.github/workflows/pr-dry-run.yml` runs on every pull request. It runs in its **own** Lakebase project, **`andon-live-ci`**, owned by the CI service principal with **zero permissions on `andon-live`**.

### Why CI lives in its own project

Lakebase permissions are scoped to the **project**, not to individual branches:

| Action | Required Lakebase ACL | Scope |
|---|---|---|
| Create, delete, reset, or update a branch (including branch protection) | `CAN_MANAGE` | Whole project (no branch-level scope) |
| Generate database credentials / connect to a compute | `CAN_USE` | Whole project |
| Create a new Lakebase project | `CAN CREATE` | Automatic for every workspace user and service principal |

Because anything with `CAN_MANAGE` on `andon-live` could also alter or unprotect `production`, the isolation boundary is the **project**. The CI service principal gets no permission on `andon-live` and no Unity Catalog access.

**Visibility note:** Automatic `CAN CREATE` includes viewing projects, listing branches, and viewing branch schemas (so `get_project("projects/andon-live")` succeeds for the CI service principal). With no Postgres role and no `CAN_USE` or `CAN_MANAGE` grant on `andon-live`, it can see the project's metadata and table definitions, like every workspace user, but can't connect or change anything.

### How the workflow runs

1. `scripts/ci/pr_dry_run.py ensure-base`: creates `andon-live-ci` if missing (Postgres 17, smallest scale-to-zero compute), applies `001_init.sql` only on its default branch, and seeds synthetic data directly from `src/andon_lakebase/synth_data.py` (no Unity Catalog). The base branch stays at `001` for good.
2. `scripts/ci/pr_dry_run.py run --pr <number>`: creates `ci-pr-<number>` from the base branch (4-hour TTL), applies all pending migrations (`002+`), runs the branch integration tests, and posts or updates one PR comment with the schema diff against the base.
3. `scripts/ci/pr_dry_run.py delete --pr <number>`: deletes `ci-pr-<number>` when the PR closes (refuses any name that is not `ci-pr-<digits>`).

Create the CI service principal with OAuth M2M and save its values in the repository secrets `DATABRICKS_HOST`, `DATABRICKS_CLIENT_ID` and `DATABRICKS_CLIENT_SECRET`. Never put them in the repo. Forks have no secrets, so the workflow skips with a note and stays green.

**IP access lists:** If your workspace enforces an IP access list, GitHub-hosted `ubuntu-latest` runners use dynamic egress IPs that the workspace will reject (`PermissionDenied: Source IP address ... is blocked by Databricks IP ACL`). Use a self-hosted runner on an allowed network or allowlist the runner's egress IPs; without repository secrets, the workflow skips and stays green.

### Cleanup for CI

When you no longer need the pull-request dry run:

1. Delete the `andon-live-ci` Lakebase project (`databricks postgres delete-project projects/andon-live-ci -p <profile>`).
2. Delete the CI service principal (`databricks service-principals delete <id> -p <profile>`).
3. Remove the repository secrets `DATABRICKS_HOST`, `DATABRICKS_CLIENT_ID` and `DATABRICKS_CLIENT_SECRET` if no other workflow uses them.

## 9. Known limits

| Limit | What happens | What to do |
|---|---|---|
| `postgres_*` bundle resources are Beta | A deploy can stop partway. | Run the same deploy again. |
| The owner role `app_schema_owner` is made with SQL | The API rejects `NO_LOGIN` roles, so it is not a bundle resource. | Step 7 above. |
| The `andon` database is not a bundle resource | A database resource needs a role resource. | Step 5 above. |
| Databases are not tracked by the bundle | `bundle destroy` does not remove them. | They go away with the project. |
| The snapshot schedule's `hour` is Private Preview | Some workspaces may reject it. | Remove the `postgres_snapshot_schedules` block. |
| Computes suspend when idle | The dev compute suspends after its idle timeout (see `resources/lakebase.yml`). The first request can take a few seconds. | Run `scripts/warm.sh` before a demo. |
| A protected branch does not block writes | `production` cannot be deleted or reset, but writes are controlled by Postgres grants. | The dev app role has zero grants on production. |
| Moving an app to another branch drops its grants | The app's role on the new branch has only CONNECT and CREATE. The board returns 500 `permission denied for schema andon`. | Run the migrate job and `scripts/bootstrap/grant_synced_reads.py` for that branch, then `scripts/verify_app_privileges.py <branch>`. |
| Repointing an app to another branch takes about 15 to 50 seconds | The recovery notebook does not print RUNNING. | Wait until Apps shows **Running** for the app (about 15 to 50 s), then reload the board. |
| Synced tables need a person | The deployer service principal cannot grant on them. | Step 10 above. |
| No reset command for branches in CLI 1.17 | You cannot reset a branch from a script. | Use the Lakebase UI (branch, **Reset from parent**) or recreate the branch. Never reset `dev` after the dev app exists, because the reset replaces the app's role. |
| Top-level `permissions` also apply to resources | Deploys print `Warning: ... already has permissions set`. | Expected. Keep the explicit entries. |
| The dev target has no `mode: development` | Job and app names stay as they are, with a `-dev` suffix on the job names. | None. |
| The close rule is `NOT VALID` | Old closed stops without an acknowledgement stay as they are. | Expected. New and updated rows are checked. |
| Expired login in Python scripts | `refresh token is invalid` from a Python script while the CLI still works. | `databricks auth login --profile <profile>`. |
| Deploys run from a laptop | The bundle deploy itself is not automated in this repo. The migrate job already runs as the deployer. | In production, run the deploy from CI. See the README. |

## 10. Reset the demo (demo only)

The reset puts the demo back to its starting state between runs. A real project never resets like this. It reverts the feature on `main` with a revert commit (no history rewrite), deletes the feature and recovery branches, and redeploys. Every bundle command in it needs the catalog:

```
export BUNDLE_VAR_catalog=<catalog>
export GIT_CREDENTIAL_ID=<credential id>   # optional: clone the Git folder with this workspace Git credential
export DATABRICKS_PROFILE=<profile>
scripts/reset-demo.sh                 # dry run: prints what would change
scripts/reset-demo.sh --yes           # apply
scripts/reset-demo.sh --check         # read only: prints "Starting state OK" or what differs
scripts/warm.sh                       # wake both computes before a session
```

## 11. Cleanup

Run these after the demo, in this order:

1. Delete the feature and recovery branches you created (`feat-*`, `recover-*`, `ci-pr-*`). Never delete `production` or `dev` this way.
2. Delete the standalone CI Lakebase project (`andon-live-ci`) if you enabled the PR dry run:

   ```
   databricks postgres delete-project projects/andon-live-ci -p <profile>
   ```

3. Delete the service principals you created (deployer and CI), once nothing uses them:

   ```
   databricks service-principals delete <id> -p <profile>
   ```

4. Remove the Git folder from the workspace.
5. Remove the local `.databricks/` folder. It holds deploy state and the deployer ID.
6. If the project is no longer needed, run `databricks bundle destroy -t prod -p <profile>`. The project has `prevent_destroy`, so remove that line first. The databases go with the project.
