-- Profile avatars stored in PostgreSQL.
--
-- Apply after 003:
--   psql -U postgres -d clientflow -f migrations/004_profile_avatar.sql

BEGIN;

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS avatar_data BYTEA,
    ADD COLUMN IF NOT EXISTS avatar_content_type VARCHAR(64),
    ADD COLUMN IF NOT EXISTS avatar_updated_at TIMESTAMP;

ALTER TABLE users
    DROP CONSTRAINT IF EXISTS users_avatar_pair_check;

ALTER TABLE users
    ADD CONSTRAINT users_avatar_pair_check
    CHECK (
        (avatar_data IS NULL AND avatar_content_type IS NULL AND avatar_updated_at IS NULL)
        OR (avatar_data IS NOT NULL AND avatar_content_type IS NOT NULL AND avatar_updated_at IS NOT NULL)
    );

COMMIT;
