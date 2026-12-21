"""Writing the audit log. Called by services, never by signals (development plan 3.2.7)."""

import json

from django.core.serializers.json import DjangoJSONEncoder
from django.db import models

from apps.core.request_context import get_request_context

from .models import AuditLog

# Never copied into the audit log, whatever the model.
SECRET_FIELDS = frozenset({"password"})


def snapshot(instance: models.Model) -> dict:
    """JSON-safe copy of a model's stored fields. Decimals become strings ("1180.00").

    Secrets (password hashes) are left out.
    """
    data = {
        field.attname: getattr(instance, field.attname)
        for field in instance._meta.concrete_fields
        if field.attname not in SECRET_FIELDS
    }
    return json.loads(json.dumps(data, cls=DjangoJSONEncoder))


def model_label(instance_or_model) -> str:
    return instance_or_model._meta.label


def record(
    *,
    business,
    user,
    action: str,
    instance: models.Model | None = None,
    model: str | None = None,
    object_id=None,
    before: dict | None = None,
    after: dict | None = None,
) -> AuditLog:
    """Add one audit entry. IP and device come from the current request, if any.

    ``business`` is None only for account-level events (register, profile, password).
    """
    if instance is not None:
        model = model or model_label(instance)
        object_id = object_id if object_id is not None else instance.pk
    if not model or object_id is None:
        raise ValueError("record() needs an instance, or both model and object_id.")

    context = get_request_context()
    return AuditLog.objects.create(
        business=business,
        user=user if getattr(user, "is_authenticated", False) else None,
        action=action,
        model=model,
        object_id=str(object_id),
        before=before,
        after=after,
        ip=context.ip,
        device=context.device,
    )
