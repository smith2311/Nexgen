"""
Celery tasks for PR Tracker notifications.

Started by views._run_in_background through core/background.dispatch: on the
worker when one answers, on a thread in the web process otherwise. Arguments
are ids and plain values — the job re-reads the PR, so the mail reflects the
row as committed rather than as it looked mid-request. ``previous`` arrives
as a two-item list after the JSON trip; it is only ever unpacked or indexed.
"""
from celery import shared_task


@shared_task(name="pr_tracker.notify_assignment")
def notify_assignment_task(pr_id, previous):
    from .views import _notify_assignment_job

    _notify_assignment_job(pr_id, previous)


@shared_task(name="pr_tracker.notify_assignment_batch")
def notify_assignment_batch_task(jobs):
    from .views import _notify_assignment_batch

    _notify_assignment_batch(jobs)


@shared_task(name="pr_tracker.pr_added_notification")
def pr_added_notification_task(added_by_id, is_bulk, created=0, updated=0, pr_number=None):
    from django.contrib.auth import get_user_model

    from .email_utils import send_pr_added_notification

    added_by = get_user_model().objects.filter(pk=added_by_id).first()
    if added_by is None:
        return
    send_pr_added_notification(added_by, is_bulk, created, updated, pr_number)
