"""
Celery task for the Export Shipment register fetch.

Started by services.shipment_source.refresh() through core/background.dispatch:
on the worker when one answers, on a thread in the web process otherwise. The
rows, the progress and the lock it releases all live in the Django cache, so
whichever process runs it, every web process sees the same fetch.
"""
from celery import shared_task


@shared_task(name="export_e2c.fetch_shipments")
def fetch_shipments_task():
    from .services.shipment_source import fetch

    fetch()
