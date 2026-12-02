"""
Create the Export E2E role groups and seed the status rules, owner teams and
settings. Migrations already do this on every deploy; the command is for
re-seeding by hand (e.g. after a test database was built without migrations).
Idempotent and non-destructive — it never overwrites a rule someone edited.

    python manage.py setup_e2c
"""
import importlib

from django.apps import apps
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand

from export_e2c.access import MODULE_GROUPS
from export_e2c.models import E2EConfig, LobMaster, OwnerTeam

# The seed data is defined once, in the migrations: the current status rules
# in 0009 as amended by 0011, the owner teams in 0005, the LOB Master in 0013.
_rules = importlib.import_module("export_e2c.migrations.0009_agreed_status_rules")
_action_pending = importlib.import_module("export_e2c.migrations.0011_action_pending_and_billed_qty")
_teams = importlib.import_module("export_e2c.migrations.0005_seed_rules_and_settings").TEAMS
_lob = importlib.import_module("export_e2c.migrations.0013_lob_from_matl_grp_desc")


class Command(BaseCommand):
    help = "Create E2E role groups and seed status rules, owner teams and settings (idempotent)."

    def handle(self, *args, **options):
        for name in MODULE_GROUPS:
            Group.objects.get_or_create(name=name)
        # 0011's wording first, so 0009 only fills the steps it leaves.
        _action_pending.seed_rules(apps, overwrite=False)
        _rules.seed_rules(apps, overwrite=False)
        for name in _teams:
            if not OwnerTeam.objects.filter(name=name).exists():
                OwnerTeam.objects.create(name=name)
        # Only an empty list: an uploaded LOB Master is never overwritten.
        if not LobMaster.objects.exists():
            _lob.seed(apps)
        E2EConfig.get()
        self.stdout.write(self.style.SUCCESS(
            f"Groups {', '.join(MODULE_GROUPS)}; {len(_rules.RULES) + 1} status rules; "
            f"owner teams {', '.join(_teams)}; {LobMaster.objects.count()} LOB mappings; settings — all present."))
