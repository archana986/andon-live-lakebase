# Chapter 03: The agent builds the feature

**Goal:** let Genie Code write the migration, the app change and a test on `feat-ack`. Stop it at two checkpoints. Check the result yourself. Then commit, push, and open the pull request.

**The rule of this chapter:** nothing is applied to Lakebase until you reply `apply` at checkpoint 1. The checkpoints are the gate. Do not rely on approval cards.

**Before you start:** chapter 02 is done (`feat-ack` is on `feat-ack` in Git, and Lakebase `feat-ack` exists with parent `dev`).

**Pre-flight: Genie Code settings.** Set **Actions** to **Ask first**. No tool may be marked **Always allow**. Never choose **Only auto-approve this chat**. Never run this flow as a Genie Code job or a scheduled task: those always auto-approve. Step 2.6 below sets Actions.

### 2.6 Start Genie Code on feat-ack

**Do**

1. Open the Git folder page. In the Genie Code side panel, choose **More options**, then **Genie Code settings**, then **Actions**.
2. Choose **Ask first** ("Approve each tool before it runs"). Leave **Auto-approve** unselected. Close the settings.
3. Open Genie Code full page, then start a **New chat**. Close the chat bar if it lists other chats.
4. Paste this prompt exactly, then click the **Submit** arrow (not Enter):

```text
On branch feat-ack ONLY: add acknowledged_by and acknowledged_at to andon.line_stops, add an Acknowledge button on the supervisor board, block Close until a stop is acknowledged. Write the change as migrations/002_ack.sql, apply it to feat-ack, and prove it with a test.
```

**You should see**

- Settings show **Actions: Ask first · Approve each tool before it runs.**
- The new chat starts a plan of about six or seven steps: install packages and check the Git branch, ensure the Lakebase branch exists, write `migrations/002_ack.sql`, edit `app.py`, `board.html` and add a test, then **CHECKPOINT 1**, then apply and run the test, then **CHECKPOINT 2**.

**If not**

- The prompt did not paste: click into the input, paste again, then click the Submit arrow.
- The chat shows an old attempt: start a new chat. Never reuse an old chat.

![Genie Code Actions set to Ask first](images/03_agent_builds_the_feature/01.png)
![The prompt in a new Genie Code chat](images/03_agent_builds_the_feature/02.png)
![The plan has started](images/03_agent_builds_the_feature/03.png)

### 3.1 Watch the agent work, and allow approval cards one at a time

**Do**

1. Watch the plan. The agent checks that the Git folder is on `feat-ack`, reads the Lakebase ledger, writes `migrations/002_ack.sql`, edits `app/app.py` and `app/static/board.html`, and adds tests. It takes about four minutes.
2. Approval cards appear (for example: install packages, check the Git branch, create or reuse the Lakebase branch, a read-only schema check). Read the tool name on each card and click **Allow** for that one tool only. Never choose **Always allow** or **Only auto-approve this chat**: both sit in the **Approval options** menu next to **Allow**.

**You should see**

- Lines such as `Git branch matches.`, `Edited app.py`, `Edited board.html`, and `Created test_ack_on_branch.py`.
- Each card names one tool. Nothing is applied to Lakebase before checkpoint 1, whatever you allow here.

**If not**

- The agent stops with an error before checkpoint 1: read the message. Do not reply `apply`. Ask it to fix the error, or start again from chapter 02 with the reset in chapter 06.

![A tool step in the plan](images/03_agent_builds_the_feature/04.png)
![The agent edits files](images/03_agent_builds_the_feature/05.png)

### 3.1a CHECKPOINT 1: review the files, click Accept all, reply apply

**Do**

1. When the agent stops, its message starts with `CHECKPOINT 1`. It says that nothing has run against Lakebase yet.
2. From the terminal, check that the migration is not applied yet: `scripts/reset_demo.py --check-feature feat-ack --profile <profile>`. A `FAIL` that says `feat-ack is missing acknowledged_by, acknowledged_at` is correct here.
3. In the Git folder, open the **Changes** list in the Git dialog and read the diffs.
4. Click **Accept all**.
5. In the Genie Code chat, type `apply` and click **Submit**.

**You should see**

- The check prints `FAIL` and exits with code 1, because nothing has been applied yet.
- After you reply, the agent says `Target branch: feat-ack. Applying 002_ack.sql there only.`
- The **Accept all** button is gone. The changed files are about five: `app.py`, `board.html`, `migrations/002_ack.sql`, a new integration test, and `test_app_on_branch.py` in our run.

**If not**

- The agent applied the migration before you replied: stop. Do not continue. Note it, and reset with chapter 06 before you run the demo again.
- The diffs look wrong: do not click **Accept all**. Reply with what to change, then review again.

![Checkpoint 1: review, Accept all, then apply](images/03_agent_builds_the_feature/06.png)
![Checkpoint 1 message at the top of the chat](images/03_agent_builds_the_feature/07.png)
![The changed files after Accept all](images/03_agent_builds_the_feature/08.png)

