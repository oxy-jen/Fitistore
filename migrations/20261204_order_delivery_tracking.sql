ALTER TABLE "order" ADD COLUMN IF NOT EXISTS delivery_country VARCHAR(80) NOT NULL DEFAULT 'Kenya';
ALTER TABLE "order" ADD COLUMN IF NOT EXISTS delivery_county VARCHAR(80) NOT NULL DEFAULT '';
ALTER TABLE "order" ADD COLUMN IF NOT EXISTS delivery_town VARCHAR(100) NOT NULL DEFAULT '';
ALTER TABLE "order" ADD COLUMN IF NOT EXISTS delivery_estate VARCHAR(120) NOT NULL DEFAULT '';
ALTER TABLE "order" ADD COLUMN IF NOT EXISTS delivery_street VARCHAR(120) NOT NULL DEFAULT '';
ALTER TABLE "order" ADD COLUMN IF NOT EXISTS delivery_landmark VARCHAR(180) NOT NULL DEFAULT '';
ALTER TABLE "order" ADD COLUMN IF NOT EXISTS delivery_latitude DOUBLE PRECISION;
ALTER TABLE "order" ADD COLUMN IF NOT EXISTS delivery_longitude DOUBLE PRECISION;

CREATE TABLE IF NOT EXISTS order_location_update (
    id SERIAL PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES "order"(id) ON DELETE CASCADE,
    admin_id INTEGER REFERENCES admin_user(id) ON DELETE SET NULL,
    label VARCHAR(180) NOT NULL,
    latitude DOUBLE PRECISION NOT NULL,
    longitude DOUBLE PRECISION NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_order_location_update_latitude CHECK (latitude >= -90 AND latitude <= 90),
    CONSTRAINT ck_order_location_update_longitude CHECK (longitude >= -180 AND longitude <= 180)
);

CREATE INDEX IF NOT EXISTS ix_order_location_update_order_id ON order_location_update(order_id);
