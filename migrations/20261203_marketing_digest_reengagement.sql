-- Add admin-managed controls for the daily product digest and re-engagement.
ALTER TABLE marketing_automation_settings
    ADD COLUMN IF NOT EXISTS product_digest_enabled BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE marketing_automation_settings
    ADD COLUMN IF NOT EXISTS re_engagement_enabled BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE marketing_automation_settings
    ADD COLUMN IF NOT EXISTS re_engagement_days INTEGER NOT NULL DEFAULT 90;
