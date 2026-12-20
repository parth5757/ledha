"""Celery app (development plan 3.2.8). Broker and results use REDIS_URL."""

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

app = Celery("ledha")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
