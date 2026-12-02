"""
python manage.py recon_cleanup [--stage-days 7] [--dry-run]

Deletes reconciliation files nobody will use again:

* **Built exports** — an hour after their first download, or a day after they
  were built (export_jobs.cleanup), plus any file in the exports folder that
  no export job points to and is over a day old (left by a crash).
* **Staged uploads** — the parsed copy of a file that was read but never
  imported. A stage belongs to its read job; it is removed once that job has
  been finished for ``--stage-days`` days, and the job forgets it. A stage of
  a job still queued or running is never touched, and an import moves the
  stage to its own job, so a running import's stage is never deleted.
  Stage files no job points to are removed after a day.

The uploaded originals are kept on purpose (importer.save_upload): when an
import turns out to be wrong, the file that caused it is the evidence.

Run it daily, e.g. from the host's cron:
    0 3 * * *  podman exec django_app python manage.py recon_cleanup
"""
import os
import time
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from reconciliation import export_jobs, importer
from reconciliation.models import ReconExportJob, ReconImportJob

DAY = 24 * 3600


class Command(BaseCommand):
    help = "Delete old reconciliation export files and abandoned upload stages."

    def add_arguments(self, parser):
        parser.add_argument("--stage-days", type=int, default=7)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        dry = options["dry_run"]
        removed = {"exports": 0, "stray exports": 0, "stages": 0, "stray stages": 0}

        if not dry:
            before = ReconExportJob.objects.exclude(result_path="").count()
            export_jobs.cleanup()
            removed["exports"] = before - ReconExportJob.objects.exclude(result_path="").count()

        known = set(ReconExportJob.objects.exclude(result_path="")
                    .values_list("result_path", flat=True))
        removed["stray exports"] = self._sweep(export_jobs.export_dir(), known, dry)

        cutoff = timezone.now() - timedelta(days=options["stage_days"])
        finished = (ReconImportJob.objects.exclude(stage_path="")
                    .exclude(state__in=(ReconImportJob.STATE_QUEUED,
                                        ReconImportJob.STATE_RUNNING))
                    .filter(finished_at__lt=cutoff))
        for job in finished:
            removed["stages"] += 1
            if not dry:
                self._remove(job.stage_path)
                ReconImportJob.objects.filter(pk=job.pk).update(stage_path="")

        known = set(ReconImportJob.objects.exclude(stage_path="")
                    .values_list("stage_path", flat=True))
        removed["stray stages"] = self._sweep(importer.staging_dir(), known, dry)

        verb = "Would remove" if dry else "Removed"
        self.stdout.write(f"{verb}: " + ", ".join(f"{n} {what}" for what, n in removed.items()))

    def _sweep(self, folder, known, dry):
        """Files in ``folder`` no job points to and older than a day."""
        count = 0
        known = {os.path.abspath(path) for path in known}
        now = time.time()
        for name in os.listdir(folder):
            path = os.path.abspath(os.path.join(folder, name))
            if path in known or not os.path.isfile(path) or now - os.path.getmtime(path) < DAY:
                continue
            count += 1
            if not dry:
                self._remove(path)
        return count

    @staticmethod
    def _remove(path):
        try:
            os.remove(path)
        except OSError:
            pass
