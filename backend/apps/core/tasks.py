from celery import shared_task

from . import idempotency


@shared_task
def ping() -> str:
    """Smoke test for the worker: `celery -A config call apps.core.tasks.ping`."""
    return "pong"


@shared_task
def purge_expired_idempotency_records() -> int:
    return idempotency.purge_expired()
