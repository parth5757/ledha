from django.core.management.base import BaseCommand
from django.db import transaction

from apps.reference import loader


class Command(BaseCommand):
    help = (
        "Load GST state codes, unit quantity codes (UQC) and GST rates from "
        "apps/reference/data/. Safe to run again; existing rows are updated."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--only",
            action="append",
            choices=loader.DATASETS,
            help="Load only this dataset (repeatable). Default: all.",
        )

    def handle(self, *args, only=None, **options):
        with transaction.atomic():
            results = loader.load(only=tuple(only or loader.DATASETS))
        for name, counts in results.items():
            self.stdout.write(f"{name}: {counts}")
            for row in counts.names:
                self.stdout.write(f"  {row}")
