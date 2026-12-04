ALTER TABLE support_bot_interaction
    ADD COLUMN IF NOT EXISTS resolution_details JSON;
