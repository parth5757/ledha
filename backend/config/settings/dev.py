"""Local development settings."""

from .env_file import load_env_file

load_env_file()

from .base import *  # noqa: E402, F403
