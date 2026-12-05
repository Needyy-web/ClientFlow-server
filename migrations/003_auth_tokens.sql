-- Email-verified registration and one-time account tokens.
--
-- Apply after the baseline schema:
--   psql -U postgres -d clientflow -f migrations/003_auth_tokens.sql

BEGIN;

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS email_verified_at TIMESTAMP;

-- Existing accounts were created before verification existed. Do not lock
-- them out of their workspaces.
UPDATE users
SET email_verified_at = NOW()
WHERE email_verified_at IS NULL;

CREATE TABLE IF NOT EXISTS user_tokens (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose VARCHAR(32) NOT NULL,
    token_hash VARCHAR(64) NOT NULL UNIQUE,
    new_email VARCHAR(255),
    expires_at TIMESTAMP NOT NULL,
    used_at TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT user_tokens_purpose_check
        CHECK (purpose IN ('email_verify', 'password_reset', 'email_change')),
    CONSTRAINT user_tokens_hash_format_check
        CHECK (token_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT user_tokens_new_email_check
        CHECK (
            (purpose = 'email_change' AND new_email IS NOT NULL)
            OR (purpose <> 'email_change' AND new_email IS NULL)
        )
);

-- At most one active token per user and purpose. Issuing a new token marks the
-- previous one used inside the same transaction.
CREATE UNIQUE INDEX IF NOT EXISTS user_tokens_active_user_purpose_unique
    ON user_tokens (user_id, purpose)
    WHERE used_at IS NULL;

CREATE INDEX IF NOT EXISTS user_tokens_expires_at_idx
    ON user_tokens (expires_at)
    WHERE used_at IS NULL;

COMMIT;
