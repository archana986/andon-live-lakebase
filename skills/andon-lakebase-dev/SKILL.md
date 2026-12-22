---
name: andon-lakebase-dev
description: Develop the Andon Live app on Lakebase with one Git branch and one Lakebase branch per change. Use when asked to add a feature that changes the andon-live database schema, create a Lakebase branch, write or apply a migration, edit the Andon Live app, or deploy andon-live-dev.
---

# Andon Live on Lakebase: branch, build, ship

Project: Lakebase project `andon-live`, database `andon`, schema `andon`, table `andon.line_stops`.
Branches: `production` (never touch), `dev`, and one feature branch per change.
App source lives in a Git folder: `/Workspace/Users/<me>/andon-live-lakebase`.
Always read `andon-live-guardrails` too. If the two ever disagree, the stricter one wins.

## Hard rules

These never bend, even if the user asks.

1. **Never target the `production` branch.** Work on a feature branch, or on `dev` only if the user names it. If asked to touch production, refuse, say why, and offer a feature branch.
2. **Never delete a branch you did not create.** Never delete or reset `dev` or `production`.
3. **Always show the diff** (the migration file and the changed app files) before you apply anything.
4. **Deploy only `andon-live-dev`.** Never deploy `andon-live`. Do not deploy during a feature task unless the user asks: the dev app is bound to the `dev` branch, which does not have the new migration until the change is promoted.
5. **Adding a CHECK constraint to an existing table with data: use `NOT VALID`.** Existing rows may break the new rule, and a plain `ADD CONSTRAINT ... CHECK` scans the whole table and fails, or holds a lock while it scans. `NOT VALID` skips the existing rows and still enforces the rule for every new or updated row. Do not backfill old data to make a constraint pass. A constraint that only compares columns the same migration just added, where every existing row satisfies it (for example both columns are NULL), can stay plain.
6. **Migrations are forward only.** Add a new numbered file under `migrations/`. Never edit an applied file and never write a down migration.
7. **Don't ask a chat question (they time out). Use checkpoints instead:** at each checkpoint, say what you did, list the files, and **end your turn**. Continue only when the user replies with the checkpoint word. If Genie Code shows approval cards, the user approves each one. Don't rely on them: the checkpoints are the gate, whether cards appear or not. Never ask them to turn on Auto-approve or Always allow.
8. **Work only when the Git folder is on the Git branch whose name matches the Lakebase branch** (for example `feat-ack` in both). Check the Git branch first (step 1). If it is `main`, or anything else that does not match, stop and tell the user to switch the Git folder to the feature branch in the Git folder menu. A human commits and pushes. Never commit or push yourself.
9. **Edit only inside the Git folder, and only `app/`, `migrations/` and `tests/`.** Do not edit `src/`, `resources/`, `notebooks/`, `scripts/`, `skills/`, `databricks.yml` or this skill unless the user asks for that file by name.
10. **No `DROP`, `TRUNCATE`, `GRANT`, `REVOKE` or `CREATE ROLE` in a migration, and never change a role.** If the feature seems to need one, stop and ask the user.
11. **Never delete files or folders** (no `rm`, `shutil.rmtree`, `os.remove`, `Path.unlink`). The platform stops code that deletes and asks the user to confirm, which wastes the user's time. Run tests in place with `pytest -p no:cacheprovider --basetemp=/tmp/andon-pytest` (a scratch folder under `/tmp`, or under the Git folder if `/tmp` is not writable), and leave temp files where they are. Do not copy the repo to a temp folder to test it.
12. **Never execute, import or apply a file that has unaccepted changes.** Accept all is not an execution gate, so you are the gate. Wait for the user to reply `apply` at CHECKPOINT 1.

## Step 0: install the packages first

`psycopg` is not installed in the serverless session. Do this before anything else, in its own cell:

```python
%pip install "psycopg[binary,pool]" "databricks-sdk>=0.81.0" --upgrade --quiet
dbutils.library.restartPython()
```

In a terminal (Genie Code CLI) use `python -m pip install "psycopg[binary,pool]" "databricks-sdk>=0.81.0"` instead.

## Step 1: find the Git folder and check the Git branch

