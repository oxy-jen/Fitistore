-- Additive support-bot training and telemetry schema.
-- Existing FAQ and unanswered-question rows are preserved.

ALTER TABLE support_bot_faq
    ADD COLUMN IF NOT EXISTS title VARCHAR(240) NOT NULL DEFAULT '';
ALTER TABLE support_bot_faq
    ADD COLUMN IF NOT EXISTS action_type VARCHAR(32) NOT NULL DEFAULT 'answer_only'
        CHECK (action_type IN ('answer_only', 'show_products', 'verify_order',
                               'connect_to_agent', 'call_support'));
ALTER TABLE support_bot_faq
    ADD COLUMN IF NOT EXISTS language VARCHAR(24) NOT NULL DEFAULT 'multi';
ALTER TABLE support_bot_faq
    ADD COLUMN IF NOT EXISTS priority INTEGER NOT NULL DEFAULT 0;
ALTER TABLE support_bot_faq
    ADD COLUMN IF NOT EXISTS status VARCHAR(16) NOT NULL DEFAULT 'draft';
ALTER TABLE support_bot_faq
    ADD COLUMN IF NOT EXISTS review_date DATE;

UPDATE support_bot_faq
SET title = question
WHERE title = '';
UPDATE support_bot_faq
SET status = CASE WHEN active THEN 'active' ELSE 'draft' END
WHERE status = 'draft';
CREATE INDEX IF NOT EXISTS ix_support_bot_faq_status
    ON support_bot_faq(status);

ALTER TABLE support_bot_unknown_question
    ADD COLUMN IF NOT EXISTS admin_notes TEXT NOT NULL DEFAULT '';
ALTER TABLE support_bot_unknown_question
    ADD COLUMN IF NOT EXISTS merged_into_id INTEGER
        REFERENCES support_bot_unknown_question(id) ON DELETE SET NULL;
ALTER TABLE support_bot_unknown_question
    ADD COLUMN IF NOT EXISTS linked_faq_id INTEGER
        REFERENCES support_bot_faq(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS ix_support_bot_unknown_merged_into_id
    ON support_bot_unknown_question(merged_into_id);
CREATE INDEX IF NOT EXISTS ix_support_bot_unknown_linked_faq_id
    ON support_bot_unknown_question(linked_faq_id);

CREATE TABLE IF NOT EXISTS support_bot_knowledge_relationship (
    id SERIAL PRIMARY KEY,
    source_faq_id INTEGER NOT NULL
        REFERENCES support_bot_faq(id) ON DELETE CASCADE,
    target_faq_id INTEGER NOT NULL
        REFERENCES support_bot_faq(id) ON DELETE CASCADE,
    relationship_type VARCHAR(24) NOT NULL,
    created_by_admin_id INTEGER REFERENCES admin_user(id) ON DELETE SET NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_support_bot_relationship_type
        CHECK (relationship_type IN ('related', 'depends_on', 'follow_up', 'alternative', 'contradicts')),
    CONSTRAINT ck_support_bot_relationship_distinct CHECK (source_faq_id <> target_faq_id),
    CONSTRAINT uq_support_bot_knowledge_relationship
        UNIQUE (source_faq_id, target_faq_id, relationship_type)
);
CREATE INDEX IF NOT EXISTS ix_support_bot_knowledge_relationship_source_faq_id
    ON support_bot_knowledge_relationship(source_faq_id);
CREATE INDEX IF NOT EXISTS ix_support_bot_knowledge_relationship_target_faq_id
    ON support_bot_knowledge_relationship(target_faq_id);

CREATE TABLE IF NOT EXISTS support_bot_faq_embedding (
    faq_id INTEGER PRIMARY KEY
        REFERENCES support_bot_faq(id) ON DELETE CASCADE,
    provider VARCHAR(40) NOT NULL,
    model VARCHAR(120) NOT NULL,
    source_hash VARCHAR(64) NOT NULL,
    embedding JSON NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS support_bot_configuration (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    confidence_threshold DOUBLE PRECISION NOT NULL DEFAULT 0.58
        CHECK (confidence_threshold >= 0 AND confidence_threshold <= 1),
    max_results INTEGER NOT NULL DEFAULT 5 CHECK (max_results BETWEEN 1 AND 10),
    generation_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    updated_by_admin_id INTEGER REFERENCES admin_user(id) ON DELETE SET NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);
INSERT INTO support_bot_configuration (id)
VALUES (1)
ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS support_bot_interaction (
    id SERIAL PRIMARY KEY,
    conversation_id INTEGER NOT NULL
        REFERENCES support_conversation(id) ON DELETE CASCADE,
    customer_message_id INTEGER NOT NULL UNIQUE
        REFERENCES support_message(id) ON DELETE CASCADE,
    bot_message_id INTEGER NOT NULL UNIQUE
        REFERENCES support_message(id) ON DELETE CASCADE,
    topic VARCHAR(24) NOT NULL DEFAULT 'general',
    detected_intent VARCHAR(40) NOT NULL DEFAULT 'general',
    language VARCHAR(16) NOT NULL DEFAULT 'unknown',
    confidence DOUBLE PRECISION NOT NULL DEFAULT 0
        CHECK (confidence >= 0 AND confidence <= 1),
    retrieved_faq_ids JSON NOT NULL DEFAULT '[]',
    live_data_sources JSON NOT NULL DEFAULT '[]',
    response_source VARCHAR(32) NOT NULL DEFAULT 'template',
    fallback_reason VARCHAR(120) NOT NULL DEFAULT '',
    latency_ms INTEGER NOT NULL DEFAULT 0 CHECK (latency_ms >= 0),
    escalated BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_support_bot_interaction_conversation_id
    ON support_bot_interaction(conversation_id);
CREATE INDEX IF NOT EXISTS ix_support_bot_interaction_created_source
    ON support_bot_interaction(created_at, response_source);

CREATE TABLE IF NOT EXISTS support_bot_message_feedback (
    id SERIAL PRIMARY KEY,
    conversation_id INTEGER NOT NULL
        REFERENCES support_conversation(id) ON DELETE CASCADE,
    message_id INTEGER NOT NULL UNIQUE
        REFERENCES support_message(id) ON DELETE CASCADE,
    reviewer_admin_id INTEGER REFERENCES admin_user(id) ON DELETE SET NULL,
    label VARCHAR(32) NOT NULL
        CHECK (label IN ('good_answer', 'incorrect_answer', 'missing_information',
                         'needs_clarification', 'human_only', 'potential_training')),
    notes VARCHAR(500) NOT NULL DEFAULT '',
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_support_bot_message_feedback_conversation_id
    ON support_bot_message_feedback(conversation_id);
