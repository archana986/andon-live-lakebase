# Chapter 04: Review and promote

**Goal:** review the schema change and the pull request, merge it into `main`, then ship the same migration to `dev` and then to production. Production is migrated by the deployer service principal, not by you.

**Important:** Lakebase has no merge. Promotion means replaying the same numbered migration on each branch. The schema diff is a UI view of DDL only.

**Before you start:** chapter 03 is done and the pull request is open.

### 4.1 Compare the schemas: feat-ack against dev

**Do**

1. In Lakebase, open `feat-ack`, then **Overview**, then **Schema diff**.
2. **Base** is `dev` and **Compare** is `feat-ack` (the defaults). Click **Compare**.

**You should see**

- **Schema Diff** shows `+ acknowledged_by text`, `+ acknowledged_at timestamp with time zone`, and two new constraints: `line_stops_ack_pair_chk`, and `line_stops_close_requires_ack_chk` (a CHECK that allows a close only when `acknowledged_at` is set, marked `NOT VALID`).

**If not**

- The diff is empty: `feat-ack` has no new migration. Go back to checkpoint 2 in chapter 03.

![Schema diff: the two columns and two constraints](images/04_review_and_promote/01.png)

### 4.2 Review the files in the pull request

**Do**

1. On the pull request, open **Files changed**.
2. Open each file, and mark it as viewed when you have read it.

**You should see**

- The list shows four or five files: `app/static/board.html`, `app/app.py`, `migrations/002_ack.sql`, and the tests. The counter starts at 0 viewed.

**If not**

- A file is missing from the list: the commit was not pushed. Go back to step 3.5.

![Pull request: files changed](images/04_review_and_promote/02.png)

### 4.3 Merge the pull request

**Do**

1. On the **Conversation** tab, click **Merge pull request**, then **Confirm merge**.
2. Leave **Delete branch** alone. Chapter 06 cleans up the feature branches.

Prefer the CLI? `gh pr merge <number> --merge`.

**You should see**

- **Pull request successfully merged and closed.**

**If not**

- There is no **Merge pull request** button: you are signed in with a GitHub account that cannot write to the repository. Switch to the account that owns it.

![Merge box: no conflicts](images/04_review_and_promote/03.png)
![Pull request merged and closed](images/04_review_and_promote/04.png)

### 4.4 Switch the Git folder to main and pull

**Do**

1. In the workspace, open the Git folder. Open the Git dialog. Click the branch chip `feat-ack`, then choose `main`.
2. A dialog asks **Switch to the main branch?** Click **Switch branch anyway**.
3. Click **Pull**. A dialog asks **Proceed with pulling?** Click **Pull anyway**.

Prefer the CLI? `databricks repos update <id> --branch main -p <profile>` switches and pulls in one call.

**You should see**

- The first dialog warns that some workspace assets might exist only on `feat-ack`. The second says that pulling clears outputs.
- The Git dialog shows **Branch: main** with the merge commit, and **No changed files**.

**If not**

- After pull, the commit is still the old one: click **Pull** again.

![Switch to main: the warning dialog](images/04_review_and_promote/05.png)
![Pull: the confirmation dialog](images/04_review_and_promote/06.png)
![Git folder on main after the pull](images/04_review_and_promote/07.png)

### 4.5 Deploy the bundle to dev

**Do**

1. Open `databricks.yml` in the Git folder. Click **Deployments**.
2. Set **Target** to `dev`, then click **Deploy**, then **Deploy** again to confirm.
3. The CLI does the same: `databricks bundle deploy -t dev -p <profile>`.

**You should see**

- **Deploy to dev**, deploying seven resources, all **Update**: the dev app, three jobs, and the Lakebase project, `dev` branch and endpoint.
- **Variable overrides enabled**. The output ends `0 created, 0 changed, 0 deleted, 8 unchanged` and **Finished "deploy" on "dev" target successfully**.

**If not**

