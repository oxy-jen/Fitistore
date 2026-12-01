-- Admin-managed homepage cards that are not tied to an existing category.
CREATE TABLE IF NOT EXISTS home_category_custom_card (
    id SERIAL PRIMARY KEY,
    destination_type VARCHAR(16) NOT NULL DEFAULT 'category'
        CHECK (destination_type IN ('category', 'product')),
    destination_category_id INTEGER
        REFERENCES category(id) ON DELETE SET NULL,
    destination_product_id INTEGER
        REFERENCES product(id) ON DELETE SET NULL,
    display_name VARCHAR(100) NOT NULL,
    image_offset_x INTEGER NOT NULL DEFAULT 0,
    image_offset_y INTEGER NOT NULL DEFAULT 0,
    image_scale INTEGER NOT NULL DEFAULT 78,
    sort_order INTEGER,
    filename VARCHAR(255) NOT NULL DEFAULT '',
    storage_backend VARCHAR(20) NOT NULL DEFAULT 'local',
    cloudinary_public_id VARCHAR(255),
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);