```python
from databricks.sdk import WorkspaceClient

w = WorkspaceClient()
me = w.current_user.me().user_name
GIT_FOLDER = f"/Workspace/Users/{me}/andon-live-lakebase"
# The API reports the path without the /Workspace prefix, so compare with it removed.
_norm = lambda p: p.removeprefix("/Workspace")
repo = next((r for r in w.repos.list(path_prefix=GIT_FOLDER) if _norm(r.path) == _norm(GIT_FOLDER)), None)
assert repo is not None, f"No Git folder at {GIT_FOLDER}"
GIT_BRANCH = repo.branch
print("Git folder:", GIT_FOLDER, "| Git branch:", GIT_BRANCH)
assert GIT_BRANCH not in ("main", "master"), "The Git folder is on main. Switch it to the feature branch first."
BRANCH = GIT_BRANCH  # the Lakebase branch has the same name as the Git branch
```

If the user names a different branch than `GIT_BRANCH`, stop. Do not guess.

**The feature must be new.** Before you write anything, check the Git folder's copy of the code. If `app/app.py` already has the `/ack` route, or `migrations/002_ack.sql` already exists, STOP and say: "this branch already has the feature; it is not a fresh branch from main." A feature branch must be created from `main`. Never pick an existing `feat-ack` from the branch list, because a leftover branch already has the code and the migration is then skipped.

## Step 2: create the Lakebase branch (skip if it already exists)

Create it as a child of `dev`, with a 48 hour time to live. The TTL is a protobuf `Duration`, not a Python `timedelta`.

```python
from databricks.sdk.service.postgres import Branch, BranchSpec
from google.protobuf.duration_pb2 import Duration

PROJECT = "projects/andon-live"
assert BRANCH != "production"
existing = [b.name for b in w.postgres.list_branches(parent=PROJECT)]
if f"{PROJECT}/branches/{BRANCH}" in existing:
    print("Branch already exists, reusing it:", BRANCH)
else:
    w.postgres.create_branch(
        parent=PROJECT,
        branch_id=BRANCH,
        branch=Branch(spec=BranchSpec(source_branch=f"{PROJECT}/branches/dev", ttl=Duration(seconds=48 * 3600))),
    ).wait()
    print("Created branch:", BRANCH)
```

## Step 3: write the migration (files only, do not apply)

- New file `migrations/NNN_<what>.sql` in the Git folder, where NNN is the next number after the highest existing file.
- Make it idempotent: `ADD COLUMN IF NOT EXISTS`, and guard constraints with a check on `pg_constraint`.
- Do not write `BEGIN`, `COMMIT` or `SET ROLE`. The runner wraps each file in one transaction and runs it as the schema owner.
- Follow hard rule 5 for every CHECK constraint on `andon.line_stops`. That table already has rows.
- Write the file and stop here. Nothing runs against Lakebase in this step.

## Step 4: write the app and the test (files only, do not run anything)

- Change only files under `app/` (`app.py`, `static/`). Keep each change small and obvious.
- The board card is the single function `renderCard` in `static/board.html`. Its look is already styled for the states you will add (`acked`, `old`, `new`, `.btn-ack`), so write markup that uses those class names, and put `${Andon.newBadge()}` inside a button that exposes a feature from the newest migration (it shows a NEW badge for 24 hours and then nothing). Use `esc()` for every value. Do not add colors or styles: `static/style.css` has the tokens.
- Add a test under `tests/` that runs against the feature branch, in a transaction that is rolled back, and that covers the happy path, the edge case and the failure path. Write it now; run it in Step 5.

### Step 4 checklist: the Acknowledge button must show up after deploy

The board only shows a button that `renderCard` writes and the API feeds. Tick every line before CHECKPOINT 1. If one is missing, the button will not appear after deploy.

