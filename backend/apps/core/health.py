"""Dependency checks for the health endpoint."""

import logging

import redis
from django.conf import settings
from django.db import connection

logger = logging.getLogger(__name__)

OK = "ok"
ERROR = "error"


def check_database() -> str:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        logger.exception("Health check: database unreachable")
        return ERROR
    return OK


def check_redis() -> str:
    try:
        client = redis.Redis.from_url(
            settings.REDIS_URL, socket_connect_timeout=2, socket_timeout=2
        )
        try:
            client.ping()
        finally:
            client.close()
    except Exception:
        logger.exception("Health check: Redis unreachable")
        return ERROR
    return OK


def get_health() -> dict[str, str]:
    checks = {"database": check_database(), "redis": check_redis()}
    status = OK if all(value == OK for value in checks.values()) else ERROR
    return {"status": status, **checks}
