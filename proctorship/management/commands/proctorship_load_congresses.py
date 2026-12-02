"""Load the congresses from the programme's prefill workbook (its "Congresses" tab), or our template.

    python manage.py proctorship_load_congresses "media/Proctorship/<prefill workbook>.xlsx"
    python manage.py proctorship_load_congresses <file> --update    # also bring changed dates up to date

The same as Holidays & congresses → Congresses → Upload (sheets.import_congresses). Each dated row becomes a
congress, shown on every proctor's calendar whatever their country. Rows without dates (status "TBC …") are
skipped — they are added once their dates are published. A congress already on the list (same name) is left as
the admin keeps it: only --update changes its dates, place and link. Running it twice adds nothing twice.
"""

from django.core.management.base import BaseCommand, CommandError

from proctorship import sheets


class Command(BaseCommand):
    help = "Add the dated congresses from the prefill workbook's Congresses tab (TBC rows are skipped)."

    def add_arguments(self, parser):
        parser.add_argument("path", help="The .xlsx or .csv file")
        parser.add_argument("--update", action="store_true",
                            help="Also update the dates, place and link of congresses already on the list")

    def handle(self, path, update=False, **options):
        try:
            result = sheets.import_congresses(path, update=update)
        except (OSError, ValueError) as exc:
            raise CommandError(f"Can't read {path}: {exc}") from None
        for title, names in (("Added", result["added"]), ("Updated", result["updated"]),
                             ("Dates differ, left as they are (use --update)", result["kept"]),
                             ("No dates yet (TBC), skipped", result["waiting"]),
                             ("Not read", [f"row {n}: {why}" for n, why in result["skipped"]])):
            if names:
                self.stdout.write(f"{title}: {len(names)}")
                for name in names:
                    self.stdout.write(f"  · {name}")
        self.stdout.write(self.style.SUCCESS(f"{len(result['added'])} added, {len(result['updated'])} updated."))
