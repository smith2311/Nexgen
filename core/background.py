"""
core/background.py — the one place that decides how background work runs.
=============================================================================
Three ways, in order of preference:

* **Celery**, when Redis is configured *and a worker answers a ping*. The job
  survives a restart of the web process and can run on another machine.
* **A daemon thread** in the web process, when there is no Redis or no worker.
  This is how every job ran before the worker existed, so a stopped worker
  degrades to the old behaviour instead of leaving jobs queued with nobody to
  run them.
* **Inline**, when the caller's own switch says so (tests, management
  commands) or ``CELERY_TASK_ALWAYS_EAGER`` is on.

Checking for a live worker rather than only a reachable broker is the point:
with Redis up and the worker down, ``task.delay()`` succeeds and the job then
sits in the queue forever while the page polls a progress bar that never moves.

The answer is remembered for ``WORKER_CHECK_SECONDS`` so a burst of uploads
does not ping the worker once each.

Emails go through :func:`send_email_async`. The worker gets the finished MIME
message as base64 inside JSON — never a pickle — and sends it through Django's
own mail backend, so retries, logging and the locmem backend in tests all
behave as they would for an ordinary ``message.send()``.
"""
import base64
import email
import logging
import threading
import time
from email.generator import BytesGenerator
from email.header import decode_header, make_header
from email.message import Message
from io import BytesIO

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import connections

logger = logging.getLogger(__name__)

# How long a "worker is up / down" verdict is trusted before asking again.
WORKER_CHECK_SECONDS = 30

# Bigger messages (screenshots attached to feedback, long video links) are
# sent on a thread rather than parked in Redis.
MAX_QUEUED_EMAIL_BYTES = 5 * 1024 * 1024

_worker_lock = threading.Lock()
_worker_state = {"ok": None, "checked": 0.0}


# ── is anyone listening? ─────────────────────────────────────────────────────

def worker_available():
    """True when Redis answers and at least one Celery worker replies to a ping."""
    if not getattr(settings, "REDIS_URL", ""):
        return False
    with _worker_lock:
        if time.monotonic() - _worker_state["checked"] < WORKER_CHECK_SECONDS:
            return bool(_worker_state["ok"])
        ok = _probe_worker()
        if ok != _worker_state["ok"]:
            # Log the transitions, not every check: a stopped worker would
            # otherwise write the same warning every thirty seconds.
            if ok:
                logger.info("Celery worker is up — background work goes to the queue")
            else:
                logger.warning("No Celery worker reachable — background work runs on threads")
        _worker_state.update(ok=ok, checked=time.monotonic())
        return ok


def forget_worker_state():
    """Make the next :func:`worker_available` ask again (after a failed queue)."""
    with _worker_lock:
        _worker_state["checked"] = 0.0


def _probe_worker():
    # Redis first, with a short timeout: when it is down, the Celery ping
    # would otherwise sit in kombu's connection retries.
    try:
        import redis

        client = redis.Redis.from_url(settings.CELERY_BROKER_URL,
                                      socket_connect_timeout=1, socket_timeout=1)
        try:
            client.ping()
        finally:
            client.close()
    except Exception as exc:  # noqa: BLE001 — any failure means "not available"
        logger.debug("Redis ping failed: %s", exc)
        return False

    try:
        from core.celery import app

        return bool(app.control.ping(timeout=1.0))
    except Exception as exc:  # noqa: BLE001
        logger.debug("Celery ping failed: %s", exc)
        return False


# ── running a task ───────────────────────────────────────────────────────────

def dispatch(task, *args, sync=False):
    """Run a Celery ``task`` with ``args`` and return how: inline, celery or thread.

    ``args`` must be JSON-serialisable — ids and plain values, never model
    instances. ``sync=True`` is each app's own "run it now" switch.
    """
    if sync or getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False):
        task(*args)
        return "inline"

    if worker_available():
        try:
            task.apply_async(args=args)
            return "celery"
        except Exception as exc:  # noqa: BLE001 — broker went away between ping and send
            logger.warning("Queueing %s failed (%s) — running it on a thread", task.name, exc)
            forget_worker_state()

    run_in_thread(task, *args, name=task.name)
    return "thread"


def run_in_thread(fn, *args, name=None):
    """Run ``fn(*args)`` on a daemon thread that returns its DB connection when done."""
    label = name or getattr(fn, "__name__", "job")

    def runner():
        try:
            fn(*args)
        except Exception:  # noqa: BLE001 — a thread's exception would otherwise vanish
            logger.exception("Background job %s failed", label)
        finally:
            # The thread opened its own connection; Django will not close it.
            connections.close_all()

    thread = threading.Thread(target=runner, name=f"bg-{label}", daemon=True)
    thread.start()
    return thread


