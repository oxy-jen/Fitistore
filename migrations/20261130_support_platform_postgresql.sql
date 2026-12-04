ALTER TABLE admin_user
    ADD COLUMN IF NOT EXISTS email VARCHAR(254);
ALTER TABLE admin_user
    ADD COLUMN IF NOT EXISTS role VARCHAR(20) NOT NULL DEFAULT 'admin';
ALTER TABLE admin_user
    ADD COLUMN IF NOT EXISTS active BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE admin_user
    ADD COLUMN IF NOT EXISTS can_manage_support_agents BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE admin_user
    ADD COLUMN IF NOT EXISTS support_knowledge_only BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE admin_user
    ADD COLUMN IF NOT EXISTS display_name VARCHAR(100) NOT NULL DEFAULT '';
ALTER TABLE admin_user
    ADD COLUMN IF NOT EXISTS biography VARCHAR(500) NOT NULL DEFAULT '';
ALTER TABLE admin_user
    ADD COLUMN IF NOT EXISTS profile_image_url VARCHAR(500) NOT NULL DEFAULT '';
ALTER TABLE admin_user
    ADD COLUMN IF NOT EXISTS email_verified_at TIMESTAMP WITHOUT TIME ZONE;
ALTER TABLE admin_user
    ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMP WITHOUT TIME ZONE;
ALTER TABLE support_conversation
    ADD COLUMN IF NOT EXISTS customer_rating INTEGER;
ALTER TABLE support_conversation
    ADD COLUMN IF NOT EXISTS customer_rating_comment VARCHAR(1000) NOT NULL DEFAULT '';
ALTER TABLE support_conversation
    ADD COLUMN IF NOT EXISTS customer_rated_at TIMESTAMP WITHOUT TIME ZONE;

CREATE UNIQUE INDEX IF NOT EXISTS uq_admin_user_email
    ON admin_user (email);

CREATE TABLE IF NOT EXISTS support_agent_invitation (
    id SERIAL PRIMARY KEY,
    admin_user_id INTEGER NOT NULL REFERENCES admin_user(id) ON DELETE CASCADE,
    invited_by_admin_id INTEGER REFERENCES admin_user(id) ON DELETE SET NULL,
    token_hash VARCHAR(64) NOT NULL UNIQUE,
    expires_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    accepted_at TIMESTAMP WITHOUT TIME ZONE,
    revoked_at TIMESTAMP WITHOUT TIME ZONE,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_support_agent_invitation_admin_user_id
    ON support_agent_invitation (admin_user_id);

CREATE TABLE IF NOT EXISTS support_agent_name_change_request (
    id SERIAL PRIMARY KEY,
    admin_user_id INTEGER NOT NULL REFERENCES admin_user(id) ON DELETE CASCADE,
    current_name VARCHAR(100) NOT NULL,
    requested_name VARCHAR(100) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected')),
    reviewed_by_admin_id INTEGER REFERENCES admin_user(id) ON DELETE SET NULL,
    reviewed_at TIMESTAMP WITHOUT TIME ZONE,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_support_agent_name_change_request_admin_user_id
    ON support_agent_name_change_request (admin_user_id);

CREATE TABLE IF NOT EXISTS support_internal_note (
    id SERIAL PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES support_conversation(id) ON DELETE CASCADE,
    author_admin_id INTEGER REFERENCES admin_user(id) ON DELETE SET NULL,
    author_name VARCHAR(100) NOT NULL,
    body VARCHAR(2000) NOT NULL
        CHECK (length(trim(body)) BETWEEN 1 AND 2000),
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_support_internal_note_conversation_id
    ON support_internal_note (conversation_id);

CREATE TABLE IF NOT EXISTS support_audit_event (
    id SERIAL PRIMARY KEY,
    actor_admin_id INTEGER REFERENCES admin_user(id) ON DELETE SET NULL,
    target_admin_id INTEGER REFERENCES admin_user(id) ON DELETE SET NULL,
    conversation_id INTEGER REFERENCES support_conversation(id) ON DELETE SET NULL,
    event_type VARCHAR(40) NOT NULL,
    details VARCHAR(1000) NOT NULL DEFAULT '',
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);
