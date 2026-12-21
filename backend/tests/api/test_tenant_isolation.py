"""Tenant isolation for every endpoint (testing plan A5.1).

The endpoints are discovered from the URLconf at collection time, so a new endpoint is
covered as soon as it is routed. A route that is neither a TenantViewSet nor
account-scoped (AccountScopedMixin) must be listed in PUBLIC_VIEWS
(tests/api/isolation.py) or the test fails.
"""

import pytest

from tests.api.isolation import (
    check_isolation,
    check_report_isolation,
    check_requires_login,
    discover,
    unscoped_views,
)
from tests.conftest import api_client
from tests.factories import make_member

pytestmark = pytest.mark.django_db

ENDPOINTS = discover()
TENANT_ENDPOINTS = [e for e in ENDPOINTS if e.is_tenant]
ACCOUNT_ENDPOINTS = [e for e in ENDPOINTS if e.is_account]
REPORT_ENDPOINTS = [e for e in ENDPOINTS if e.is_report]
LEAKY_URLCONF = "tests.api.leaky_urls"
GADGETS_URL = "/api/v1/test/gadgets/"


def test_endpoints_are_discovered():
    names = {e.name for e in TENANT_ENDPOINTS}
    assert {
        "test-gadget-list",
        "test-gadget-detail",
        "test-gadget-deactivate",
        "test-widget-list",
        "test-widget-detail",
    } <= names


def test_every_api_view_is_tenant_scoped_or_public():
    assert unscoped_views(ENDPOINTS) == []


def test_report_endpoints_are_discovered():
    assert "report-trial-balance" in {e.name for e in REPORT_ENDPOINTS}


@pytest.mark.parametrize("endpoint", REPORT_ENDPOINTS, ids=lambda e: e.label)
def test_report_isolation(endpoint, owner_a, business_a, business_b, owner_b):
    check_report_isolation(endpoint, user_a=owner_a, business_a=business_a, business_b=business_b)


def test_account_endpoints_are_discovered():
    assert {"me", "me-password"} <= {e.name for e in ACCOUNT_ENDPOINTS}


@pytest.mark.parametrize("endpoint", ACCOUNT_ENDPOINTS, ids=lambda e: e.label)
def test_account_endpoints_require_login(endpoint):
    check_requires_login(endpoint)


@pytest.mark.parametrize("endpoint", TENANT_ENDPOINTS, ids=lambda e: e.label)
def test_tenant_isolation(endpoint, owner_a, business_a, business_b, owner_b):
    check_isolation(endpoint, user_a=owner_a, business_a=business_a, business_b=business_b)


def test_inactive_membership_is_forbidden(business_a):
    user = make_member(business_a, is_active=False)
    response = api_client(user, business_a).get(GADGETS_URL)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "business_forbidden"


def test_inactive_business_is_forbidden(business_a, owner_a):
    business_a.is_active = False
    business_a.save()
    response = api_client(owner_a, business_a).get(GADGETS_URL)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "business_forbidden"


def test_unknown_business_is_forbidden(owner_a):
    response = api_client(owner_a, **{"X-Business-ID": "00000000-0000-0000-0000-000000000000"}).get(
        GADGETS_URL
    )
    assert response.status_code == 403


@pytest.mark.parametrize("header", [None, "", "not-a-uuid"])
def test_missing_or_bad_business_header(owner_a, header):
    headers = {} if header is None else {"X-Business-ID": header}
    response = api_client(owner_a, **headers).get(GADGETS_URL)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "business_required"


# --- The checks themselves must catch leaks -----------------------------------------


def test_discovery_flags_views_that_bypass_tenant_viewset():
    assert unscoped_views(discover(LEAKY_URLCONF)) == ["/api/v1/unscoped/ [UnscopedView]"]


def test_login_check_catches_an_open_account_view(settings):
    settings.ROOT_URLCONF = LEAKY_URLCONF
    endpoint = next(e for e in discover(LEAKY_URLCONF) if e.name == "open-account")
    with pytest.raises(AssertionError) as caught:
        check_requires_login(endpoint)
    assert "GET without login: expected 401 not_authenticated, got 200" in str(caught.value)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("leaky-gadget-detail", "GET on Business B's object: expected 404, got 200"),
        ("leaky-gadget-detail", "DELETE on Business B's object: expected 404, got 204"),
        ("leaky-gadget-deactivate", "POST on Business B's object: expected 404, got 200"),
        ("leaky-gadget-list", "GET list returned Business B's row"),
        ("leaky-widget-list", "'gadget' pointing to Business B's object"),
        ("leaky-widget-list", "'extras' pointing to Business B's object"),
    ],
)
def test_checks_catch_a_leaky_viewset(settings, name, expected, owner_a, business_a, business_b):
    settings.ROOT_URLCONF = LEAKY_URLCONF
    endpoint = next(e for e in discover(LEAKY_URLCONF) if e.name == name)
    with pytest.raises(AssertionError) as caught:
        check_isolation(endpoint, user_a=owner_a, business_a=business_a, business_b=business_b)
    assert expected in str(caught.value)
