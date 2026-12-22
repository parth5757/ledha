"""Idempotency-Key handling (development plan 3.2.4).

Every POST to a tenant endpoint may send ``Idempotency-Key``. The key is stored per
business for 48 hours with the response of the first successful (2xx) request; every
repeat gets that response back instead of creating a duplicate.

The key's row is inserted at the start of the request and completed at its end, inside
the same transaction as the request's own writes (see ``TenantViewSet.dispatch``):
- success: the business data and the stored response commit together;
- failure: both roll back, so the client can correct the request and reuse the key;
- a parallel request with the same key waits on the row's unique index until the first
  request finishes, then replays its response (or runs, if the first one failed).
"""

import hashlib
import json
from datetime import timedelta

from django.conf import settings
from django.core.files.uploadedfile import UploadedFile
from django.core.serializers.json import DjangoJSONEncoder
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from rest_framework import status

from .exceptions import ConflictError, LedhaError
from .models import IdempotencyRecord

HEADER = "Idempotency-Key"
REPLAY_HEADER = "Idempotent-Replayed"
MAX_KEY_LENGTH = 255


class IdempotencyKeyInvalid(LedhaError):
    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "idempotency_key_invalid"
    default_message = _("Idempotency-Key must be 1 to 255 visible characters.")


class IdempotencyKeyReused(LedhaError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_code = "idempotency_key_reused"
    default_message = _("This Idempotency-Key was already used for a different request.")


class IdempotencyInProgress(ConflictError):
    default_code = "idempotency_in_progress"
    default_message = _("A request with this Idempotency-Key is still being processed.")


class StoredResponse(Exception):
    """Raised to short-circuit a view with the response stored for a repeated key."""

    def __init__(self, status_code: int, body: object):
        super().__init__(status_code)
        self.status_code = status_code
        self.body = body


def ttl() -> timedelta:
    return timedelta(hours=settings.IDEMPOTENCY_TTL_HOURS)


class _Encoder(DjangoJSONEncoder):
    """Uploaded files (Excel imports) are fingerprinted by their content."""

    def default(self, o):
        if isinstance(o, UploadedFile):
            digest = hashlib.sha256()
            for chunk in o.chunks():
                digest.update(chunk)
            o.seek(0)
            return {"file_sha256": digest.hexdigest()}
        return super().default(o)


def to_json(data) -> object:
    """Plain JSON copy (Decimals and UUIDs become strings, files their hash)."""
    return json.loads(json.dumps(data, cls=_Encoder))


def fingerprint(*, method: str, path: str, user_id, data) -> str:
    payload = json.dumps(
        {"method": method, "path": path, "user": str(user_id), "data": to_json(data)},
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def validate_key(key: str) -> str:
    if not key or len(key) > MAX_KEY_LENGTH or not key.isprintable() or key.strip() != key:
        raise IdempotencyKeyInvalid()
    return key


def claim(*, business, user, key: str, request_hash: str) -> IdempotencyRecord:
    """Claim a key for a new request. Must run inside the request's transaction.

    Raises StoredResponse when the key already succeeded, IdempotencyKeyReused when it
    was used for a different request.
    """
    validate_key(key)
    now = timezone.now()
    user = user if getattr(user, "is_authenticated", False) else None

    for _attempt in range(3):
        try:
            with transaction.atomic():  # savepoint: a duplicate key must not break the outer tx
                return IdempotencyRecord.objects.create(
                    business=business,
                    key=key,
                    user=user,
                    request_hash=request_hash,
                    expires_at=now + ttl(),
                )
        except IntegrityError:
            existing = IdempotencyRecord.objects.for_business(business).filter(key=key).first()
            if existing is None:
                continue  # Purged between our insert and our read: try again.
            if existing.expires_at <= now:
                existing.delete()
                continue
            if existing.request_hash != request_hash:
                raise IdempotencyKeyReused() from None
            if existing.response_status is None:
                raise IdempotencyInProgress() from None
            raise StoredResponse(existing.response_status, existing.response_body) from None
    raise IdempotencyInProgress()


def complete(record: IdempotencyRecord, *, status_code: int, body) -> None:
    record.response_status = status_code
    record.response_body = to_json(body)
    record.save(update_fields=["response_status", "response_body"])


def purge_expired(now=None) -> int:
    deleted, _details = IdempotencyRecord.objects.filter(
        expires_at__lte=now or timezone.now()
    ).delete()
    return deleted
