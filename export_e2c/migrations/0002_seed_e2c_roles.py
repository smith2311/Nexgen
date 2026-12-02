"""
Seed the Export E2C role groups as part of ``migrate``, so the roles exist on
every deploy (see export_e2c/access.py for what each one grants). Idempotent;
the reverse is a deliberate no-op so rolling back never strips a role that
people have already been given.
"""
from django.db import migrations

GROUPS = ["E2C-Admin", "E2C-Members"]


def seed_roles(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for name in GROUPS:
        Group.objects.get_or_create(name=name)


class Migration(migrations.Migration):

    dependencies = [
        ("export_e2c", "0001_initial"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        migrations.RunPython(seed_roles, migrations.RunPython.noop),
    ]
