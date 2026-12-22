"""Excel import of products and parties (development plan 3.4.2): validate the whole
file, report row errors, import in one transaction or not at all."""

import io
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from freezegun import freeze_time
from openpyxl import Workbook, load_workbook

from apps.audit.models import AuditAction, AuditLog
from apps.catalog.imports import COLUMNS as PRODUCT_COLUMNS
from apps.catalog.models import Category, Product
from apps.core import excel
from apps.ledger.models import Account, JournalEntry
from apps.parties.models import Party
from apps.tenancy.services import create_business
from tests.conftest import api_client
from tests.factories import make_gstin, make_unit, make_user

pytestmark = pytest.mark.django_db

PRODUCTS = "/api/v1/products/import/"
PARTIES = "/api/v1/parties/import/"
HEADER = ["Name", "SKU", "Unit", "GST rate", "Sale price", "Category", "HSN"]


@pytest.fixture
def owner():
    return make_user()


@pytest.fixture
def shop(owner):
    with freeze_time("2026-12-22 06:00:00"):
        return create_business(user=owner, name="Shop", state_code="24")


@pytest.fixture
def client(owner, shop):
    return api_client(owner, shop)


def xlsx(*rows, name="items.xlsx") -> SimpleUploadedFile:
    workbook = Workbook()
    for row in rows:
        workbook.active.append(list(row))
    buffer = io.BytesIO()
    workbook.save(buffer)
    return SimpleUploadedFile(name, buffer.getvalue(), content_type=excel.XLSX_CONTENT_TYPE)


def upload(client, url, file, **fields):
    return client.post(url, {"file": file, **fields}, format="multipart")


def fields_of(response) -> dict:
    return response.json()["error"]["fields"]


# --- Products ------------------------------------------------------------------------


def test_import_products(client, shop, owner):
    response = upload(
        client,
        PRODUCTS,
        xlsx(
            HEADER,
            ["Tata Salt 1kg", "ts-1", "Pcs", 5, 28, "Grocery", "2501"],
            ["Toor Dal", "TD", "kilogram", "5%", 145.5, "grocery", "0713"],
            ["Bread", None, "Pkt", "exempt", 40, None, None],
            [None, None, None, None, None, None, None],  # empty rows are skipped
        ),
    )
    assert response.status_code == 201, response.content
    assert response.json() == {"created": 3, "dry_run": False}
    products = {p.name: p for p in Product.objects.filter(business=shop)}
    assert set(products) == {"Tata Salt 1kg", "Toor Dal", "Bread"}
    salt, dal, bread = products["Tata Salt 1kg"], products["Toor Dal"], products["Bread"]
    assert (salt.sku, salt.unit.symbol, salt.tax_rate.label) == ("TS-1", "Pcs", "GST 5%")
    assert (dal.unit.symbol, dal.sale_price, dal.hsn_code) == ("Kg", Decimal("145.50"), "0713")
    assert bread.tax_rate.label == "Exempt" and bread.category is None
    # "Grocery" was created once and reused (names match ignoring case).
    assert list(Category.objects.filter(business=shop).values_list("name", flat=True)) == [
        "Grocery"
    ]
    assert salt.category == dal.category
    assert AuditLog.objects.filter(model="catalog.Product", action=AuditAction.CREATE).count() == 3


def test_every_row_error_is_reported_and_nothing_is_imported(client, shop):
    response = upload(
        client,
        PRODUCTS,
        xlsx(
            HEADER,
            ["Good", "A1", "Pcs", 18, 10, "New Category", None],
            ["Bad unit", "A2", "Crate", 18, 10, None, None],
            ["Duplicate SKU", "a1", "Pcs", 18, 10, None, None],
            ["Bad HSN and rate", "A4", "Pcs", 12, 10, None, "123"],
            ["Too precise", "A5", "Pcs", 18, 10.555, None, None],
            [None, "A6", "Pcs", 18, 10, None, None],
        ),
    )
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "import_rows_invalid"
    assert error["message"].startswith("5 rows have errors")
    assert set(error["fields"]) == {
        "rows[3].unit",
        "rows[4].sku",  # duplicates an earlier row of the same file
        "rows[5].hsn_code",
        "rows[5].gst_rate",  # 12% ended on 21-09-2025
        "rows[6].sale_price",
        "rows[7].name",
    }
    assert not Product.objects.filter(business=shop).exists()
    assert not Category.objects.filter(business=shop).exists()  # created by row 2, undone
    assert not AuditLog.objects.filter(model="catalog.Product").exists()


