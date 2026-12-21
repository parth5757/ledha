import pytest
from django.conf import settings
from django.contrib.auth.hashers import check_password, identify_hasher, make_password
from django.core.exceptions import ImproperlyConfigured

from config.settings import base
from config.settings.base import ensure_postgres


def test_tests_run_on_postgres():
    assert settings.DATABASES["default"]["ENGINE"] == "django.db.backends.postgresql"


def test_sqlite_is_refused():
    with pytest.raises(ImproperlyConfigured):
        ensure_postgres({"ENGINE": "django.db.backends.sqlite3", "NAME": "db.sqlite3"})


def test_times_are_stored_in_utc():
    assert settings.USE_TZ is True
    assert settings.TIME_ZONE == "UTC"


def test_passwords_are_hashed_with_argon2():
    """Test settings use a fast hasher; every real environment uses base's list."""
    assert base.PASSWORD_HASHERS[0] == "django.contrib.auth.hashers.Argon2PasswordHasher"


def test_argon2_works(settings):
    settings.PASSWORD_HASHERS = base.PASSWORD_HASHERS
    hashed = make_password("Kirana@2027!")
    assert identify_hasher(hashed).algorithm == "argon2"
    assert check_password("Kirana@2027!", hashed)


def test_refresh_tokens_rotate_and_are_blacklisted():
    jwt = base.SIMPLE_JWT
    assert jwt["ROTATE_REFRESH_TOKENS"] is True
    assert jwt["BLACKLIST_AFTER_ROTATION"] is True
    assert "rest_framework_simplejwt.token_blacklist" in settings.INSTALLED_APPS


def test_api_authenticates_with_jwt_only():
    """JWT first (and only), so anonymous API requests get 401, not 403."""
    assert settings.REST_FRAMEWORK["DEFAULT_AUTHENTICATION_CLASSES"] == [
        "rest_framework_simplejwt.authentication.JWTAuthentication"
    ]


def test_forwarded_for_is_not_trusted_by_default():
    assert base.REST_FRAMEWORK["NUM_PROXIES"] == 0


def test_throttle_cache_is_shared_in_real_environments():
    assert base.CACHES["default"]["BACKEND"] == "django.core.cache.backends.redis.RedisCache"
