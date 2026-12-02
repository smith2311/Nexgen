"""
python manage.py recon_sez_impact [--from YYYY-MM-DD] [--to YYYY-MM-DD]
                                  [--vertical CODE] [--out FILE.xlsx]

The SEZ-under-B2B impact check from the command line — the same measurement
as the button on the Sales type master page. Prints the verdict; ``--out``
also writes the workbook. Nothing is saved to the database.
"""
from django.core.management.base import BaseCommand

from reconciliation import filters, roles, sez


class Command(BaseCommand):
    help = "Show what moving SEZ supplies under B2B would change. Saves nothing."

    def add_arguments(self, parser):
        parser.add_argument("--from", dest="date_from", default="")
        parser.add_argument("--to", dest="date_to", default="")
        parser.add_argument("--vertical", default="",
                            help="Parent vertical code, e.g. MDPL. Default: every vertical.")
        parser.add_argument("--out", default="", help="Also write the workbook here.")

    def handle(self, *args, **options):
        data = {"gst_date_from": options["date_from"], "gst_date_to": options["date_to"]}
        queryset, spec = filters.filtered_records(data)
        if options["vertical"]:
            queryset = queryset.filter(roles.vertical_name_q("EntityName", [options["vertical"]]))
        result = sez.impact(queryset)
        described = ", ".join(spec.describe())

        write = self.stdout.write
        write(f"Selection: {described or 'all documents'}"
              + (f", vertical {options['vertical'].upper()}" if options["vertical"] else ""))
        write(f"Documents: {result.total_documents:,}   SEZ documents: {len(result.documents):,}"
              f"   would move: {len(result.moved):,}")
        counts = {}
        for doc in result.documents:
            key = (doc["vertical"], doc["transaction_type"], doc["before_section"],
                   doc["after_section"])
            counts[key] = counts.get(key, 0) + 1
        for (vertical, code, before, after), count in sorted(counts.items()):
            write(f"  {vertical:<10} {code:<8} {before or '-':<10} -> {after or '-':<10} {count:,}")
        write(f"Grand total unchanged:     {result.grand_unchanged}")
        write(f"Vertical totals unchanged: {result.verticals_unchanged}")
        write(f"Only SEZ documents move:   {result.only_sez_moved}")
        if result.stale:
            write(f"Note: {result.stale:,} document(s) are classified under older rules.")
        verdict = "SAFE to move SEZ under B2B" if result.safe else "NOT SAFE — read the workbook"
        write(self.style.SUCCESS(verdict) if result.safe else self.style.ERROR(verdict))
        if options["out"]:
            sez.workbook(result, description=described).save(options["out"])
            write(f"Workbook written to {options['out']}")
