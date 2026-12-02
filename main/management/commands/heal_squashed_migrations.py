"""Make a database that predates the migration squashes safe to migrate.

Both ``merilv`` and ``vendorlink`` were squashed to a single migration each,
and the replaced files were deleted. Django resolves a squash by looking up
every name in its ``replaces`` list:

* **all** of them recorded  -> the squash is marked applied. Nothing to do.
* **none** of them recorded -> a fresh database, the squash runs. Nothing to do.
* **some** of them recorded -> Django cannot decide, and with the replaced
  files gone it cannot fall back to running them either. ``migrate`` fails,
  and on a container whose start-up chain begins with ``migrate`` that means
  the app never boots.

Production is in exactly that middle state: it has merilv ``0001``-``0007``
but never received ``0009`` (the courier-code drop, numbered ``0008`` on the
development branch that wrote the squash).

Additionally, the ``manas`` and ``smith`` branches diverged their migration
numbering for merilv 0010-0013. A production database that ran ``manas``
migrations has different names at those slots than the code now expects. The
rename step below reconciles those records so ``migrate`` does not try to
replay schema changes the database already has.

It also clears out apps that were deleted from the codebase but whose tables
and bookkeeping rows are still in older databases (``DROPPED_APPS``). Those are
not a migrate hazard — Django ignores ``django_migrations`` rows for an app it
no longer has — but they are dead weight, and a trap if the app is ever restored
from a stale branch onto a database that still remembers its history.

Idempotent. Run it before ``migrate`` on every start; it exits immediately
when there is nothing to do, which is the normal case.
"""

from django.apps import apps
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.migrations.loader import MigrationLoader

#: app -> (squashed migration name, the names it replaces)
SQUASHES = {
    "merilv": (
        "0001_merilv_initial",
        [
            "0001_initial",
            "0002_couriermaster_mode_of_transit_and_more",
            "0003_alter_entity_ai21_is_material_and_more",
            "0004_dispatched_serial_ledger",
            "0005_scanlog_delivery_no",
            "0006_close_fully_shipped_sessions",
            "0007_couriermaster_courier_code",
            "0009_remove_couriermaster_courier_code",
        ],
    ),
    "vendorlink": (
        "0001_vendorlink_initial",
        [
            "0001_squashed_0009_gptdocument_gptdocumentchunk_and_more",
            "0002_capability_master",
            "0003_seed_capabilities",
            "0004_remove_capability_booleans",
            "0005_award_no_longer_asks_the_vendor",
            "0006_vendor_state_and_gptmessage_source",
            "0007_seed_role_groups",
        ],
    ),
}

#: Migrations that exist in the production DB under ``manas`` names but are
#: now at different numbers on this branch. Each tuple is (old_name, new_name).
#: The rename makes Django see them as already-applied instead of trying to
#: replay the same schema change under a new filename.
#:
#: A plain UPDATE of the name is not enough: the new numbering slots a
#: migration the database never ran *before* each renamed one (0010 before
#: 0011, 0012 before 0013). Recording 0011 without 0010 is an inconsistent
#: history and ``migrate`` refuses to start. So the old row is dropped, the
#: missing parent is applied for real (both are permission seeds), and only
#: then is the renamed migration recorded with ``--fake``.
#:
#: manas 0011_permission_overrides is now 0020_permission_overrides; 0021
#: then drops the MerilvPermission table, which smith's code does not use.
RENAMES = {
    "merilv": [
        ("0010_focus_belongs_to_the_operator", "0011_focus_belongs_to_the_operator"),
        ("0012_user_entity_access", "0013_user_entity_access"),
        # The old permission editor's table, renumbered after the smith
        # migrations so 0021 can drop it. Without the rename 0020 would try
        # to create a table the database already has.
        ("0011_permission_overrides", "0020_permission_overrides"),
    ],
}