- The deploy fails with `no value assigned to required variable catalog`: click **Configure variable overrides** and set `catalog` to your catalog. Running `scripts/reset_demo.py --yes` in chapter 06 writes the same value for you.

![Deployments panel with target dev](images/04_review_and_promote/08.png)
![Deploy to dev dialog](images/04_review_and_promote/09.png)
![Deployment complete for dev](images/04_review_and_promote/10.png)

### 4.6 Apply the migration to dev with the migrate job

**Do**

1. Go to **Workflows**, then **Jobs & Pipelines**. Filter for `andon-live-migrate`, and open `andon-live-migrate-dev`.
2. Click **Run now**.
3. The CLI does the same: `databricks bundle run migrate -t dev -p <profile>`.

**You should see**

- A run with status **Succeeded** and the run branch `dev`. It takes about half a minute.

**If not**

- The run fails: read its output. Do not edit the migration file. Migrations are forward only.

![The migrate job for dev](images/04_review_and_promote/11.png)
![Migrate dev succeeded](images/04_review_and_promote/12.png)

### 4.7 Deploy the dev app, one click

**Do**

1. Go to **Apps**, open `andon-live-dev`, and click **Deploy**. There is no confirmation dialog: one click.

**You should see**

- Before the click: **Last deploy completed** an old time. After it: the app restarts and shows **App started successfully**, then **Running**.

**If not**

- The page still says the last deploy was long ago: you have not clicked **Deploy** yet. Click it.
- The CLI route: `databricks bundle run andon_live -t dev -p <profile>`. Then run `scripts/reset_demo.py --check-promotion dev --profile <profile>`, which prints `OK`.

![Dev app before the deploy: the old code is still running](images/04_review_and_promote/13.png)
![Dev app after the deploy: running the new code](images/04_review_and_promote/14.png)

### 4.8 Reload the dev board

**Do**

1. Open the dev app and go to **Board**. Press **Cmd+Shift+R** (Ctrl+Shift+R on Windows and Linux).

**You should see**

- The **DEV** chip. Every open card has an orange **Acknowledge (NEW)** button, and **Close** is greyed out.

**If not**

- No Acknowledge button: the browser shows the old page, or the app runs old code. Repeat step 4.7, then reload.

![Dev board with an Acknowledge button on each card](images/04_review_and_promote/15.png)

### 4.9 Acknowledge one stop

**Do**

1. On any card, click **Acknowledge**.

**You should see**

- The card shows **ACKNOWLEDGED** and **Acknowledged by Supervisor at** a time. **Close** is now enabled, and the counter reads **ACKNOWLEDGED 1**.

**If not**

- The button does nothing: reload the board with Cmd+Shift+R.

![One stop acknowledged, Close enabled](images/04_review_and_promote/16.png)

### 4.10 Close the acknowledged stop

**Do**

1. On the same card, click **Close**.

**You should see**

- The card leaves the list. **OPEN STOPS** goes down by one, and **CLOSED THIS SHIFT** goes up by one.

**If not**

- Close is greyed out: the stop is not acknowledged. Acknowledge it first (4.9). The migration makes the database refuse a close without an acknowledgement too.

![Stop closed: the counters have moved](images/04_review_and_promote/17.png)

### 4.11 Check the dev branch's schema version

**Do**

1. Open the dev app, then the **Branches** tab.

Prefer the CLI? `scripts/reset_demo.py --check-promotion dev --profile <profile>` prints `OK` when the app runs the new code.

**You should see**

- **This app is bound to dev**, **Schema version 002_ack**, and **Parent: production**.
- It lists the two added columns and the two constraints `line_stops_ack_pair_chk` and `line_stops_close_requires_ack_chk`.

**If not**

- Schema version is still `001_init`: the migrate job for dev did not finish. Check its run in step 4.6.

![Dev Branches page: schema version 002_ack](images/04_review_and_promote/18.png)

