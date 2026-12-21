# ADR 0001 — Core patterns: tenancy, services, errors, idempotency, audit, numbering

Status: accepted (Task 2) · Spec: development plan 3.2.1–3.2.8

## Tenancy

- Every business record inherits `apps.core.models.TenantModel` (UUID id, `business`,
  `created_at`, `updated_at`, `created_by`). Query it with
  `Model.objects.for_business(business)`.
- Every tenant endpoint is a `apps.core.viewsets.TenantViewSet` (or a
  `TenantGenericViewSet` with only some DRF mixins, see ADR 0002) with a
  `apps.core.serializers.TenantModelSerializer`.
  - The viewset requires login, then resolves `X-Business-ID` to `request.business` and
    `request.membership`. A missing or malformed header gives 400 `business_required`.
    No active membership in an active business gives 403 `business_forbidden`.
  - `get_queryset()` always filters by `request.business`, so another business's id is a 404.
  - The serializer limits every foreign key to a tenant model to the current business.
    It makes `business` and `created_by` read-only.
- **Why not a Django middleware:** it runs before DRF authentication, so with JWT
  (ADR 0002) it cannot see the user. Business resolution happens in
  `TenantViewSet.check_permissions()`, before role permission classes run, so they can
  read `request.membership`.
- `apps.core.request_context.RequestContextMiddleware` (a real Django middleware) only
  captures the IP and `X-Device-ID` for the audit log.

## Service layer

- Views validate with serializers and call a service. Services hold the logic, run in
  `transaction.atomic()`, recalculate everything, write the audit log and raise
  `apps.core.exceptions` errors.
- `TenantViewSet` never calls `serializer.save()`. It calls `create_object`,
  `update_object` and `delete_object`. By default these use the generic services in
  `apps.core.services`; modules with real rules override the hooks to call their own
  services.
- A unique-constraint violation becomes 409 `duplicate`. Deleting a row that is still
  referenced becomes 409 `in_use` (deactivate instead, rule R3).

## Error format

Every error, including unknown URLs and crashes, is
`{"error": {"code", "message", "fields"}}`. Nested field errors get paths such as
`lines[2].quantity`. The OpenAPI schema documents the format as `ErrorResponse` on every
tenant endpoint.

## Idempotency

- A POST with `Idempotency-Key` runs in one transaction.
- That transaction inserts the key's row first and stores the response last, so the
  business writes and the stored response commit together.
- A parallel request with the same key waits on the unique index. It then replays the
  stored response (with the header `Idempotent-Replayed: true`), or runs normally if
  the first request failed.
- Failed requests leave no key behind. The same key with a different body or user
  gives 422 `idempotency_key_reused`.
- Keys live 48 hours. An hourly Celery beat task purges expired ones.

## Audit log

- `apps.audit.services.record()` is called by services, never by signals.
- `snapshot()` gives JSON-safe before/after (Decimals as strings).
- Audit rows refuse `save()` after creation and refuse `delete()`.

## Numbering

- `apps.numbering.services.next_number(business=, doc_type=, day=)` locks the
  `NumberSeries` row (`select_for_update`) and returns e.g. `INV/2627/0001`.
- Numbers have at most 16 characters, using only A-Z, 0-9, `-` and `/`.
- A new financial year gets its own series automatically, copying last year's prefix
  and padding.
- Call it inside the posting transaction, so a failed post does not use up the number.
- Per-device reserved blocks come with offline billing.

## Tenant-isolation test (testing plan A5.1)

`tests/api/test_tenant_isolation.py` discovers every route under `/api/v1/` at
collection time.

- Any route that is not a `TenantViewSet` and not in `PUBLIC_VIEWS` fails.
- Each tenant endpoint is checked for:
  - not logged in → rejected
  - foreign `X-Business-ID` → 403
  - another business's ids → 404 for every method, and the row is unchanged
  - lists never contain another business's rows
  - a foreign key to another business's object → 400 on that field
  - the client cannot choose `business`
- **To add an endpoint:** route it, then add its model's factory to
  `TENANT_FACTORIES` in `tests/factories.py`. The test fails and names the model until
  you do.
- Meta-tests run the same checks against deliberately leaky viewsets
  (`tests/api/leaky_urls.py`) to prove they catch leaks.
