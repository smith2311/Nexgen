"""
Create the "Proctorship" group — who may open the Proctorship dashboard
(proctorship/access.py). Granting access is a checkbox on this group in Django
admin; superusers always have it.

get_or_create, so re-running is harmless. The reverse is a no-op on purpose:
deleting the group on a rollback would silently strip its members of access.
"""

from django.db import migrations

GROUP = "Proctorship"


def create_group(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    Group.objects.get_or_create(name=GROUP)


class Migration(migrations.Migration):

    dependencies = [
        ("proctorship", "0001_initial"),
        # The group lives in auth, so its tables must already exist.
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        migrations.RunPython(create_group, migrations.RunPython.noop),
    ]
