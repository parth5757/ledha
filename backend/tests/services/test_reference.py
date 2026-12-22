"""Reference data: states, UQC and GST rates loaded from apps/reference/data (R6)."""

import json
import shutil
from datetime import date
from decimal import Decimal
from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction

from apps.core.validators import gstin_state_code, normalize_gstin
from apps.reference import loader
from apps.reference.models import State, TaxKind, TaxRate, Uqc
from apps.reference.services import check_state_code, check_tax_rate_in_effect
from tests.factories import make_gstin

pytestmark = pytest.mark.django_db


def test_the_migrations_loaded_the_data():
    assert State.objects.get(code="24").name == "Gujarat"
    assert State.objects.get(code="38").name == "Ladakh"
    assert State.objects.filter(is_active=True).count() == 38  # 36 + 96 + 97
    assert Uqc.objects.count() == 45
    assert {"NOS", "KGS", "LTR", "PCS", "OTH"} <= set(Uqc.objects.values_list("code", flat=True))
    rates = {(r.kind, r.rate) for r in TaxRate.objects.all()}
    assert (TaxKind.TAXABLE, Decimal("18.00")) in rates
    assert (TaxKind.EXEMPT, Decimal("0.00")) in rates


def test_loading_again_changes_nothing():
    results = loader.load()
    assert all(c.created == c.updated == 0 for c in results.values()), results


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    target = tmp_path / "data"
    shutil.copytree(loader.DATA_DIR, target)
    monkeypatch.setattr(loader, "DATA_DIR", target)
    return target


def edit(data_dir, name, change):
    path = data_dir / f"{name}.json"
    content = json.loads(path.read_text(encoding="utf-8"))
    change(content)
    path.write_text(json.dumps(content), encoding="utf-8")


def test_a_changed_file_updates_and_adds_rows(data_dir):
    def end_18_and_add_cess(content):
        for rate in content["rates"]:
            if rate["rate"] == "18":
                rate["effective_to"] = "2030-03-31"
        content["rates"].append(
            {"kind": "taxable", "rate": "28", "cess_rate": "12", "effective_from": "2017-07-01"}
        )

    edit(data_dir, "gst_rates", end_18_and_add_cess)
    counts = loader.load(only=("gst_rates",))["gst_rates"]
    assert (counts.created, counts.updated) == (1, 1)
    assert TaxRate.objects.get(rate=18).effective_to == date(2030, 3, 31)
    assert TaxRate.objects.get(rate=28, cess_rate=12).label == "GST 28% + Cess 12%"


def test_command_reports_what_it_did(data_dir):
    edit(
        data_dir,
        "states",
        lambda c: c["states"].append({"code": "39", "name": "New State", "kind": "state"}),
    )
    out = StringIO()
    call_command("load_reference_data", "--only", "states", stdout=out)
    assert "states: 1 created, 0 updated, 40 unchanged" in out.getvalue()
    assert "'code': '39'" in out.getvalue()
    assert State.objects.get(code="39").name == "New State"


def test_rows_are_never_deleted(data_dir):
    edit(data_dir, "uqc", lambda c: c.update(uqc=c["uqc"][:3]))
    loader.load(only=("uqc",))
    assert Uqc.objects.count() == 45


@pytest.mark.parametrize(
    ("day", "rates"),
    [
        (date(2025, 9, 21), {"12.00", "28.00"}),  # last day of 12%; 40% not yet
        (date(2025, 9, 22), {"28.00", "40.00"}),  # the rationalisation
        (date(2017, 7, 1), {"12.00", "28.00"}),
    ],
)
def test_rates_in_effect_on_a_date(day, rates):
    in_effect = {f"{r.rate}" for r in TaxRate.objects.in_effect(day) if r.rate in (12, 28, 40)}
    assert in_effect == rates


def test_check_tax_rate_in_effect():
    twelve = TaxRate.objects.get(rate=12)
    assert check_tax_rate_in_effect(twelve, date(2025, 9, 21)) == twelve
    with pytest.raises(ValidationError) as caught:
        check_tax_rate_in_effect(twelve, date(2025, 9, 22))
    assert caught.value.code == "tax_rate_not_in_effect"


@pytest.mark.parametrize(
    ("kind", "rate", "label"),
    [
        (TaxKind.TAXABLE, "18", "GST 18%"),
        (TaxKind.TAXABLE, "0.25", "GST 0.25%"),
        (TaxKind.EXEMPT, "0", "Exempt"),
        (TaxKind.NIL_RATED, "0", "Nil rated"),
    ],
)
def test_labels(kind, rate, label):
    assert TaxRate.objects.get(kind=kind, rate=Decimal(rate), cess_rate=0).label == label


@pytest.mark.parametrize(
    "fields",
    [
        {"kind": TaxKind.EXEMPT, "rate": 5},  # untaxed kinds are 0%
        {"rate": 101},
        {"rate": -1},
        {"rate": 5, "effective_to": date(2017, 6, 30)},  # ends before it starts
    ],
)
def test_tax_rate_constraints(fields):
    fields.setdefault("effective_from", date(2017, 7, 1))
    with pytest.raises(IntegrityError), transaction.atomic():
        TaxRate.objects.create(**{"kind": TaxKind.TAXABLE, "rate": 1, **fields})


def test_state_code_check():
    assert check_state_code("24") == "24"
    assert check_state_code("96", allow_foreign=True) == "96"
    for code in ("99", "00", "96", "28"):  # unknown, unknown, foreign, retired
        with pytest.raises(ValidationError):
            check_state_code(code)


def test_gstin_with_an_unknown_state_code():
    """A1.2 "wrong state code": the format and check character are fine, the state is
    not. Businesses and parties check it against the State table."""
    gstin = normalize_gstin(make_gstin(state_code="99"))
    with pytest.raises(ValidationError):
        check_state_code(gstin_state_code(gstin))
