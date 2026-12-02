"""
Permanently delete every Logistics Performance record.

    python manage.py purge_lp_records              # shows the count, asks to confirm
    python manage.py purge_lp_records --uploads    # also the upload job history + files
    python manage.py purge_lp_records --yes        # no prompt (scripts)

Only LogisticsPerformance rows — the shipment data brought in by the upload
page — including ones already soft-deleted. Master data (Location, Courier,
Zone, Mode, State, Plant, Division, Sales Type) is not touched. This is a real
DELETE, not a soft delete: take a backup first if the data might be needed.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from logistics_performance.models import LogisticsPerformance, LPUpload


class Command(BaseCommand):
    help = 'Permanently delete all Logistics Performance records (not master data).'

    def add_arguments(self, parser):
        parser.add_argument('--yes', action='store_true',
                            help='Do not ask for confirmation.')
        parser.add_argument('--uploads', action='store_true',
                            help='Also delete the LP upload job history and its saved files.')

    def handle(self, *args, **opts):
        records = LogisticsPerformance.all_objects.all()   # includes soft-deleted
        uploads = LPUpload.all_objects.all()
        n_records = records.count()
        n_uploads = uploads.count() if opts['uploads'] else 0

        self.stdout.write('Logistics Performance records to delete: %d' % n_records)
        if opts['uploads']:
            self.stdout.write('LP upload jobs to delete (with files): %d' % n_uploads)
        if not n_records and not n_uploads:
            self.stdout.write('Nothing to delete.')
            return

        if not opts['yes']:
            answer = input('This cannot be undone. Type DELETE to continue: ')
            if answer.strip() != 'DELETE':
                raise CommandError('Aborted — nothing was deleted.')

        with transaction.atomic():
            deleted, _ = records.delete()
        self.stdout.write(self.style.SUCCESS('Deleted %d Logistics Performance records.' % deleted))

        if opts['uploads']:
            removed_files = 0
            for job in uploads.iterator():
                for f in (job.file, job.rejects_file):
                    # A commit job points at its check's file; delete once.
                    if f and f.name and f.storage.exists(f.name):
                        f.storage.delete(f.name)
                        removed_files += 1
            deleted_jobs, _ = uploads.delete()
            self.stdout.write(self.style.SUCCESS(
                'Deleted %d upload jobs and %d files.' % (deleted_jobs, removed_files)))
