# Chapter 05: Recover point in time

**Goal:** break the dev data on purpose, then recover it. A recovery branch is a child of the branch the dev app serves, created from a point in time before the damage. The dev app is pointed at it. Production is never touched.

**Before you start:** chapter 04 is done. The dev app runs on the 002 code.

**Serverless first.** In each notebook, choose **Serverless** in the compute picker before you click **Run all**. A terminated cluster from an earlier run makes Run all fail.

### 5.1 Run the bad update on dev

**Do**

1. In the workspace, open the bundle copy of the notebook: `/Workspace/Users/<you>/.bundle/andon-live/dev/files/notebooks/pitr_01_bad_update`.
2. In the compute picker, choose **Serverless**. Then click **Run all**.

**You should see**

- **Finished running 6 cells: 6 succeeded.**
- The target branch is `dev`. The output says `bad update: 5 open stops moved to GA-04`, and records the time of the bad update in UTC.

**If not**

- The run fails with `Cannot run commands because cluster ... is Terminated`: choose **Serverless** in the compute picker, then **Run all** again.

![The bad-update notebook, ready to run on Serverless](images/05_recover_point_in_time/01.png)
![Bad update: six cells succeeded](images/05_recover_point_in_time/02.png)
![Bad update: five stops moved to GA-04](images/05_recover_point_in_time/03.png)

### 5.2 See the damage on the dev board

**Do**

1. Open the dev app, go to **Board**, and press Cmd+Shift+R.

**You should see**

- The **DEV** chip and **OPEN STOPS 5**. **Body Shop** has no open stops, **General Assembly** has five, and the moved cards all show the bad update's text.

**If not**

- The board looks unchanged: the bad update did not run on dev. Go back to 5.1 and check its output.

![Dev board after the bad update](images/05_recover_point_in_time/04.png)

### 5.3 Recover dev into a recovery branch and point the dev app at it

**Do**

1. Open the bundle copy of `pitr_02_recover`: `/Workspace/Users/<you>/.bundle/andon-live/dev/files/notebooks/pitr_02_recover`.
2. Choose **Serverless**, then click **Run all**.
3. Wait until **Apps**, then `andon-live-dev`, shows **Running** (about 15 to 50 seconds). The notebook does not print RUNNING, so check the app page.

**You should see**

- The output reads `Recover dev as it was at <time> UTC into branch recover-<hhmm>`, then `Created: recover-<hhmm>`.
- A cell redeploys the app from the bundle, then prints `andon-live-dev now serves: recover-<hhmm>`.
- The last cell lists the open stops by station, and **Finished running 7 cells: 7 succeeded**.

**If not**

- The app page does not reach **Running** within a minute: read the app's page for the error. Do not run the notebook again, because it creates another recovery branch.
- After the repoint the board returns `500` with `permission denied for schema andon`: the app's role on the new branch has no grants. Run the migrate job, then `scripts/bootstrap/grant_synced_reads.py` for that branch (see `docs/SETUP.md`, section 9).

![The recovery notebook, ready to run on Serverless](images/05_recover_point_in_time/05.png)
![Recovery finished: the dev app serves the recovery branch](images/05_recover_point_in_time/06.png)

### 5.4 Reload the recovered board

**Do**

1. Open the dev app, go to **Board**, and press Cmd+Shift+R.

**You should see**

- The chip and the watermark show **RECOVER-<hhmm>**. **OPEN STOPS** is back to five, spread over the stations again. In our run, Body Shop had four and General Assembly had one.
- **Acknowledge (NEW)** is still on every card.

**If not**

- The board still shows the damage: wait until the app shows **Running** in Apps (5.3), then reload.

![Dev board on the recovery branch](images/05_recover_point_in_time/07.png)

### 5.5 See the recovery branch in Lakebase

**Do**

1. Go to **Lakebase**, then **Projects**. Search for `andon`, open **Andon Live**, then **Branches**.

**You should see**

- Four branches: `production` (Default, protected), `dev` (parent `production`), `feat-ack` (parent `dev`), and `recover-<hhmm>` (parent `dev`). Open `feat-ack` or `recover-<hhmm>` to see its expiry date on the overview.

Prefer the CLI? `databricks postgres list-branches projects/andon-live -p <profile>`.

**If not**

- A direct URL to the project says `project not found`: go through the project list instead.

![Lakebase branches including the recovery branch](images/05_recover_point_in_time/08.png)

### 5.6 Check the dev app's binding

**Do**

1. Open the dev app, then the **Branches** tab. Reload the page.

**You should see**

- **This app is bound to recover-<hhmm>**, **Parent: dev**, and the schema version `002_ack`.
- Under the added columns and constraints: **Comparison not available (this app cannot read dev)**. That is expected: the app's role has no grants on `dev`.
- The footer shows the Lakebase branch `recover-<hhmm>`.

**If not**

- The app is still bound to `dev`: the repoint did not finish. Wait for **Running** in Apps, then reload.

![Dev app bound to the recovery branch](images/05_recover_point_in_time/09.png)

## Check yourself

- The dev board shows the recovered data (five open stops, spread over the stations), not the bad update.
- The dev app's Branches page says it is bound to `recover-<hhmm>`.
- The production board is unchanged: it does not show the bad update.

## What can go wrong

- **Run all fails with `Terminated`.** Choose Serverless in the compute picker, then run again.
- **The app repoint is slow.** It takes 15 to 50 seconds. Wait for **Running** in Apps before you reload the board.
- **The notebook shows no RUNNING.** That is expected. Check the app page.
- **The board returns 500 `permission denied for schema andon`.** The app's role on the new branch has no grants. Run the migrate job and the grants script for that branch.
- **The board shows the old data.** The browser cached it. Press Cmd+Shift+R.
- **The direct project URL says not found.** Open the project from the Lakebase project list.

Next: [06 Reset and cleanup](06_reset_and_cleanup.md).
