"""Catalog services: categories, units, products (development plan 3.3 Catalog, 3.4.2)."""

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from freezegun import freeze_time

from apps.audit.models import AuditAction, AuditLog
from apps.catalog import services
from apps.catalog.models import Category, Product, Unit
from apps.catalog.services import DEFAULT_UNITS
from apps.core.exceptions import ConflictError
from apps.core.services import delete_object
from apps.reference.models import TaxRate
from tests.factories import gst_rate, make_category, make_product, make_unit, make_user

pytestmark = pytest.mark.django_db


@pytest.fixture
def user(business_a):
    return make_user()


def errors_of(caught) -> dict:
    return caught.value.message_dict


# --- Categories --------------------------------------------------------------------


def test_category_names_are_unique_among_siblings(business_a, user):
    grocery = services.create_category(business=business_a, user=user, data={"name": "Grocery"})
    with pytest.raises(ValidationError) as caught:
        services.create_category(business=business_a, user=user, data={"name": " grocery "})
    assert "name" in errors_of(caught)
    # The same name under another parent is fine.
    services.create_category(
        business=business_a, user=user, data={"name": "Grocery", "parent": grocery}
    )


def test_two_top_level_categories_cannot_share_a_name_in_the_database(business_a):
    make_category(business_a, name="Dairy")
    with pytest.raises(IntegrityError), transaction.atomic():
        Category.objects.create(business=business_a, name="DAIRY")


def test_category_cannot_be_inside_itself(business_a, user):
    a = make_category(business_a)
    b = make_category(business_a, parent=a)
    c = make_category(business_a, parent=b)
    for parent in (a, c):
        with pytest.raises(ValidationError) as caught:
            services.update_category(a, user=user, data={"parent": parent})
        assert "parent" in errors_of(caught)
    services.update_category(c, user=user, data={"parent": a})  # moving down is fine


def test_category_parent_must_be_active(business_a, user):
    parent = make_category(business_a, is_active=False)
    with pytest.raises(ValidationError) as caught:
        services.create_category(
            business=business_a, user=user, data={"name": "Soaps", "parent": parent}
        )
    assert "parent" in errors_of(caught)


def test_category_in_use_cannot_be_deleted(business_a, user):
    parent = make_category(business_a)
    make_category(business_a, parent=parent)
    used = make_category(business_a)
    make_product(business_a, category=used)
    for category in (parent, used):
        with pytest.raises(ConflictError) as caught:
            delete_object(category, user=user)
        assert caught.value.code == "in_use"


# --- Units -------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["name", "symbol"])
def test_unit_name_and_symbol_are_unique(business_a, user, field):
    make_unit(business_a, name="Kilogram", symbol="Kg")
    data = {"name": "Other", "symbol": "Other", "uqc_id": "KGS"}
    data[field] = "kilogram" if field == "name" else "KG"
    with pytest.raises(ValidationError) as caught:
        services.create_unit(business=business_a, user=user, data=data)
    assert field in errors_of(caught)


def test_default_units_are_created_once(business_a, user):
    make_unit(business_a, name="Kilogram", symbol="kilo")  # the business already has one
    created = services.ensure_default_units(business=business_a, user=user)
    assert len(created) == len(DEFAULT_UNITS) - 1
    assert services.ensure_default_units(business=business_a, user=user) == []
    assert AuditLog.objects.filter(model="catalog.Unit", action=AuditAction.CREATE).count() == (
        len(DEFAULT_UNITS) - 1
    )


def test_unit_used_by_a_product_can_only_be_deactivated(business_a, user):
    unit = make_unit(business_a)
    make_product(business_a, unit=unit)
    with pytest.raises(ConflictError):
        delete_object(unit, user=user)
    assert Unit.objects.filter(pk=unit.pk).exists()


# --- Products ----------------------------------------------------------------------


@pytest.fixture
def pcs(business_a):
    return make_unit(business_a, name="Pieces", symbol="Pcs")


def product_data(pcs, **fields):
    return {"name": "Tata Salt 1kg", "unit": pcs, "tax_rate": gst_rate("5"), **fields}


def test_create_product_is_audited(business_a, user, pcs):
    product = services.create_product(business=business_a, user=user, data=product_data(pcs))
    log = AuditLog.objects.get(model="catalog.Product", object_id=str(product.pk))
    assert log.action == AuditAction.CREATE and log.user == user
    assert log.after["name"] == "Tata Salt 1kg"


def test_price_includes_tax_defaults_to_the_business_setting(business_a, user, pcs):
    business_a.tax_inclusive_default = True
    business_a.save()
    product = services.create_product(business=business_a, user=user, data=product_data(pcs))
    assert product.price_includes_tax is True
    product = services.create_product(
        business=business_a, user=user, data=product_data(pcs, name="B", price_includes_tax=False)
    )
    assert product.price_includes_tax is False


def test_sku_is_upper_cased_and_unique(business_a, user, pcs):
    product = services.create_product(
        business=business_a, user=user, data=product_data(pcs, sku=" ts-1 ")
    )
    assert product.sku == "TS-1"
    with pytest.raises(ValidationError) as caught:
        services.create_product(
            business=business_a, user=user, data=product_data(pcs, name="B", sku="Ts-1")
        )
    assert "sku" in errors_of(caught)
    # Editing a product without changing its SKU is fine.
    services.update_product(product, user=user, data={"sku": "TS-1", "name": "Tata Salt"})


