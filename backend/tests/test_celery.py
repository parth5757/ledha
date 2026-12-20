from django.conf import settings

from apps.core.tasks import ping
from config.celery import app


def test_celery_uses_redis_url():
    assert app.conf.broker_url == settings.REDIS_URL
    assert app.conf.result_backend == settings.REDIS_URL


def test_task_runs():
    assert ping.delay().get(timeout=5) == "pong"


def test_purge_is_scheduled():
    tasks = {entry["task"] for entry in settings.CELERY_BEAT_SCHEDULE.values()}
    assert "apps.core.tasks.purge_expired_idempotency_records" in tasks