### 3.2 CHECKPOINT 2: read the raw output, then verify

**Do**

1. Wait for the agent to finish applying. It takes about a minute.
2. Read its output. It should print the apply result, the test summary lines, and the table rows it compared on `feat-ack` and on `dev`. Then it stops with `CHECKPOINT 2`.
3. From the terminal, run the verify check: `scripts/reset_demo.py --check-feature feat-ack --profile <profile>`.
4. When the check prints `ok`, reply `verify` in the Genie Code chat.

**You should see**

- The apply result lists `002_ack` as applied to `feat-ack` only. The test summary has no failures (in our run: 8 passed in the new integration test and 25 passed in the app tests).
- The check prints `ok feat-ack has acknowledged_by, acknowledged_at; dev and production do not`.

**If not**

- The check fails with `SSL connection has been closed unexpectedly`: a transient drop. Run it again. It printed `ok` on the second try in our run.
- The check says `dev` has the new columns: stop. `dev` must not have them until you promote the change in chapter 04.

![Checkpoint 2: the raw apply output and test lines](images/03_agent_builds_the_feature/09.png)
![Checkpoint 2 message at the top of the chat](images/03_agent_builds_the_feature/10.png)

### 3.3 Check the new table on feat-ack

**Do**

1. In Lakebase, open the branch `feat-ack`, then **Tables**. Open the schema `andon`, then the table `line_stops`, then **Structure**.

**You should see**

- Nine columns. The last two are `acknowledged_by` (text) and `acknowledged_at` (timestamp with time zone).
- A check constraint that says both columns are empty together or set together.

**If not**

- The Tables view opens `public.databricks_auth_metrics`: choose `andon`, then `line_stops`.

![line_stops on feat-ack: nine columns](images/03_agent_builds_the_feature/11.png)

### 3.4 Review the changes in the Git folder

**Do**

1. In the Git folder, open the Git dialog, then **Changes**.

**You should see**

- Four or five changed files. They are `app/app.py`, `app/static/board.html`, the new `migrations/002_ack.sql`, and the tests. Our run changed five: it also updated `tests/integration/test_app_on_branch.py`.

**If not**

- A file outside `app/`, `migrations/` or `tests/` changed: do not commit. The agent should edit only those folders. Ask it to revert that file, then review again.

![The changed files in the Git dialog](images/03_agent_builds_the_feature/12.png)

### 3.5 Commit and push to feat-ack

**Do**

1. In the Git dialog, type the commit message `002: acknowledge before close`.
2. Click **Commit & Push**.

Prefer the CLI? From a clone on `feat-ack`: `git commit -am "002: acknowledge before close" && git push`.

**You should see**

- A message says `Successfully committed and pushed changes to branch "feat-ack"`, with a **Create a pull request** link. The changed-files list is empty.

**If not**

- The push fails with `Error pushing changes ... returned error: 503`: click **Commit & Push** once more.
- The button is disabled: it turns on a few seconds after the diff loads.

![Commit message in the Git dialog](images/03_agent_builds_the_feature/13.png)
![Pushed to feat-ack](images/03_agent_builds_the_feature/14.png)

### 3.6 Open the pull request

**Do**

1. On GitHub, open the repository's **Compare** page for `main...feat-ack`. Click **Create pull request**.
2. The title is `002: acknowledge before close`. Add a short description, then click **Create pull request**.

**You should see**

- **Able to merge**, one commit, and the files changed (four or five).
- No checks run on the pull request: this repo ships no CI workflow. To check every pull request on its own Lakebase branch automatically, see [docs/SETUP.md, section 8](../docs/SETUP.md#8-optional-add-your-own-pull-request-check).

**If not**

- GitHub shows a 404 page: you are signed in with an account that cannot see the repository. Switch to the GitHub account that owns it, then open the page again.

![GitHub compare page for main and feat-ack](images/03_agent_builds_the_feature/15.png)
![The open pull request form](images/03_agent_builds_the_feature/16.png)
![The open pull request](images/03_agent_builds_the_feature/17.png)

## Check yourself

- From the terminal, `scripts/reset_demo.py --check-feature feat-ack --profile <profile>` prints `ok`.
- The Lakebase branch `feat-ack` has `acknowledged_by` and `acknowledged_at` on `line_stops`. `dev` does not.
- The Git changes are four or five files, all in `app/`, `migrations/` or `tests/`.
- A pull request from `feat-ack` into `main` is open.

## What can go wrong

- **An approval card appeared.** Read the tool name. Click **Allow** for that one tool only. Never choose **Always allow**. Expect none in some runs; the checkpoints are the gate either way.
- **The agent applied the migration without `apply`.** Stop, note it, and reset with chapter 06.
- **The check shows a transient SSL error.** Run it again.
- **Commit & Push fails with 503.** Click it again.
- **GitHub shows 404.** You are signed in with the wrong account.

Next: [04 Review and promote](04_review_and_promote.md).
