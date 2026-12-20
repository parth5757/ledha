"""Base models shared by every domain app (development plan 3.2.1)."""

import uuid

from django.db import models


class TenantQuerySet(models.QuerySet):
    def for_business(self, business):
        """Rows of one business. The only way views and services should query tenant data."""
        if business is None:
            raise ValueError("for_business() needs a business; got None.")
        return self.filter(business=business)


class TenantManager(models.Manager.from_queryset(TenantQuerySet)):
    pass


class TenantModel(models.Model):
    """Every business record inherits this (rule R1)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    business = models.ForeignKey("tenancy.Business", on_delete=models.PROTECT, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    objects = TenantManager()

    class Meta:
        abstract = True


class IdempotencyRecord(models.Model):
    """Stored outcome of a create/post request sent with an Idempotency-Key (3.2.4).

    The row is inserted when the request starts and completed in the same transaction,
    so other connections only ever see completed rows.
    """

    id = models.BigAutoField(primary_key=True)
    business = models.ForeignKey("tenancy.Business", on_delete=models.CASCADE, related_name="+")
    key = models.CharField(max_length=255)
    user = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    request_hash = models.CharField(max_length=64)
    response_status = models.PositiveSmallIntegerField(null=True, blank=True)
    response_body = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)

    objects = TenantManager()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["business", "key"], name="idempotency_unique_key"),
        ]

    def __str__(self) -> str:
        return f"{self.business_id}:{self.key}"
