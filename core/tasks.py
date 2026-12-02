"""
Celery tasks that belong to no single app.

``core.send_email`` delivers a message built in the web process (see
core/background.send_email_async). It retries only when the mail server could
not be reached at all. Anything later — a timeout after the message body was
sent — is not retried: a duplicate notification storm is worse than one lost
mail, and the worker log keeps the failure.
"""
import smtplib

from celery import shared_task

from .background import deliver_serialized

RETRYABLE = (smtplib.SMTPConnectError, ConnectionRefusedError)


@shared_task(name="core.send_email", autoretry_for=RETRYABLE, max_retries=2,
             retry_backoff=60, retry_jitter=False)
def send_email_task(payload):
    return deliver_serialized(payload)
