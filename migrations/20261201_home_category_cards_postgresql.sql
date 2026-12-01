-- Admin-managed home category-card images and destinations.
CREATE TABLE IF NOT EXISTS home_category_card (
    id SERIAL PRIMARY KEY,
    category_id INTEGER NOT NULL UNIQUE
        REFERENCES category(id) ON DELETE CASCADE,
    destination_type VARCHAR(16) NOT NULL DEFAULT 'category'
        CHECK (destination_type IN ('category', 'product')),
    destination_category_id INTEGER
        REFERENCES category(id) ON DELETE SET NULL,
    destination_product_id INTEGER
        REFERENCES product(id) ON DELETE SET NULL,
    filename VARCHAR(255) NOT NULL DEFAULT '',
    storage_backend VARCHAR(20) NOT NULL DEFAULT 'local',
    cloudinary_public_id VARCHAR(255),
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);
