# ClientFlow MVP status

## Implemented

- Public landing and auth flows, email verification and resend, reset and change confirmations, separate public and account theme.
- Tenant dashboard with real counts, recent order creation, assigned open orders and in-place order creation.
- Company CRUD, contact validation, search and pagination. Linked orders block company deletion.
- Order CRUD, assignment, status, date, archive and restore. Owner/Admin permanent removal is archive-only.
- Employees, invitation lifecycle, organization ownership transfer, deferred deletion, cleanup and cancellation.
- Account profile, avatar crop and re-encoding, security controls, preferences and notifications.
- English/Russian dictionaries and date-format preferences for the workspace.
- Production examples, database migration instructions, readiness, roles and security documentation. Separate CI checks and a browser smoke test with local SMTP.

## Production handoff

- Apply migrations based on the database's recorded state. Check ownership integrity before 007.
- Verify real SMTP credentials and delivery, proxy origin routing, TLS, log redaction and backup restore in the target infrastructure.
- Screen-level filtering and pagination currently operate on the tenant results returned by the API. Introduce server-side list pagination if tenant sizes make full-list transfers expensive.
- Notification polling updates the unread badge while visible. The notifications screen refreshes on navigation and mutations.
- The Dashboard displays order creation activity. The MVP has no cross-entity audit feed.
