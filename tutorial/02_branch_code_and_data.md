# Chapter 02: Branch the code and the data

**Goal:** create one name in two places. `feat-ack` is a Git branch in the Git folder, and a Lakebase branch of `dev`. Then prove that `feat-ack` has the same data as `dev`, that the dev app cannot write to production, and that production is protected.

**Before you start:** chapter 01 ended with `Starting state OK`. The starting point is the 200 sample stops plus the stop you raised in 1.3 (#201).

The steps are 2.1 to 2.5, then 2.7 and 2.8. Step 2.6 (starting Genie Code) is the first step of chapter 03.

### 2.1 Put the Git folder on main

**Do**

1. Go to **Workspace**, then open the Git folder `andon-live-lakebase`.
2. Click the branch chip (it shows `main`) to open the Git dialog.

**You should see**

- The Git dialog shows **Branch: main**, a short commit id, and **No changed files**.

**If not**

- The Git folder is on another branch: switch it to `main` (chapter 04, step 4.4 explains the two switch and pull dialogs).

Prefer to ask? The Git dialog may show **Did you know? Genie can help with Git**. Click **Try it now**: Genie can create the branch, commit and push, pull, and answer questions about this Git folder's history.

Prefer the CLI? `databricks repos list -p <profile>` shows the Git folder's id. `databricks repos update <id> --branch main -p <profile>` puts it on `main` and pulls.

![The Git folder in the workspace](images/02_branch_code_and_data/01.png)
![Git dialog on main with no changed files](images/02_branch_code_and_data/02.png)

### 2.2 Create the Git branch feat-ack from main

**Do**

1. In the Git dialog, choose **Create Branch**.
2. Branch name: `feat-ack`. **Based on** must read `Branch: main`.
3. Create the branch.

Prefer the CLI? Create the branch on GitHub from a clone (`git push origin main:feat-ack`), then `databricks repos update <id> --branch feat-ack -p <profile>`.

**You should see**

- The dialog title is **Create a branch**, and it says **Based on: Branch: main**.
- The Git folder is now on `feat-ack`.

**If not**

- Never pick an existing `feat-*` branch from the list. An old branch carries an old attempt, and the agent then skips the migration.
- The dialog stays on a loading spinner: close it and open it again.

![Create a branch dialog based on main](images/02_branch_code_and_data/03.png)

### 2.3 Check that feat-ack equals main

**Do**

1. Stay in the Git dialog. The branch chip reads `feat-ack`, and the commit is the same as `main`.
2. Check the commit id next to the branch chip: it is the same as on `main` (switch the chip to `main` and back to compare).

Prefer the CLI? The read-only check `scripts/reset_demo.py --check-branch feat-ack --profile <profile>` prints `OK`.

**You should see**

- The Git dialog shows **Branch: feat-ack**, the same commit as `main`, and **No changed files**.
- The check prints `OK: feat-ack = main (<short commit>)`.

**If not**

- The check prints `STOP: feat-ack is at ..., main is at ...`: the branch is old. Delete the `feat-ack` branch in the Git folder, then create it from `main` again (step 2.2).

![feat-ack in the Git folder, same commit as main](images/02_branch_code_and_data/04.png)

### 2.4 Create the Lakebase branch feat-ack from dev

**Do**

1. Go to **Lakebase**, open **Andon Live**, then **Branches**, then **New Branch**.
2. Name: `feat-ack`. Auto-delete after: **1 day**.
3. **Parent branch**: the dialog defaults to `production`. Change it to **dev**. Keep **Branch data and schema**.
4. Click **Create**. A **Connection details for your new branch** pop-up appears. Click **Close**.
5. Alternative from the terminal, if you prefer the CLI: `databricks postgres create-branch projects/andon-live feat-ack --ttl 1d --json '{"spec":{"source_branch":"projects/andon-live/branches/dev"}}' -p <profile>`.

**You should see**

- The pop-up says the `feat-ack` branch was created and will expire in one day.
- The overview of `feat-ack` shows **Parent branch: dev**, a **primary** endpoint that is **ACTIVE**, and an automatic delete date.

**If not**

- The parent is `production`: do not continue. Delete `feat-ack` (it is not `dev` or `production`, so you may delete it), then create it again with parent `dev`.

![New branch dialog with parent set to dev](images/02_branch_code_and_data/05.png)
![Connection details pop-up after creating the branch](images/02_branch_code_and_data/06.png)
![feat-ack overview: parent dev, expires in one day](images/02_branch_code_and_data/07.png)

### 2.5 Check the dev app's branch page

**Do**

1. Go to **Apps**, open `andon-live-dev`, then the **Branches** tab.

**You should see**

- **DEV**, **This app is bound to dev**, **Schema version 001_init**, **Parent: production**, and no columns or constraints added yet.

**If not**

- The app asks you to **Authorize as...** first: accept it, then open the tab again.

![Dev app Branches page: bound to dev, schema 001_init](images/02_branch_code_and_data/08.png)

### 2.7 Run one query on feat-ack

**Do**

1. Get the dev app's role. It is the app's service principal id. Go to **Apps**, open `andon-live-dev`, and on **Overview** find **About the app**. Copy the **App ID** (a UUID).

   Prefer the CLI?

```bash
databricks apps get andon-live-dev -p <profile> -o json | python3 -c "import json,sys;print(json.load(sys.stdin)['service_principal_client_id'])"
```
2. In Lakebase, open the branch `feat-ack` and then **SQL Editor**. Select all the text (Cmd+A) and replace it. The editor keeps the last text across branches, so clear it first.
3. Paste this query, with the id from the first step in place of `<dev app role>`, and click **Run**:

```sql
SELECT count(*) AS stops,
       CASE WHEN has_table_privilege('<dev app role>', 'andon.line_stops', 'INSERT')
            THEN 'YES' ELSE 'NO' END AS "Can the dev app write here?"
FROM andon.line_stops;
```

**You should see**

- One row. `stops` equals the count on `dev` (200 sample stops), and **Can the dev app write here?** reads **YES**.

**If not**

- A query fails with `SSL connection has been closed unexpectedly`: the connection dropped. Run the query again.
- The query text from the last run is still in the editor: clear it, then paste the query again.

![Query result on feat-ack: 200 stops, the dev app can write](images/02_branch_code_and_data/09.png)

### 2.8 Run the same query on production and read the answer

**Do**

1. In the SQL editor, change the branch to **production**. A banner says **Protected branch**.
2. If the role picker shows **Select...**, choose your role again.
3. Click **Run query** in the **Protected Branch** dialog (it warns that you are about to query a protected branch).

**You should see**

- The result shows **NO** for **Can the dev app write here?**. The stop count is one higher than on `feat-ack`, because you raised a stop in step 1.3. That difference has nothing to do with branching.

**If not**

- No warning appears: check that the branch picker reads `production` before you run.

![Protected branch banner on production](images/02_branch_code_and_data/10.png)
![Production result: the dev app cannot write](images/02_branch_code_and_data/11.png)

## Check yourself

- The Git dialog shows `feat-ack` at the same commit as `main`, with no changed files.
- The Lakebase overview of `feat-ack` shows parent `dev`, with an expiry date.
- On `feat-ack` the stop count equals the count on `dev`, and the dev app can write there.
- On `production` the dev app cannot write.

## What can go wrong

- **An old `feat-*` branch is selected.** It carries an old attempt. Delete it and create it from `main` (2.2 and 2.3).
- **The Lakebase parent is `production`.** The dialog defaults to it. Change it to `dev` before **Create** (2.4).
- **The SQL editor shows an old query.** Select all and replace the text before you run (2.7).
- **The query fails with an SSL error.** A dropped connection. Run the query again.
- **The role picker shows Select...** after you change branch. Pick your role (2.8).

Next: [03 The agent builds the feature](03_agent_builds_the_feature.md).
