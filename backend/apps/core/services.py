"""Service-layer convention (development plan 3.2.2, rule R10).

Views validate input with serializers and then call a service. Services hold the
business logic, run inside one ``transaction.atomic()``, never trust totals sent by the
client, and write the audit log.

Every service:
- takes keyword arguments, including ``business`` and ``user`` (or an instance that
  already belongs to a business);
- raises ``apps.core.exceptions`` errors (or Django ``ValidationError``) for anything the
  user must fix, never returns error values;
- returns the saved model instance(s).

The generic services below are enough for simple master data. Modules with real rules
(invoices, stock, payments) write their own services and point their viewsets at them.
"""

from contextlib import contextmanager

from django.core.exceptions import ValidationError
from django.db import IntegrityError, models, transaction
from django.db.models import ProtectedError, RestrictedError
from django.utils.translation import gettext as _
from psycopg import errors as pg_errors

from apps.audit import services as audit
from apps.audit.models import AuditAction

from .exceptions import ConflictError


@contextmanager
def duplicates_as_conflict():
    """Turn a unique-constraint violation into a 409 ``duplicate`` error."""
    try:
        with transaction.atomic():
            yield
    except IntegrityError as exc:
        if isinstance(exc.__cause__, pg_errors.UniqueViolation):
            raise ConflictError(
                _("A record with these details already exists."), code="duplicate"
            ) from exc
        raise


class FieldErrors:
    """Collects field errors and raises them together."""

    def __init__(self):
        self.errors: dict[str, list[str]] = {}

    def add(self, field: str, message) -> None:
        self.errors.setdefault(field, []).append(str(message))

    def check(self, field: str, function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except ValidationError as exc:
            for message in exc.messages:
                self.add(field, message)
            return None

    def raise_if_any(self) -> None:
        if self.errors:
            raise ValidationError(self.errors)


def _user_or_none(user):
    return user if getattr(user, "is_authenticated", False) else None


def _split_many_to_many(model: type[models.Model], data: dict) -> tuple[dict, dict]:
    m2m_names = {field.name for field in model._meta.many_to_many}
    plain = {key: value for key, value in data.items() if key not in m2m_names}
    related = {key: value for key, value in data.items() if key in m2m_names}
    return plain, related


@transaction.atomic
def create_object(model: type[models.Model], *, business, user, data: dict) -> models.Model:
    plain, related = _split_many_to_many(model, data)
    instance = model(business=business, created_by=_user_or_none(user), **plain)
    with duplicates_as_conflict():
        instance.save()
    for name, values in related.items():
        getattr(instance, name).set(values)
    audit.record(
        business=business,
        user=user,
        action=AuditAction.CREATE,
        instance=instance,
        after=audit.snapshot(instance),
    )
    return instance


@transaction.atomic
def update_object(instance: models.Model, *, user, data: dict) -> models.Model:
    # Lock the row so two people editing at once cannot lose each other's change silently.
    instance = type(instance).objects.select_for_update().get(pk=instance.pk)
    before = audit.snapshot(instance)
    plain, related = _split_many_to_many(type(instance), data)
    for name, value in plain.items():
        setattr(instance, name, value)
    with duplicates_as_conflict():
        instance.save()
    for name, values in related.items():
        getattr(instance, name).set(values)
    after = audit.snapshot(instance)
    audit.record(
        business=instance.business,
        user=user,
        action=AuditAction.UPDATE,
        instance=instance,
        before=before,
        after=after,
    )
    return instance


@transaction.atomic
def delete_object(instance: models.Model, *, user) -> None:
    """Delete master data or a draft. Rows already used elsewhere cannot be deleted (R3)."""
    before = audit.snapshot(instance)
    business, label, pk = instance.business, audit.model_label(instance), instance.pk
    try:
        with transaction.atomic():
            instance.delete()
    except (ProtectedError, RestrictedError):
        raise ConflictError(
            _("This record is used elsewhere, so it cannot be deleted. Deactivate it instead."),
            code="in_use",
        ) from None
    audit.record(
        business=business,
        user=user,
        action=AuditAction.DELETE,
        model=label,
        object_id=pk,
        before=before,
    )
