-- Additive canonical-intent support. Existing FAQ rows remain the canonical
-- intent records so their IDs, answers, and action types are preserved.

ALTER TABLE support_bot_faq
    ADD COLUMN IF NOT EXISTS description TEXT NOT NULL DEFAULT '';
ALTER TABLE support_bot_faq
    ADD COLUMN IF NOT EXISTS created_by_admin_id INTEGER
        REFERENCES admin_user(id) ON DELETE SET NULL;
ALTER TABLE support_bot_faq
    ADD COLUMN IF NOT EXISTS approved_by_admin_id INTEGER
        REFERENCES admin_user(id) ON DELETE SET NULL;
ALTER TABLE support_bot_faq
    ADD COLUMN IF NOT EXISTS approved_at TIMESTAMP WITHOUT TIME ZONE;

ALTER TABLE support_bot_interaction
    ADD COLUMN IF NOT EXISTS resolved_faq_id INTEGER
        REFERENCES support_bot_faq(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS ix_support_bot_interaction_resolved_faq_id
    ON support_bot_interaction(resolved_faq_id);

CREATE TABLE IF NOT EXISTS support_bot_faq_variation (
    id SERIAL PRIMARY KEY,
    faq_id INTEGER NOT NULL
        REFERENCES support_bot_faq(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    normalized_question VARCHAR(1000) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'active', 'archived')),
    is_primary BOOLEAN NOT NULL DEFAULT FALSE,
    source_unknown_question_id INTEGER
        REFERENCES support_bot_unknown_question(id) ON DELETE SET NULL,
    created_by_admin_id INTEGER REFERENCES admin_user(id) ON DELETE SET NULL,
    updated_by_admin_id INTEGER REFERENCES admin_user(id) ON DELETE SET NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_support_bot_faq_variation_question
        UNIQUE (faq_id, normalized_question)
);
CREATE INDEX IF NOT EXISTS ix_support_bot_faq_variation_faq_id
    ON support_bot_faq_variation(faq_id);
CREATE INDEX IF NOT EXISTS ix_support_bot_faq_variation_normalized_question
    ON support_bot_faq_variation(normalized_question);
CREATE INDEX IF NOT EXISTS ix_support_bot_faq_variation_status
    ON support_bot_faq_variation(status);
CREATE INDEX IF NOT EXISTS ix_support_bot_faq_variation_active_normalized
    ON support_bot_faq_variation(status, normalized_question);

CREATE TABLE IF NOT EXISTS support_bot_knowledge_audit (
    id SERIAL PRIMARY KEY,
    event_type VARCHAR(48) NOT NULL,
    actor_admin_id INTEGER REFERENCES admin_user(id) ON DELETE SET NULL,
    faq_id INTEGER REFERENCES support_bot_faq(id) ON DELETE SET NULL,
    variation_id INTEGER
        REFERENCES support_bot_faq_variation(id) ON DELETE SET NULL,
    unknown_question_id INTEGER
        REFERENCES support_bot_unknown_question(id) ON DELETE SET NULL,
    reason VARCHAR(1000) NOT NULL DEFAULT '',
    details JSON NOT NULL DEFAULT '{}'::json,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_support_bot_knowledge_audit_event_type
    ON support_bot_knowledge_audit(event_type);
CREATE INDEX IF NOT EXISTS ix_support_bot_knowledge_audit_faq_id
    ON support_bot_knowledge_audit(faq_id);
CREATE INDEX IF NOT EXISTS ix_support_bot_knowledge_audit_variation_id
    ON support_bot_knowledge_audit(variation_id);
CREATE INDEX IF NOT EXISTS ix_support_bot_knowledge_audit_unknown_question_id
    ON support_bot_knowledge_audit(unknown_question_id);
CREATE INDEX IF NOT EXISTS ix_support_bot_knowledge_audit_created_at
    ON support_bot_knowledge_audit(created_at);

WITH legacy_variations AS (
    SELECT
        faq.id AS faq_id,
        faq.question AS question,
        faq.status AS status,
        TRUE AS is_primary,
        COALESCE(faq.created_by_admin_id, faq.updated_by_admin_id) AS actor_id
    FROM support_bot_faq AS faq

    UNION ALL

    SELECT
        faq.id AS faq_id,
        btrim(variation.question) AS question,
        faq.status AS status,
        FALSE AS is_primary,
        COALESCE(faq.created_by_admin_id, faq.updated_by_admin_id) AS actor_id
    FROM support_bot_faq AS faq
    CROSS JOIN LATERAL regexp_split_to_table(
        COALESCE(faq.variations, ''),
        E'[\\n' || chr(59) || E']+'
    ) AS variation(question)
    WHERE btrim(variation.question) <> ''
),
normalized_variations AS (
    SELECT
        faq_id,
        question,
        left(
            lower(btrim(regexp_replace(question, '[^[:alnum:]]+', ' ', 'g'))),
            1000
        )
            AS normalized_question,
        status,
        is_primary,
        actor_id
    FROM legacy_variations
)
INSERT INTO support_bot_faq_variation (
    faq_id,
    question,
    normalized_question,
    status,
    is_primary,
    created_by_admin_id,
    updated_by_admin_id
)
SELECT
    faq_id,
    question,
    normalized_question,
    status,
    is_primary,
    actor_id,
    actor_id
FROM normalized_variations
WHERE normalized_question <> ''
ORDER BY faq_id, is_primary DESC
ON CONFLICT (faq_id, normalized_question) DO NOTHING;