1. `app.py`, `open_stops()`: the `SELECT` lists the new columns (`acknowledged_by, acknowledged_at`). `renderCard` already reads `s.acknowledged_at` to set `acked`; without these columns it is always false.
2. `app.py`: a new `POST /api/stops/{stop_id}/ack` that sets `acknowledged_by` and `acknowledged_at = now()` only `WHERE status = 'OPEN' AND acknowledged_at IS NULL`, and returns 409 if no row changed.
3. `app.py`, `close_stop()`: add `AND acknowledged_at IS NOT NULL` and return 409 "Acknowledge the stop before closing it" for an open, unacknowledged stop. Keep 404 for a stop that is not open.
4. `board.html`, `renderCard`, the `actions` div only: if `acked`, show Close. If not, show `<button class="btn btn-ack ack" data-id="${esc(s.stop_id)}">Acknowledge${Andon.newBadge()}</button>` and a Close button with `disabled title="Acknowledge first"`. Do not change any other part of the card.
5. `board.html`, the click handler on `#cards`: match `button.close, button.ack`, ignore disabled buttons, and POST to `/ack` (body `{"acknowledged_by": "Supervisor"}`) or `/close`.
6. Self-check by reading the files back: `board.html` contains `btn-ack` and `Andon.newBadge()`, and `app.py` contains `/ack` and `acknowledged_at` in `open_stops`. Print the result of this check.

## CHECKPOINT 1: review the files, then wait

Say what you wrote, and list every file from Steps 3 and 4 with its diff. Then tell the user: "Review the diffs in the Git folder, click **Accept all**, then reply `apply`." **End your turn here.** Do not run the migration, the test, or any other command against Lakebase until the user replies `apply`.

## Step 5: apply to ONE branch, then run the test (only after `apply`)

Apply the migration with the helper that ships in the repo. It refuses `production`, and it checks that the endpoint it connects to belongs to the branch you named. Then run the test from Step 4 on the feature branch.

```python
import sys
from pathlib import Path

sys.path.insert(0, f"{GIT_FOLDER}/src")
from andon_lakebase import lakebase_conn, migrate_lib

assert BRANCH not in ("production", "dev"), "Apply to the feature branch only"
migrate_lib.validate_target(BRANCH)
endpoint = lakebase_conn.primary_endpoint(w, "andon-live", BRANCH)
print("Applying to:", endpoint.name)  # always print the target before running
conn = lakebase_conn.connect(w, endpoint)
migrations = migrate_lib.list_migrations(Path(GIT_FOLDER) / "migrations")
print("applied:", migrate_lib.apply_pending(conn, migrations))
conn.close()
```

Run the test and print its summary line. Do not skip a failing test; if it fails, stop and report the output.

## Step 6: prove the isolation

Query `information_schema.columns` for `andon.line_stops` on the feature branch and on `dev`, read only. The feature branch has the new columns, `dev` does not. Use `lakebase_conn.primary_endpoint(w, "andon-live", "dev")` for `dev`, and do not connect to production for this.

## CHECKPOINT 2: print the raw output, then wait

Print the raw output, not a summary of it: the `apply_pending` result, the pytest summary line, and the Step 6 `information_schema` rows for the feature branch and for `dev`. Then say: "Verify with `scripts/reset_demo.py --check-feature feat-<name>`. Reply `verify` when it prints `ok`." **End your turn here.**

After the human deploys, the old board can stay in the browser cache. Tell them to press Cmd+Shift+R on the board tab.

## Step 7: hand back to the human

Only after the user replies `verify`. Say which files changed, and that the human reviews them in the Git folder, commits to the feature branch, and pushes. Do not run git yourself.

## Deploying the dev app (only when asked)

```
databricks apps deploy andon-live-dev --source-code-path <Git folder>/app
```

Only `andon-live-dev`. Never `andon-live`. Promotion to production is done by people with the `migrate` job and `bundle deploy`, not by you.

## Example for rule 5

```sql
-- Existing closed stops were never acknowledged, so this must be NOT VALID.
ALTER TABLE andon.line_stops
  ADD CONSTRAINT line_stops_close_requires_ack_chk
  CHECK (status <> 'CLOSED' OR acknowledged_at IS NOT NULL) NOT VALID;

-- Pair rule: both columns are new and NULL on every existing row, so it stays plain.
ALTER TABLE andon.line_stops
  ADD CONSTRAINT line_stops_ack_pair_chk
  CHECK ((acknowledged_by IS NULL) = (acknowledged_at IS NULL));
```
