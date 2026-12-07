BEGIN;
CREATE INDEX IF NOT EXISTS client_companies_organization_idx
    ON public.client_companies (organization_id, id);
CREATE INDEX IF NOT EXISTS orders_company_archive_created_idx
    ON public.orders (client_company_id, is_archived, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS orders_assignee_idx
    ON public.orders (assignee_id) WHERE assignee_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS users_organization_idx
    ON public.users (organization_id) WHERE organization_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS users_one_owner_per_organization_idx
    ON public.users (organization_id) WHERE role = 'Owner';
COMMIT;
