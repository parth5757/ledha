# ADR 0002 — Authentication, businesses, roles and invites

Status: accepted (Task 3) · Spec: development plan 3.4.1, 2.2.4, 3.2.6, 3.3 Tenancy ·
Tests: testing plan A5.2, A5.4

## Users and login

- `accounts.User` keeps `AbstractUser` and its UUID primary key. It adds `full_name`,
  `phone` and `language` (en/hi/gu).
- People log in with an **email or an Indian mobile number**.
  - Phones are stored as `+91XXXXXXXXXX`. Login accepts any common spelling
    (`98250 12345`, `+91-98250-12345`, `098250…`).
  - Email (case-insensitive) and phone are each unique when filled in, enforced by
    the database.
- `username` stays only for Django admin and `createsuperuser`. The API fills it
  with an internal value that nobody sees.
- Passwords use Argon2 and Django's four password validators. Tests use MD5 for
  speed; a settings test checks that the base settings use Argon2.
- Users are never deleted. Removing someone deactivates their Membership.

## Tokens (djangorestframework-simplejwt)

- **Lifetimes:** access tokens last 15 minutes and refresh tokens 30 days
  (`JWT_ACCESS_MINUTES`, `JWT_REFRESH_DAYS`).
- **Rotation:** every refresh returns a new refresh token and blacklists the old
  one, so a refresh token works once.
  - The rotation locks the outstanding-token row, so two parallel refreshes with
    the same token cannot both succeed.
- **Logout** blacklists this device's refresh token.
- **Changing or resetting a password** blacklists all of that user's refresh tokens.
  Access tokens already issued expire on their own, within 15 minutes.
- **Losing access to a business is immediate**, because every tenant request checks
  the membership.
- JWT is the **only** API authenticator. Session login exists only for Django admin.
  - A request without a token gets **401 `not_authenticated`** with
    `WWW-Authenticate: Bearer`.
  - A bad or expired token gets **401 `token_not_valid`**, which tells the client to
    refresh.
- Tokens travel in the JSON body. Keeping the web app's refresh token in an
  httpOnly cookie (2.1) is decided when the web app is built.
- A daily Celery beat job removes expired tokens.

## Password reset

- Reset works by **email only**.
  - Users who registered with only a phone number cannot reset their password
    until SMS OTP exists (decision, Task 3).
- `POST /auth/password-reset/` always answers 202, so it does not reveal who has an
  account.
- The Celery worker builds the link, so no secret passes through the broker. Links
  use Django's token generator: they last 1 hour (`PASSWORD_RESET_TIMEOUT`) and
  work once.

## Throttling

| Scope | Limit | Key |
|---|---|---|
| `login` | 10/min | IP |
| `login_account` | 20/hour | the email or phone tried (normalised, hashed) |
| `register` | 10/hour | IP |
| `password_reset`, `password_reset_account` | 5/hour | IP; email |
| `invite` | 30/hour | IP (invite preview and accept) |
| `anon` / `user` | 60/min / 1200/min | everything else |

- Counters live in the Django cache, which is Redis (`REDIS_URL`), so they count
  across all workers.
- `/health/` is not throttled, because it must still answer during a Redis outage.
- The client IP is `REMOTE_ADDR` unless `NUM_PROXIES` says how many proxies sit in
  front. With DRF's default, a client could forge `X-Forwarded-For` and get around
  the throttle.

## Three kinds of endpoints

| Kind | Base | Needs | Isolation test checks |
|---|---|---|---|
| Public | `apps.core.views.PublicView` + listed in `PUBLIC_VIEWS` | nothing | — |
| Account-scoped | `apps.core.views.AccountScopedMixin` | login | 401 `not_authenticated` for every method |
| Tenant | `apps.core.viewsets.TenantGenericViewSet` / `TenantViewSet` | login + `X-Business-ID` | full A5.1 checks |

- A route that is none of these fails the isolation test.
- `TenantViewSet` is `TenantGenericViewSet` plus all five DRF mixins.
- Endpoints that offer fewer actions combine `TenantGenericViewSet` with only the
  mixins they need, **with `TenantGenericViewSet` listed first**. Listing it later
  raises a `TypeError` at import, because DRF's `perform_*` would skip the service
  layer.
