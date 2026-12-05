-- Security hardening for accounts, invitations and legacy token storage.
--
-- Run once against the ClientFlow PostgreSQL database after 001:
--   psql -U postgres -d clientflow -f migrations/002_security_hardening.sql
--
-- Fixes:
--   * case-insensitive uniqueness of user emails;
--   * at most one active invitation per organization/email;
--   * no plaintext invitation tokens left in the database or backup table.

BEGIN;

-- Login and registration compare emails case-insensitively, while the old
-- unique constraint was case-sensitive. Normalize existing rows first, then
-- enforce uniqueness on LOWER(email) so a race cannot create two accounts.
UPDATE users
SET email = LOWER(email)
WHERE email <> LOWER(email);

CREATE UNIQUE INDEX IF NOT EXISTS users_email_lower_unique
    ON users (LOWER(email));

-- Concurrent invitations for the same address must not create several active
-- tokens. Revoked invitations are kept for audit and are excluded.
CREATE UNIQUE INDEX IF NOT EXISTS invitations_active_org_email_unique
    ON invitations (organization_id, LOWER(email))
    WHERE revoked_at IS NULL;

-- Legacy rows stored the raw token before SHA-256 hashing was introduced.
-- Hash them so the database never keeps a usable plaintext token.
UPDATE invitations
SET token_hash = encode(sha256(convert_to(token_hash, 'UTF8')), 'hex')
WHERE token_hash !~ '^[0-9a-f]{64}$';

ALTER TABLE invitations
    DROP CONSTRAINT IF EXISTS invitations_token_hash_format_check;

ALTER TABLE invitations
    ADD CONSTRAINT invitations_token_hash_format_check
    CHECK (token_hash ~ '^[0-9a-f]{64}$');

-- The pre-migration backup table also contains raw tokens. Scrub it too.
DO $$
BEGIN
    IF to_regclass('public.invitations_backup_20261204') IS NOT NULL THEN
        UPDATE invitations_backup_20261204
        SET token = encode(sha256(convert_to(token, 'UTF8')), 'hex')
        WHERE token !~ '^[0-9a-f]{64}$';
    END IF;
END
$$;

COMMIT;
