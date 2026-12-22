# Chapter 01: Setup

**Goal:** deploy Andon Live to your workspace, do the person steps that the script cannot do, look at the running demo once, and pass the starting-state gate.

**Time:** most of an hour. The script itself takes a few minutes. Your person steps are the slow part.

Every step is numbered. Do them in order. Setup steps are labeled **A** (one for each action), the running-demo steps keep their numbers, and the chapter ends with the gate.

### A1 Clone the repository and sign in

**Do**

1. Clone your copy of the repository and go into it:

```bash
git clone https://github.com/<you>/andon-live-lakebase.git
cd andon-live-lakebase
```
2. Sign in to the CLI with your profile: `databricks auth login --profile <profile>`. A browser window opens. Finish the sign-in there.
3. Create a virtual environment and install the test requirements:

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
```
4. Run the unit tests. They need no workspace:

```bash
.venv/bin/python -m pytest tests -q --ignore=tests/integration
```

**You should see**

- The browser shows that the CLI login completed.
- The pytest line ends with `passed` and no failures.

**If not**

- A command prints `Log in first: databricks auth login --profile <profile>`: your login expired. Run that command and start again.
- `python3 -m venv` fails: install Python 3 with `venv`, then repeat the command.

### A2 Create the Git folder (a person, once)

**Do**

1. In the workspace, choose **Create**, then **Git folder**.
2. Git repository URL: your GitHub repository. Provider: **GitHub**.
3. Path: `/Workspace/Users/<you>/andon-live-lakebase`.
4. Branch: `main`. Create the folder.

**You should see**

- The Git folder appears at that path, and its branch chip reads `main`.

**If not**

- The workspace cannot read the private repository: save a fine-grained GitHub token that includes the repository, and make it the default for GitHub: `databricks git-credentials update <id> gitHub --is-default-for-provider -p <profile>`. Then create the Git folder again.

### A3 Create the deployer service principal (a person, once)

**Do**

1. Create it with no secret: `databricks service-principals create --display-name andon-live-deployer -p <profile>`.
2. In the workspace, go to **Settings**, then **Identity and access**, then **Service principals**. Open `andon-live-deployer`, then **Permissions**.
3. Give yourself **Use**. Being a workspace admin is not enough: the permission must be set on this service principal.

**You should see**

- The service principal is listed, and your user has **Use** in its permissions.

**If not**

- The setup script stops with exit code 3 and says the deployer does not exist yet. Finish this step and run the script again.

### A4 Run the setup script

**Do**

1. Preview the steps without changing anything: `scripts/setup.sh -p <profile> --catalog <catalog> --dry-run`.
2. Run it: `scripts/setup.sh -p <profile> --catalog <catalog>`.
3. When it stops, read the message. It tells you whether a person step is next. Do that step, then run the same command again. Running it again is safe.

**You should see**

- Each step prints `== <number> <name>`, then `ok: ...` when it passes.
- It stops at the first failure with `STOP: ...`. The exit codes are: **0** every step passed, **3** a person step is needed (the script prints it), **2** wrong arguments or an expired login, **1** a step failed.
- The steps that need a person are A3 (above), A5 (the database) and A6 (the owner role). The script stops at each of them and tells you what to do.

**If not**

- A step fails with exit code 1: fix the error it prints, then run the command again. Do not delete the Lakebase project by hand to get past it.

### A5 Create the andon database on production and dev (a person, once per branch)

**Do**

1. Find your owner role id. It is the last part of the name of your own user's role:

```bash
databricks postgres list-roles projects/andon-live/branches/production -p <profile>
```
2. Create the database on `production`, with that id in place of `<owner-role-id>`:

```bash
databricks postgres create-database projects/andon-live/branches/production --database-id andon \
  --json '{"spec":{"postgres_database":"andon","role":"projects/andon-live/branches/production/roles/<owner-role-id>"}}' \
  -p <profile>
