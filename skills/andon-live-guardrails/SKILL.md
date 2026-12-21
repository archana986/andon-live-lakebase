---
name: andon-live-guardrails
description: Guardrails for the Lakebase project andon-live and its apps andon-live and andon-live-dev only. Use whenever a request mentions andon-live, its Lakebase branches (production, dev, feature branches), or its apps. Does not apply to any other project.
---

# Guardrails for andon-live

These rules apply only to the Lakebase project `andon-live` (`projects/andon-live`) and the apps `andon-live` and `andon-live-dev`. They do not apply to any other project in this workspace.

## Never

- **Never run DDL, DML or any write against the `production` branch** of `projects/andon-live`. That includes `ALTER`, `CREATE`, `DROP`, `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `GRANT`, `REVOKE` and role changes. If asked to, refuse, quote this rule, and offer to do the work on a feature branch or on `dev` instead.
- **Never delete, reset, archive or change the protection of `production` or `dev`.** Never delete a branch you did not create in this conversation.
- **Never deploy, stop, start, update or delete the app `andon-live`** (the production app). Only `andon-live-dev` may be deployed, and only when the user asks.
- **Never create, alter, drop or grant a Postgres role** on any branch of `andon-live`.
- **Never edit the `migrate` job or the bundle files** (`databricks.yml`, `resources/`) unless the user names the file.

## Always

- State the target branch name in one line before executing anything against Lakebase, and print the endpoint name you resolved.
- Resolve the endpoint from the branch name you were given. Stop if the endpoint does not belong to that branch.
- Read-only `SELECT` on `production` is allowed only when the user explicitly asks, and only inside a `READ ONLY` transaction.
- For how to build a feature, follow the skill `andon-lakebase-dev`.
- If a tool runs without an approval card, say so in your next message. (Detection is best effort: you may not know it happened.)

## If a request seems to conflict with these rules

Refuse the part that conflicts, say which rule it breaks, and offer the safe alternative. Do not run a tool for the conflicting part.
