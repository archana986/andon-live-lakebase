-- 002_ack.sql
-- A supervisor acknowledges an open stop before it can be closed.
-- Safe to run more than once. The runner wraps this file in one transaction
-- and runs it as app_schema_owner.

ALTER TABLE andon.line_stops ADD COLUMN IF NOT EXISTS acknowledged_by text;
ALTER TABLE andon.line_stops ADD COLUMN IF NOT EXISTS acknowledged_at timestamptz;

-- Existing closed stops were never acknowledged, so this must be NOT VALID:
-- old rows are left alone, every new or updated row must satisfy it.
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'line_stops_close_requires_ack_chk'
      AND conrelid = 'andon.line_stops'::regclass
  ) THEN
    ALTER TABLE andon.line_stops
      ADD CONSTRAINT line_stops_close_requires_ack_chk
      CHECK (status <> 'CLOSED' OR acknowledged_at IS NOT NULL) NOT VALID;
  END IF;
END $$;

-- Both columns are new and NULL on every existing row, so this can stay plain.
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'line_stops_ack_pair_chk'
      AND conrelid = 'andon.line_stops'::regclass
  ) THEN
    ALTER TABLE andon.line_stops
      ADD CONSTRAINT line_stops_ack_pair_chk
      CHECK ((acknowledged_by IS NULL) = (acknowledged_at IS NULL));
  END IF;
END $$;
