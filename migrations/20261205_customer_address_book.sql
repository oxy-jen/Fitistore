ALTER TABLE "order" ADD COLUMN IF NOT EXISTS delivery_country VARCHAR(80) NOT NULL DEFAULT 'Kenya';

CREATE TABLE IF NOT EXISTS customer_address (
    id SERIAL PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES customer_account(id) ON DELETE CASCADE,
    address_type VARCHAR(20) NOT NULL,
    label VARCHAR(80) NOT NULL,
    recipient_name VARCHAR(120) NOT NULL,
    phone VARCHAR(40) NOT NULL,
    country VARCHAR(80) NOT NULL DEFAULT 'Kenya',
    county VARCHAR(80) NOT NULL DEFAULT '',
    town VARCHAR(100) NOT NULL DEFAULT '',
    estate VARCHAR(120) NOT NULL DEFAULT '',
    street VARCHAR(120) NOT NULL DEFAULT '',
    landmark VARCHAR(180) NOT NULL DEFAULT '',
    location_label VARCHAR(240) NOT NULL DEFAULT '',
    latitude DOUBLE PRECISION,
    longitude DOUBLE PRECISION,
    is_default BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_customer_address_type CHECK (address_type IN ('door', 'pickup')),
    CONSTRAINT ck_customer_address_coordinates CHECK (
        (latitude IS NULL AND longitude IS NULL) OR
        (latitude >= -90 AND latitude <= 90 AND longitude >= -180 AND longitude <= 180)
    )
);

CREATE INDEX IF NOT EXISTS ix_customer_address_account_id ON customer_address(account_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_customer_address_default_type
    ON customer_address(account_id, address_type) WHERE is_default = TRUE;

CREATE TABLE IF NOT EXISTS customer_wishlist_item (
    id SERIAL PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES customer_account(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES product(id) ON DELETE CASCADE,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_customer_wishlist_account_product UNIQUE (account_id, product_id)
);

CREATE INDEX IF NOT EXISTS ix_customer_wishlist_item_account_id ON customer_wishlist_item(account_id);
CREATE INDEX IF NOT EXISTS ix_customer_wishlist_item_product_id ON customer_wishlist_item(product_id);
