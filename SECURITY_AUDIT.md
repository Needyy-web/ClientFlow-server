# Security review

The review covered the API authorization and database paths for the ClientFlow MVP and the browser-to-API session flow. It used source review and normal integration tests on isolated PostgreSQL.

| Area | Control or result |
| --- | --- |
| Tenant isolation | Orders and client companies use the organization resolved from the authenticated session. Read, write, archive and delete paths check ownership in SQL. Related company and assignee checks are transaction-scoped. Dashboard and notifications have explicit organization predicates. Integration tests exercise independent organizations. |
| Destructive operations | Client deletion cannot cascade into orders. Permanent order deletion requires an archived order and Owner/Admin. Account deletion checks the password and rejects the last Owner while other members remain. Ownership transfer uses locks and a single transaction with an at-most-one DB index. |
| Sessions | Tokens are random and hashed at rest. Cookies are HttpOnly and SameSite=Lax, with Secure mandatory in production. Session expiration and revocation are server-side. Critical account flows exercise revocation in tests. |
| CSRF and CORS | Unsafe browser requests are rejected when their Origin is outside the explicit allowlist. Credentialed CORS uses the same origins. Cross-site Fetch Metadata is rejected when Origin is absent. Browsers on the same host use the same HTTPS origin through the reverse proxy. |
| Tokens and account disclosure | Verification requires the registration password in addition to the emailed token. Re-registration replaces pending credentials and supersedes existing links for an unverified account. Recovery and registration return uniform responses for account existence. One-time tokens are consumed in transactions. |
| SQL and XSS | SQL inputs are bound parameters. Dynamic update columns are constrained to declared fields. React renders workspace text as text. API errors omit validation input, and private responses use no-store. |
| Media | Avatars are checked by MIME, size, decoded format and decoded dimensions, then safely re-encoded as JPEG. |
| Operational logs | API access log filter removes queries and bearer-token path segments. SQL errors hide parameters. SMTP logs omit recipient and message contents in production. Frontend pages containing tokens require no-store and use a no-referrer policy. |

## Deployment constraints

- Rate limiting is process-local. Use one worker or add an independently configured proxy rate limit before using multiple workers. Account existence responses are uniform, but synchronous SMTP timing may still differ between known and unknown addresses.
- The reverse proxy, CDN, APM and SMTP configuration must be reviewed on the target environment. In particular, exclude raw credential-bearing URLs and bodies from those systems' logs.
- The ownership index constrains duplicates. The application transactions maintain at least one owner while the organization exists. Users with direct database write access are outside that invariant.
- This review does not attest to dependency CVE coverage or to production infrastructure that was not supplied.
