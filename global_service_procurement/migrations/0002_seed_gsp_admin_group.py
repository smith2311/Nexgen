"""
Create the GSP-Admin group.

Seeded by a migration rather than a management command, for the same reason
grocery_stock/0002 and visa_management/0004 do it: a fresh environment should
come up with the module's role already in place, so granting someone access is
a checkbox in Django admin rather than a deployment step somebody has to
remember.

get_or_create, so re-running is harmless. The reverse is a no-op on purpose —
deleting the group on a rollback would silently strip every member of their
access, and rolling a migration back should not change who can see what.

There is no group for the Coll. No. User role. That role is granted by adding
a person to the GSP User Master with their e-mail address, which is the whole
point of that table; see global_service_procurement/roles.py.
"""
from django.db import migrations

from global_service_procurement.roles import ALL_GROUPS


def create_groups(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for name in ALL_GROUPS:
        Group.objects.get_or_create(name=name)


class Migration(migrations.Migration):

    dependencies = [
        ("global_service_procurement", "0001_initial"),
        # The group lives in auth, so its tables must already exist.
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        migrations.RunPython(create_groups, migrations.RunPython.noop),
    ]
