"""Audit log written by the service layer (development plan 3.2.7, rule R8)."""

from decimal import Decimal

import pytest

from apps.audit import services as audit
from apps.audit.models import AuditLog
from apps.core import services
from tests.factories import TENANT_FACTORIES
from tests.tenant_testapp.models import Gadget, Widget

pytestmark = pytest.mark.django_db

GADGETS = "/api/v1/test/gadgets/"


def test_api_create_writes_audit_with_user_ip_and_device(client_a, owner_a, business_a):
    response = client_a.post(
        GADGETS, {"name": "Salt", "price": "20.5"}, format="json", HTTP_X_DEVICE_ID="android-7f3a"
    )
    assert response.status_code == 201

    entry = AuditLog.objects.get()
    assert entry.business == business_a
    assert entry.user == owner_a
    assert entry.action == "create"
    assert entry.model == "tenant_testapp.Gadget"
    assert entry.object_id == response.json()["id"]
    assert entry.before is None
    assert entry.after["name"] == "Salt"
    assert entry.after["price"] == "20.50"
    assert entry.after["created_by_id"] == str(owner_a.pk)
    assert entry.ip == "127.0.0.1"
    assert entry.device == "android-7f3a"


def test_api_update_writes_before_and_after(client_a, business_a):
    gadget = TENANT_FACTORIES[Gadget].make(business_a)
    response = client_a.patch(f"{GADGETS}{gadget.pk}/", {"price": "12.00"}, format="json")
    assert response.status_code == 200

    entry = AuditLog.objects.get(action="update")
    assert entry.before["price"] == "10.00"
    assert entry.after["price"] == "12.00"


def test_api_delete_writes_before(client_a, business_a):
    gadget = TENANT_FACTORIES[Gadget].make(business_a)
    assert client_a.delete(f"{GADGETS}{gadget.pk}/").status_code == 204

    entry = AuditLog.objects.get(action="delete")
    assert entry.object_id == str(gadget.pk)
    assert entry.before["name"] == gadget.name
    assert entry.after is None


def test_failed_delete_writes_no_audit(client_a, business_a):
    widget = TENANT_FACTORIES[Widget].make(business_a)
    assert client_a.delete(f"{GADGETS}{widget.gadget_id}/").status_code == 409
    assert not AuditLog.objects.filter(action="delete").exists()


def test_service_outside_a_request_has_no_ip_or_device(business_a, owner_a):
    gadget = services.create_object(
        Gadget, business=business_a, user=owner_a, data={"name": "Tea", "price": Decimal("5")}
    )
    entry = AuditLog.objects.get(object_id=str(gadget.pk))
    assert entry.ip is None
    assert entry.device == ""
    assert gadget.created_by == owner_a


def test_service_sets_many_to_many(business_a, owner_a):
    extra = TENANT_FACTORIES[Gadget].make(business_a)
    gadget = TENANT_FACTORIES[Gadget].make(business_a)
    widget = services.create_object(
        Widget,
        business=business_a,
        user=owner_a,
        data={"name": "W", "gadget": gadget, "extras": [extra]},
    )
    assert list(widget.extras.all()) == [extra]


def test_audit_entries_cannot_be_changed_or_deleted(business_a, owner_a):
    gadget = TENANT_FACTORIES[Gadget].make(business_a)
    entry = audit.record(business=business_a, user=owner_a, action="create", instance=gadget)

    entry.action = "delete"
    with pytest.raises(RuntimeError):
        entry.save()
    with pytest.raises(RuntimeError):
        entry.delete()


def test_snapshot_is_json_safe(business_a):
    gadget = Gadget.objects.get(pk=TENANT_FACTORIES[Gadget].make(business_a).pk)
    data = audit.snapshot(gadget)
    assert data["price"] == "10.00"
    assert data["id"] == str(gadget.pk)
    assert data["business_id"] == str(business_a.pk)
    assert isinstance(data["created_at"], str)
