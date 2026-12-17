-- 002_ack.sql
-- A supervisor acknowledges an open stop before it can be closed.
-- Safe to run more than once. The runner wraps this file in one transaction
-- and runs it as app_schema_owner.

ALTER TABLE andon.line_stops ADD COLUMN IF NOT EXISTS acknowledged_by text;
ALTER TABLE andon.line_stops ADD COLUMN IF NOT EXISTS acknowledged_at timestamptz;

-- Who and when go together. Both columns are new and NULL on every existing
-- row, so this constraint is plain (validated).
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'andon.line_stops'::regclass AND conname = 'line_stops_ack_pair_chk'
  ) THEN
    ALTER TABLE andon.line_stops
      ADD CONSTRAINT line_stops_ack_pair_chk
      CHECK ((acknowledged_by IS NULL) = (acknowledged_at IS NULL));
  END IF;
END $$;

-- A stop cannot be CLOSED unless it was acknowledged. Existing closed stops
-- were never acknowledged, so this is NOT VALID: old rows are skipped, every
-- new or updated row is checked. Old rows are not backfilled.
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'andon.line_stops'::regclass AND conname = 'line_stops_close_requires_ack_chk'
  ) THEN
    ALTER TABLE andon.line_stops
      ADD CONSTRAINT line_stops_close_requires_ack_chk
      CHECK (status <> 'CLOSED' OR acknowledged_at IS NOT NULL) NOT VALID;
  END IF;
END $$;
