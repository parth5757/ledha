"""Catalog services: categories, units and products.

Each ``clean_*`` normalises the fields being set, checks them together with the
record's other fields, and raises Django ``ValidationError`` keyed by field (400).
Saving and the audit log are the generic ``core.services`` ones.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models.functions import Lower, Upper
from django.utils.translation import gettext as _

from apps.audit import services as audit
from apps.audit.models import AuditAction
from apps.core import services as core
from apps.core.services import FieldErrors
from apps.core.validators import normalize_hsn
from apps.reference.models import Uqc
from apps.reference.services import check_tax_rate_in_effect

from .models import Category, Product, Unit

CENT = Decimal("0.01")

# Created for every new business: (name, symbol, UQC).
DEFAULT_UNITS = (
    ("Pieces", "Pcs", "PCS"),
    ("Kilogram", "Kg", "KGS"),
    ("Litre", "Ltr", "LTR"),
    ("Box", "Box", "BOX"),
    ("Dozen", "Dzn", "DOZ"),
    ("Metre", "Mtr", "MTR"),
    ("Packet", "Pkt", "PAC"),
    ("Bag", "Bag", "BAG"),
)


def _strip(data: dict, *names: str) -> None:
    for name in names:
        if isinstance(data.get(name), str):
            data[name] = data[name].strip()


def _final(data: dict, current, name: str, default=None):
    return data[name] if name in data else getattr(current, name, default)


def _changed(data: dict, current, name: str) -> bool:
    return name in data and (current is None or data[name] != getattr(current, name))


def _taken(queryset, current, **lookup) -> bool:
    if current is not None:
        queryset = queryset.exclude(pk=current.pk)
    return queryset.filter(**lookup).exists()


def _check_active(errors: FieldErrors, data: dict, current, name: str, label: str) -> None:
    """A changed reference must point to an active record."""
    target = data.get(name)
    if target is not None and _changed(data, current, name) and not target.is_active:
        errors.add(
            name, _("This %(label)s is deactivated. Reactivate it first.") % {"label": label}
        )


# --- Categories --------------------------------------------------------------------


def clean_category(data: dict, *, business, current: Category | None = None) -> dict:
    data = dict(data)
    _strip(data, "name")
    errors = FieldErrors()
    name, parent = _final(data, current, "name", ""), _final(data, current, "parent")
    if "name" in data and not name:
        errors.add("name", _("Enter a name."))
    _check_active(errors, data, current, "parent", _("category"))
    if parent is not None and current is not None:
        ancestor = parent
        while ancestor is not None:
            if ancestor.pk == current.pk:
                errors.add("parent", _("A category cannot be inside itself or its subcategory."))
                break
            ancestor = ancestor.parent
    siblings = Category.objects.for_business(business).filter(parent=parent)
    if name and _taken(siblings.annotate(n=Lower("name")), current, n=name.lower()):
        errors.add("name", _("A category with this name already exists here."))
    errors.raise_if_any()
    return data


def create_category(*, business, user, data: dict) -> Category:
    data = clean_category(data, business=business)
    return core.create_object(Category, business=business, user=user, data=data)


def update_category(category: Category, *, user, data: dict) -> Category:
    data = clean_category(data, business=category.business, current=category)
    return core.update_object(category, user=user, data=data)


# --- Units -------------------------------------------------------------------------


def clean_unit(data: dict, *, business, current: Unit | None = None) -> dict:
    data = dict(data)
    _strip(data, "name", "symbol")
    errors = FieldErrors()
    units = Unit.objects.for_business(business)
    for field in ("name", "symbol"):
        if field not in data:
            continue
        if not data[field]:
            errors.add(field, _("This field is required."))
        elif _taken(units.annotate(v=Lower(field)), current, v=data[field].lower()):
            errors.add(field, _("Another unit already uses this %(field)s.") % {"field": field})
    errors.raise_if_any()
    return data


def create_unit(*, business, user, data: dict) -> Unit:
    data = clean_unit(data, business=business)
    return core.create_object(Unit, business=business, user=user, data=data)


def update_unit(unit: Unit, *, user, data: dict) -> Unit:
    data = clean_unit(data, business=unit.business, current=unit)
    return core.update_object(unit, user=user, data=data)


@transaction.atomic
def ensure_default_units(*, business, user) -> list[Unit]:
    """Create the default units the business does not have yet. Safe to run again."""
    existing = set()
    for name, symbol in Unit.objects.for_business(business).values_list("name", "symbol"):
        existing |= {name.lower(), symbol.lower()}
    uqcs = Uqc.objects.in_bulk([uqc for _name, _symbol, uqc in DEFAULT_UNITS])
    created = []
    for name, symbol, uqc in DEFAULT_UNITS:
        if {name.lower(), symbol.lower()} & existing:
            continue
        unit = Unit.objects.create(
            business=business,
            created_by=core._user_or_none(user),
            name=name,
            symbol=symbol,
            uqc=uqcs[uqc],
        )
        audit.record(
            business=business,
            user=user,
            action=AuditAction.CREATE,
            instance=unit,
            after=audit.snapshot(unit),
        )
        created.append(unit)
    return created


# --- Products ----------------------------------------------------------------------


def tax_inclusive_price(price: Decimal, tax_rate) -> Decimal:
    """``price`` plus GST and cess, rounded to paise."""
    factor = 1 + (tax_rate.rate + tax_rate.cess_rate) / 100
    return (price * factor).quantize(CENT, rounding=ROUND_HALF_UP)


def clean_product(data: dict, *, business, current: Product | None = None) -> dict:
    data = dict(data)
    _strip(data, "name", "sku", "barcode", "hsn_code")
    if current is None:
        data.setdefault("price_includes_tax", business.tax_inclusive_default)
    errors = FieldErrors()
    final = lambda name, default=None: _final(data, current, name, default)  # noqa: E731

    if "name" in data and not data["name"]:
        errors.add("name", _("Enter the product name."))
    if "sku" in data:
        data["sku"] = data["sku"].upper()

    products = Product.objects.for_business(business)
    sku, barcode = final("sku", ""), final("barcode", "")
    if sku and "sku" in data and _taken(products.annotate(s=Upper("sku")), current, s=sku):
        errors.add("sku", _("Another product already uses this SKU."))
    if barcode and "barcode" in data and _taken(products, current, barcode=barcode):
        errors.add("barcode", _("Another product already uses this barcode."))

    hsn, is_service = final("hsn_code", ""), final("is_service", False)
    if hsn and ("hsn_code" in data or "is_service" in data):
        cleaned = errors.check("hsn_code", normalize_hsn, hsn, is_service=is_service)
        if cleaned:
            data["hsn_code"] = cleaned

    _check_active(errors, data, current, "unit", _("unit"))
    _check_active(errors, data, current, "category", _("category"))
    if _changed(data, current, "tax_rate"):
        errors.check("tax_rate", check_tax_rate_in_effect, data["tax_rate"])

    mrp, sale_price, tax_rate = final("mrp"), final("sale_price", Decimal(0)), final("tax_rate")
    if mrp is not None and tax_rate is not None and sale_price:
        price = (
            sale_price
            if final("price_includes_tax", False)
            else (tax_inclusive_price(sale_price, tax_rate))
        )
        if price > mrp:
            errors.add(
                "sale_price",
                _("The selling price with tax (%(price)s) is above the MRP (%(mrp)s).")
                % {"price": price, "mrp": mrp},
            )
    errors.raise_if_any()
    return data


def create_product(*, business, user, data: dict) -> Product:
    data = clean_product(data, business=business)
    return core.create_object(Product, business=business, user=user, data=data)


def update_product(product: Product, *, user, data: dict) -> Product:
    data = clean_product(data, business=product.business, current=product)
    return core.update_object(product, user=user, data=data)
