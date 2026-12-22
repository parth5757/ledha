"""Product import from Excel: columns and how one row becomes a product.

Rows go through ``catalog.services.create_product``, so an import follows the same
rules as the API. Category, unit and GST rate are given by name:
- category: an existing category with that name; created (top level) if there is none;
- unit: an active unit's symbol or name ("Kg" or "Kilogram");
- gst_rate: a number (18, 18%, 0.25) or exempt / nil / non-gst, in effect today.
"""

from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils.translation import gettext as _
from rest_framework import serializers

from apps.core.dates import business_today
from apps.core.excel import CellText, Column
from apps.core.fields import MONEY_DECIMAL_PLACES, QUANTITY_DECIMAL_PLACES
from apps.reference.models import TaxKind, TaxRate

from . import services
from .models import Category, Unit

COLUMNS = (
    Column("name", "Name", required=True, example="Tata Salt 1kg"),
    Column("sku", "SKU", example="TS-1", help="Your own product code. Unique.", text=True),
    Column("barcode", "Barcode", example="8901058000015", help="Unique.", text=True),
    Column(
        "category",
        "Category",
        example="Grocery",
        help="Category name. A new name creates the category.",
    ),
    Column("unit", "Unit", required=True, example="Pcs", help="Unit symbol or name, e.g. Pcs, Kg."),
    Column(
        "hsn_code",
        "HSN",
        example="2501",
        help="4, 6 or 8 digits (SAC starting with 99 for services).",
        text=True,
    ),
    Column(
        "gst_rate",
        "GST rate",
        required=True,
        example="5",
        help="GST % (0.25, 3, 5, 18, 28, 40), or exempt, nil, non-gst.",
    ),
    Column("sale_price", "Sale price", example="28.00"),
    Column("purchase_price", "Purchase price", example="24.50"),
    Column("mrp", "MRP", example="30.00", help="Including tax. The sale price cannot exceed it."),
    Column(
        "price_includes_tax",
        "Price includes tax",
        example="yes",
        help="yes or no. Empty: the business setting.",
    ),
    Column("min_stock", "Min stock", example="10", help="Low-stock alert level."),
    Column("is_service", "Service", example="no", help="yes for services (no stock)."),
)

UNTAXED = {
    "exempt": TaxKind.EXEMPT,
    "nil": TaxKind.NIL_RATED,
    "nilrated": TaxKind.NIL_RATED,
    "nongst": TaxKind.NON_GST,
}


def _money(**kwargs):
    return serializers.DecimalField(
        max_digits=14, decimal_places=MONEY_DECIMAL_PLACES, min_value=0, **kwargs
    )


class ProductRowSerializer(serializers.Serializer):
    name = CellText(max_length=200)
    sku = CellText(max_length=50, required=False)
    barcode = CellText(max_length=50, required=False)
    category = CellText(max_length=100, required=False)
    unit = CellText(max_length=50)
    hsn_code = CellText(max_length=20, required=False)
    gst_rate = CellText(max_length=20)
    sale_price = _money(required=False)
    purchase_price = _money(required=False)
    mrp = _money(required=False)
    price_includes_tax = serializers.BooleanField(required=False)
    min_stock = serializers.DecimalField(
        max_digits=14, decimal_places=QUANTITY_DECIMAL_PLACES, min_value=0, required=False
    )
    is_service = serializers.BooleanField(required=False)


def find_tax_rate(text: str) -> TaxRate:
    key = str(text).strip().lower().replace("%", "").replace("-", "").replace(" ", "")
    rates = TaxRate.objects.in_effect(business_today()).filter(cess_rate=0)
    if key in UNTAXED:
        rates = rates.filter(kind=UNTAXED[key])
    else:
        try:
            rates = rates.filter(kind=TaxKind.TAXABLE, rate=Decimal(key))
        except InvalidOperation:
            rates = rates.none()
    rate = rates.first()
    if rate is None:
        raise ValidationError(
            {"gst_rate": [_("No GST rate %(rate)s applies today.") % {"rate": text}]}
        )
    return rate


def find_unit(business, text: str) -> Unit:
    units = Unit.objects.for_business(business).filter(
        Q(symbol__iexact=text) | Q(name__iexact=text), is_active=True
    )
    unit = units.first()
    if unit is None:
        raise ValidationError({"unit": [_("No active unit called %(unit)s.") % {"unit": text}]})
    return unit


def find_or_create_category(business, user, name: str) -> Category:
    matches = list(Category.objects.for_business(business).filter(name__iexact=name)[:2])
    if len(matches) > 1:
        raise ValidationError(
            {"category": [_("Several categories are called %(name)s.") % {"name": name}]}
        )
    if matches:
        return matches[0]
    return services.create_category(business=business, user=user, data={"name": name})


def _as_columns(errors: dict) -> dict:
    """Service errors on tax_rate belong to the gst_rate column."""
    return {("gst_rate" if name == "tax_rate" else name): list(m) for name, m in errors.items()}


def import_product(*, business, user, values: dict):
    row = ProductRowSerializer(data=values)
    row.is_valid(raise_exception=True)
    data = dict(row.validated_data)
    errors = {}
    for name, find in (
        ("unit", lambda: find_unit(business, data.pop("unit"))),
        ("tax_rate", lambda: find_tax_rate(data.pop("gst_rate"))),
    ):
        try:
            data[name] = find()
        except ValidationError as exc:
            errors.update(exc.message_dict)
    if data.get("category"):
        data["category"] = find_or_create_category(business, user, data["category"])
    if errors:
        # Report the row's other problems too, not only the first one found.
        try:
            services.clean_product(data, business=business)
        except ValidationError as exc:
            errors = {**_as_columns(exc.message_dict), **errors}
        raise ValidationError(errors)
    try:
        return services.create_product(business=business, user=user, data=data)
    except ValidationError as exc:
        raise ValidationError(_as_columns(exc.message_dict)) from None