- `PartialUpdateMixin` gives PATCH without PUT.

## Businesses

- **Creating a business:** `tenancy.services.create_business` runs in one
  transaction. It creates:
  - the Business
  - the owner Membership
  - the current FinancialYear
  - the default Warehouse
  - one NumberSeries per document type (the sales invoice prefix comes from the
    setup wizard)
  - the chart of accounts, through `tenancy.setup.create_chart_of_accounts`. This
    is a placeholder that does nothing; Task 4 fills it in.

  If any step fails, nothing is created. Every row is audited.
- **"Today"** is the India date (`BUSINESS_TIME_ZONE = Asia/Kolkata`). At
  31 March 18:31 UTC it is already 1 April in India, so a business created then
  starts in the new financial year. Stored times stay UTC.
- **Warehouse:** a minimal `inventory.Warehouse` (name, address, is_default,
  is_active) lives in the `inventory` app, where 3.1 places it. The database allows
  one default per business and unique names. Task 5 adds its API; Task 6 adds stock.
- **Validation:**
  - GSTIN: format and mod-36 check character, and the state code must match the
    business.
  - PAN: must equal characters 3–12 of the GSTIN, and is filled in from the GSTIN
    when left empty.
  - Composition scheme needs a GSTIN.
  - The validators are in `apps/core/validators.py` for reuse by parties (Task 5).
  - State codes are checked for format only; the list of codes is seed data
    (Task 5).
- `fy_start_month` is not settable through the API, because the financial year is
  April–March (R7).
- **Switching business:** `GET /businesses/` lists the active businesses where the
  user is an active member, with their role and capabilities. The client sends the
  chosen id as `X-Business-ID`. Another business's id is a 404.
- **Not covered:**
  - The logo comes with the `files` app.
  - Business creation does not support `Idempotency-Key`, because idempotency
    records belong to a business.

## Roles and permissions

- `apps/tenancy/permissions.py` maps each role (2.2.4) to a set of **capabilities**.
- Endpoints require a capability through generated DRF classes (`CanManageUsers`,
  `CanViewCost`, …), never a role name.
- The classes run after the business is resolved and read `request.membership`.
  Denied requests get 403 `permission_denied`.
- **Test (A5.2):** `tests/api/test_permissions_matrix.py`.
  - It holds a hand-written table of (route, method) → roles allowed. It tries every
    role against every tenant endpoint and method.
  - It fails if a discovered endpoint or method has no row, so **a new endpoint needs
    a row there**, just as it needs a factory in `TENANT_FACTORIES`.
- Field hiding for `CanViewCost` (purchase price, margin) comes with the first cost
  field (Task 5).

## Memberships

- Only the owner can manage people (`manage_users`). The available actions are list,
  change role (PATCH), deactivate and reactivate. There is no create (that goes
  through invites), no PUT and no DELETE.
- Nobody can change their own role.
- A business always keeps at least one active owner whose user account is active.
  - The service locks the business's memberships and checks this after every change.
  - Two owners demoting each other at the same moment cannot leave the business
    without an owner.

## Invites

- An invite is sent by email and/or mobile number, with a role.
- The token is `django.core.signing` with its own salt and a 7-day max age
  (`INVITE_MAX_AGE_DAYS`). The token itself is not stored.
- The `Invite` row decides whether the token still works: pending/accepted/revoked,
  plus `expires_at`, which is checked as well as the signature.
- The create response contains the token and link **once**, so the owner can share
  them on WhatsApp. Email invites are also mailed; the worker makes its own token.
- A new invite to the same person revokes the earlier pending one.
- **Accepting** needs login, and the user's email or phone must match the invite
  (decision, Task 3).
  - Email and phone are not verified yet, so this protection is partial until
    verification exists.
- Accepting creates the membership, or reactivates a removed one with the invited
  role. The invite then cannot be used again.
- `POST /auth/invites/preview/` is public and throttled. It shows the business,
  role, inviter and a masked contact.

## Audit

- `AuditLog.business` is nullable: account events (register, profile, password
  change and reset) belong to a user, not a business.
- `audit.snapshot()` never includes `password`, whatever the model.
