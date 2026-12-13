-- 040_widen_vendors_status.sql
--
-- OPEN_ITEMS §9 (BUG12): the vendor create/edit form, the status filter, and
-- VendorController's $validStatuses all offer 'terminated' as a vendor status,
-- but vendors_status_check only allowed active/inactive/under_review — so
-- creating or editing a vendor as "Terminated" hard-500'd (CHECK violation
-- under EMULATE_PREPARES=false). The code's intent is that a vendor can be
-- terminated; the constraint was simply out of date. Widen it to match.
--
-- Drop-then-add is idempotent (safe to re-run).

ALTER TABLE aegis.vendors DROP CONSTRAINT IF EXISTS vendors_status_check;
ALTER TABLE aegis.vendors ADD  CONSTRAINT vendors_status_check
    CHECK (status IN ('active','inactive','under_review','terminated'));