def test_dry_run_checks_but_keeps_nothing(client, shop):
    file = xlsx(HEADER, ["Salt", "S", "Pcs", 5, 20, "Grocery", None])
    response = upload(client, PRODUCTS, file, dry_run="true")
    assert response.status_code == 200
    assert response.json() == {"created": 1, "dry_run": True}
    assert not Product.objects.filter(business=shop).exists()
    assert not Category.objects.filter(business=shop).exists()


def test_headers_match_loosely(client, shop):
    response = upload(
        client,
        PRODUCTS,
        xlsx(["  name * ", "UNIT", "gst_rate", "sale price"], ["Salt", "Pcs", 5, 20]),
    )
    assert response.status_code == 201, response.content


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        ((["Name", "Unit", "Colour"], ["Salt", "Pcs", "red"]), "Unknown columns: Colour"),
        ((["Name", "GST rate"], ["Salt", 5]), "Missing columns: Unit"),
        ((["Name", "Unit", "Name", "GST rate"], ["A", "Pcs", "B", 5]), "Name (twice)"),
        ((HEADER,), "no rows"),
    ],
)
def test_file_problems(client, rows, message):
    response = upload(client, PRODUCTS, xlsx(*rows))
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_import_file"
    assert message in response.json()["error"]["message"]


def test_not_an_excel_file(client):
    for file in (
        SimpleUploadedFile("items.csv", b"Name,Unit\nSalt,Pcs\n"),
        SimpleUploadedFile("items.xlsx", b"not really a workbook"),
    ):
        response = upload(client, PRODUCTS, file)
        assert response.status_code == 400
        assert "file" in fields_of(response)


def test_file_is_required(client):
    response = client.post(PRODUCTS, {}, format="multipart")
    assert response.status_code == 400
    assert "file" in fields_of(response)


def test_size_and_row_limits(client, monkeypatch):
    monkeypatch.setattr(excel, "MAX_ROWS", 2)
    rows = [HEADER] + [[f"P{i}", f"S{i}", "Pcs", 5, 1, None, None] for i in range(3)]
    response = upload(client, PRODUCTS, xlsx(*rows))
    assert response.status_code == 400 and "At most 2 rows" in response.json()["error"]["message"]
    monkeypatch.setattr(excel, "MAX_BYTES", 100)
    response = upload(client, PRODUCTS, xlsx(*rows[:2]))
    assert response.status_code == 400 and "larger than" in response.json()["error"]["message"]


def test_formula_without_a_saved_value_is_a_row_error(client, shop):
    # openpyxl saves formulas without their results, like a file never opened in Excel.
    response = upload(
        client,
        PRODUCTS,
        xlsx(["Name", "Unit", "GST rate", "Sale price"], ["Salt", "Pcs", 5, "=10*2"]),
    )
    assert response.status_code == 400
    assert "formula" in fields_of(response)["rows[2].sale_price"][0]


def test_numeric_cells_keep_codes_and_never_become_floats(client, shop):
    response = upload(
        client,
        PRODUCTS,
        xlsx(
            ["Name", "Barcode", "Unit", "GST rate", "Sale price", "Purchase price"],
            ["Salt", 8901058000015, "Pcs", 0.25, 0.1, 24.5],
        ),
    )
    assert response.status_code == 201, response.content
    salt = Product.objects.get(business=shop)
    assert salt.barcode == "8901058000015"
    assert salt.tax_rate.label == "GST 0.25%"
    assert (salt.sale_price, salt.purchase_price) == (Decimal("0.10"), Decimal("24.50"))


def test_inactive_unit_cannot_be_used(client, shop):
    make_unit(shop, name="Crate", symbol="Crt", is_active=False)
    response = upload(client, PRODUCTS, xlsx(["Name", "Unit", "GST rate"], ["Salt", "Crt", 5]))
    assert "rows[2].unit" in fields_of(response)


