"""
Celery tasks for VendorLink's slow AI work.

Started through core/background.dispatch
(agents/ai_evaluator/evaluator.run_evaluation_async,
agents/vendor_scraper/discovery.start_run): on the worker when one answers, on a thread in the web
process otherwise. Both take an id and persist their own outcome on the row
the page polls, so neither returns anything.

Not here on purpose: the vendor credentials email (views.py) — a temporary
password must never sit in the Redis queue or its append-only file.
"""
import logging

from celery import shared_task

logger = logging.getLogger("vendorlink.discovery")


@shared_task(name="vendorlink.run_evaluation")
def run_evaluation_task(vr_pk):
    from .agents.ai_evaluator.evaluator import run_evaluation

    run_evaluation(vr_pk)


@shared_task(name="vendorlink.discovery_run")
def discovery_run_task(run_id):
    from .agents.vendor_scraper.discovery import execute_run

    try:
        execute_run(run_id)
    except Exception:  # noqa: BLE001 — logged where the module already logs
        logger.exception("discovery run %s crashed", run_id)