def test_barcode_is_unique_but_may_be_empty(business_a, user, pcs):
    services.create_product(
        business=business_a, user=user, data=product_data(pcs, barcode="8901058000015")
    )
    with pytest.raises(ValidationError) as caught:
        services.create_product(
            business=business_a,
            user=user,
            data=product_data(pcs, name="B", barcode="8901058000015"),
        )
    assert "barcode" in errors_of(caught)
    for name in ("C", "D"):
        services.create_product(business=business_a, user=user, data=product_data(pcs, name=name))


def test_same_sku_in_another_business_is_fine(business_a, business_b, user, pcs):
    services.create_product(business=business_a, user=user, data=product_data(pcs, sku="X1"))
    services.create_product(
        business=business_b, user=user, data=product_data(make_unit(business_b), sku="X1")
    )


def test_hsn_is_cleaned_and_checked_against_is_service(business_a, user, pcs):
    product = services.create_product(
        business=business_a, user=user, data=product_data(pcs, hsn_code="2501.00")
    )
    assert product.hsn_code == "250100"
    with pytest.raises(ValidationError) as caught:
        services.update_product(product, user=user, data={"is_service": True})
    assert "hsn_code" in errors_of(caught)
    product = services.update_product(
        product, user=user, data={"is_service": True, "hsn_code": "998314"}
    )
    assert product.hsn_code == "998314"


def test_inactive_unit_or_category_cannot_be_chosen(business_a, user, pcs):
    pcs.is_active = False
    pcs.save()
    category = make_category(business_a, is_active=False)
    with pytest.raises(ValidationError) as caught:
        services.create_product(
            business=business_a, user=user, data=product_data(pcs, category=category)
        )
    assert set(errors_of(caught)) == {"unit", "category"}


def test_existing_product_keeps_a_deactivated_unit_when_other_fields_change(business_a, user, pcs):
    product = make_product(business_a, unit=pcs)
    pcs.is_active = False
    pcs.save()
    product = services.update_product(product, user=user, data={"unit": pcs, "name": "New"})
    assert product.name == "New"


@freeze_time("2026-12-22 06:00:00")
def test_tax_rate_must_apply_today(business_a, user, pcs):
    twelve = TaxRate.objects.get(rate=12)  # ended 21-09-2025
    with pytest.raises(ValidationError) as caught:
        services.create_product(
            business=business_a, user=user, data=product_data(pcs, tax_rate=twelve)
        )
    assert "tax_rate" in errors_of(caught)
    # A product created when 12% applied can still be edited without changing its rate.
    with freeze_time("2025-09-01"):
        product = services.create_product(
            business=business_a, user=user, data=product_data(pcs, tax_rate=twelve)
        )
    services.update_product(product, user=user, data={"name": "Renamed", "tax_rate": twelve})


@pytest.mark.parametrize(
    ("includes_tax", "sale_price", "mrp", "ok"),
    [
        (True, "100.00", "100.00", True),
        (True, "100.01", "100.00", False),
        (False, "84.74", "100.00", True),  # + 18% = 99.99
        (False, "84.75", "100.00", False),  # + 18% = 100.005, rounds to 100.01
        (False, "84.75", "100.01", True),
    ],
)
def test_selling_price_with_tax_cannot_exceed_mrp(
    business_a, user, pcs, includes_tax, sale_price, mrp, ok
):
    data = product_data(
        pcs,
        tax_rate=gst_rate("18"),
        mrp=Decimal(mrp),
        sale_price=Decimal(sale_price),
        price_includes_tax=includes_tax,
    )
    if ok:
        services.create_product(business=business_a, user=user, data=data)
    else:
        with pytest.raises(ValidationError) as caught:
            services.create_product(business=business_a, user=user, data=data)
        assert "sale_price" in errors_of(caught)


def test_mrp_is_checked_when_only_the_rate_changes(business_a, user, pcs):
    product = services.create_product(
        business=business_a,
        user=user,
        data=product_data(pcs, mrp=Decimal("105"), sale_price=Decimal("100")),  # 5% → 105
    )
    with pytest.raises(ValidationError):
        services.update_product(product, user=user, data={"tax_rate": gst_rate("18")})


def test_unused_product_can_be_deleted(business_a, user):
    product = make_product(business_a)
    pk = product.pk
    delete_object(product, user=user)
    assert not Product.objects.filter(pk=pk).exists()
    assert AuditLog.objects.filter(action=AuditAction.DELETE, object_id=str(pk)).exists()


@pytest.mark.parametrize(
    "fields",
    [
        {"sale_price": Decimal("-1")},
        {"mrp": Decimal("-1")},
        {"min_stock": Decimal("-1")},
        {"hsn_code": "12345"},
        {"name": ""},
    ],
)
def test_product_constraints(business_a, fields):
    with pytest.raises(IntegrityError), transaction.atomic():
        make_product(business_a, **fields)


def test_tax_inclusive_price():
    assert services.tax_inclusive_price(Decimal("84.75"), gst_rate("18")) == Decimal("100.01")
    assert services.tax_inclusive_price(Decimal("100"), gst_rate("5")) == Decimal("105.00")
