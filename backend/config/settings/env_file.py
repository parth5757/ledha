"""Loads backend/.env for local runs. Real environment variables always win."""

from pathlib import Path

import environ

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


def load_env_file() -> None:
    if ENV_FILE.is_file():
        environ.Env.read_env(str(ENV_FILE), overwrite=False)
