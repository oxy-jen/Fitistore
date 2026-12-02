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
    image_zoom_percent INTEGER NOT NULL DEFAULT 87,
    image_zoom_version INTEGER NOT NULL DEFAULT 2,
    card_frame_background_color VARCHAR(7) NOT NULL DEFAULT '#ffffff',
    card_background_color VARCHAR(7) NOT NULL DEFAULT '#8f1321',
    circle_background_color VARCHAR(7) NOT NULL DEFAULT '#f7e9e9',
    accent_color VARCHAR(7) NOT NULL DEFAULT '#f2bf75',
    name_color VARCHAR(7) NOT NULL DEFAULT '#252525',
    display_order INTEGER NOT NULL DEFAULT 0
        CHECK (display_order >= 0),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);

DO $$
DECLARE
    has_legacy_scale BOOLEAN;
    has_legacy_text_color BOOLEAN;
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'homepage_sponsor_logo'
          AND column_name = 'image_zoom_percent'
    ) THEN
        SELECT EXISTS (
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = 'homepage_sponsor_logo'
              AND column_name = 'image_scale'
        ) INTO has_legacy_scale;

        ALTER TABLE homepage_sponsor_logo
            ADD COLUMN image_zoom_percent INTEGER NOT NULL DEFAULT 58;
        IF has_legacy_scale THEN
            UPDATE homepage_sponsor_logo
            SET image_zoom_percent = GREATEST(
                1,
                CAST(ROUND(image_scale * 92.0 / 152.0) AS INTEGER)
            );
        END IF;
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'homepage_sponsor_logo'
          AND column_name = 'card_frame_background_color'
    ) THEN
        ALTER TABLE homepage_sponsor_logo
            ADD COLUMN card_frame_background_color VARCHAR(7) NOT NULL DEFAULT '#ffffff';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'homepage_sponsor_logo'
          AND column_name = 'name_color'
    ) THEN
        SELECT EXISTS (
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = 'homepage_sponsor_logo'
              AND column_name = 'text_color'
        ) INTO has_legacy_text_color;

        ALTER TABLE homepage_sponsor_logo
            ADD COLUMN name_color VARCHAR(7) NOT NULL DEFAULT '#252525';
        IF has_legacy_text_color THEN
            UPDATE homepage_sponsor_logo
            SET name_color = CASE
                WHEN lower(text_color) = '#ffffff' THEN '#252525'
                ELSE text_color
            END;
        END IF;
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'homepage_sponsor_logo'
          AND column_name = 'image_zoom_version'
    ) THEN
        ALTER TABLE homepage_sponsor_logo
            ADD COLUMN image_zoom_version INTEGER NOT NULL DEFAULT 1;
    END IF;

    UPDATE homepage_sponsor_logo
    SET image_zoom_percent = CASE
        WHEN CAST(ROUND(image_zoom_percent * 1.5) AS BIGINT) > 2147483647
            THEN 2147483647
        ELSE CAST(ROUND(image_zoom_percent * 1.5) AS INTEGER)
    END,
    image_zoom_version = 2
    WHERE image_zoom_version < 2;
END $$;

CREATE INDEX IF NOT EXISTS ix_homepage_sponsor_logo_display_order
    ON homepage_sponsor_logo (display_order);
CREATE INDEX IF NOT EXISTS ix_homepage_sponsor_logo_is_active
    ON homepage_sponsor_logo (is_active);
