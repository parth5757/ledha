import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.accounts.services import issue_tokens
from apps.core.tenancy import HEADER as BUSINESS_HEADER
from tests.factories import make_business, make_member


@pytest.fixture(autouse=True)
def _reload_reference_data(request):
    """A ``transaction=True`` test empties every table when it ends, including the
    national reference data (states, UQC, GST rates) the migrations loaded. Load it
    again so the tests after it see the same database as the others."""
    yield
    marker = request.node.get_closest_marker("django_db")
    if marker and marker.kwargs.get("transaction"):
        from apps.reference import loader

        with request.getfixturevalue("django_db_blocker").unblock():
            loader.load()


@pytest.fixture(autouse=True)
def _clear_throttle_counters():
    cache.clear()
    yield
    cache.clear()


def api_client(user=None, business=None, **headers) -> APIClient:
    """APIClient logged in as ``user`` (without a token) and working on ``business``."""
    client = APIClient()
    if user is not None:
        client.force_authenticate(user)
    if business is not None:
        headers[BUSINESS_HEADER] = str(business.pk)
    client.credentials(
        **{f"HTTP_{name.upper().replace('-', '_')}": v for name, v in headers.items()}
    )
    return client


def jwt_client(user, business=None, **headers) -> APIClient:
    """APIClient that sends a real access token for ``user``, like a frontend does."""
    headers["Authorization"] = f"Bearer {issue_tokens(user)['access']}"
    return api_client(None, business, **headers)


@pytest.fixture
def business_a(db):
    return make_business("Business A")


@pytest.fixture
def business_b(db):
    return make_business("Business B")


@pytest.fixture
def owner_a(business_a):
    return make_member(business_a)


@pytest.fixture
def owner_b(business_b):
    return make_member(business_b)


@pytest.fixture
def client_a(owner_a, business_a):
    return api_client(owner_a, business_a)


def run_commit_checks() -> None:
    """Run deferred constraint triggers now, as COMMIT would.

    Tests run inside a transaction that is rolled back, so checks deferred to commit
    (e.g. "every journal entry balances") would otherwise never run.
    """
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")
