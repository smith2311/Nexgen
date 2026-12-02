"""
Create the "Proctorship admins" group — the Admin role (proctorship/access.py): everything in Proctorship,
including deciding a request they sent themselves and giving people their roles. The "Proctorship" group is
now the Team role, and "Proctorship requesters" the Requester role. Superusers are always admins.

get_or_create, so re-running is harmless. The reverse is a no-op on purpose: deleting the group on a rollback
would silently strip its members of access.
"""

from django.db import migrations

ADMINS = "Proctorship admins"


def create_admins(apps, schema_editor):
    apps.get_model("auth", "Group").objects.get_or_create(name=ADMINS)


class Migration(migrations.Migration):

    dependencies = [
        ("proctorship", "0015_congresses_2026_2027"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        migrations.RunPython(create_admins, migrations.RunPython.noop),
    ]
