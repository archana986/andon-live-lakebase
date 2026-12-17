-- 001_init.sql
-- Creates the owner role, schema andon, line_stops and the migration ledger.
-- Safe to run more than once. Applied by the migrate job, one branch at a time.
--
-- Grants to the app roles are not here. App role names (service principal
-- client IDs) differ per branch and exist only after the app is deployed, so the
-- migrate job grants to the roles that exist on the target branch after each run.

-- Owner role: can own objects, cannot log in.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_schema_owner') THEN
    CREATE ROLE app_schema_owner NOLOGIN;
  END IF;
END $$;

-- The runner (a person for the bootstrap run, the deployer service principal
-- afterwards) works as the owner role, so every object is owned by it.
DO $$
BEGIN
  -- PostgreSQL 16 and later: the creator of a role is given ADMIN but not SET,
  -- so SET ROLE fails. Check the SET option, not plain membership.
  IF NOT EXISTS (
    SELECT 1
    FROM pg_auth_members m
    JOIN pg_roles g ON g.oid = m.roleid AND g.rolname = 'app_schema_owner'
    JOIN pg_roles r ON r.oid = m.member AND r.rolname = current_user
    WHERE m.set_option
  ) THEN
    EXECUTE format('GRANT app_schema_owner TO %I WITH SET TRUE, INHERIT TRUE', current_user);
  END IF;
END $$;

DO $$
BEGIN
  EXECUTE format('GRANT CONNECT, CREATE ON DATABASE %I TO app_schema_owner', current_database());
END $$;

SET ROLE app_schema_owner;

CREATE SCHEMA IF NOT EXISTS andon;

CREATE TABLE IF NOT EXISTS andon.line_stops (
  stop_id     bigserial PRIMARY KEY,
  station_id  text NOT NULL,
  reason_code text NOT NULL,
  raised_by   text,
  raised_at   timestamptz NOT NULL DEFAULT now(),
  status      text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED')),
  closed_at   timestamptz
);

CREATE INDEX IF NOT EXISTS line_stops_status_station_idx
  ON andon.line_stops (status, station_id);

-- Needed by Lakebase Change Data Feed (kept even if that stretch goal is skipped).
ALTER TABLE andon.line_stops REPLICA IDENTITY FULL;

CREATE TABLE IF NOT EXISTS andon.schema_migrations (
  version    text PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);
