from unittest import mock

import pytest
from django.db import OperationalError, connection
from django.urls import reverse

pytestmark = pytest.mark.django_db

HEALTH_URL = "/api/v1/health/"


def test_health_url_is_versioned():
    assert reverse("health") == HEALTH_URL


def test_health_ok_without_login(client):
    response = client.get(HEALTH_URL)

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok", "redis": "ok"}


def test_health_reports_redis_down(client, settings):
    # Port 1 is never a Redis server: this is a real connection failure, not a mock.
    settings.REDIS_URL = "redis://127.0.0.1:1/0"

    response = client.get(HEALTH_URL)

    assert response.status_code == 503
    assert response.json() == {"status": "error", "database": "ok", "redis": "error"}


def test_health_reports_database_down(client):
    with mock.patch.object(connection, "cursor", side_effect=OperationalError("down")):
        response = client.get(HEALTH_URL)

    assert response.status_code == 503
    assert response.json() == {"status": "error", "database": "error", "redis": "ok"}


def test_health_rejects_writes(client):
    assert client.post(HEALTH_URL).status_code == 405