#: Schema the replaced migrations would have produced but a partially-migrated
#: database has not reached yet. Only ``merilv.0009`` is in this position: it
#: drops a column ``0007`` added, so a database stopped at ``0007`` still has
#: it. Faking the squash without this would leave the column behind forever.
CATCH_UP_SQL = [
    ("merilv_couriermaster", "courier_code",
     "ALTER TABLE merilv_couriermaster DROP COLUMN IF EXISTS courier_code"),
]

#: Apps removed from the codebase whose tables and bookkeeping rows survive in
#: databases that ran them. ``migrate`` is unaffected — Django ignores the
#: history of an app it no longer has — so this is housekeeping, not a fix.
#:
#: Each entry is {"tables": [...], "groups": [...]}, tables listed leaf-first
#: so the order reads as the dependency unwind even though the DROP uses
#: CASCADE. Restoring one of these apps means deleting its entry here in the
#: same change. ``scripts/ci_migration_guard.py`` fails the build otherwise,
#: because the ``is_installed`` guard below would silently disable the cleanup.
#:
#: Empty for now. ``epcg_license`` was the first entry: the cancelled module's
#: 14 tables, 13 migration rows, 21 content types, 84 permissions and 6 groups
#: were cleared from production with it on 2 Nov 2026 (35b7f801, see
#: docs/EPCG_PROD_CLEANUP.md). The same day the module came back as Kailash's
#: rewrite (c37a8e33), which reuses the table names ``epcg_request``,
#: ``epcg_document`` and ``epcg_company`` and the groups ``EPCG-Purchase`` and
#: ``EPCG-Import``. Those are live data now, so the entry went.
DROPPED_APPS = {}


