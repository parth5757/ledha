"""Loads the reference data files in ``data/`` into the database.

Safe to run again: rows are matched on their natural key and only changed fields are
written. Rows are never deleted (old documents may point to them); a code that stops
being valid is marked inactive, or a rate gets an ``effective_to``, in the data file.

Used by ``manage.py load_reference_data`` and by the migration that first loads the
data (which passes its historical models).
"""

import json
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"
DATASETS = ("states", "uqc", "gst_rates")


@dataclass
class Counts:
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    names: list[str] = field(default_factory=list)  # rows created or updated

    def __str__(self) -> str:
        return f"{self.created} created, {self.updated} updated, {self.unchanged} unchanged"


def _read(name: str) -> dict:
    return json.loads((DATA_DIR / f"{name}.json").read_text(encoding="utf-8"))


def _upsert(model, key: dict, values: dict, counts: Counts) -> None:
    row = model.objects.filter(**key).first()
    if row is None:
        model.objects.create(**key, **values)
        counts.created += 1
        counts.names.append(str(key))
        return
    changed = [name for name, value in values.items() if getattr(row, name) != value]
    if changed:
        for name in changed:
            setattr(row, name, values[name])
        row.save(update_fields=changed)
        counts.updated += 1
        counts.names.append(str(key))
    else:
        counts.unchanged += 1


def load_states(State) -> Counts:
    counts = Counts()
    for item in _read("states")["states"]:
        values = {
            "name": item["name"],
            "kind": item["kind"],
            "is_active": item.get("is_active", True),
        }
        _upsert(State, {"code": item["code"]}, values, counts)
    return counts


def load_uqc(Uqc) -> Counts:
    counts = Counts()
    for item in _read("uqc")["uqc"]:
        _upsert(Uqc, {"code": item["code"]}, {"description": item["description"]}, counts)
    return counts


def load_gst_rates(TaxRate) -> Counts:
    counts = Counts()
    for item in _read("gst_rates")["rates"]:
        key = {
            "kind": item["kind"],
            "rate": Decimal(item["rate"]),
            "cess_rate": Decimal(item.get("cess_rate", "0")),
            "effective_from": date.fromisoformat(item["effective_from"]),
        }
        end = item.get("effective_to")
        values = {"effective_to": date.fromisoformat(end) if end else None}
        _upsert(TaxRate, key, values, counts)
    return counts


def load(*, models: dict | None = None, only: tuple[str, ...] = DATASETS) -> dict[str, Counts]:
    """Load the datasets in ``only``. ``models`` maps State/Uqc/TaxRate to model classes
    (historical ones in migrations); by default the current models are used."""
    if models is None:
        from .models import State, TaxRate, Uqc

        models = {"State": State, "Uqc": Uqc, "TaxRate": TaxRate}
    loaders = {
        "states": lambda: load_states(models["State"]),
        "uqc": lambda: load_uqc(models["Uqc"]),
        "gst_rates": lambda: load_gst_rates(models["TaxRate"]),
    }
    return {name: loaders[name]() for name in only}
