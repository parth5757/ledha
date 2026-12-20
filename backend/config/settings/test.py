"""Settings for pytest. Runs against PostgreSQL, like every other environment."""

from .env_file import load_env_file

load_env_file()

from .base import *  # noqa: E402, F403

# Hashing passwords properly is slow and adds nothing to most tests.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
