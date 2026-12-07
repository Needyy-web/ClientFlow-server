# ClientFlow API

FastAPI API for a B2B CRM running on PostgreSQL and SQLAlchemy Core. The [frontend](https://github.com/Needyy-web/ClientFlow-frontend) is deployed separately.

## Run locally

Install Python 3.12 and PostgreSQL 17. Create an empty database and give a local PostgreSQL login ownership. Copy `.env.example` to `.env` and set its connection details.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
```

### Database

Set `PGHOST`, `PGPORT`, `PGUSER`, and `PGDATABASE` to your local database settings. Use a password prompt or a protected `.pgpass` file. Run the following from the server checkout on a **new, empty database**.

```sh
for migration in migrations/000_*.sql migrations/00[3-9]_*.sql; do
  psql -X -v ON_ERROR_STOP=1 -f "$migration" || exit 1
done
```

`000_base_schema.sql` includes the effects of 001 and 002. Upgrades should start after the last applied migration. For a database already at 006, apply just 007. Never reapply 003 to a running installation because its historical backfill marks pre-existing accounts verified. Take a PostgreSQL backup and rehearse restore before upgrading a deployed database.

Migration 007 adds workspace indexes and a partial unique index permitting at most one owner per organization. Before upgrading older installations, check for legacy organizations with a missing or duplicate owner.

```sql
SELECT o.id, COUNT(u.id) AS owners
FROM organizations o
LEFT JOIN users u ON u.organization_id = o.id AND u.role = 'Owner'
GROUP BY o.id HAVING COUNT(u.id) <> 1;
```

Resolve any discrepancies with the organization operators before running the migration.

```sh
python -m uvicorn main:app --host 127.0.0.1 --port 8000
curl -f http://127.0.0.1:8000/health/ready
```

See [demo instructions](SEEDING.md) for a separate demo database and [frontend E2E setup](https://github.com/Needyy-web/ClientFlow-frontend) for a browser test that receives synthetic email via local SMTP.

## Production

- Set `ENVIRONMENT=production` and set `FRONTEND_URL` to the public HTTPS frontend origin. Include that exact origin in `FRONTEND_ORIGINS` (comma-separated for multiple origins). The production cookie remains Secure, HttpOnly and SameSite=Lax.
- Set the frontend’s `NEXT_PUBLIC_API_BASE_URL=/api` and `API_BASE_URL` to FastAPI’s reachable URL. Next.js handles the reverse proxy and keeps the avatar handler local. Keep the backend on a private listener if deployment networking allows it.
- Start with one API worker per installation because authentication rate limits are local to a process. Pass forwarded-header trust only for your actual proxy. Disable raw URL, query string and request-body logs at the edge for authentication links, email changes and invitations. Limit request sizes upstream, allowing enough for a 2 MiB multipart avatar.
- Use `GET /` for liveness and `GET /health/ready` for PostgreSQL readiness. Apply migrations before starting the API. Set the server and PostgreSQL timezone to UTC for stored legacy timestamps. Monitor API errors, SMTP delivery and PostgreSQL backups.
- Cleanup runs at startup and every six hours. You can also run `python -m organization_cleanup` from a configured API host. A PostgreSQL advisory lock prevents overlapping cleanup runs.

### ONREZA service, database and transactional mail

Select the FastAPI process preset with Python 3.12 and ASGI entry point `main:app`. Install the production packages from `requirements.txt`. Use `/health/ready` as the readiness check after applying the existing migrations. [ONREZA FastAPI documentation](https://docs.onreza.ru/projects/frameworks/)

Use the managed database connection string as the backend's `DATABASE_URL`. A nonempty URL takes precedence over `DB_*`. The application accepts `postgresql://` and `postgres://`, and passes connection parameters to Psycopg. Production DSNs default to `sslmode=verify-full` and refuse modes that can connect unencrypted. For ONREZA's KAIKI v2 hostname, keep `sslmode=verify-full`. With this mode, the application uses the system trust store when no CA is specified. Use `sslrootcert=/path/to/ca.pem` in the DSN or set `PGSSLROOTCERT` for a provider-supplied CA. Keep the managed database hostname in the connection string so certificate hostname verification can succeed. [ONREZA managed PostgreSQL documentation](https://docs.onreza.ru/integrations/postgresql/)

### Public demo on ONREZA

Use a separate managed PostgreSQL database for the public demo. Configure the following backend variables:

| Variable | Value |
| --- | --- |
| `ENVIRONMENT` | `production` |
| `DEMO_MODE` | `true` |
| `DEMO_PASSWORD` | The demo password as a deployment secret, 12–72 UTF-8 bytes |
| `DATABASE_URL` | The managed PostgreSQL URL using `sslmode=verify-full` |
| `FRONTEND_URL`, `FRONTEND_ORIGINS` | The exact public frontend HTTPS origin, without a path |

The public login is `demo@example.com`. Quick sign-in verifies the configured password against the seeded bcrypt hash and issues the same production session cookie as manual sign-in. The demo accepts only the seeded verified employee account and serves CRM data read-only. Sign-in and individual sign-out remain available. Registration, email operations and all workspace writes are blocked, including account changes and deletion. Separate demo and production databases so only synthetic data is visible with the public login.

**SQL Console on an empty database.** Generate one transaction containing the schema and data using the same `DEMO_PASSWORD` as the backend:

```sh
python -m seed_demo --write-sql ClientFlow-ONREZA-demo.sql
```

Run the whole file in ONREZA SQL Console. The generated file includes migration `000`, migrations `003–007`, a demo workspace, three members, two clients, four orders and one notification. It contains password hashes. It is intended for a fresh database.

**Command on an already migrated but empty demo database.** Set `DATABASE_URL`, `DEMO_MODE=true` and the same `DEMO_PASSWORD`, then run:

```sh
python -m seed_demo
```

Both methods seed once and preserve existing data. For the frontend, set `DEMO_MODE=true` at build time and runtime. See the [frontend repository](https://github.com/Needyy-web/ClientFlow-frontend).

### Normal SMTP setup

For ordinary production, set `SMTP_HOST` and `SMTP_FROM`. Configure `SMTP_PORT`, `SMTP_USER` and `SMTP_PASSWORD` if required by your server, and use `SMTP_TLS=true` for STARTTLS or `SMTP_SSL=true` for implicit TLS. Local Compose can continue using `DB_*` and SMTP. Local development also retains the console mail fallback. When running FastAPI with an injected port, use `python -m uvicorn main:app --host 0.0.0.0 --port "${PORT:-8000}"`.

## API and permissions

Set `ENABLE_API_DOCS=true` in development for `/docs` and `/openapi.json`. Sign-in, registration, profile and invitation workflows use JSON. Avatar upload uses multipart. Private routes authenticate the host-only `session_token` cookie.

| Area | Routes and behavior |
| --- | --- |
| Auth | `/auth/register`, `/auth/register/resend`, `/auth/register/confirm`, `/auth/login`, `/auth/me`, `/auth/password-reset/*`, `/auth/password/change`, `/auth/email-change/*`, `/auth/logout`, `/auth/logout-all`. Verification requires the token and the original registration password. |
| Dashboard | `GET /dashboard`. Open counts exclude archive and terminal statuses. Overdue means an open order due before today in UTC. Recent activity lists newly created unarchived orders. Assignments show the signed-in user's open orders. |
| Clients | `GET/POST /client_companies`, `GET/PATCH/DELETE /client_companies/{id}`. PATCH distinguishes omitted and empty contact fields. Delete returns 409 when any order still references the company. |
| Orders | `GET/POST /orders`, `GET/PATCH/DELETE /orders/{id}`. Archive and restore by PATCH `is_archived`. Pass `archived=true` to list archival records. Permanent deletion requires Owner or Admin and a record already in the archive. The order’s attachments, comments, activity and notifications follow existing DB cascade rules. |
| Organization | `GET/POST /organizations`, `PATCH/DELETE /organizations/{id}`, `POST /organizations/{id}/transfer` or `/cancel-deletion`. |
| Employees | `GET /users`, `PATCH /users/{id}/role`, `DELETE /users/{id}`, `/invitations` and its token routes. |
| Settings | `GET /settings`, `GET/PATCH/DELETE /users/me`, `GET/PUT/DELETE /users/me/avatar`, `GET/PATCH /users/me/preferences`. |
| Notifications | `GET /notifications`, `GET /notifications/unread-count`, `POST /notifications/{id}/read`, `POST /notifications/read-all`. |

| Operation | Owner | Admin | Employee |
| --- | --- | --- | --- |
| Organization clients, order CRUD up to archive/restore, members list | Yes | Yes | Yes |
| Permanently delete archived orders | Yes | Yes | No |
| Invite or revoke invitations | Yes | Yes | No |
| Remove employees | Yes | Yes | No |
| Remove administrators or assign admin role | Yes | No | No |
| Rename, transfer, schedule or cancel organization deletion | Yes | No | No |
| Edit own account and preferences | Yes | Yes | Yes |

The Owner can only be changed through ownership transfer. Account deletion requires the account password and is blocked for an Owner with other members. All private resources are scoped server-side.

## Tests

Install `requirements-dev.txt` and run `python -m pytest -ra` with a local PostgreSQL login able to create a dedicated test database. The fixture uses `DB_*` (including when a managed `DATABASE_URL` is set) and recreates `<DB_NAME>_test` or `TEST_DB_NAME`, rejects an identical database name, and applies the same migrations as a fresh deployment. GitHub Actions runs the same suite on temporary PostgreSQL 17.

See [SECURITY_AUDIT.md](SECURITY_AUDIT.md) and [TASKS.md](TASKS.md) for scope and remaining deployment checks.