class Command(BaseCommand):
    help = "Reconcile django_migrations with the squashed migrations (idempotent)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Report what would change without writing anything.",
        )

    def handle(self, *args, **options):
        dry = options["dry_run"]
        healed = False

        with connection.cursor() as cursor:
            if "django_migrations" not in connection.introspection.table_names(cursor):
                self.stdout.write(
                    "  No django_migrations table — a brand new database. "
                    "Nothing to reconcile; migrate will create it."
                )
                return

            for app, (squashed, replaced) in SQUASHES.items():
                cursor.execute(
                    "SELECT name FROM django_migrations WHERE app = %s", [app]
                )
                recorded = {row[0] for row in cursor.fetchall()}

                present = [name for name in replaced if name in recorded]
                if not present and squashed not in recorded:
                    self.stdout.write(
                        f"  {app}: no history — a fresh database, migrate will run the squash."
                    )
                    continue
                if not present and squashed in recorded:
                    self.stdout.write(
                        f"  {app}: squash {squashed} ran on a fresh DB — "
                        "no replaced rows to reconcile."
                    )
                    continue
                if len(present) == len(replaced):
                    self.stdout.write(
                        f"  {app}: all {len(replaced)} replaced migrations recorded — "
                        "Django will mark the squash applied by itself."
                    )
                    continue

                missing = [name for name in replaced if name not in recorded]
                self.stdout.write(self.style.WARNING(
                    f"  {app}: PARTIAL — {len(present)}/{len(replaced)} recorded. "
                    f"Missing: {', '.join(missing)}"
                ))
                healed = True
                if dry:
                    continue

                with transaction.atomic():
                    self._catch_up_schema(cursor, app)
                    cursor.executemany(
                        "INSERT INTO django_migrations (app, name, applied) "
                        "VALUES (%s, %s, NOW())",
                        [(app, name) for name in missing],
                    )
                self.stdout.write(self.style.SUCCESS(
                    f"  {app}: healed — recorded {len(missing)} missing migration(s); "
                    f"{squashed} now reads as applied."
                ))

            renamed = []
            for app, pairs in RENAMES.items():
                cursor.execute(
                    "SELECT name FROM django_migrations WHERE app = %s", [app]
                )
                recorded = {row[0] for row in cursor.fetchall()}

                for old_name, new_name in pairs:
                    if old_name in recorded and new_name not in recorded:
                        self.stdout.write(self.style.WARNING(
                            f"  {app}: renaming {old_name} → {new_name}"
                        ))
                        renamed.append((app, old_name, new_name))
                    elif new_name in recorded:
                        self.stdout.write(
                            f"  {app}: {new_name} already recorded — no rename needed."
                        )

            if self._drop_removed_apps(cursor, dry):
                healed = True

        if renamed:
            healed = True
            if not dry:
                self._apply_renames(renamed)

        if healed and not dry:
            self.stdout.write(self.style.SUCCESS("Migration history reconciled."))
        elif not healed:
            self.stdout.write("Nothing to reconcile.")

    def _apply_renames(self, renamed):
        """Re-record each renamed migration under its new name, in order.

        One transaction for the lot: if a parent fails to apply, the old rows
        come back and the next start retries from the same place, instead of
        leaving a database whose renamed migrations are recorded under neither
        name (``migrate`` would then replay their schema changes and crash).
        """
        with transaction.atomic():
            with connection.cursor() as cursor:
                for app, old_name, _ in renamed:
                    cursor.execute(
                        "DELETE FROM django_migrations WHERE app = %s AND name = %s",
                        [app, old_name],
                    )
            for app, _, new_name in renamed:
                loader = MigrationLoader(connection)
                for parent in loader.graph.node_map[(app, new_name)].parents:
                    if parent.key not in loader.applied_migrations:
                        self.stdout.write(f"    applying {parent.key[0]}.{parent.key[1]}")
                        call_command("migrate", parent.key[0], parent.key[1],
                                     interactive=False, verbosity=0)
                self.stdout.write(f"    recording {app}.{new_name} (fake)")
                call_command("migrate", app, new_name, fake=True,
                             interactive=False, verbosity=0)

    def _catch_up_schema(self, cursor, app):
        """Apply DDL from replaced migrations this database never received."""
        for table, column, sql in CATCH_UP_SQL:
            if not table.startswith(app + "_"):
                continue
            cursor.execute(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = %s AND column_name = %s",
                [table, column],
            )
            if cursor.fetchone():
                cursor.execute(sql)
                self.stdout.write(f"    dropped stale column {table}.{column}")

    def _drop_removed_apps(self, cursor, dry):
        """Clear tables and bookkeeping for apps no longer in the codebase.

        Returns True if anything was removed, or would be under ``--dry-run``.
        """
        acted = False

        for label, spec in DROPPED_APPS.items():
            tables = spec["tables"]
            groups = spec.get("groups", [])

            # The one guard that matters. If the app is back, its tables are
            # live data and must never be dropped — whoever restored it should
            # have deleted the DROPPED_APPS entry, so say so plainly.
            if apps.is_installed(label):
                self.stdout.write(self.style.WARNING(
                    f"  {label}: back in INSTALLED_APPS — its data is left alone. "
                    f"Delete its DROPPED_APPS entry; the cleanup is disabled while "
                    f"the app is live."
                ))
                continue

            present = self._present_tables(cursor, tables)
            counts = self._leftover_counts(cursor, label, groups)

            if not present and not any(counts.values()):
                self.stdout.write(f"  {label}: already cleared — nothing left behind.")
                continue

            acted = True
            self.stdout.write(self.style.WARNING(
                f"  {label}: removed app with leftovers — "
                f"{len(present)} table(s), {counts['migrations']} migration row(s), "
                f"{counts['content_types']} content type(s), "
                f"{counts['permissions']} permission(s), "
                f"{counts['groups']} empty group(s)."
            ))

            # CASCADE must not reach outside the set. Anything pointing in from
            # a live table means the app is not as dead as this entry claims,
            # so stop rather than widen the blast radius.
            escaping = self._inbound_foreign_keys(cursor, present)
            if escaping:
                raise CommandError(
                    f"{label}: refusing to drop — {len(escaping)} foreign key(s) point "
                    f"into these tables from outside the set: "
                    + ", ".join(f"{src_t}.{name} -> {dst_t}" for src_t, dst_t, name in escaping)
                )

            for table in present:
                cursor.execute(f'SELECT COUNT(*) FROM "{table}"')
                self.stdout.write(f"    {table}: {cursor.fetchone()[0]} row(s)")

            if dry:
                continue

            # One transaction for the lot — Postgres rolls DDL back too, so a
            # failure part-way leaves the database exactly as it was.
            with transaction.atomic():
                perms_of_app = (
                    "SELECT p.id FROM auth_permission p "
                    "JOIN django_content_type ct ON ct.id = p.content_type_id "
                    "WHERE ct.app_label = %s"
                )
                ctypes_of_app = "SELECT id FROM django_content_type WHERE app_label = %s"

                # Children first: Django builds these FKs without ON DELETE
                # CASCADE and does the cascading in Python, so raw SQL has to
                # unwind them by hand.
                cursor.execute(
                    f"DELETE FROM auth_group_permissions WHERE permission_id IN ({perms_of_app})",
                    [label])
                cursor.execute(
                    f"DELETE FROM auth_user_user_permissions WHERE permission_id IN ({perms_of_app})",
                    [label])
                cursor.execute(
                    f"DELETE FROM django_admin_log WHERE content_type_id IN ({ctypes_of_app})",
                    [label])
                cursor.execute(
                    f"DELETE FROM auth_permission WHERE content_type_id IN ({ctypes_of_app})",
                    [label])
                cursor.execute("DELETE FROM django_content_type WHERE app_label = %s", [label])

                if groups:
                    cursor.execute(
                        "DELETE FROM auth_group_permissions WHERE group_id IN "
                        "(SELECT id FROM auth_group WHERE name = ANY(%s))", [list(groups)])
                    # A group someone has been added to is left standing: the
                    # membership is a human decision this command should not
                    # silently undo. Mirrors 0009_seed_epcg_roles' reverse.
                    cursor.execute(
                        "DELETE FROM auth_group WHERE name = ANY(%s) AND id NOT IN "
                        "(SELECT group_id FROM auth_user_groups)", [list(groups)])

                cursor.execute("DELETE FROM django_migrations WHERE app = %s", [label])

                if present:
                    quoted = ", ".join(f'"{t}"' for t in present)
                    cursor.execute(f"DROP TABLE IF EXISTS {quoted} CASCADE")

            self.stdout.write(self.style.SUCCESS(
                f"  {label}: cleared — dropped {len(present)} table(s) and its "
                f"migration, content-type, permission and group records."
            ))

        return acted

    def _present_tables(self, cursor, tables):
        """The subset of *tables* that actually exists, in the given order."""
        cursor.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name = ANY(%s)",
            [list(tables)],
        )
        found = {row[0] for row in cursor.fetchall()}
        return [table for table in tables if table in found]

    def _leftover_counts(self, cursor, label, groups):
        """Bookkeeping rows still recorded for a removed app."""
        cursor.execute("SELECT COUNT(*) FROM django_migrations WHERE app = %s", [label])
        migrations_ = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM django_content_type WHERE app_label = %s", [label])
        content_types = cursor.fetchone()[0]
        cursor.execute(
            "SELECT COUNT(*) FROM auth_permission p "
            "JOIN django_content_type ct ON ct.id = p.content_type_id "
            "WHERE ct.app_label = %s", [label])
        permissions = cursor.fetchone()[0]
        group_count = 0
        if groups:
            cursor.execute(
                "SELECT COUNT(*) FROM auth_group WHERE name = ANY(%s) AND id NOT IN "
                "(SELECT group_id FROM auth_user_groups)", [list(groups)])
            group_count = cursor.fetchone()[0]
        return {
            "migrations": migrations_,
            "content_types": content_types,
            "permissions": permissions,
            "groups": group_count,
        }

    def _inbound_foreign_keys(self, cursor, tables):
        """Foreign keys into *tables* from tables outside the set."""
        if not tables:
            return []
        cursor.execute(
            "SELECT c.conrelid::regclass::text, c.confrelid::regclass::text, c.conname "
            "FROM pg_constraint c WHERE c.contype = 'f' "
            "AND c.confrelid::regclass::text = ANY(%s) "
            "AND c.conrelid::regclass::text <> ALL(%s)",
            [list(tables), list(tables)],
        )
        return cursor.fetchall()
