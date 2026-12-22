"""First load of the reference data. Later changes: ``manage.py load_reference_data``."""

from django.db import migrations


def load(apps, schema_editor):
    from apps.reference import loader

    loader.load(
        models={name: apps.get_model("reference", name) for name in ("State", "Uqc", "TaxRate")}
    )


class Migration(migrations.Migration):
    dependencies = [("reference", "0001_initial")]

    operations = [migrations.RunPython(load, migrations.RunPython.noop)]
