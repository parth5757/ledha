"""Settings for pytest. Runs against PostgreSQL, like every other environment."""

from .env_file import load_env_file

load_env_file()

from .base import *  # noqa: E402, F403
from .base import INSTALLED_APPS  # noqa: E402

# Hashing passwords properly is slow and adds nothing to most tests.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# Throttle counters live in memory and are cleared before every test (tests/conftest.py).
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

# Celery tasks run in-process, synchronously.
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True

# A small test-only app with tenant endpoints, so the tenant-isolation test (A5.1)
# exercises TenantViewSet before any real module exists. Never installed elsewhere.
INSTALLED_APPS = [*INSTALLED_APPS, "tests.tenant_testapp"]
ROOT_URLCONF = "tests.urls"
