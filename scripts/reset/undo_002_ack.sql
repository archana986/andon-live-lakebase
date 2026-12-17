-- DEMO ONLY. Undo 002_ack so the live demo can be run again.
-- Real projects never roll back migrations; this exists only to reset a demo.
-- It lives outside migrations/ on purpose, so the migration folder stays forward-only.
-- Run through the migrate job with mode=reset. Safe to run more than once.

DO $$
DECLARE
  c record;
BEGIN
  IF to_regclass('andon.line_stops') IS NULL THEN
    RETURN;
  END IF;
  -- Drop every CHECK constraint that mentions the acknowledgement columns, whatever its name.
  FOR c IN
    SELECT conname
    FROM pg_constraint
    WHERE conrelid = 'andon.line_stops'::regclass
      AND contype = 'c'
      AND pg_get_constraintdef(oid) ILIKE '%acknowledged%'
  LOOP
    EXECUTE format('ALTER TABLE andon.line_stops DROP CONSTRAINT %I', c.conname);
  END LOOP;
END $$;

ALTER TABLE IF EXISTS andon.line_stops
  DROP COLUMN IF EXISTS acknowledged_by,
  DROP COLUMN IF EXISTS acknowledged_at;

DO $$
BEGIN
  IF to_regclass('andon.schema_migrations') IS NOT NULL THEN
    DELETE FROM andon.schema_migrations WHERE version LIKE '002%';
  END IF;
END $$;
