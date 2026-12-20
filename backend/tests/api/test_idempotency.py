"""Idempotency-Key (development plan 3.2.4, testing plan A4 third bullet)."""

import threading
from datetime import timedelta
from unittest import mock

import pytest
from django.db import connection
from django.utils import timezone

from apps.core import services
from apps.core.models import IdempotencyRecord
from apps.core.tasks import purge_expired_idempotency_records
from tests.conftest import api_client
from tests.factories import make_business, make_member
from tests.tenant_testapp.models import Gadget

GADGETS = "/api/v1/test/gadgets/"


def post(client, body, key=None):
    headers = {"HTTP_IDEMPOTENCY_KEY": key} if key is not None else {}
    return client.post(GADGETS, body, format="json", **headers)


@pytest.mark.django_db
class TestIdempotency:
    def test_repeat_returns_the_first_response(self, client_a):
        first = post(client_a, {"name": "Salt", "price": "20"}, key="k1")
        second = post(client_a, {"name": "Salt", "price": "20"}, key="k1")

        assert first.status_code == second.status_code == 201
        assert second.json() == first.json()
        assert second.headers["Idempotent-Replayed"] == "true"
        assert "Idempotent-Replayed" not in first.headers
        assert Gadget.objects.count() == 1

    def test_without_key_each_post_creates(self, client_a):
        post(client_a, {"name": "A"})
        post(client_a, {"name": "B"})
        assert Gadget.objects.count() == 2

    def test_same_key_different_body_is_rejected(self, client_a):
        post(client_a, {"name": "Salt"}, key="k1")
        response = post(client_a, {"name": "Sugar"}, key="k1")
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "idempotency_key_reused"
        assert Gadget.objects.count() == 1

    def test_same_key_other_user_is_rejected(self, client_a, business_a):
        post(client_a, {"name": "Salt"}, key="k1")
        colleague = api_client(make_member(business_a), business_a)
        response = post(colleague, {"name": "Salt"}, key="k1")
        assert response.status_code == 422

    def test_failed_request_does_not_keep_the_key(self, client_a):
        bad = post(client_a, {"price": "1"}, key="k1")
        assert bad.status_code == 400
        assert not IdempotencyRecord.objects.exists()

        good = post(client_a, {"name": "Salt", "price": "1"}, key="k1")
        assert good.status_code == 201

    def test_keys_are_per_business(self, client_a, owner_b, business_b):
        client_b = api_client(owner_b, business_b)
        assert post(client_a, {"name": "Salt"}, key="k1").status_code == 201
        assert post(client_b, {"name": "Salt"}, key="k1").status_code == 201
        assert Gadget.objects.count() == 2

    def test_expired_key_is_a_new_request(self, client_a):
        post(client_a, {"name": "Salt"}, key="k1")
        IdempotencyRecord.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        response = post(client_a, {"name": "Salt"}, key="k1")
        assert response.status_code == 409  # a real second create: duplicate name
        assert response.json()["error"]["code"] == "duplicate"

    def test_record_expires_after_48_hours(self, client_a):
        post(client_a, {"name": "Salt"}, key="k1")
        record = IdempotencyRecord.objects.get()
        assert abs(record.expires_at - record.created_at - timedelta(hours=48)) < timedelta(
            seconds=5
        )

    @pytest.mark.parametrize("key", ["", " padded ", "x" * 256, "tab\there"])
    def test_invalid_key(self, client_a, key):
        response = post(client_a, {"name": "Salt"}, key=key)
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "idempotency_key_invalid"
        assert not Gadget.objects.exists()

    def test_purge_task_deletes_only_expired(self, client_a):
        post(client_a, {"name": "A"}, key="old")
        post(client_a, {"name": "B"}, key="new")
        IdempotencyRecord.objects.filter(key="old").update(expires_at=timezone.now())

        assert purge_expired_idempotency_records.delay().get() == 1
        assert list(IdempotencyRecord.objects.values_list("key", flat=True)) == ["new"]


@pytest.mark.django_db(transaction=True)
def test_parallel_requests_with_same_key_create_one_row():
    business = make_business()
    user = make_member(business)
    barrier = threading.Barrier(2)
    responses = []
    original = services.create_object

    def slow_create(*args, **kwargs):
        instance = original(*args, **kwargs)
        threading.Event().wait(0.5)  # hold the transaction open while the other request arrives
        return instance

    def worker():
        try:
            client = api_client(user, business)
            barrier.wait()
            responses.append(post(client, {"name": "Salt"}, key="same"))
        finally:
            connection.close()

    with mock.patch.object(services, "create_object", side_effect=slow_create):
        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

    assert [r.status_code for r in responses] == [201, 201]
    assert responses[0].json() == responses[1].json()
    assert sorted(r.headers.get("Idempotent-Replayed", "") for r in responses) == ["", "true"]
    assert Gadget.objects.count() == 1
