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


# --- HSN and SAC -------------------------------------------------------------------
#
# HSN (goods): 4, 6 or 8 digits. SAC (services): chapter 99, written as 4 or 6 digits.
# Only the format is checked; there is no HSN master yet.

HSN_REGEX = r"^([0-9]{4}|[0-9]{6}|[0-9]{8})$"
SAC_PREFIX = "99"


def normalize_hsn(raw: str, *, is_service: bool) -> str:
    """Returns the code without spaces or dots, or raises ValidationError."""
    code = re.sub(r"[\s.]", "", raw or "")
    if not re.match(HSN_REGEX, code):
        raise ValidationError(
            _("Enter a 4, 6 or 8-digit HSN code (SAC for services)."), code="invalid_hsn"
        )
    if is_service:
        if not code.startswith(SAC_PREFIX) or len(code) == 8:
            raise ValidationError(
                _("A service needs a SAC code: 4 or 6 digits starting with 99."),
                code="invalid_sac",
            )
    elif code.startswith(SAC_PREFIX):
        raise ValidationError(
            _("Codes starting with 99 are SAC codes for services. Mark this as a service."),
            code="invalid_hsn",
        )
    return code
