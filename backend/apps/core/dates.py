"""Business dates. Times are stored in UTC; which *day* it is depends on India."""

from datetime import date
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone


def business_today() -> date:
    """Today's date where Ledha's businesses are (Asia/Kolkata), not in UTC.

    At 31 March 23:00 UTC it is already 1 April in India: a new financial year.
    """
    return timezone.now().astimezone(ZoneInfo(settings.BUSINESS_TIME_ZONE)).date()