def test_template_round_trip(client, shop):
    response = client.get("/api/v1/products/import-template/")
    assert response.status_code == 200
    assert response["Content-Type"] == excel.XLSX_CONTENT_TYPE
    assert "attachment" in response["Content-Disposition"]
    workbook = load_workbook(io.BytesIO(response.content))
    sheet = workbook.worksheets[0]
    headers = [cell.value for cell in sheet[1]]
    assert headers == [c.header + (" *" if c.required else "") for c in PRODUCT_COLUMNS]
    assert workbook.sheetnames[1] == "Help"
    # The template with its example row imports as it is.
    file = SimpleUploadedFile("t.xlsx", response.content, content_type=excel.XLSX_CONTENT_TYPE)
    response = upload(client, PRODUCTS, file)
    assert response.status_code == 201, response.content
    assert Product.objects.get(business=shop).name == "Tata Salt 1kg"


def test_idempotency_key_replays_an_import(client, shop):
    file = xlsx(HEADER, ["Salt", "S", "Pcs", 5, 20, None, None])
    first = client.post(
        PRODUCTS, {"file": file}, format="multipart", HTTP_IDEMPOTENCY_KEY="import-1"
    )
    file.seek(0)
    second = client.post(
        PRODUCTS, {"file": file}, format="multipart", HTTP_IDEMPOTENCY_KEY="import-1"
    )
    assert first.status_code == second.status_code == 201
    assert second.headers.get("Idempotent-Replayed") == "true"
    assert Product.objects.filter(business=shop).count() == 1


# --- Parties -------------------------------------------------------------------------

PARTY_HEADER = ["Type", "Name", "GSTIN", "State code", "Phone", "Opening balance", "Balance type"]


def test_import_parties_posts_opening_balances(client, shop):
    gstin = make_gstin("27", pan="AAPFU0939F")
    response = upload(
        client,
        PARTIES,
        xlsx(
            PARTY_HEADER,
            ["Customer", "Ramesh Traders", None, None, 9825012345, 1500, None],
            ["vendor", "Mumbai Suppliers", gstin, None, None, 800, None],
            ["both", "Delhi Agency", None, 7, None, 200, "Payable"],
        ),
    )
    assert response.status_code == 201, response.content
    parties = {p.name: p for p in Party.objects.filter(business=shop)}
    ramesh, mumbai, delhi = (
        parties[n] for n in ("Ramesh Traders", "Mumbai Suppliers", "Delhi Agency")
    )
    assert (ramesh.phone, ramesh.state_code) == ("+919825012345", "24")
    assert (mumbai.state_code, mumbai.pan) == ("27", "AAPFU0939F")
    assert delhi.state_code == "07"
    assert (
        JournalEntry.objects.filter(business=shop, source_type="parties.opening_balance").count()
        == 3
    )
    from apps.parties.services import balance_of

    assert [balance_of(p) for p in (ramesh, mumbai, delhi)] == [
        Decimal("1500.00"),
        Decimal("-800.00"),
        Decimal("-200.00"),
    ]


def test_party_import_error_leaves_no_accounts_or_entries(client, shop):
    accounts_before = Account.objects.filter(business=shop).count()
    response = upload(
        client,
        PARTIES,
        xlsx(
            PARTY_HEADER,
            ["customer", "Good", None, None, None, 100, None],
            ["supplier", "Bad type", None, None, None, None, None],
            ["customer", "Bad GSTIN", "24AAACR5055K1ZX", None, None, None, None],
        ),
    )
    assert response.status_code == 400
    assert set(fields_of(response)) == {"rows[3].type", "rows[4].gstin"}
    assert not Party.objects.filter(business=shop).exists()
    assert Account.objects.filter(business=shop).count() == accounts_before
    assert not JournalEntry.objects.filter(business=shop).exists()


def test_party_template(client):
    response = client.get("/api/v1/parties/import-template/")
    assert response.status_code == 200
    headers = [c.value for c in load_workbook(io.BytesIO(response.content)).worksheets[0][1]]
    assert headers[:2] == ["Type *", "Name *"]
