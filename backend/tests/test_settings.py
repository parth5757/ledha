import pytest
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from config.settings.base import ensure_postgres


def test_tests_run_on_postgres():
    assert settings.DATABASES["default"]["ENGINE"] == "django.db.backends.postgresql"


def test_sqlite_is_refused():
    with pytest.raises(ImproperlyConfigured):
        ensure_postgres({"ENGINE": "django.db.backends.sqlite3", "NAME": "db.sqlite3"})


def test_times_are_stored_in_utc():
    assert settings.USE_TZ is True
    assert settings.TIME_ZONE == "UTC"
