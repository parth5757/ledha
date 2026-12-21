"""Validators shared by several apps (users, businesses, parties).

They return the normalised value or raise Django's ``ValidationError``.
"""

import re

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

PHONE_PREFIX = "+91"
_MOBILE = re.compile(r"^[6-9]\d{9}$")
_SEPARATORS = re.compile(r"[\s\-().]")

# Indian mobile number as stored: +91 followed by 10 digits starting with 6-9.
STORED_PHONE_REGEX = r"^\+91[6-9][0-9]{9}$"


def normalize_phone(raw: str) -> str:
    """``98250 12345``, ``+91-98250-12345`` or ``098250 12345`` → ``+919825012345``."""
    digits = _SEPARATORS.sub("", raw or "")
    if digits.startswith(PHONE_PREFIX):
        digits = digits[len(PHONE_PREFIX) :]
    elif digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]
    elif digits.startswith("0") and len(digits) == 11:
        digits = digits[1:]
    if not _MOBILE.match(digits):
        raise ValidationError(
            _("Enter a valid 10-digit Indian mobile number."), code="invalid_phone"
        )
    return PHONE_PREFIX + digits


def normalize_email(raw: str) -> str:
    """Emails are compared and stored in lower case."""
    return (raw or "").strip().lower()


# --- GSTIN and PAN -------------------------------------------------------------------
#
# PAN: 5 letters, 4 digits, 1 letter. The 4th letter is the holder type
# (P person, C company, H HUF, F firm, A AOP, T trust, B BOI, L local authority,
# J artificial juridical person, G government).
# GSTIN: 2-digit state code + PAN + entity number (1-9, A-Z) + "Z" + check character.

PAN_REGEX = r"^[A-Z]{3}[ABCFGHJLPT][A-Z][0-9]{4}[A-Z]$"
GSTIN_REGEX = r"^[0-9]{2}[A-Z]{3}[ABCFGHJLPT][A-Z][0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$"
STATE_CODE_REGEX = r"^[0-9]{2}$"
PINCODE_REGEX = r"^[1-9][0-9]{5}$"

_GSTIN_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def gstin_check_char(first_14: str) -> str:
    """The GSTIN check character (a mod-36 Luhn variant) for the first 14 characters."""
    total = 0
    for index, char in enumerate(first_14):
        product = _GSTIN_CHARS.index(char) * (2 if index % 2 else 1)
        total += product // 36 + product % 36
    return _GSTIN_CHARS[(36 - total % 36) % 36]


def normalize_pan(raw: str) -> str:
    pan = (raw or "").strip().upper()
    if not re.match(PAN_REGEX, pan):
        raise ValidationError(
            _("Enter a valid 10-character PAN, e.g. AAAPZ1234C."), code="invalid_pan"
        )
    return pan


def normalize_gstin(raw: str) -> str:
    gstin = (raw or "").strip().upper()
    if not re.match(GSTIN_REGEX, gstin):
        raise ValidationError(
            _("Enter a valid 15-character GSTIN, e.g. 24AAACR5055K1ZD."), code="invalid_gstin"
        )
    if gstin_check_char(gstin[:14]) != gstin[14]:
        raise ValidationError(
            _("This GSTIN has a typo: its last character does not match."), code="invalid_gstin"
        )
    return gstin


def gstin_state_code(gstin: str) -> str:
    return gstin[:2]


def gstin_pan(gstin: str) -> str:
    return gstin[2:12]


def validate_state_code(raw: str) -> str:
    """Format only. The list of valid codes is seed data (Task 5), not code."""
    code = (raw or "").strip()
    if not re.match(STATE_CODE_REGEX, code):
        raise ValidationError(_("Enter the 2-digit GST state code, e.g. 24."), code="invalid_state")
    return code


def validate_pincode(raw: str) -> str:
    pincode = (raw or "").strip()
    if not re.match(PINCODE_REGEX, pincode):
        raise ValidationError(_("Enter a valid 6-digit PIN code."), code="invalid_pincode")
    return pincode
