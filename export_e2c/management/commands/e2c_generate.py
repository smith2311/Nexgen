"""
Generate an Export E2E session from files on disk — the Generate page without
the browser (scheduled loads, support, re-running a day's files).

    python manage.py e2c_generate --user manas \
        --orders "All Order Dump.XLSX" \
        --allocation "Maximum SAP Allocation - 30.09.2026.xlsx" \
        --billing "Billing for Automation.XLSX" \
        --shipment "Export_Shipment_Master30092026_132001.xls"

Any file left out reuses the latest upload of that kind, as on the page — but at
least one of the four must differ from the latest dashboard's.
"""
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand, CommandError

from export_e2c.datasets import DATASETS
from export_e2c.models import E2CUpload
from export_e2c.services import runs

K = E2CUpload.Kind
OPTIONS = {"orders": K.ALL_ORDERS, "allocation": K.ALLOCATION, "billing": K.BILLING,
           "shipment": K.SHIPMENT_DELIVERY}


class Command(BaseCommand):
    help = "Generate an E2E session from the four files (paths on disk)."

    def add_arguments(self, parser):
        parser.add_argument("--user", required=True, help="Username recorded as the session's creator.")
        for opt, kind in OPTIONS.items():
            parser.add_argument(f"--{opt}", help=f"Path to the {DATASETS[kind].title} file.")

    def handle(self, *args, user, **options):
        files = {}
        for opt, kind in OPTIONS.items():
            path = options.get(opt)
            if not path:
                continue
            p = Path(path)
            if not p.is_file():
                raise CommandError(f"--{opt}: no such file: {path}")
            files[kind] = SimpleUploadedFile(p.name, p.read_bytes())
        outcome = runs.generate(files, user)
        for kind, slot in outcome.slots.items():
            state = slot.error or f"{slot.how}: {slot.upload.original_name}"
            self.stdout.write(f"{DATASETS[kind].title}: {state}")
        if outcome.run is None:
            raise CommandError(outcome.problem or "Nothing generated — fix the file(s) above.")
        run = outcome.run
        self.stdout.write(self.style.SUCCESS(
            f"Session {run.pk}: {run.order_lines} order line(s), {run.open_lines} open, "
            f"{run.shipments} shipment(s) ({run.shipments_linked} tied to an order line)."))
