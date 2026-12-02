"""
Re-apply the LOB rule (services/lob.py) to dashboards already generated.
Uploading a LOB Master on the Settings page does this by itself; the command
is for a list changed another way (Django admin, the database).

    python manage.py e2c_refresh_lob             # every dashboard
    python manage.py e2c_refresh_lob --session 7 # one dashboard
"""
from django.core.management.base import BaseCommand, CommandError

from export_e2c.models import E2ERun
from export_e2c.services import lob


class Command(BaseCommand):
    help = "Re-apply the LOB rules to stored dashboards."

    def add_arguments(self, parser):
        parser.add_argument("--session", type=int, help="Only this dashboard (its number in the URL).")

    def handle(self, *args, session=None, **options):
        runs = E2ERun.objects.all()
        if session is not None:
            runs = runs.filter(pk=session)
            if not runs.exists():
                raise CommandError(f"No dashboard {session}.")
        changed = lob.refresh(runs)
        self.stdout.write(self.style.SUCCESS(f"LOB updated on {changed} line(s) across {runs.count()} dashboard(s)."))
