# Chapter 06: Reset or remove

**Goal:** put the demo back to the end of setup so you can run it again, or remove everything setup made. Both run in the workspace, in one notebook: `setup/06_reset_or_remove`.

**Demo only.** A real project never resets like this. The reset undoes the feature with a revert commit on `main`; it never rewrites history, and never deletes `dev` or `production`.

### R1 Reset the demo

**Do**

1. **Code first, on GitHub.** Open the merged `feat-ack` pull request and click **Revert**, then merge the revert pull request. Delete the `feat-ack` branch.
2. In the Git folder, switch the branch chip to `main` and click **Pull**.
3. Open `setup/06_reset_or_remove`. In **Parameters** (the `{ }` icon) set `mode` to `reset` and type `reset` in `confirm`, then **Run all**. It deletes the feature and recovery branches, undoes `002` on `dev` and `production` (production through the migrate job, as the deployer), and puts the 200 sample stops back.
4. **Deploy** the **dev** target, then the **prod** target. The apps go back to the code on `main`, and the prod app back to the `production` branch if chapter 05 pointed it at a recovery branch.
5. Run the notebook again with `mode` = `check`.

**You should see**

- Step 3 prints `ok:` lines for the branches it deleted, `002 undone on dev` and `on production`, and the stops, then `Reset done`.
- Step 5 prints `ok: Starting state OK`.

**If not**

- `mode reset changes things`: type `reset` in `confirm` (the mode's own name, so an old confirmation never runs another mode).
- The check lists a `problem:` line: fix that item (often a deploy you skipped in step 4), then run the check again.

Prefer the CLI? `scripts/reset-demo.sh --yes`, then `scripts/reset-demo.sh --check` (it also does the GitHub revert).

### R2 Before you present (optional)

**Do**

1. Open both apps a few minutes before you start. The dev compute suspends when idle, and the first request after that takes a few seconds.

Prefer the CLI? `scripts/warm.sh` wakes both computes.

## What the reset touches, and what it never touches

- **Touches:** the feature and recovery branches it finds (everything except `dev` and `production`), migration `002` on both branches, the sample stops (back to 200, six open).
- **Never touches:** the `dev` and `production` branches themselves, the git history (no force-push), your settings.

### R3 Remove everything

**Do**

1. Open `setup/06_reset_or_remove`, set `mode` to `remove` and type `remove` in `confirm`, then **Run all**.
2. If you are done for good, delete the Git folder and the `andon-live-deployer` service principal by hand (**Settings**, **Identity and access**, **Service principals**).

**You should see**

- `ok: deleted ...` for both apps, the jobs, the synced tables, the Lakebase project (**purged**, so you can run setup again with the same name), the `andon_live` and source schemas, the deploy state and your saved settings.

**If not**

- Setup later fails with `A soft-deleted project currently has this resource name`: a project deleted any other way keeps its name for a while. Run `mode` = `remove` again; it purges it.

Prefer the CLI? Delete the apps and jobs, then `databricks postgres delete-project projects/andon-live --purge` after unprotecting `production`.

## Check yourself

- `setup/06_reset_or_remove` with `mode` = `check` prints `Starting state OK` after a reset.
- Lakebase shows only `production` and `dev`.
- Both app footers read schema `001`.

This was the last chapter. Start again at [00 Overview](00_overview.md) to run the tutorial as a new user.
