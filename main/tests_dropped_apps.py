"""The ``DROPPED_APPS`` half of ``heal_squashed_migrations``.

These cover the cleanup of an app that was deleted from the codebase while
existing databases kept its tables and bookkeeping rows. ``epcg_license`` was
the real entry until it came back as a live app on 2 Nov 2026; the list is
empty now, so the tests patch in a made-up retired app shaped the same way —
two tables joined by a foreign key, migration rows, a content type, a
permission and a group.

The two guards matter more than the happy path: the cleanup must never run
against an app that is back in ``INSTALLED_APPS``, and its ``DROP ... CASCADE``
must never be able to reach a table outside the listed set.
"""

from unittest import mock

from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase

from main.management.commands import heal_squashed_migrations as heal

COMMAND = "heal_squashed_migrations"
LABEL = "retired_app"
SPEC = {
    "tables": ["retired_request", "retired_company"],
    "groups": ["RETIRED-Manager", "RETIRED-Member"],
}


def table_exists(name):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name = %s",
            [name],
        )
        return cursor.fetchone() is not None


class DroppedAppsTests(TestCase):
    """A removed app's leftovers, shaped as production's EPCG ones were."""

    def setUp(self):
        patcher = mock.patch.dict(heal.DROPPED_APPS, {LABEL: SPEC}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def seed_leftovers(self):
        """Recreate a database that still remembers the removed app.

        Two tables are enough — the command works from whichever of the listed
        tables it finds — and the foreign key between them is what makes the
        CASCADE in the DROP meaningful.
        """
        with connection.cursor() as cursor:
            cursor.execute(
                'CREATE TABLE "retired_company" (id bigserial PRIMARY KEY, name varchar(50))'
            )
            cursor.execute(
                'CREATE TABLE "retired_request" ('
                " id bigserial PRIMARY KEY,"
                " company_id bigint REFERENCES retired_company(id))"
            )
            cursor.execute("INSERT INTO retired_company (name) VALUES ('MLSPL'), ('MMIPL')")
            cursor.execute(
                "INSERT INTO django_migrations (app, name, applied) "
                "VALUES (%s, '0001_initial', NOW()), (%s, '0002_seed_companies', NOW())",
                [LABEL, LABEL],
            )

        content_type = ContentType.objects.create(app_label=LABEL, model="retiredrequest")
        Permission.objects.create(
            content_type=content_type, codename="add_retiredrequest", name="Can add retired request"
        )
        Group.objects.create(name="RETIRED-Manager")

    def leftovers(self):
        """What is still on the database, as counts."""
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM django_migrations WHERE app = %s", [LABEL])
            migrations = cursor.fetchone()[0]
        return {
            "tables": [t for t in ("retired_company", "retired_request") if table_exists(t)],
            "migrations": migrations,
            "content_types": ContentType.objects.filter(app_label=LABEL).count(),
            "permissions": Permission.objects.filter(content_type__app_label=LABEL).count(),
            "groups": Group.objects.filter(name__startswith="RETIRED-").count(),
        }

    # -- the normal case ----------------------------------------------------

    def test_nothing_left_behind_is_a_noop(self):
        """A database that never ran the app reports it has nothing to do."""
        out = mock.MagicMock()
        call_command(COMMAND, stdout=out)
        written = "".join(str(c.args[0]) for c in out.write.call_args_list)
        self.assertIn(f"{LABEL}: already cleared", written)

    def test_clears_tables_and_bookkeeping(self):
        self.seed_leftovers()
        self.assertEqual(self.leftovers()["tables"], ["retired_company", "retired_request"])

        call_command(COMMAND, stdout=mock.MagicMock())

        self.assertEqual(
            self.leftovers(),
            {"tables": [], "migrations": 0, "content_types": 0, "permissions": 0, "groups": 0},
        )

    def test_second_run_is_a_noop(self):
        """Idempotent: it runs before migrate on every container start."""
        self.seed_leftovers()
        call_command(COMMAND, stdout=mock.MagicMock())

        out = mock.MagicMock()
        call_command(COMMAND, stdout=out)
        written = "".join(str(c.args[0]) for c in out.write.call_args_list)
        self.assertIn(f"{LABEL}: already cleared", written)

    def test_dry_run_writes_nothing(self):
        self.seed_leftovers()
        before = self.leftovers()

        out = mock.MagicMock()
        call_command(COMMAND, "--dry-run", stdout=out)
        written = "".join(str(c.args[0]) for c in out.write.call_args_list)

        self.assertEqual(self.leftovers(), before)
        self.assertIn("retired_company: 2 row(s)", written)

    # -- the guards ---------------------------------------------------------

    def test_a_live_app_is_left_alone(self):
        """The app being back in INSTALLED_APPS makes its tables live data."""
        self.seed_leftovers()
        before = self.leftovers()

        installed = mock.MagicMock()
        installed.is_installed.side_effect = lambda label: label == LABEL
        out = mock.MagicMock()
        with mock.patch.object(heal, "apps", installed):
            call_command(COMMAND, stdout=out)

        written = "".join(str(c.args[0]) for c in out.write.call_args_list)
        self.assertEqual(self.leftovers(), before)
        self.assertIn("back in INSTALLED_APPS", written)

    def test_a_foreign_key_from_outside_aborts_the_drop(self):
        """CASCADE must not reach a table the entry does not list."""
        self.seed_leftovers()
        with connection.cursor() as cursor:
            cursor.execute(
                'CREATE TABLE "other_app_thing" ('
                " id bigserial PRIMARY KEY,"
                " company_id bigint REFERENCES retired_company(id))"
            )
        before = self.leftovers()

        with self.assertRaises(CommandError) as caught:
            call_command(COMMAND, stdout=mock.MagicMock())

        self.assertIn("refusing to drop", str(caught.exception))
        self.assertIn("other_app_thing", str(caught.exception))
        self.assertEqual(self.leftovers(), before)

    def test_a_group_with_members_survives(self):
        """Someone was put in the group by hand; that is not ours to undo."""
        self.seed_leftovers()
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.create(username="kailash")
        Group.objects.get(name="RETIRED-Manager").user_set.add(user)

        call_command(COMMAND, stdout=mock.MagicMock())

        after = self.leftovers()
        self.assertEqual(after["tables"], [])
        self.assertEqual(after["migrations"], 0)
        self.assertEqual(after["groups"], 1)


class DroppedAppsTableTests(TestCase):
    """The real list, whatever is in it."""

    def test_entries_are_well_formed(self):
        """A typo in a table list would otherwise surface only on production."""
        for label, spec in heal.DROPPED_APPS.items():
            self.assertTrue(spec["tables"], f"{label} lists no tables")
            self.assertEqual(len(set(spec["tables"])), len(spec["tables"]), label)
            self.assertEqual(set(spec) - {"tables", "groups"}, set(), label)

    def test_dropped_apps_are_not_installed(self):
        """The guard is a backstop; the entry should be right in the first place."""
        from django.apps import apps as registry

        for label in heal.DROPPED_APPS:
            self.assertFalse(registry.is_installed(label), f"{label} is still installed")

    def test_epcg_license_is_live_again(self):
        """Its table names and groups are the restored module's live data now."""
        from django.apps import apps as registry

        self.assertTrue(registry.is_installed("epcg_license"))
        self.assertNotIn("epcg_license", heal.DROPPED_APPS)
