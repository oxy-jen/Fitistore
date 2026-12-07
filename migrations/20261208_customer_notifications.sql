CREATE TABLE IF NOT EXISTS customer_notification_state (
    state_key VARCHAR(80) PRIMARY KEY,
    state_value VARCHAR(255) NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS customer_notification (
    id SERIAL PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES customer_account(id) ON DELETE CASCADE,
    order_id INTEGER REFERENCES "order"(id) ON DELETE SET NULL,
    kind VARCHAR(32) NOT NULL,
    title VARCHAR(180) NOT NULL,
    message TEXT NOT NULL,
    target_url VARCHAR(500),
    dedupe_key VARCHAR(180) NOT NULL,
    read_at TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_customer_notification_account_dedupe UNIQUE (account_id, dedupe_key),
    CONSTRAINT ck_customer_notification_kind CHECK (
        kind IN ('order_status', 'payment_status', 'terms_update', 'admin_broadcast')
    )
);

CREATE INDEX IF NOT EXISTS ix_customer_notification_account_id
    ON customer_notification(account_id);
CREATE INDEX IF NOT EXISTS ix_customer_notification_order_id
    ON customer_notification(order_id);
CREATE INDEX IF NOT EXISTS ix_customer_notification_account_created
    ON customer_notification(account_id, created_at);

INSERT INTO customer_notification_state (state_key, state_value)
VALUES ('terms_acceptance_version', '2026-11-customer-terms-acknowledgement-v2')
ON CONFLICT (state_key) DO NOTHING;
