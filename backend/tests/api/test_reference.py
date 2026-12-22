"""Reference data endpoints: any logged-in user, no business needed."""

import pytest
from freezegun import freeze_time

from tests.conftest import api_client
from tests.factories import make_user

pytestmark = pytest.mark.django_db


@pytest.fixture
def client():
    return api_client(make_user())  # no X-Business-ID


def test_states(client):
    states = client.get("/api/v1/reference/states/").json()
    assert {"code": "24", "name": "Gujarat", "kind": "state", "is_active": True} in states
    assert any(s["code"] == "25" and not s["is_active"] for s in states)


def test_uqc(client):
    assert {"code": "NOS", "description": "Numbers"} in client.get("/api/v1/reference/uqc/").json()


@freeze_time("2026-12-22 06:00:00")
def test_tax_rates_in_effect_today(client):
    rates = client.get("/api/v1/reference/tax-rates/").json()
    labels = [r["label"] for r in rates]
    assert "GST 18%" in labels and "GST 40%" in labels and "Exempt" in labels
    assert "GST 12%" not in labels
    eighteen = next(r for r in rates if r["label"] == "GST 18%")
    assert (eighteen["rate"], eighteen["cess_rate"]) == ("18.00", "0.00")


def test_tax_rates_on_a_date_and_all(client):
    on = [
        r["label"] for r in client.get("/api/v1/reference/tax-rates/", {"on": "2025-09-21"}).json()
    ]
    assert "GST 12%" in on and "GST 40%" not in on
    every = [r["label"] for r in client.get("/api/v1/reference/tax-rates/", {"all": "true"}).json()]
    assert {"GST 12%", "GST 40%"} <= set(every)


def test_bad_date_is_a_400(client):
    response = client.get("/api/v1/reference/tax-rates/", {"on": "someday"})
    assert response.status_code == 400
    assert "on" in response.json()["error"]["fields"]
