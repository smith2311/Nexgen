"""
Recalculate the derived columns on every Subsidiaries Purchase row.

    python manage.py gsp_recalc_subsidiaries            # fill missing rates, then recalculate
    python manage.py gsp_recalc_subsidiaries --refetch  # replace every row's rate with its PO Date's
    python manage.py gsp_recalc_subsidiaries --dry-run  # say what would change, write nothing

Rows uploaded before the INR and saving columns were worked out carry
whatever the sheet said. This brings them in line with the rules in
services/subsidiaries_pricing.py. A row with no Exch. Rate gets the rate for
its Currency on its PO Date; with ``--refetch`` every row's rate is replaced
that way. Rates are fetched once per distinct pair, in parallel, and cached.
A row still without a rate keeps the INR figures it was uploaded with.

Each row is written through save(), so updated_by is stamped as usual.
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from logistics_performance.middleware import set_current_username

from ...models import GspSubsidiariesPurchase
from ...services import exchange_rates, subsidiaries_pricing

FIELDS = ("exch_rate",) + subsidiaries_pricing.DERIVED_FIELDS


class Command(BaseCommand):
    help = "Recalculate the INR and saving columns of the Subsidiaries Purchase register."

    def add_arguments(self, parser):
        parser.add_argument("--refetch", action="store_true",
                            help="Replace each row's Exch. Rate with the rate for its PO Date.")
        parser.add_argument("--dry-run", action="store_true",
                            help="Report what would change without saving.")

    def handle(self, *args, refetch=False, dry_run=False, **options):
        set_current_username("system:gsp_recalc_subsidiaries")
        rows = list(GspSubsidiariesPurchase.objects.all())

        def wants_rate(row):
            return bool(row.currency and row.po_date
                        and (refetch or row.exch_rate is None))

        pairs = {(exchange_rates.normalise_code(r.currency), r.po_date)
                 for r in rows if wants_rate(r)}
        rates = {}
        if pairs:
            self.stdout.write("Resolving {} currency/date pair(s)…".format(len(pairs)))
            rates = exchange_rates.rates_for(pairs)

        changed = unresolved = 0
        with transaction.atomic():
            for row in rows:
                before = tuple(getattr(row, f) for f in FIELDS)
                code = exchange_rates.normalise_code(row.currency)
                if code == exchange_rates.BASE_CURRENCY:
                    row.exch_rate = subsidiaries_pricing.stored_rate(1)
                elif wants_rate(row):
                    rate = rates.get((code, row.po_date))
                    if rate is None:
                        unresolved += 1
                    else:
                        row.exch_rate = subsidiaries_pricing.stored_rate(rate)
                # No rate: the sheet's own INR figures stay — see
                # subsidiaries_pricing.apply_to_instance.
                if row.exch_rate is None:
                    continue
                # The loaded (currency, date) is kept, so save() does not look
                # the rate up a second time.
                for field, value in subsidiaries_pricing.derive(row.__dict__).items():
                    setattr(row, field, value)
                after = tuple(getattr(row, f) for f in FIELDS)
                if before != after:
                    changed += 1
                    if not dry_run:
                        row.save()
            if dry_run:
                transaction.set_rollback(True)

        self.stdout.write(self.style.SUCCESS(
            "{} of {} row(s) {}.{}".format(
                changed, len(rows), "would change" if dry_run else "updated",
                " {} row(s) had no rate available and kept their own.".format(unresolved)
                if unresolved else "")))
