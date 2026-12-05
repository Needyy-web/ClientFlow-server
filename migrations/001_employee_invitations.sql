-- Employee management: secure, revocable, single-use invitations.
--
-- Run once against the ClientFlow PostgreSQL database before starting the API:
--   psql -U postgres -d clientflow -f migrations/001_employee_invitations.sql
--
-- The existing invitations table stored raw tokens. This migration renames the
-- column to token_hash, limits it to SHA-256 hex length and invalidates legacy
-- plaintext tokens. Revoked invitations are kept for audit purposes.

BEGIN;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'invitations'
          AND column_name = 'token'
    ) THEN
        ALTER TABLE invitations RENAME COLUMN token TO token_hash;
    END IF;
END
$$;

ALTER TABLE invitations ALTER COLUMN token_hash TYPE VARCHAR(64);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'invitations'
          AND column_name = 'revoked_at'
    ) THEN
        ALTER TABLE invitations ADD COLUMN revoked_at TIMESTAMP;
    END IF;
END
$$;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conrelid = 'invitations'::regclass
          AND conname = 'invitations_token_key'
    ) THEN
        ALTER TABLE invitations
            RENAME CONSTRAINT invitations_token_key TO invitations_token_hash_key;
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS invitations_organization_email_idx
    ON invitations (organization_id, LOWER(email));

-- Legacy rows contain raw tokens, not SHA-256 hashes. Revoke them so they can
-- no longer be used. Role is always Employee for newly created invitations.
UPDATE invitations
SET revoked_at = NOW()
WHERE token_hash !~ '^[0-9a-f]{64}$';

UPDATE invitations
SET role = 'Employee'
WHERE role <> 'Employee';

COMMIT;
