"""
Celery tasks for proctorship.

``send_links_task`` emails a long list of proctors their calendar links — each
first link carries the tutorial video, so sixty of them take minutes. Started
by views_admin._send_links_in_background through core/background.dispatch:
the worker when one answers, a thread in the web process otherwise. Takes ids
only; the links (which work as passwords) are built here, never queued.
"""
import logging

from celery import shared_task

logger = logging.getLogger("proctorship.views_admin")


@shared_task(name="proctorship.send_links")
def send_links_task(proctor_ids, sent_by_id, base):
    from django.contrib.auth import get_user_model

    from . import emails
    from .models import Proctor

    sent_by = get_user_model().objects.filter(pk=sent_by_id).first() if sent_by_id else None
    try:
        emails.send_links(list(Proctor.objects.filter(pk__in=proctor_ids).order_by("name")),
                          sent_by=sent_by, base=base)
    except Exception:  # noqa: BLE001 — logged where the team already looks
        logger.exception("proctorship: sending %d links in the background failed", len(proctor_ids))