# ── email ────────────────────────────────────────────────────────────────────

def send_email_async(message, on_sent=None, on_error=None):
    """Send one built ``EmailMessage`` off the request thread. See send_emails_async."""
    return send_emails_async([message], on_sent=on_sent, on_error=on_error)


def send_emails_async(messages, on_sent=None, on_error=None):
    """Send built ``EmailMessage`` objects off the request thread. Returns the mode.

    With a worker: one queued task per message, each retried on its own.
    Without: one thread sends them in order — not a thread each, so a list of
    twenty recipients does not open twenty SMTP connections at once.

    ``on_sent(message)`` / ``on_error(message, exc)`` run for thread sends, so a
    caller keeps its own log lines; a queued send is logged by the worker.
    A message that cannot be queued (too big, or the queue fails part-way)
    goes on the thread, and only the ones not already queued do.
    """
    messages = [m for m in messages if m is not None]
    if not messages:
        return None

    leftover = messages
    if worker_available():
        from .tasks import send_email_task

        leftover, queue_ok = [], True
        for message in messages:
            payload = _queueable_payload(message) if queue_ok else None
            if payload is not None:
                try:
                    send_email_task.apply_async(args=(payload,))
                    continue
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Queueing an email failed (%s) — sending on a thread", exc)
                    forget_worker_state()
                    queue_ok = False
            leftover.append(message)
        if not leftover:
            return "celery"

    def send_all():
        for message in leftover:
            try:
                message.send(fail_silently=False)
            except Exception as exc:  # noqa: BLE001 — one bad address must not stop the rest
                if on_error is not None:
                    on_error(message, exc)
                else:
                    logger.error("Email %r to %s failed: %s", message.subject, message.recipients(), exc)
                continue
            if on_sent is not None:
                on_sent(message)

    run_in_thread(send_all, name="email")
    return "thread"


def _queueable_payload(message):
    """The JSON payload for ``message``, or None when it should go on a thread."""
    try:
        payload = serialize_email(message)
    except Exception:  # noqa: BLE001 — an unserialisable message still gets sent
        logger.exception("Could not serialise email %r — sending on a thread",
                         getattr(message, "subject", ""))
        return None
    return payload if len(payload["raw"]) <= MAX_QUEUED_EMAIL_BYTES else None


def serialize_email(message):
    """The finished MIME message plus its envelope, as JSON-safe values."""
    raw = message.message().as_bytes(linesep="\n")
    return {
        "raw": base64.b64encode(raw).decode("ascii"),
        "from_email": message.from_email or settings.DEFAULT_FROM_EMAIL,
        "recipients": list(message.recipients()),
    }


def deliver_serialized(payload):
    """Send a payload made by :func:`serialize_email` through Django's backend."""
    message = RawEmailMessage(
        base64.b64decode(payload["raw"]),
        from_email=payload["from_email"],
        recipients=payload["recipients"],
    )
    sent = message.send(fail_silently=False)
    logger.info("Email %r sent to %s", message.subject, ", ".join(message.recipients()))
    return sent


class _RawMIME(Message):
    """A parsed message that flattens the way Django's SafeMIME classes do —
    the SMTP backend calls ``as_bytes(linesep="\\r\\n")``."""

    def as_bytes(self, unixfrom=False, linesep="\n"):  # noqa: D401 — mirrors SafeMIMEMessage
        buffer = BytesIO()
        BytesGenerator(buffer, mangle_from_=False).flatten(self, unixfrom=unixfrom, linesep=linesep)
        return buffer.getvalue()


class RawEmailMessage(EmailMessage):
    """An EmailMessage whose MIME was built elsewhere (in the web process).

    Bcc lives only in the envelope: Django never writes it into the headers,
    so ``recipients`` is passed separately and returned as-is.
    """

    def __init__(self, raw, from_email, recipients, connection=None):
        super().__init__(from_email=from_email, connection=connection)
        self._raw = raw
        self._recipients = list(recipients)
        # Only for log lines and the locmem outbox; the MIME itself is untouched.
        self.subject = str(make_header(decode_header(self.message().get("Subject", ""))))
        self.to = self._recipients

    def message(self, **kwargs):
        return email.message_from_bytes(self._raw, _class=_RawMIME)

    def recipients(self):
        return list(self._recipients)
