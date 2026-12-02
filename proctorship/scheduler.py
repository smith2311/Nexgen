"""The timer that moves proctorship requests on by themselves.

A proctor has a day to answer an offer. Every few minutes this checks for an
offer whose day is over, marks it expired and asks the next proctor. It also
asks for a confirmed visit's case summary and feedback once they are due
(followups.py) — the things in the request flow that have to happen while
nobody is looking.

This app has no cron or task queue, so the timer is a daemon thread inside the
web server (daphne), started by ProctorshipConfig.ready(). It does not start
for manage.py commands — migrate, shell, tests — and PROCTORSHIP_TIMER=0 in the
environment switches it off. offers.expire_due() and followups.send_due() are safe
to run from several places at once (they lock each request), and the dashboard
runs them too, so nobody ever looks at a request that is behind.

    python manage.py proctorship_advance     # the same check, by hand or from cron
"""

import logging
import os
import sys
import threading

from django.db import close_old_connections

logger = logging.getLogger(__name__)

INTERVAL = 300        # seconds between checks
FIRST_CHECK = 60      # after the server starts
SERVERS = {"daphne", "uvicorn", "gunicorn"}

_started = False
_lock = threading.Lock()


def should_run():
    if os.environ.get("PROCTORSHIP_TIMER", "1") == "0":
        return False
    program = os.path.basename(sys.argv[0]) if sys.argv else ""
    if program in SERVERS:
        return True
    # `manage.py runserver` imports the app twice; only the process that serves (RUN_MAIN) runs the timer.
    return "runserver" in sys.argv and os.environ.get("RUN_MAIN") == "true"


def start():
    global _started
    with _lock:
        if _started or not should_run():
            return
        _started = True
    threading.Thread(target=_loop, name="proctorship-timer", daemon=True).start()
    logger.info("proctorship: request timer started (every %s s)", INTERVAL)


def _loop():
    from . import followups, offers, reminders

    wait = FIRST_CHECK
    stop = threading.Event()
    while not stop.wait(wait):
        wait = INTERVAL
        close_old_connections()
        try:
            moved = offers.expire_due()
            if moved:
                logger.info("proctorship: moved %s request(s) on", moved)
            asked = followups.send_due()
            if asked:
                logger.info("proctorship: asked for the follow-up of %s visit(s)", asked)
            reminded = reminders.send_cs_due()
            if reminded:
                logger.info("proctorship: reminded %s requester(s) to add the clinical specialist", reminded)
            # Xavier's emails of 5 Nov: a feedback form not back, a tentative proctor past their own date, and the
            # quarterly calendar check.
            for what, count in (("feedback reminder", followups.send_reminders_due()),
                                ("still-tentative alert", reminders.send_tentative_due()),
                                ("calendar check", reminders.send_calendar_checks())):
                if count:
                    logger.info("proctorship: sent %s %s(s)", count, what)
        except Exception:
            logger.exception("proctorship: the request timer failed; it will try again")
        finally:
            close_old_connections()
