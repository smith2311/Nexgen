"""
Management command: threepl_load_salespeople
============================================
Brings the salesperson master and account assignments in line with
threepl_consignment/fixtures/salesperson_accounts.csv — the same work as
migration 0005, for when the CSV changes (a new country's owners, a
handover). Accounts someone assigned on the dashboard keep their owner.

Usage:
    python manage.py threepl_load_salespeople            # apply
    python manage.py threepl_load_salespeople --dry-run  # report, change nothing
"""

import importlib

from django.apps import apps
from django.core.management.base import BaseCommand
from django.db import DEFAULT_DB_ALIAS, transaction

seed = importlib.import_module("threepl_consignment.migrations.0005_real_salespeople")


class Command(BaseCommand):
    help = "Load the real 3PL salespeople and their hospitals from salesperson_accounts.csv."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Report what would change; change nothing.")

    def handle(self, *args, dry_run=False, **options):
        with transaction.atomic():
            seed.load(apps, DEFAULT_DB_ALIAS, log=self.stdout.write)
            if dry_run:
                transaction.set_rollback(True)
                self.stdout.write("Dry run: nothing saved.")
