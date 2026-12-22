"""Give businesses created before Task 5 the default units. No audit entries."""

from django.db import migrations

# A copy of catalog.services.DEFAULT_UNITS as of this migration.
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


def add_units(apps, schema_editor):
    Business = apps.get_model("tenancy", "Business")
    Unit = apps.get_model("catalog", "Unit")
    for business in Business.objects.all():
        existing = set()
        for name, symbol in Unit.objects.filter(business=business).values_list("name", "symbol"):
            existing |= {name.lower(), symbol.lower()}
        for name, symbol, uqc in DEFAULT_UNITS:
            if not {name.lower(), symbol.lower()} & existing:
                Unit.objects.create(business=business, name=name, symbol=symbol, uqc_id=uqc)


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0001_initial"),
        ("reference", "0002_load_reference_data"),
        ("tenancy", "0002_business_details_invite"),
    ]

    operations = [migrations.RunPython(add_units, migrations.RunPython.noop)]
