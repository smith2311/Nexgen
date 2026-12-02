"""Force Send (Branch Transfer) — a manager's signature on an aged batch.

Branch transfer now refuses stock that is outside the shelf life its dispatch
mode allows: five years for an export line, ten for a domestic one, read off the
line's own ``mode`` column. Some of those shipments still have to go, so the
refusal has an override.

The override needed a right of its own. The obvious candidate was Batch
Correction (Branch Transfer), which already means "I am overriding what the
system chose about which stock goes out" — but that capability is seeded at
*picker* level, so reusing it would have let every picker on the floor wave
through an out-of-registration batch. An authorisation that everybody holds is
not an authorisation.

Seeded to Manager and Admin only. Pickers and Viewers are deliberately absent:
a picker who meets the block fetches someone who answers for the shipment, which
is the entire point of the block.

Reverse is a no-op, matching 0010, 0012 and 0014 — who holds what is an
administrative decision recorded in the database, and rolling a schema change
back is not a reason to discard it.
"""

from django.db import migrations

_CODENAME = "mv_force_send_transfer"
_LABEL = "Meril-V: Force Send (Branch Transfer)"

#: Listed in full rather than as a delta, so a re-run repairs a partially
#: granted install.
_GRANT_TO = ("Meril-V Manager", "Meril-V Admin")


def grant_force_send(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")
    ContentType = apps.get_model("contenttypes", "ContentType")

    content_type, _ = ContentType.objects.get_or_create(
        app_label="merilv", model="entity",
    )
    permission, _ = Permission.objects.get_or_create(
        codename=_CODENAME,
        content_type=content_type,
        defaults={"name": _LABEL},
    )
    for group_name in _GRANT_TO:
        # get_or_create, not get: an installation may not have opened Roles &
        # Access yet, so the tier groups are not guaranteed to exist.
        group, _ = Group.objects.get_or_create(name=group_name)
        group.permissions.add(permission)


def ungrant_force_send(apps, schema_editor):
    """Deliberately a no-op — see the module docstring."""


class Migration(migrations.Migration):

    dependencies = [
        ("merilv", "0021_delete_merilvpermission"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [
        migrations.RunPython(grant_force_send, ungrant_force_send),
    ]
