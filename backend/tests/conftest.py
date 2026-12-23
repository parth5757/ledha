import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.accounts.services import issue_tokens
from apps.core.tenancy import HEADER as BUSINESS_HEADER
from tests.factories import make_business, make_member


def _uses_database(request) -> bool:
    if request.node.get_closest_marker("django_db"):
        return True
    from django.test import TransactionTestCase  # Django/hypothesis test classes

    return isinstance(getattr(request, "instance", None), TransactionTestCase)


@pytest.fixture(autouse=True)
def _reference_data(request):
    """The national reference data (states, UQC, GST rates) is loaded by a migration,
    but a ``transaction=True`` test empties every table when it ends. Before each
    database test, load it again if it is gone, so every test sees the same data
    whatever ran before it."""
    if _uses_database(request):
        request.getfixturevalue("django_db_setup")  # the test database, never the real one
        from apps.reference import loader
        from apps.reference.models import State

        with request.getfixturevalue("django_db_blocker").unblock():
            if not State.objects.exists():
                loader.load()
    yield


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
