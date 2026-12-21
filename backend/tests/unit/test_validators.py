import pytest
from django.core.exceptions import ValidationError

from apps.core.validators import normalize_email, normalize_phone


@pytest.mark.parametrize(
    "raw",
    [
        "9825012345",
        "98250 12345",
        "98250-12345",
        "+919825012345",
        "+91 98250 12345",
        "+91-98250-12345",
        "919825012345",
        "09825012345",
        "(98250) 12345",
    ],
)
def test_phone_is_normalised(raw):
    assert normalize_phone(raw) == "+919825012345"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "12345",
        "5825012345",  # Indian mobiles start with 6-9
        "98250123456",  # 11 digits
        "+19825012345",  # not India
        "+91982501234",  # 9 digits
        "98250abcde",
        "0091 98250 12345",
    ],
)
def test_bad_phone_is_rejected(raw):
    with pytest.raises(ValidationError) as caught:
        normalize_phone(raw)
    assert caught.value.code == "invalid_phone"


def test_email_is_lower_cased_and_trimmed():
    assert normalize_email("  Ramesh.Patel@Example.COM ") == "ramesh.patel@example.com"


# --- GSTIN, PAN, PIN code, state code -----------------------------------------------

from apps.core.validators import (  # noqa: E402
    gstin_check_char,
    gstin_pan,
    gstin_state_code,
    normalize_gstin,
    normalize_pan,
    validate_pincode,
    validate_state_code,
)


@pytest.mark.parametrize("gstin", ["27AAPFU0939F1ZV", "29AAGCB7383J1Z4", "24AAACR5055K1ZD"])
def test_valid_gstin(gstin):
    assert normalize_gstin(gstin) == gstin


def test_gstin_is_upper_cased_and_trimmed():
    assert normalize_gstin(" 27aapfu0939f1zv ") == "27AAPFU0939F1ZV"


@pytest.mark.parametrize(
    "gstin",
    [
        "27AAPFU0939F1ZW",  # wrong check character (typo in the last place)
        "27AAPFU0939F1ZV1",  # 16 characters
        "27AAPFU0939F1Z",  # 14 characters
        "27AAPFU0939F0ZV",  # entity number 0
        "27AAPFU0939F1YV",  # 14th character must be Z
        "27AAPXU0939F1ZV",  # X is not a PAN holder type
        "2AAAPFU0939F1ZV",
        "",
    ],
)
def test_invalid_gstin(gstin):
    with pytest.raises(ValidationError) as caught:
        normalize_gstin(gstin)
    assert caught.value.code == "invalid_gstin"


def test_any_single_character_typo_is_caught():
    gstin = "27AAPFU0939F1ZV"
    for position in range(14):
        for replacement in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            if replacement == gstin[position]:
                continue
            typo = gstin[:position] + replacement + gstin[position + 1 :]
            assert gstin_check_char(typo[:14]) != gstin[14], typo


def test_gstin_parts():
    assert gstin_state_code("27AAPFU0939F1ZV") == "27"
    assert gstin_pan("27AAPFU0939F1ZV") == "AAPFU0939F"


@pytest.mark.parametrize("pan", ["AAPFU0939F", "aaacr5055k", "ABCPE1234F"])
def test_valid_pan(pan):
    assert normalize_pan(pan) == pan.upper()


@pytest.mark.parametrize("pan", ["AAPXU0939F", "AAPF0939F", "AAPFU0939", "1APFU0939F", ""])
def test_invalid_pan(pan):
    with pytest.raises(ValidationError):
        normalize_pan(pan)


@pytest.mark.parametrize(("value", "ok"), [("380001", True), ("080001", False), ("38000", False)])
def test_pincode(value, ok):
    if ok:
        assert validate_pincode(value) == value
    else:
        with pytest.raises(ValidationError):
            validate_pincode(value)


@pytest.mark.parametrize(("value", "ok"), [("24", True), ("07", True), ("7", False), ("GJ", False)])
def test_state_code(value, ok):
    if ok:
        assert validate_state_code(value) == value
    else:
        with pytest.raises(ValidationError):
            validate_state_code(value)
