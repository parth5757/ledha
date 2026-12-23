"""Permissions matrix (testing plan A5.2): every role x every endpoint x every method.

``EXPECTED`` is written by hand from development plan 2.2.4. It is deliberately not
derived from the code, so a wrong permission class shows up as a failure. Every tenant
endpoint discovered from the URLconf must have a row for each of its methods, so a new
endpoint cannot be added without deciding who may use it.

Allowed means the role is not refused (no 401/403); the request may still fail for
other reasons (validation). Denied means 403 ``permission_denied``.
Reports are included. Account-scoped endpoints (``/businesses/``) are covered in
tests/api/test_businesses.py.
"""

import pytest

from apps.tenancy.models import Role
from tests.api.isolation import _error_code, _model, _send, discover
from tests.conftest import api_client
from tests.factories import TENANT_FACTORIES, make_business, make_member

pytestmark = pytest.mark.django_db

ALL = frozenset(Role.values)
OWNER = frozenset({Role.OWNER})
BOOKS = frozenset({Role.OWNER, Role.ACCOUNTANT})  # accounting and reports

EXPECTED: dict[tuple[str, str], frozenset[str]] = {
    # Test-only endpoints (tests/tenant_testapp): any member.
    ("test-gadget-list", "get"): ALL,
    ("test-gadget-list", "post"): ALL,
    ("test-gadget-detail", "get"): ALL,
    ("test-gadget-detail", "put"): ALL,
    ("test-gadget-detail", "patch"): ALL,
    ("test-gadget-detail", "delete"): ALL,
    ("test-gadget-deactivate", "post"): ALL,
    ("test-widget-list", "get"): ALL,
    ("test-widget-list", "post"): ALL,
    ("test-widget-detail", "get"): ALL,
    ("test-widget-detail", "put"): ALL,
    ("test-widget-detail", "patch"): ALL,
    ("test-widget-detail", "delete"): ALL,
    # User management: owner only (2.2.4: "Accountant: ... No user management").
    ("member-list", "get"): OWNER,
    ("member-detail", "get"): OWNER,
    ("member-detail", "patch"): OWNER,
    ("member-deactivate", "post"): OWNER,
    ("member-reactivate", "post"): OWNER,
    ("invite-list", "get"): OWNER,
    ("invite-list", "post"): OWNER,
    ("invite-detail", "get"): OWNER,
    ("invite-revoke", "post"): OWNER,
    # Accounting (2.2.4: accountant does all accounting and reports; billing staff
    # "cannot see ... reports"; store staff "no money screens").
    ("account-list", "get"): BOOKS,
    ("account-detail", "get"): BOOKS,
    ("report-trial-balance", "get"): BOOKS,
}

# Masters (2.2.4: accountant "can edit masters"; staff only read them: billing staff
# pick products, store staff need products and warehouses).
MASTERS = frozenset({Role.OWNER, Role.ACCOUNTANT})
for _basename in ("category", "unit", "product", "warehouse"):
    EXPECTED.update(
        {
            (f"{_basename}-list", "get"): ALL,
            (f"{_basename}-detail", "get"): ALL,
            (f"{_basename}-list", "post"): MASTERS,
            (f"{_basename}-detail", "patch"): MASTERS,
            (f"{_basename}-detail", "delete"): MASTERS,
            (f"{_basename}-deactivate", "post"): MASTERS,
            (f"{_basename}-reactivate", "post"): MASTERS,
        }
    )
EXPECTED[("warehouse-make-default", "post")] = MASTERS

# Parties: everyone but delivery reads them; billing staff may add customers at the
# counter (Task 5 decision); only owner and accountant edit, delete or deactivate.
NOT_DELIVERY = ALL - {Role.DELIVERY}
EXPECTED.update(
    {
        ("party-list", "get"): NOT_DELIVERY,
        ("party-detail", "get"): NOT_DELIVERY,
        ("party-list", "post"): MASTERS | {Role.BILLING_STAFF},
        ("party-detail", "patch"): MASTERS,
        ("party-detail", "delete"): MASTERS,
        ("party-deactivate", "post"): MASTERS,
        ("party-reactivate", "post"): MASTERS,
    }
)

# Stock (2.2.4): everyone but delivery sees stock levels and movements (billing staff
# check stock while selling); adjustments and transfers are store work: owner and store
# staff (manage_stock). Opening stock is master setup: owner and accountant.
STOCK = frozenset({Role.OWNER, Role.STORE_STAFF})
EXPECTED.update(
    {
        ("stock-balance-list", "get"): NOT_DELIVERY,
        ("stock-movement-list", "get"): NOT_DELIVERY,
        ("stock-movement-detail", "get"): NOT_DELIVERY,
        ("stock-transfer-list", "get"): STOCK,
        ("stock-transfer-list", "post"): STOCK,
        ("stock-transfer-detail", "get"): STOCK,
        ("stock-adjustment-list", "get"): STOCK,
        ("stock-adjustment-list", "post"): STOCK,
        ("stock-adjustment-detail", "get"): STOCK,
        ("product-opening-stock", "post"): MASTERS,
    }
)

# Excel import and its template: owner and accountant (they edit masters).
for _basename in ("product", "party"):
    EXPECTED[(f"{_basename}-import-file", "post")] = MASTERS
    EXPECTED[(f"{_basename}-import-template", "get")] = MASTERS

TENANT_ENDPOINTS = [e for e in discover() if e.is_tenant or e.is_report]
CASES = [
    (endpoint, method, role)
    for endpoint in TENANT_ENDPOINTS
    for method in endpoint.methods
    for role in Role.values
]


def check_permission(endpoint, method: str, role: str, allowed: bool) -> None:
    business = make_business()
    user = make_member(business, role)
    if endpoint.is_report:
        url, body = endpoint.url(), None
    else:
        factory = TENANT_FACTORIES[_model(endpoint)]
        obj = factory.make(business)
        url = endpoint.url(obj.pk) if endpoint.is_detail else endpoint.url()
        body = factory.payload(business)

    response = _send(api_client(user, business), method, url, body)
    code = _error_code(response)
    where = f"{role} {method.upper()} {endpoint.label}"
    if allowed:
        assert response.status_code not in (401, 403), f"{where}: refused ({code})"
        assert response.status_code < 500, f"{where}: server error"
    else:
        assert (response.status_code, code) == (403, "permission_denied"), (
            f"{where}: expected 403 permission_denied, got {response.status_code} {code}"
        )


def test_every_tenant_endpoint_is_in_the_matrix():
    discovered = {(e.name, m) for e in TENANT_ENDPOINTS for m in e.methods}
    missing = sorted(discovered - set(EXPECTED))
    stale = sorted(set(EXPECTED) - discovered)
    assert not missing, f"Add these to EXPECTED with the roles allowed: {missing}"
    assert not stale, f"These routes no longer exist; remove them from EXPECTED: {stale}"


@pytest.mark.parametrize(
    ("endpoint", "method", "role"),
    CASES,
    ids=[f"{role}-{method}-{e.name}" for e, method, role in CASES],
)
def test_permissions(endpoint, method, role):
    check_permission(endpoint, method, role, role in EXPECTED[(endpoint.name, method)])


def test_matrix_catches_a_missing_permission(settings):
    settings.ROOT_URLCONF = "tests.api.leaky_urls"
    endpoint = next(e for e in discover("tests.api.leaky_urls") if e.name == "leaky-member-list")
    with pytest.raises(AssertionError) as caught:
        check_permission(endpoint, "get", Role.BILLING_STAFF, allowed=False)
    assert "expected 403 permission_denied, got 200" in str(caught.value)
