"""
Generate an Export E2E demo session (services/demo.py) through the real
pipeline — the four files in their real layouts, uploaded and generated exactly
as a user would — after loading the demo LOB and alternate-code lists. Every
demo record belongs to the user ``e2c-demo``.

    python manage.py e2c_demo_data            # generate a demo session
    python manage.py e2c_demo_data --purge    # remove every demo session, upload and list row

For UAT and training only: the demo session sits in the history beside real ones.
"""
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand, CommandError

from export_e2c.datasets import DATASETS, MASTER_KINDS
from export_e2c.models import E2CUpload, E2ERun
from export_e2c.services import demo, runs
from export_e2c.services.ingest import process_upload


class Command(BaseCommand):
    help = "Generate (or --purge) the Export E2E demo session."

    def add_arguments(self, parser):
        parser.add_argument("--purge", action="store_true", help="Remove everything the demo user created.")

    def handle(self, *args, purge=False, **options):
        user = demo.DEMO_USER
        if purge:
            removed = 0
            for run in E2ERun.all_objects.filter(created_by=user):
                runs.delete_run(run)
                removed += 1
            for kind in MASTER_KINDS:
                DATASETS[kind].model.all_objects.filter(created_by=user).delete()
            for up in E2CUpload.all_objects.filter(created_by=user):
                # A real session that reused a demo file keeps it.
                if not runs.upload_in_use(up):
                    DATASETS[up.kind].model.all_objects.filter(upload=up).delete()
                    up.file.delete(save=False)
                    up.delete()
            self.stdout.write(self.style.SUCCESS(f"Removed {removed} demo session(s) and the demo lists."))
            return

        for kind in demo.DEMO_MASTER_KINDS:
            name = f"demo_{kind}.xlsx"
            up = E2CUpload(kind=kind, original_name=name, created_by=user, updated_by=user)
            up.file.save(name, ContentFile(demo.master_workbook(kind)), save=True)
            process_upload(up, DATASETS[kind], user)
            self.stdout.write(f"{DATASETS[kind].title}: {up.message.splitlines()[0]}")

        files = {kind: SimpleUploadedFile(name, content) for kind, (name, content) in demo.files().items()}
        outcome = runs.generate(files, user)
        if outcome.run is None:
            raise CommandError(outcome.problem
                               or "; ".join(f"{DATASETS[k].title}: {e}" for k, e in outcome.errors.items()))
        run = outcome.run
        self.stdout.write(self.style.SUCCESS(
            f"Session {run.pk}: {run.order_lines} order line(s), {run.shipments} shipment(s)."))
