"""Meril's travel desk, and the MATS number it books a proctor under (Xavier, 19 Nov 2026).

  • Request settings gain the travel desk: once a proctor is confirmed, it gets its own email — logistics only,
    never the case details — and an update when the visit changes or is cancelled. Where the app is in use (a
    database with proctors), it starts with the two addresses Xavier gave: meriltraveldesk@merillife.com (flights)
    and hotels@theearth.in (hotels). A fresh database starts without, as the tests do.
  • Each proctor gains a MATS number. The numbers follow; until then the email reads "MATS: to be confirmed".

Nobody is emailed.
"""

from django.db import migrations, models

TRAVEL_DESK = "meriltraveldesk@merillife.com, hotels@theearth.in"


def travel_desk(apps, schema_editor):
    Proctor = apps.get_model("proctorship", "Proctor")
    RequestSettings = apps.get_model("proctorship", "RequestSettings")
    if not Proctor.objects.exists():
        return  # a fresh database
    settings_ = RequestSettings.objects.order_by("pk").first() or RequestSettings.objects.create()
    if not settings_.travel_desk:
        settings_.travel_desk = TRAVEL_DESK
        settings_.save(update_fields=["travel_desk"])


class Migration(migrations.Migration):

    dependencies = [
        ('proctorship', '0031_keep_who_was_asked'),
    ]

    operations = [
        migrations.AddField(
            model_name='proctor',
            name='mats_number',
            field=models.CharField(blank=True, help_text="Their number with Meril's travel desk", max_length=50,
                                   verbose_name='MATS number'),
        ),
        migrations.AddField(
            model_name='requestsettings',
            name='travel_desk',
            field=models.CharField(blank=True, help_text="Who books the proctor's flights and hotel, comma-separated; "
                                                         "empty sends no travel email", max_length=500),
        ),
        migrations.RunPython(travel_desk, migrations.RunPython.noop),
    ]
