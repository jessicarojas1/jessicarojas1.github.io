-- 039_promote_runtime_columns.sql
-- Promote the last runtime-only columns into the migration record (TD-4 / TD-1).
--
-- These six columns previously existed ONLY via the index.php runtime self-heal
-- block, so a fresh install.php (schema.sql + migrations, no web boot) was missing
-- them until a request landed. A schema-diff (install.php output vs the schema
-- after the runtime block runs) showed these were the entire remaining gap.
-- Promoting them here makes database/schema.sql + database/migrations the complete,
-- authoritative schema; the runtime block's matching ALTERs are now redundant
-- no-ops, and scripts/verify_fresh_schema.php guards their presence in CI.
--
-- Idempotent. Types mirror the runtime block's ALTERs exactly.
SET search_path TO aegis;

ALTER TABLE risks ADD COLUMN IF NOT EXISTS treatment_plan   TEXT;
ALTER TABLE risks ADD COLUMN IF NOT EXISTS treatment_status VARCHAR(50);
ALTER TABLE risks ADD COLUMN IF NOT EXISTS due_date         DATE;

ALTER TABLE vendor_assessments ADD COLUMN IF NOT EXISTS overall_score        INTEGER;
ALTER TABLE vendor_assessments ADD COLUMN IF NOT EXISTS risk_rating          VARCHAR(20);
ALTER TABLE vendor_assessments ADD COLUMN IF NOT EXISTS next_assessment_date DATE;

-- overall_score range guard (0–100), matching the runtime block. Added separately
-- and tolerantly so re-runs on a DB that already has the constraint don't error.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.constraint_column_usage
        WHERE table_name = 'vendor_assessments' AND column_name = 'overall_score'
          AND constraint_name = 'vendor_assessments_overall_score_check'
    ) THEN
        ALTER TABLE vendor_assessments
            ADD CONSTRAINT vendor_assessments_overall_score_check
            CHECK (overall_score IS NULL OR (overall_score >= 0 AND overall_score <= 100));
    END IF;
END$$;
