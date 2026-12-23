"""Standard error format (development plan 3.2.5, testing plan A5.3)."""

from unittest import mock

import pytest
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError

from apps.core.exception_handler import exception_handler, flatten_errors
from apps.core.exceptions import BusinessRuleError
from tests.conftest import api_client
from tests.factories import TENANT_FACTORIES
from tests.tenant_testapp.models import Gadget, Widget
from tests.tenant_testapp.views import GadgetViewSet

pytestmark = pytest.mark.django_db

GADGETS = "/api/v1/test/gadgets/"


def assert_error(response, status: int, code: str) -> dict:
    assert response.status_code == status, response.content
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "fields"}
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    assert isinstance(body["error"]["fields"], dict)
    return body["error"]


def test_validation_error(client_a):
    error = assert_error(
        client_a.post(GADGETS, {"price": "abc"}, format="json"), 400, "validation_error"
    )
    assert set(error["fields"]) == {"name", "price"}
    assert all(isinstance(m, str) for msgs in error["fields"].values() for m in msgs)


def test_not_authenticated(business_a):
    response = api_client(None, business_a).get(GADGETS)
    assert_error(response, 401, "not_authenticated")
    assert response.headers["WWW-Authenticate"].startswith("Bearer")


def test_bad_token_is_token_not_valid(business_a):
    response = api_client(None, business_a, Authorization="Bearer not-a-token").get(GADGETS)
    error = assert_error(response, 401, "token_not_valid")
    assert error["message"] == "Your session has expired. Please log in again."


def test_business_forbidden(owner_a, business_b):
    assert_error(api_client(owner_a, business_b).get(GADGETS), 403, "business_forbidden")


def test_business_required(owner_a):
    assert_error(api_client(owner_a).get(GADGETS), 400, "business_required")


def test_not_found_object(client_a):
    url = f"{GADGETS}00000000-0000-0000-0000-000000000000/"
    assert_error(client_a.get(url), 404, "not_found")


def test_not_found_url(client_a):
    assert_error(client_a.get("/api/v1/no-such-thing/"), 404, "not_found")


def test_method_not_allowed(client_a):
    assert_error(client_a.put(GADGETS, {}, format="json"), 405, "method_not_allowed")


def test_parse_error(client_a):
    response = client_a.post(GADGETS, data="{not json", content_type="application/json")
    assert_error(response, 400, "parse_error")


def test_unsupported_media_type(client_a):
    response = client_a.post(
        GADGETS, data="name=x", content_type="application/x-www-form-urlencoded"
    )
    assert_error(response, 415, "unsupported_media_type")


def test_duplicate_is_conflict(client_a):
    assert client_a.post(GADGETS, {"name": "Salt"}, format="json").status_code == 201
    assert_error(client_a.post(GADGETS, {"name": "Salt"}, format="json"), 409, "duplicate")


def test_deleting_used_record_is_conflict(client_a, business_a):
    widget = TENANT_FACTORIES[Widget].make(business_a)
    response = client_a.delete(f"{GADGETS}{widget.gadget_id}/")
    assert_error(response, 409, "in_use")
    assert Gadget.objects.filter(pk=widget.gadget_id).exists()


def test_server_error(owner_a, business_a):
    client = api_client(owner_a, business_a)
    client.raise_request_exception = False
    with mock.patch.object(GadgetViewSet, "list", side_effect=RuntimeError("boom")):
        response = client.get(GADGETS)
    error = assert_error(response, 500, "server_error")
    assert "boom" not in error["message"]


def test_money_is_a_string_with_two_decimals(client_a):
    response = client_a.post(GADGETS, {"name": "Tea", "price": "118"}, format="json")
    assert response.status_code == 201
    assert response.json()["price"] == "118.00"


# --- Handler units -----------------------------------------------------------------


def test_nested_errors_get_paths():
    detail = {
        "lines": [
            {},
            {},
            {"quantity": ["Exceeds available stock"], "non_field_errors": ["Bad line"]},
        ],
        "party": {"gstin": ["Invalid GSTIN"]},
        "non_field_errors": ["Totals do not match"],
    }
    fields, general = flatten_errors(ValidationError(detail).detail)
    assert fields == {
        "lines[2].quantity": ["Exceeds available stock"],
        "lines[2]": ["Bad line"],
        "party.gstin": ["Invalid GSTIN"],
    }
    assert general == ["Totals do not match"]


def test_nested_serializer_errors_from_drf_get_index_paths():
    """DRF itself (3.16+) reports many=True errors as {index: errors}; the paths must be
    the same as the ones services use ("lines[1].quantity")."""
    from rest_framework import serializers

    class Line(serializers.Serializer):
        quantity = serializers.DecimalField(max_digits=14, decimal_places=3, min_value=1)

    class Document(serializers.Serializer):
        lines = Line(many=True)

    document = Document(data={"lines": [{"quantity": "1"}, {"quantity": "0"}, {}]})
    assert not document.is_valid()
    fields, general = flatten_errors(ValidationError(document.errors).detail)
    assert set(fields) == {"lines[1].quantity", "lines[2].quantity"}
    assert general == []


def test_business_rule_error_renders_its_code():
    exc = BusinessRuleError(
        "Only 3 units of Tata Salt 1kg in Main Shop",
        code="insufficient_stock",
        fields={"lines[2].quantity": ["Exceeds available stock"]},
    )
    response = exception_handler(exc, {})
    assert response.status_code == 422
    assert response.data == {
        "error": {
            "code": "insufficient_stock",
            "message": "Only 3 units of Tata Salt 1kg in Main Shop",
            "fields": {"lines[2].quantity": ["Exceeds available stock"]},
        }
    }


def test_django_validation_error_from_a_service():
    response = exception_handler(DjangoValidationError({"name": ["Too short"]}), {})
    assert response.status_code == 400
    assert response.data["error"]["code"] == "validation_error"
    assert response.data["error"]["fields"] == {"name": ["Too short"]}


def test_general_validation_message_is_used():
    response = exception_handler(DjangoValidationError("Debit and credit differ"), {})
    assert response.data["error"]["message"] == "Debit and credit differ"
    assert response.data["error"]["fields"] == {}
