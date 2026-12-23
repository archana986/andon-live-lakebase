# Chapter 01: Setup

**Goal:** build all the infrastructure and the original app in your workspace, the way the rest of the tutorial works: **build on `dev` first, check it, then promote to `production`**. Then look at the running demo once.

**Time:** about 45 minutes, mostly waiting for the apps to start.

**Everything happens in the Databricks workspace.** You need no laptop and no CLI. Each step has a short **Prefer the CLI?** line for people who want it.

| Step | Where | What |
|---|---|---|
| A1 | Workspace | Git folder for this repository |
| A2 | Settings | The deployer service principal |
| A3 | `setup/00_settings` | Your settings, once |
| A4 | `setup/01_prepare` + **Deploy dev** | Source data; the Lakebase project and the `dev` branch |
| A5 | `setup/02_build_dev` + **Deploy dev** | The database and lookup lists on dev; the dev app |
| A6 | `setup/03_finish_dev` | Schema 001 and sample stops on dev; **you check the dev app** |
| A7 | **Deploy prod** | The promotion |
| A8 | `setup/04_promote_prod` | The one-time production bootstrap (a checkpoint) |
| A9 | `setup/05_finish_prod` | Production finished; the starting-state check |

Steps 1.1 to 1.4 then look at the running demo.

### A1 Create the Git folder (workspace)

**Do**

1. Go to **Workspace**, open your home folder, and click the blue **Create** button (top right), then **Git folder**. (The sidebar **New** menu has no Git folder item.)
2. Paste your repository URL. **Git provider** fills in as **GitHub** and **Git folder name** as `andon-live-lakebase`. Click **Create Git folder**.
3. If the dialog says **Authentication needed for cloning**, keep **Link Git account**, click **Link**, approve the Databricks app on GitHub (include this repository), come back, and click **Clone**.

**You should see**

- The folder `andon-live-lakebase` in your home folder, and the branch chip reads `main`.

**If not**

- **Clone** stays greyed out: the Git credential isn't saved yet. Finish step 3, or choose **Personal access token** and paste a GitHub token that can read the repository.

