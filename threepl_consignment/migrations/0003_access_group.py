"""
Create the "3PL Consignment" group and enrol the module's existing users.

While 3PL Consignment was a MeriTrack tab it opened for MeriTrack managers —
the MT Manager and MT Logistics groups. As an app of its own it opens for
this one group (threepl_consignment/access.py). Everyone in those two groups
today is added to it, so the move takes nobody's access away; from here on,
granting or removing 3PL access is a checkbox on this group in Django admin,
independent of MeriTrack.

get_or_create / add, so re-running is harmless. The reverse is a no-op on
purpose: deleting the group on a rollback would silently strip its members of
their access.
"""

from django.db import migrations

GROUP = "3PL Consignment"
FORMER_GROUPS = ("MT Manager", "MT Logistics")


def create_group(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    User = apps.get_model("auth", "User")
    group, _ = Group.objects.get_or_create(name=GROUP)
    users = User.objects.filter(groups__name__in=FORMER_GROUPS).distinct()
    group.user_set.add(*users)


class Migration(migrations.Migration):

    dependencies = [
        ("threepl_consignment", "0002_copy_from_meritrack"),
        # The group lives in auth, so its tables must already exist.
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        migrations.RunPython(create_group, migrations.RunPython.noop),
    ]
