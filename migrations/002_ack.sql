-- 002_ack.sql
-- Supervisor acknowledgement: who acknowledged an open stop and when.
-- A stop can be closed only after it is acknowledged.
-- Idempotent. The runner wraps this file in one transaction as app_schema_owner.

ALTER TABLE andon.line_stops ADD COLUMN IF NOT EXISTS acknowledged_by text;
ALTER TABLE andon.line_stops ADD COLUMN IF NOT EXISTS acknowledged_at timestamptz;

-- Pair rule: both columns are new and NULL on every existing row, so it stays plain (validated).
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

-- Existing closed stops were never acknowledged, so this must be NOT VALID:
-- old rows are skipped, every new or updated row is checked.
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
