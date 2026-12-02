-- Admin-managed sponsor cards shown in a single homepage logo row.
CREATE TABLE IF NOT EXISTS homepage_sponsor_logo (
    id BIGSERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL DEFAULT '',
    website_url VARCHAR(1000) NOT NULL DEFAULT '',
    alt_text VARCHAR(255) NOT NULL DEFAULT 'Sponsor logo',
    filename VARCHAR(255) NOT NULL DEFAULT '',
    storage_backend VARCHAR(20) NOT NULL DEFAULT 'local',
    cloudinary_public_id VARCHAR(255),
    image_offset_x INTEGER NOT NULL DEFAULT 0
        CHECK (image_offset_x BETWEEN -50 AND 50),
    image_offset_y INTEGER NOT NULL DEFAULT 0
        CHECK (image_offset_y BETWEEN -50 AND 50),
    image_scale INTEGER NOT NULL DEFAULT 88
        CHECK (image_scale BETWEEN 40 AND 180),
    card_background_color VARCHAR(7) NOT NULL DEFAULT '#8f1321',
    circle_background_color VARCHAR(7) NOT NULL DEFAULT '#f7e9e9',
    accent_color VARCHAR(7) NOT NULL DEFAULT '#f2bf75',
    text_color VARCHAR(7) NOT NULL DEFAULT '#ffffff',
    display_order INTEGER NOT NULL DEFAULT 0
        CHECK (display_order >= 0),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS ix_homepage_sponsor_logo_display_order
    ON homepage_sponsor_logo (display_order);
CREATE INDEX IF NOT EXISTS ix_homepage_sponsor_logo_is_active
    ON homepage_sponsor_logo (is_active);