### 4.12 Deploy the bundle to production

**Do**

1. Open `databricks.yml`, then **Deployments**. Change **Target** from `dev` to `prod`. The dialog says Production mode.
2. Click **Deploy**, then **Deploy** again to confirm.
3. The CLI does the same: `databricks bundle deploy -t prod -p <profile>`.

**You should see**

- **Deploy to prod**, deploying ten resources, all **Update**: the production app, two jobs, the `production` branch and its endpoint, the deployer role, the daily snapshot schedule, two synced tables and the schema.
- The output ends `0 created, 0 changed, 0 deleted, 13 unchanged` (the count includes permissions), then **Deployment complete**.

**If not**

- The same catalog error as step 4.5: set the catalog under **Configure variable overrides**.

![Deployments panel with target prod](images/04_review_and_promote/19.png)
![Deploy to prod dialog](images/04_review_and_promote/20.png)
![Deployment complete for prod](images/04_review_and_promote/21.png)

### 4.13 Apply the migration to production as the deployer

**Do**

1. Go to **Jobs & Pipelines**, open `andon-live-migrate`, then click **Run now**, then **Run now with different settings**.
2. Click the pencil next to `confirm_prod`, type `yes`, and click **Run**. The branch is `production` and the mode is `apply` (the defaults).
3. The CLI does the same: `databricks bundle run migrate -t prod -p <profile> --params confirm_prod=yes`.

**You should see**

- The run succeeds in about half a minute. Its run-as identity is the service principal `andon-live-deployer`, not you.

**If not**

- The run does not start: check that `confirm_prod` is exactly `yes`.

![The migrate job for production](images/04_review_and_promote/22.png)
![confirm_prod set to yes](images/04_review_and_promote/23.png)
![Migrate production succeeded, run as the deployer](images/04_review_and_promote/24.png)

### 4.14 Deploy the production app, one click

**Do**

1. Go to **Apps**, open `andon-live`, and click **Deploy**. One click, no dialog.

**You should see**

- After the click: the app restarts and shows **App started successfully**, then **Running** on branch `production`.

**If not**

- The page still shows the old deploy time: click **Deploy** again.
- The CLI route: `databricks bundle run andon_live -t prod -p <profile>`.

![Production app before the deploy](images/04_review_and_promote/25.png)
![Production app after the deploy](images/04_review_and_promote/26.png)

### 4.15 Check the production board

**Do**

1. Open the production app and go to **Board**. Press Cmd+Shift+R. Scroll to the footer.

**You should see**

- The **PRODUCTION** chip. Every open card has **Acknowledge (NEW)**, and **Close** is greyed out.
- The footer reads `Lakebase branch production · Schema 002`.

**If not**

- The footer still shows schema 001: the migrate job for production did not finish (step 4.13), or the app runs old code (step 4.14).

![Production board with Acknowledge on each card](images/04_review_and_promote/27.png)
![Production footer: schema 002](images/04_review_and_promote/28.png)

## Check yourself

- On dev and on production, the board has **Acknowledge (NEW)** and **Close** is greyed out until a stop is acknowledged.
- The dev app's branch page reads schema version `002_ack`. The production footer reads schema `002`.
- The pull request is merged into `main`, and the Git folder is on `main`.

## What can go wrong

- **The app shows old code.** It runs the code from before the last bundle deploy. Click **Deploy** on the app, then reload the board with Cmd+Shift+R.
- **The browser shows the old board.** It cached the JavaScript. Press Cmd+Shift+R.
- **The deploy fails with `no value assigned to required variable catalog`.** Set `catalog` under **Configure variable overrides**.
- **The Git folder asks two questions when you switch and pull.** Click **Switch branch anyway**, then **Pull anyway**. Both are expected.
- **The production migrate run did not start.** Check that `confirm_prod` is exactly `yes`.

Next: [05 Recover point in time](05_recover_point_in_time.md).