Prefer the CLI? `databricks repos create <repository URL> gitHub --path /Workspace/Users/<you>/andon-live-lakebase`.
Docs: [Git folders](https://docs.databricks.com/aws/en/repos/git-operations-with-repos), [Git credentials](https://docs.databricks.com/aws/en/repos/get-access-tokens-from-git-provider).

### A2 Create the deployer service principal (workspace settings)

Production is changed only by this service principal, never by a person directly.

**Do**

1. Go to **Settings**, **Identity and access**, **Service principals**, and click **Add service principal**.
2. Type `andon-live-deployer`, choose **Add new service principal to account and workspace**, keep the default entitlements (not **Admin**), and click **Add service principal**.
3. Open its **Permissions** tab. You are listed with **Manage** only. Click **Grant access**, pick yourself, add **Use** (keep Manage), and click **Save**.

**You should see**

- The details page with an **Application Id**, and on **Permissions** your row reads **Manage, Use**. The service principal has no secret, and needs none.

**If not**

- The notebooks later say `No service principal named andon-live-deployer`: check the exact name.

Prefer the CLI? `databricks service-principals create --display-name andon-live-deployer`, then grant yourself **Use** in the UI.
Docs: [Service principals](https://docs.databricks.com/aws/en/admin/users-groups/service-principals), [Manage service principals](https://docs.databricks.com/aws/en/admin/users-groups/manage-service-principals).

![The new service principal](images/01_setup/a2_01_deployer_created.png)
![Grant yourself Use](images/01_setup/a2_02_grant_use.png)
![Manage and Use](images/01_setup/a2_03_manage_use.png)

### A3 Your settings, once (`setup/00_settings`)

**Do**

1. Open `setup/00_settings` in the Git folder. Attach **Serverless** and click **Run all**.
2. It creates two settings in **Parameters** (the `{ }` icon on the left): `catalog` (your workspace's default catalog) and `source_schema` (`andon_demo`). If you need another catalog, change it there and click **Run all** again.

**You should see**

- `saved .databricks/andon_settings.json` and two `variable-overrides.json` lines, then `Settings saved. Next: open setup/01_prepare`.

**If not**

- `must be letters, digits and underscores`: fix the value in **Parameters**.

The settings are saved in this Git folder and never committed. Every other notebook, and the **Deploy** button, reads them.

Prefer the CLI? `scripts/setup.sh -p <profile> --catalog <catalog>` does steps A3 to A9 from your computer.

### A4 Prepare, then the first Deploy dev (`setup/01_prepare`)

**Do**

1. Open `setup/01_prepare`, attach **Serverless**, and click **Run all**.
2. **How to deploy:** open any notebook in this Git folder, click **Deployments** (the rocket icon on the left), pick the **Target**, click **Deploy**, check the list of resources, and click **Deploy** again. The output appears in the **Deployment output** panel at the bottom. Use the **dev** target.

**You should see**

- The notebook prints `ok: found it (application id ends ...)` and `ok: source data ready`.
- The deploy creates the **Lakebase project** (Lakebase makes its first branch, `production`, empty), the **`dev` branch** and its compute, and the dev jobs. It ends with `Resources: 7 created, ... 1 failed` and `Failed running "deploy" on "dev" target`. **That is expected.** The one failure is the dev app (`Database .../branches/dev/databases/andon does not exist`): the app waits for the `andon` database that A5 creates. A red **Error deploying bundle** message pops up and a **Diagnose error** button appears: close the message and **don't click Diagnose error**. Go on to A5.

  ![The first Deploy dev: 7 created, 1 failed (the dev app). Expected.](images/01_setup/a4_deploy_dev_expected_failure.png)

**If not**

- **Deploy** is greyed out and the panel says `Could not parse command output`: click **Retry** in the **Bundle resources** box.
- `no value assigned to required variable catalog`: run A3 first.

Prefer the CLI? `databricks bundle deploy -t dev`.

### A5 Build dev, then Deploy dev again (`setup/02_build_dev`)

**Do**

1. Open `setup/02_build_dev` and click **Run all**.
2. **Deploy** the **dev** target again.

**You should see**

- `created the andon database on dev`, `dev has the lookup lists (8 stations, 16 reason codes)`, and `created the andon database on production`. The production database stays empty until the promotion.
- The deploy ends with `0 failed`: the dev app now exists.

Prefer the CLI? `databricks bundle deploy -t dev` after the notebook.

### A6 Finish dev and check it (`setup/03_finish_dev`)

**Do**

1. Open `setup/03_finish_dev` and click **Run all**. It takes a few minutes: it applies schema `001` on dev, adds the 200 sample stops, and starts the dev app.
2. Open the link it prints (**Check the dev app now**). The first time, accept the **Authorize** page.

**You should see**

- The operator page with the **DEV** badge, the stations (Body Shop, General Assembly) and the reasons. The footer reads `Lakebase branch dev · Schema 001`.

**If not**

- The app shows an error about `andon_live`: run the notebook again. The lookup-list grants come after the migration.

This is the point of building on dev first: you check the original app before anything reaches production.

![The dev app, checked before the promotion](images/01_setup/a7_dev_app.png)

### A7 Promote: Deploy prod

**Do**

1. **Deploy** the **prod** target. ** open any notebook in this Git folder, click **Deployments** (the rocket icon on the left), pick the **Target**, click **Deploy**, check the list of resources, and click **Deploy** again. The output appears in the **Deployment output** panel at the bottom.

**You should see**

- About 13 resources created and `0 failed`: production's compute, the deployer's Postgres role, the daily snapshot, the two synced lookup lists from Unity Catalog, the prod jobs and the prod app.

**If not**

- The prod app fails with `database ... andon does not exist`: run `setup/02_build_dev` again (it creates the production database), then deploy again.

Prefer the CLI? `databricks bundle deploy -t prod`.

### A8 The one-time production bootstrap (`setup/04_promote_prod`)

After this step only the deployer service principal changes production.

**Do**

1. Open `setup/04_promote_prod` and click **Run all**. It stops with `STOP: read the SQL above` and prints the **owner SQL**: `migrations/001_init.sql`, one line that records 001, and one `GRANT` that lets the deployer run migrations as `app_schema_owner`. The stop shows as a red error box (`SetupStop: STOP: read the SQL above ...`, the cell says **Last execution failed**) with **Fix error** and **Debug** buttons. **This is the checkpoint, not a failure. Don't click Fix error or Debug.**

   ![The checkpoint: a red SetupStop box. Don't click Fix error.](images/01_setup/a8_stop_checkpoint.png)
2. **Read the SQL first.** Then, in **Parameters**, set `confirm_owner_sql` to `yes`. **Choosing yes applies it right away:** the notebook re-runs by itself and prints the `ok` line below. If it doesn't re-run, click **Run all**. Running it twice is safe.

**You should see**

- `ok: 001_init.sql applied on production and the deployer can SET ROLE app_schema_owner`.

This is a checkpoint on purpose: nothing runs on production until you have read the SQL and said yes.

Prefer the CLI? Run the same SQL in the Lakebase **SQL editor** on `production` (see `docs/SETUP.md`, step 7).

### A9 Finish production (`setup/05_finish_prod`)

**Do**

1. Open `setup/05_finish_prod` and click **Run all**. It takes a few minutes.
2. Open the production app once (**Apps**, `andon-live`) and accept the **Authorize** page.

**You should see**

- Migrations on production run **as the deployer**, the 200 sample stops, both apps' access, the prod app started, the two Genie Code skills installed in your user folder, and finally `ok: Starting state OK`.
- The prod app shows the **PRODUCTION** chip and `Lakebase branch production · Schema 001`.

**If not**

- A `problem:` line names what is missing: fix that item and run the notebook again. Running it again is safe.

![The prod app after setup](images/01_setup/a10_prod_app.png)

## Part B: look at the running demo

These four steps are read-only, except step 1.3, which raises one stop on production so you can see it on the board. That stop is the starting point of the demo. Do them before the gate.

### 1.1 Open the production app

**Do**

1. Go to **Apps**, then **andon-live**, then **Overview**.
2. If the Genie Code side panel opens, close it. It can show old chats.

**You should see**

- The app shows **Running**, `Database: andon`, `Branch: production`, and a line that says when the last deploy completed.

**If not**

- The app is **Stopped**: open it and click **Start**, or run `setup/05_finish_prod` again.

![Production app overview: Running, database andon, branch production](images/01_setup/01.png)

### 1.2 Look at the Lakebase branches

**Do**

1. Go to **Lakebase**, open the project **Andon Live**, then **Branches**.

**You should see**

- Two branches: `production` (Default, with a protected shield), and `dev` (parent `production`).

**If not**

- A direct link to the project says `project not found`: open the project from the project list instead.

![Lakebase branches: production (default, protected) and dev](images/01_setup/02.png)

### 1.3 Raise a stop on production

**Do**

1. Open the operator page of the production app. Choose **Body Shop Station 3**, then **Robot fault or E-stop**, then **RAISE STOP**.

**You should see**

- The page shows the **PRODUCTION** chip and the message `Stop #<number> raised · it is on the board now.` It is `#201`: setup added 200 sample stops, and an **Undo** button is visible for a few seconds.

**If not**

- The first time, the app shows an **Authorize as...** page: accept it, then raise the stop again.

![The stop is raised on production](images/01_setup/04.png)

### 1.4 Open the production board

**Do**

1. Open the production app and go to **Board**. Press **Cmd+Shift+R** (Ctrl+Shift+R on Windows and Linux) to skip the browser cache.

**You should see**

- The counters read **OPEN STOPS**, **OLDEST OPEN**, **ACKNOWLEDGED 0**, and **CLOSED THIS SHIFT**. Your stop from 1.3 is in the list as **OPEN**, with **Close only**. The footer shows schema `001`.

**If not**

- The board looks old or half updated: press Cmd+Shift+R again.

![Production board with the stop from step 1.3](images/01_setup/05.png)

## Check yourself

- Both apps show **Running**, and each footer names its own branch (`dev`, `production`) with schema `001`.
- The production board shows your stop from 1.3 as **OPEN**, with **ACKNOWLEDGED 0**.
- `setup/06_reset_or_remove` with `mode` = `check` prints `Starting state OK` (it changes nothing). Your stop from 1.3 is part of the starting point, and it does not matter how long ago setup ran. Then go straight to chapter 02.

## What can go wrong

- **The first Deploy dev ends with `1 failed`.** Expected: the dev app waits for the database (A5).
- **Deploy is greyed out.** Click **Retry** in the **Bundle resources** box of the Deployments panel.
- **An app opens on an Authorize page.** Accept it once. It is not an error.
- **The board looks like yesterday.** The browser cached the old page. Press Cmd+Shift+R.
- **Starting over in the same workspace.** Run `setup/06_reset_or_remove` with `mode` = `remove`. It purges the Lakebase project, so the name `andon-live` is free again (a deleted project otherwise keeps its name for a while).

Next: [02 Branch the code and the data](02_branch_code_and_data.md).