```
3. Do the same for `dev`: use `projects/andon-live/branches/dev` in both places.
4. Run the setup script again.

**You should see**

- The script prints `ok: production has the andon database` and `ok: dev has the andon database`.

**If not**

- The script still stops at step 5: check that you used the id of your own role, not another user's.

### A6 Create the owner role and the schema on production (a person, once)

**Do**

1. In the Lakebase project, open the **SQL editor** on the `production` branch, signed in as the project owner.
2. Open `migrations/001_init.sql` from the repository, copy it, and run it in the editor.
3. Run this statement. The setup script prints the deployer's application id in place of `<deployer application id>`:

```sql
GRANT app_schema_owner TO "<deployer application id>" WITH SET TRUE, INHERIT TRUE;
```
4. Run the setup script again with the flag that says the owner role is ready: `scripts/setup.sh -p <profile> --catalog <catalog> --owner-role-ready`.

**You should see**

- The `GRANT` runs with no error, and the script moves on to the dev app role, the migrations, and the apps.

**If not**

- The editor shows a **Protected Branch** dialog for `production`. That is expected: click **Run query**.
- The role picker in the editor can reset to **Select...** when you switch branch. Pick your role again.

### A7 Open both apps once

**Do**

1. Go to **Apps**. Open `andon-live-dev`, then `andon-live`.
2. The first time, the browser shows an OAuth consent page. Accept it. Then open the operator page and the board of each app.

**You should see**

- Both apps show **Running**.
- The board loads. It shows the **Acknowledge** button only after chapter 04, so do not expect it yet.

**If not**

- An app shows **Stopped**: run `databricks bundle run andon_live -t dev -p <profile>` (and `-t prod` for the production app), then check again.

### A8 Install the Genie Code skills into your user folder

**Do**

1. Preview the copy: `scripts/install-skills.sh -p <profile> --dry-run`.
2. Install them: `scripts/install-skills.sh -p <profile>`. The default is your own user folder. Do not add `--workspace` unless you are a workspace admin and want the copy for everyone.

**You should see**

- The script lists the two skills, `andon-lakebase-dev` and `andon-live-guardrails`, and copies them under your user folder (`/Users/<you>/.assistant/skills/`).

**If not**

- A copy fails: check the profile name, then run the command again. The gate in step C checks the copies against the repository.

## Part B: look at the running demo

These four steps are read-only, except step 1.3, which raises one stop on production so you can see it on the board. That stop is the starting point of the demo. Do them before the gate.

### 1.1 Open the production app

**Do**

1. Go to **Apps**, then **andon-live**, then **Overview**.
2. If the Genie Code side panel opens, close it. It can show old chats.

**You should see**

- The app shows **Running**, `Database: andon`, `Branch: production`, and a line that says when the last deploy completed.

**If not**

- The app is **Stopped**: see A7.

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

1. Open the operator page of the production app. Choose **Weld Cell 3**, then **Robot fault / E-stop**, then **RAISE STOP**.

**You should see**

- The page shows the **PRODUCTION** chip and the message `Stop #<number> raised · it is on the board now.` The number depends on your data (ours was 201), and an **Undo** button is visible for a few seconds.

**If not**

- The first time, the app shows an **Authorize as...** page: accept it, then raise the stop again.

![Operator page with Weld Cell 3 selected](images/01_setup/03.png)
![The stop is raised on production](images/01_setup/04.png)

### 1.4 Open the production board

**Do**

1. Open the production app and go to **Board**. Press **Cmd+Shift+R** (Ctrl+Shift+R on Windows and Linux) to skip the browser cache.

**You should see**

- The counters read **OPEN STOPS**, **OLDEST OPEN**, **ACKNOWLEDGED 0**, and **CLOSED THIS SHIFT**. Your stop from 1.3 is in the list as **OPEN**, with **Close only**. The footer shows schema `001`.

**If not**

- The board looks old or half updated: press Cmd+Shift+R again.

![Production board with the stop from step 1.3](images/01_setup/05.png)

## Part C: the gate

Chapter 02 starts only when the gate passes. It checks the apps, the branches, the Git folder, the bundle variable overrides, and the Genie Code skills.

### C1 Check the starting state

**Do**

1. Export the two values the check needs, then run it:

```bash
export BUNDLE_VAR_catalog=<catalog>
export DATABRICKS_PROFILE=<profile>
scripts/reset-demo.sh --check
```

**You should see**

- The last line reads `Starting state OK`.

**If not**

- The check lists what differs. Fix that one item, then run the check again. Common items: the Git folder is not on `main` (step A2), the Git folder is missing (A2), or an app runs code from before the last bundle deploy. For the app, open it and click **Deploy**.
- The check reports a skill that differs from the repository: run `scripts/install-skills.sh -p <profile>` again (A8).

## Check yourself

- Both apps show **Running**.
- The production board shows your stop from 1.3, with **ACKNOWLEDGED 0** and schema `001`.
- `scripts/reset-demo.sh --check` prints `Starting state OK`.

## What can go wrong

- **The CLI says `Log in first`.** Your login expired. Run `databricks auth login --profile <profile>`.
- **The setup script stops with exit code 3.** That is a person step. The message says which one. Do it, then run the script again.
- **The app opens on an OAuth page.** Accept it once. It is not an error.
- **The board looks like yesterday.** The browser cached the old JavaScript. Press Cmd+Shift+R.
- **The Git folder check fails.** The folder is not on `main`, or it does not exist yet (A2).
- **An app says `Stopped`.** Start it with `databricks bundle run andon_live -t dev -p <profile>`, or the production target.

Next: [02 Branch the code and the data](02_branch_code_and_data.md).
