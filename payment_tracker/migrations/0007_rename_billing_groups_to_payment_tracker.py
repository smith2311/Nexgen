"""Create the two Payment Tracker groups and carry existing Billing-* members over.

Payment Tracker now owns its own role groups (``Payment Tracker Admin`` and
``Payment Tracker User``) rather than sharing the ``Billing-Admin`` /
``Billing-Members`` groups with ``billing_dashboard``. People already in the
Billing-* groups are COPIED (not moved) into the new groups so nobody loses
access on deploy, and the old groups stay in place because ``billing_dashboard``
still reads them. ``Billing Dashboard`` members are copied to Admin: that group
could upload here too. Admins can tidy up the duplicates afterwards from the module
Users screen.
"""
from django.db import migrations


NEW_ADMIN = "Payment Tracker Admin"
NEW_USER = "Payment Tracker User"
OLD_ADMIN = "Billing-Admin"
OLD_USER = "Billing-Members"
OLD_LEGACY = "Billing Dashboard"


def forward(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    new_admin, _ = Group.objects.get_or_create(name=NEW_ADMIN)
    new_user, _ = Group.objects.get_or_create(name=NEW_USER)
    try:
        old_admin = Group.objects.get(name=OLD_ADMIN)
    except Group.DoesNotExist:
        old_admin = None
    try:
        old_user = Group.objects.get(name=OLD_USER)
    except Group.DoesNotExist:
        old_user = None
    if old_admin is not None:
        for u in old_admin.user_set.all():
            new_admin.user_set.add(u)
    old_legacy = Group.objects.filter(name=OLD_LEGACY).first()
    if old_legacy is not None:
        for u in old_legacy.user_set.all():
            new_admin.user_set.add(u)
    if old_user is not None:
        for u in old_user.user_set.all():
            new_user.user_set.add(u)


def backward(apps, schema_editor):
    """Reverse by removing the new groups. Membership on Billing-* is left as-is."""
    Group = apps.get_model("auth", "Group")
    Group.objects.filter(name__in=(NEW_ADMIN, NEW_USER)).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("payment_tracker", "0006_countrycurrency_continent"),
    ]

    operations = [
        migrations.RunPython(forward, backward),
    ]
