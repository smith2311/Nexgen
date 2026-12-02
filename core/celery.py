"""
Celery application for the project. Enables background processing (e.g. the
Billing Dashboard dump upload). The worker is started separately, e.g.:

    celery -A core worker -l info

In the compose files it is the `worker` service (container nexgen_worker).
Nothing is queued unless that worker answers a ping — see core/background.py.

Broker/backend come from CELERY_BROKER_URL / CELERY_RESULT_BACKEND in settings.
"""
import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings")

app = Celery("core")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
# The project package is not an installed app, so its tasks module
# (core.send_email) has to be named explicitly.
app.autodiscover_tasks(["core"])
