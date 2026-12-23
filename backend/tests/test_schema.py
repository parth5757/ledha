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


def test_auth_endpoints_are_documented(schema):
    for path in (
        "/api/v1/auth/register/",
        "/api/v1/auth/login/",
        "/api/v1/auth/refresh/",
        "/api/v1/auth/logout/",
        "/api/v1/auth/password-reset/",
        "/api/v1/auth/password-reset/confirm/",
        "/api/v1/me/",
        "/api/v1/me/password/",
    ):
        assert path in schema["paths"], path


def test_bearer_security(schema):
    schemes = schema["components"]["securitySchemes"]
    assert any(s.get("scheme") == "bearer" for s in schemes.values())
    me = schema["paths"]["/api/v1/me/"]["get"]
    assert any(set(req) & set(schemes) for req in me["security"])
    login = schema["paths"]["/api/v1/auth/login/"]["post"]
    assert all(not req for req in login.get("security", [{}]))


def test_auth_errors_are_documented(schema):
    responses = schema["paths"]["/api/v1/auth/login/"]["post"]["responses"]
    for code in ("400", "401", "429"):
        ref = responses[code]["content"]["application/json"]["schema"]["$ref"]
        assert ref == "#/components/schemas/ErrorResponse"


def test_business_and_people_endpoints_are_documented(schema):
    for path in (
        "/api/v1/businesses/",
        "/api/v1/businesses/{id}/",
        "/api/v1/members/",
        "/api/v1/members/{id}/",
        "/api/v1/members/{id}/deactivate/",
        "/api/v1/invites/",
        "/api/v1/invites/{id}/revoke/",
        "/api/v1/auth/invites/preview/",
        "/api/v1/auth/invites/accept/",
    ):
        assert path in schema["paths"], path


def test_people_are_never_deleted_or_replaced_in_the_contract(schema):
    assert set(schema["paths"]["/api/v1/members/{id}/"]) == {"get", "patch"}
    assert "post" not in schema["paths"]["/api/v1/members/"]
    assert set(schema["paths"]["/api/v1/businesses/{id}/"]) == {"get", "patch"}


def test_businesses_do_not_need_the_business_header(schema):
    params = schema["paths"]["/api/v1/businesses/"]["get"].get("parameters", [])
    assert "X-Business-ID" not in {p["name"] for p in params}
    member_params = schema["paths"]["/api/v1/members/"]["get"]["parameters"]
    assert "X-Business-ID" in {p["name"] for p in member_params}


def test_ledger_endpoints_are_documented(schema):
    assert set(schema["paths"]["/api/v1/accounts/"]) == {"get"}
    assert set(schema["paths"]["/api/v1/accounts/{id}/"]) == {"get"}
    report = schema["paths"]["/api/v1/reports/trial-balance/"]
    assert set(report) == {"get"}
    params = {p["name"] for p in report["get"]["parameters"]}
    assert {"date_from", "date_to", "include_zero", "X-Business-ID"} <= params


def test_trial_balance_money_is_a_string(schema):
    row = schema["components"]["schemas"]["TrialBalanceRow"]["properties"]
    for name in ("opening_debit", "period_credit", "closing_debit"):
        assert row[name]["type"] == "string", name


def test_master_endpoints_are_documented(schema):
    paths = schema["paths"]
    for base in ("categories", "units", "products", "warehouses"):
        assert set(paths[f"/api/v1/{base}/"]) == {"get", "post"}
        assert set(paths[f"/api/v1/{base}/{{id}}/"]) == {"get", "patch", "delete"}
        assert set(paths[f"/api/v1/{base}/{{id}}/deactivate/"]) == {"post"}
    assert "/api/v1/warehouses/{id}/make-default/" in paths
    search = {p["name"] for p in paths["/api/v1/products/"]["get"]["parameters"]}
    assert {"search", "category", "is_active"} <= search
    for name in ("states", "uqc", "tax-rates"):
        assert set(paths[f"/api/v1/reference/{name}/"]) == {"get"}


def test_purchase_price_may_be_missing_from_a_product(schema):
    product = schema["components"]["schemas"]["Product"]
    assert "purchase_price" in product["properties"]
    assert "purchase_price" not in product.get("required", [])
    assert product["properties"]["sale_price"]["type"] == "string"


def test_party_endpoints_are_documented(schema):
    paths = schema["paths"]
    assert set(paths["/api/v1/parties/"]) == {"get", "post"}
    party = schema["components"]["schemas"]["Party"]["properties"]
    assert party["balance"]["type"] == "string" and party["balance"]["readOnly"]
    assert party["type"]["$ref"].endswith("/PartyTypeEnum")


def test_imports_are_multipart_with_a_binary_template(schema):
    for base in ("products", "parties"):
        upload = schema["paths"][f"/api/v1/{base}/import/"]["post"]
        assert set(upload["requestBody"]["content"]) == {"multipart/form-data"}
        assert {"200", "201", "400"} <= set(upload["responses"])
        template = schema["paths"][f"/api/v1/{base}/import-template/"]["get"]
        content = template["responses"]["200"]["content"]
        xlsx = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        assert content[xlsx]["schema"]["format"] == "binary"


def test_stock_endpoints_are_documented(schema):
    paths = schema["paths"]
    assert set(paths["/api/v1/stock/summary/"]) == {"get"}
    assert set(paths["/api/v1/stock/movements/"]) == {"get"}
    assert set(paths["/api/v1/stock/movements/{id}/"]) == {"get"}
    for base in ("transfers", "adjustments"):  # posted at once, never edited or deleted
        assert set(paths[f"/api/v1/stock/{base}/"]) == {"get", "post"}
        assert set(paths[f"/api/v1/stock/{base}/{{id}}/"]) == {"get"}
    opening = paths["/api/v1/products/{id}/opening-stock/"]["post"]
    assert set(opening["responses"]) >= {"201"}
    filters = {p["name"] for p in paths["/api/v1/stock/movements/"]["get"]["parameters"]}
    assert {"product", "warehouse", "movement_type", "date_from", "date_to"} <= filters
    filters = {p["name"] for p in paths["/api/v1/stock/summary/"]["get"]["parameters"]}
    assert {"search", "warehouse", "category", "low_stock"} <= filters


@pytest.mark.parametrize(
    ("component", "cost_fields", "always"),
    [
        ("StockBalance", ("avg_cost", "value"), "quantity"),
        ("StockMovement", ("unit_cost", "value", "cost_variance", "avg_cost_after"), "quantity"),
        ("StockTransferLine", ("value",), "quantity"),
        ("StockAdjustment", ("value",), "reason"),
        ("StockAdjustmentLine", ("unit_cost", "value"), "product"),
    ],
)
def test_stock_cost_may_be_missing(schema, component, cost_fields, always):
    """Roles without view_cost never receive these, so the contract must not promise them."""
    body = schema["components"]["schemas"][component]
    for field in cost_fields:
        assert field in body["properties"]
        assert field not in body.get("required", [])
        assert body["properties"][field]["type"] == "string"  # money and cost: Decimal strings
    assert always in body["required"]  # only the cost fields are taken out
