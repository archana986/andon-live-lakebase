# Chapter 06: Reset and cleanup

**Goal:** put the demo back to its starting state so you can run it again, and know what the reset touches and what it never touches.

**Demo only.** A real project never resets like this. The reset reverts a feature on `main` with a new revert commit. It never rewrites history, never resets `dev` or `production`, and never deletes them.

**Before you start:** the demo has run through chapter 05, or you want to start over.

### R1 Reset the demo

**Do**

1. Export the catalog and the profile, then preview the reset. The preview changes nothing:

```bash
export BUNDLE_VAR_catalog=<catalog>
export DATABRICKS_PROFILE=<profile>
scripts/reset-demo.sh
```
2. Apply it. It takes about five minutes:

```bash
scripts/reset-demo.sh --yes
```
3. Check the result. This is read only:

```bash
scripts/reset-demo.sh --check
```

**You should see**

- The preview lists what would change. After `--yes`, the check prints `Starting state OK`.

**If not**

- The check lists what differs: fix that item, then run `scripts/reset-demo.sh --check` again. Chapter 01, gate C1, lists the common items.

### R2 Wake the computes before a session (optional)

**Do**

1. Run `scripts/warm.sh` before you present or record. Computes suspend when idle, and the first request after that can take a few seconds.

**You should see**

- The script finishes without an error.

**If not**

- The first request is still slow: run the script again a minute before you start.

## What the reset touches

- It reverts the feature on `main` with a new revert commit. It does not rewrite history.
- It deletes the feature branches (`feat-*`), the recovery branches (`recover-*`) and the CI branches (`ci-pr-*`) it created.
- It points the dev app back at `dev`, and redeploys the apps from the bundle.
- It writes the catalog into the Git folder's bundle variable overrides, so the UI deploy needs no typing.

## What the reset never touches

- The `production` and `dev` branches. It does not delete or reset them.
- The git history. It never force-pushes.

The full list of checks and steps is in the docstring of `scripts/reset_demo.py`.

### R3 Clean up when you are done

**Do**

1. Delete the feature and recovery branches you created (`feat-*`, `recover-*`, `ci-pr-*`). Never delete `production` or `dev` this way.
2. If you enabled the pull-request dry run, delete its standalone Lakebase project: `databricks postgres delete-project projects/andon-live-ci -p <profile>`.
3. Delete the service principals you created once nothing uses them: `databricks service-principals delete <id> -p <profile>`.
4. Remove the Git folder from the workspace, and the local `.databricks/` folder in your clone (it holds deploy state).
5. Only if the project is no longer needed: `databricks bundle destroy -t prod -p <profile>`. The production project has a `prevent_destroy` line, so remove that line first. The databases go with the project.

**You should see**

- Lakebase shows only `production` and `dev` once the feature and recovery branches are gone.

**If not**

- A branch cannot be deleted: check that it is not `production` or `dev`, then try again from the Lakebase branch list.

## Check yourself

- `scripts/reset-demo.sh --check` prints `Starting state OK` after a reset.
- The Lakebase branches are `production` and `dev`, plus any branches you deliberately kept.
- The dev app is bound to `dev`.

## What can go wrong

- **The reset reports a problem it cannot fix.** Read the `STOP` line. The reset stops at the first problem and tells you what to do by hand.
- **The reset is slow.** It takes about five minutes because it redeploys the apps.
- **You want to keep a feature branch.** Do not run the reset. Delete only the branches you no longer need, by hand.

This was the last chapter. Start again at [00 Overview](00_overview.md) to run the tutorial as a new user.
