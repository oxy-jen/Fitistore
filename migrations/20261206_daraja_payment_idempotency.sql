ALTER TABLE payment_attempt ADD COLUMN IF NOT EXISTS idempotency_key VARCHAR(96);

CREATE UNIQUE INDEX IF NOT EXISTS ix_payment_attempt_idempotency_key
    ON payment_attempt (idempotency_key);
