"""Fill in (or refresh) the public holidays of the holiday master.

    python manage.py proctorship_load_holidays                 # this year and next, every country
    python manage.py proctorship_load_holidays 2028 --country DE --refresh

Calendars fill in the years they show by themselves; this is for loading a
year ahead of time, or refreshing names after a `holidays` library upgrade.
"""

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from proctorship import countries, holiday_loader


class Command(BaseCommand):
    help = "Load public holidays into the Proctorship holiday master."

    def add_arguments(self, parser):
        parser.add_argument("years", nargs="*", type=int)
        parser.add_argument("--country", action="append", default=[], help="ISO code; repeat for several")
        parser.add_argument("--refresh", action="store_true", help="Also refresh years already loaded")

    def handle(self, *args, **options):
        this_year = timezone.localdate().year
        years = options["years"] or [this_year, this_year + 1]
        codes = [c.upper() for c in options["country"]] or countries.codes()
        known = {c.code for c in countries.listed(active_only=False)}
        unknown = [c for c in codes if c not in known]
        if unknown:
            raise CommandError(f"Unknown country code(s): {', '.join(unknown)}")
        added = 0
        for year in years:
            for code in codes:
                added += holiday_loader.load(code, year, refresh=options["refresh"])
        self.stdout.write(self.style.SUCCESS(f"{added} holiday(s) added for {len(codes)} countries, {years}."))
