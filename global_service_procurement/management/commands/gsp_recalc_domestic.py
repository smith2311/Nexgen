"""
Recalculate the derived columns on every Domestic Purchase row.

    python manage.py gsp_recalc_domestic            # recalculate and save
    python manage.py gsp_recalc_domestic --dry-run  # say what would change, write nothing

Rows uploaded before Month, Total Order Value and the INR and saving columns
were worked out carry whatever the sheet said. This brings them in line with
the rules in services/subsidiaries_pricing.py (apply_to_domestic). A row with
no Exch. Rate (and not in INR) keeps the INR figures it was uploaded with.

Each changed row is written through save(), so updated_by is stamped as usual.
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from logistics_performance.middleware import set_current_username

from ...columns import DOMESTIC_COMPUTED_FIELDS
from ...models import GspDomesticPurchase
from ...services import subsidiaries_pricing

FIELDS = ("month", "exch_rate") + tuple(DOMESTIC_COMPUTED_FIELDS)


class Command(BaseCommand):
    help = "Recalculate Month, Total Order Value and the INR and saving columns of the Domestic Purchase register."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true",
                            help="Report what would change without saving.")

    def handle(self, *args, dry_run=False, **options):
        set_current_username("system:gsp_recalc_domestic")
        changed = total = 0
        with transaction.atomic():
            for row in GspDomesticPurchase.objects.all().iterator(chunk_size=2000):
                total += 1
                before = tuple(getattr(row, f) for f in FIELDS)
                subsidiaries_pricing.apply_to_domestic(row)
                if tuple(getattr(row, f) for f in FIELDS) != before:
                    changed += 1
                    if not dry_run:
                        row.save()
            if dry_run:
                transaction.set_rollback(True)

        self.stdout.write(self.style.SUCCESS("{} of {} row(s) {}.".format(
            changed, total, "would change" if dry_run else "updated")))
