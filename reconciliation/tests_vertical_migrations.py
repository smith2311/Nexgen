"""
Migrations 0017–0019 against the data production actually holds.

0017 seeded one vertical master per raw GSTIN; 0018 normalised GSTINs and then
made master names unique. Two ordinary situations broke that, leaving 0013–0017
applied, 0018 not, and the app unable to start:

* one EntityName with two GSTINs — a second state registration, an SEZ unit;
* a GSTIN stored lower-case or with surrounding whitespace.

0018 also failed on any database with a superuser or Recon-Admin ("pending
trigger events"), and rolling back past 0019 failed with a NotNullViolation.

Each test migrates reconciliation back to 0016, loads the pathological rows
with the historical models, and drives the real migration executor. The
database is returned to the latest migration afterwards so other tests are
unaffected.

Kept as a flat ``tests_*.py`` module because the repository ignores
``tests/`` and ``test_*.py``; Django's runner still discovers it.
"""
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

APP = "reconciliation"
BEFORE = (APP, "0016_backfill_month_snapshots")
AFTER_0018 = (APP, "0018_vertical_access_admin")


def _latest():
    executor = MigrationExecutor(connection)
    return executor.loader.graph.leaf_nodes(APP)[0]


class VerticalMigrationTests(TransactionTestCase):
    """0016 → 0018 → latest → 0016 → latest with pathological fixtures."""

    serialized_rollback = False

    def _migrate(self, target):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate([target])
        return executor.loader.project_state(target).apps

    def setUp(self):
        self.latest = _latest()
        apps = self._migrate(BEFORE)
        Record = apps.get_model(APP, "ReconRecord")
        Assignment = apps.get_model(APP, "ReconUserVertical")
        Job = apps.get_model(APP, "ReconImportJob")
        User = apps.get_model("auth", "User")
        Group = apps.get_model("auth", "Group")

        # A superuser and a Recon-Admin: 0018 gives each an access row, which
        # is what used to trip "pending trigger events" on the FK indexes.
        User.objects.create(username="root", email="root@x.com", is_superuser=True)
        admin = User.objects.create(username="anita", email="anita@x.com")
        admin.groups.add(Group.objects.get_or_create(name="Recon-Admin")[0])
        self.ravi = User.objects.create(username="ravi", email="ravi@x.com")
        self.ravi.groups.add(Group.objects.get_or_create(name="Recon-User")[0])

        for name, gstin, number in (
            ("MHPL_GJ", "24AAHCM1404G1ZZ", "DOC-1"),       # one name …
            ("MHPL_GJ", "24AAHCM1404G2ZY", "DOC-2"),       # … two GSTINs
            ("MHPL_Delhi", " 07aahcm1406e1zx ", "DOC-3"),  # lower case + padding
            ("MHPL_Delhi", "07AAHCM1406E1ZX", "DOC-4"),    # its normalised twin
            ("mhpl_gj", "24AAHCM1404G3ZX", "DOC-5"),       # name differs only in case
            ("MMIPL_TN", "33AAACM1234B1ZQ", "DOC-6"),
        ):
            Record.objects.create(EntityName=name, EntityGstin=gstin,
                                  DocumentNumber=number, DocumentType="Invoice")
        Assignment.objects.create(user_id=self.ravi.pk, gstin=" 07aahcm1406e1zx ",
                                  name="MHPL_Delhi")
        Assignment.objects.create(user_id=self.ravi.pk, gstin="24AAHCM1404G1ZZ",
                                  name="MHPL_GJ")
        Assignment.objects.create(user_id=self.ravi.pk, gstin="24AAHCM1404G2ZY",
                                  name="MHPL_GJ")
        Job.objects.create(kind="import", state="done", vertical_gstin="24aahcm1404g1zz")

    def tearDown(self):
        # Always hand the database back at the latest migration.
        self._migrate(self.latest)

    def test_0018_applies_and_normalises(self):
        apps = self._migrate(AFTER_0018)
        Master = apps.get_model(APP, "ReconVerticalMaster")
        Assignment = apps.get_model(APP, "ReconUserVertical")
        Job = apps.get_model(APP, "ReconImportJob")
        Access = apps.get_model(APP, "ReconUserAccess")

        names = list(Master.objects.values_list("name", flat=True))
        self.assertEqual(len(names), len({name.casefold() for name in names}),
                         "master names must be unique case-insensitively")
        self.assertEqual({name.casefold() for name in names},
                         {"mhpl_gj", "mhpl_delhi", "mmipl_tn"})
        for gstin in Master.objects.values_list("gstin", flat=True):
            self.assertEqual(gstin, gstin.strip().upper(), gstin)
            self.assertNotIn(" ", gstin)

        # Every assignment is linked to a surviving master, GSTIN normalised.
        for row in Assignment.objects.all():
            self.assertIsNotNone(row.vertical_id, row.gstin)
            self.assertEqual(row.gstin, row.gstin.strip().upper())
        self.assertEqual(Job.objects.get().vertical_gstin, "24AAHCM1404G1ZZ")
        # Superuser and Recon-Admin both received their access row.
        self.assertEqual(Access.objects.filter(all_verticals=True).count(), 2)

    def test_round_trip_to_0016_and_back(self):
        self._migrate(self.latest)
        apps = self._migrate(BEFORE)          # used to fail past 0019
        self.assertEqual(apps.get_model(APP, "ReconRecord").objects.count(), 6)
        apps = self._migrate(self.latest)

        Master = apps.get_model(APP, "ReconVerticalMaster")
        Gstin = apps.get_model(APP, "ReconVerticalGstin")
        Assignment = apps.get_model(APP, "ReconUserVertical")
        Job = apps.get_model(APP, "ReconImportJob")
        self.assertEqual(set(Master.objects.values_list("code", flat=True)),
                         {"MHPL", "MMIPL"})
        self.assertIn("07AAHCM1406E1ZX", set(Gstin.objects.values_list("gstin", flat=True)))
        # Three GSTIN-keyed assignments for one vertical became one.
        self.assertEqual(list(Assignment.objects.filter(user_id=self.ravi.pk)
                              .values_list("code", flat=True)), ["MHPL"])
        # A job stored under a lower-case GSTIN translated to its vertical's
        # name rather than carrying the GSTIN on as one.
        self.assertEqual(Job.objects.get().vertical_name, "MHPL_GJ")
