from io import StringIO

import pytest
import yaml
from django.core.management import call_command


@pytest.fixture(scope="module")
def schema():
    out = StringIO()
    call_command("spectacular", "--validate", "--fail-on-warn", stdout=out)
    return yaml.safe_load(out.getvalue())


def test_openapi_schema_generates_without_warnings(schema):
    assert "/api/v1/health/" in schema["paths"]


def test_tenant_endpoints_document_business_header(schema):
    operation = schema["paths"]["/api/v1/test/gadgets/"]["get"]
    header = next(p for p in operation["parameters"] if p["name"] == "X-Business-ID")
    assert header["in"] == "header"
    assert header["required"] is True


def test_post_documents_idempotency_key(schema):
    names = {p["name"] for p in schema["paths"]["/api/v1/test/gadgets/"]["post"]["parameters"]}
    assert "Idempotency-Key" in names


def test_errors_use_the_standard_format(schema):
    responses = schema["paths"]["/api/v1/test/gadgets/{id}/"]["get"]["responses"]
    for code in ("400", "401", "403", "404"):
        ref = responses[code]["content"]["application/json"]["schema"]["$ref"]
        assert ref == "#/components/schemas/ErrorResponse"
    assert "fields" in schema["components"]["schemas"]["ErrorDetail"]["properties"]


def test_money_is_a_string(schema):
    price = schema["components"]["schemas"]["Gadget"]["properties"]["price"]
    assert price["type"] == "string"
