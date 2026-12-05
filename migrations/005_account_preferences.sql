-- Per-account appearance and localization preferences.
--
-- Apply after 004:
--   psql -U postgres -d clientflow -f migrations/005_account_preferences.sql

BEGIN;

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS theme VARCHAR(8) NOT NULL DEFAULT 'light',
    ADD COLUMN IF NOT EXISTS language VARCHAR(2) NOT NULL DEFAULT 'ru',
    ADD COLUMN IF NOT EXISTS date_format VARCHAR(10) NOT NULL DEFAULT 'DD.MM.YYYY';

ALTER TABLE users
    DROP CONSTRAINT IF EXISTS users_theme_check,
    DROP CONSTRAINT IF EXISTS users_language_check,
    DROP CONSTRAINT IF EXISTS users_date_format_check;

ALTER TABLE users
    ADD CONSTRAINT users_theme_check
        CHECK (theme IN ('light', 'dark')),
    ADD CONSTRAINT users_language_check
        CHECK (language IN ('ru', 'en')),
    ADD CONSTRAINT users_date_format_check
        CHECK (date_format IN ('DD.MM.YYYY', 'MM/DD/YYYY', 'YYYY-MM-DD'));

COMMIT;
