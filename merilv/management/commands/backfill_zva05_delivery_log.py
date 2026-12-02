"""Add already-closed ZVA05 sales orders to Delivery History.

Before ZVA05's Finish wrote Delivery Log rows (see ``zva05.record_finished_orders``),
closing an extract left nothing there, so its sales orders were invisible to
pickers and admins alike. This writes those rows for extracts closed before the
change — from the extract's own lines and scans, never from guesses.

Dry run by default: it lists what it would write and changes nothing. Pass
``--apply`` to write. Safe to re-run: an order already recorded for its extract
is skipped, so a second run writes nothing.

Each row is dated when its extract was closed (the ``zva05_finish`` activity
entry, else the extract's last update) and attributed to whoever closed it
(else whoever uploaded it) — not to the person running this command, today.

    python manage.py backfill_zva05_delivery_log            # report only
    python manage.py backfill_zva05_delivery_log --apply    # write
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from merilv.models import ActivityLog, FinishedDelivery, Zva05Dump
from merilv.zva05 import record_finished_orders


class Command(BaseCommand):
    help = "Write Delivery History rows for ZVA05 sales orders closed before Finish recorded them."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Write the rows (default: dry run).")

    def handle(self, *args, **options):
        apply = options["apply"]
        total = 0
        dumps = Zva05Dump.objects.filter(is_finished=True).select_related("entity", "created_by")
        for dump in dumps.order_by("pk"):
            closed = (
                ActivityLog.objects.filter(
                    action="zva05_finish", target_type="Zva05Dump", target_id=str(dump.pk),
                )
                .select_related("actor").order_by("-created_at").first()
            )
            picker = (closed.actor if closed and closed.actor_id else None) or dump.created_by
            when = closed.created_at if closed else dump.updated_at

            # Always inside a transaction that a dry run rolls back, so the
            # report comes from the same code path that writes — not a second
            # copy of the rules that could disagree with it.
            with transaction.atomic():
                rows = record_finished_orders(dump, picker)
                FinishedDelivery.objects.filter(pk__in=[row.pk for row in rows]).update(created_at=when)
                if not apply:
                    transaction.set_rollback(True)
            if rows:
                total += len(rows)
                self.stdout.write(
                    f"Extract #{dump.pk} {dump} ({dump.entity.code}): "
                    f"{len(rows)} order(s) — {', '.join(row.delivery_no for row in rows[:10])}"
                    f"{'…' if len(rows) > 10 else ''}"
                )

        verb = "Wrote" if apply else "Would write"
        self.stdout.write(self.style.SUCCESS(f"{verb} {total} Delivery History row(s)."))
        if not apply and total:
            self.stdout.write("Dry run — nothing was changed. Re-run with --apply to write them.")
