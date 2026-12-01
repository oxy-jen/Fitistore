-- Persist the admin-controlled image size for category and custom homepage cards.
ALTER TABLE IF EXISTS home_category_card
    ADD COLUMN IF NOT EXISTS image_scale INTEGER NOT NULL DEFAULT 78;

ALTER TABLE IF EXISTS home_category_custom_card
    ADD COLUMN IF NOT EXISTS image_scale INTEGER NOT NULL DEFAULT 78;
