"""
HOD stub accounts created at application submit used the full email address as
the username. Rename any Visa-HOD member whose username still contains "@" to
the email's local part (with a numeric suffix if that name is taken), the same
rule views._unique_username now applies. Zoho SSO links by email and social
auth rows point at the user id, so a rename doesn't break anyone's sign-in.
"""

from django.conf import settings
from django.db import migrations


def strip_domain_from_hod_usernames(apps, schema_editor):
    User = apps.get_model(*settings.AUTH_USER_MODEL.split("."))
    for user in User.objects.filter(groups__name="Visa-HOD", username__contains="@").distinct():
        base = user.username.strip().split("@")[0].lower() or f"user{user.pk}"
        username, counter = base, 1
        while User.objects.filter(username=username).exclude(pk=user.pk).exists():
            username = f"{base}{counter}"
            counter += 1
        user.username = username
        user.save(update_fields=["username"])


class Migration(migrations.Migration):

    dependencies = [
        ("visa_management", "0005_visaapplication_stage_remarks"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(strip_domain_from_hod_usernames, migrations.RunPython.noop),
    ]
