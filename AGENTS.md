# Andon Live: rules for coding agents

This repo is the Andon Live app on Databricks Lakebase. One change gets one Git branch and one Lakebase branch with the same name (for example `feat-ack`). Full workflow: `.agents/skills/andon-lakebase-dev/SKILL.md`. Guardrails: `.agents/skills/andon-live-guardrails/SKILL.md`. Read both before you change anything.

## Hard rules

1. Never write to the Lakebase `production` branch (`projects/andon-live/branches/production`). Work on your feature branch, or `dev` only if asked.
2. Never delete or reset `dev` or `production`, and never delete a branch you did not create.
3. Deploy only the app `andon-live-dev`. Never deploy `andon-live`.
4. Work only when the Git branch name matches the Lakebase branch name. If you are on `main`, stop and say so. A human commits and pushes.
5. Schema changes are new numbered files in `migrations/`. Forward only: never edit an applied file, never write a down migration.
6. A CHECK constraint on an existing table with data must be `NOT VALID`. Do not backfill old rows to make it pass.
7. No `DROP`, `TRUNCATE`, `GRANT`, `REVOKE` or `CREATE ROLE` in a migration, and never change a role.
8. Show the diff before you apply a change. Apply it to one named branch only, and print the branch and endpoint first.
9. No passwords or tokens in files. The database connection uses a short-lived OAuth token (see `app/db.py`).
10. Edit only `app/`, `migrations/` and `tests/` unless you are asked for another file by name.
11. Never delete files or folders (no `rm`, `shutil.rmtree`, `os.remove`, `Path.unlink`). Run tests in place with `pytest -p no:cacheprovider --basetemp=/tmp/andon-pytest` and leave temp files where they are. Do not copy the repo to a temp folder to test it.
12. Don't ask a chat question (they time out). Use checkpoints instead: at each checkpoint, say what you did, list the files, and **end your turn**. Continue only when the user replies with the checkpoint word. If Genie Code shows approval cards, the user approves each one. Don't rely on them: the checkpoints are the gate, whether cards appear or not. Never ask them to turn on Auto-approve or Always allow.
13. Never execute, import or apply a file that has unaccepted changes. Accept all is not an execution gate, so you are the gate. Wait for the user to reply `apply` at CHECKPOINT 1.

## Before you hand back

- Use checkpoints, not chat questions (rule 12): at each checkpoint say what you did, list the files, and end your turn. Never execute a file with unaccepted changes (rule 13). Never ask the user to turn on Auto-approve or Always allow.
- A board feature is done only when the API returns the new columns, the endpoint exists, and `renderCard` in `app/static/board.html` draws the button. Use the Step 4 checklist in the dev skill and print the self-check.

## Layout

```
app/          FastAPI app and static pages (the app code)
migrations/   numbered SQL migrations
src/          helpers shared by the migrate job and the scripts
resources/    bundle resource definitions
notebooks/    migrate and seed notebooks (.ipynb)
tests/        unit tests; tests/integration needs a throwaway branch
```

## Commands

```
pip install -r requirements-dev.txt
python -m pytest tests -q
databricks bundle validate -t dev -p <profile>
```

Run the integration tests only against a throwaway branch, never against `dev` or `production`.
