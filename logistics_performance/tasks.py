"""
Background tasks for Logistics Performance.

``process_location_upload_task`` runs the bulk Location Master import off the
request thread. Mirrors billing_dashboard.tasks, including the fallback: if no
Celery worker or broker is reachable, the work still happens — on a plain
thread — so an upload never silently does nothing on a machine without redis.
"""
import logging

from celery import shared_task

logger = logging.getLogger("logistics_performance")


@shared_task(name="logistics_performance.process_location_upload")
def process_location_upload_task(upload_id, username=None):
    from .models import LocationUpload
    from .services.location_import import process_location_upload

    try:
        upload = LocationUpload.all_objects.get(pk=upload_id)
    except LocationUpload.DoesNotExist:
        logger.warning('process_location_upload_task: upload %s is gone', upload_id)
        return None

    return process_location_upload(upload, username=username)


def dispatch_location_upload(upload_id, username=None):
    """
    Start the import and return how it was started.

    Three ways, in order of preference:

      * a Celery worker, when one is configured and reachable — survives a
        restart of the web process and is the right answer in production;
      * a plain daemon thread, when Celery cannot be reached. The import still
        runs and the progress bar still moves; it just dies with the web
        process, which is acceptable for a dev box and honest about it;
      * inline, when settings say so (tests).

    The caller gets the mode back so the UI can say what is happening rather
    than guessing.
    """
    return _dispatch(process_location_upload_task, upload_id, username)


@shared_task(name="logistics_performance.process_lp_upload")
def process_lp_upload_task(upload_id, username=None, creator=None):
    from .models import LPUpload
    from .services.lp_import import process_lp_upload

    try:
        upload = LPUpload.all_objects.get(pk=upload_id)
    except LPUpload.DoesNotExist:
        logger.warning('process_lp_upload_task: upload %s is gone', upload_id)
        return None

    return process_lp_upload(upload, username=username, creator=creator)


def dispatch_lp_upload(upload_id, username=None, creator=None):
    """Start a Logistics Performance check or import — same three ways as above."""
    return _dispatch(process_lp_upload_task, upload_id, username, creator)


def _dispatch(task, *args):
    """Celery if a worker answers, else a daemon thread; inline when settings say so.

    Delegates to core/background.dispatch, which pings for a live worker rather
    than only a reachable broker: with Redis up and the worker stopped, a bare
    ``task.delay()`` succeeds and the upload then waits in the queue forever.
    """
    from django.conf import settings

    from core.background import dispatch

    return dispatch(task, *args, sync=not getattr(settings, 'LOCATION_ASYNC_UPLOAD', True))
