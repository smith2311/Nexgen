"""
Data migration: seed 3PL Consignment with its demo dataset — now a no-op.

3PL Consignment has left MeriTrack for an app of its own (threepl_consignment).
Its demo fixture moved with it, and threepl_consignment's migration
0004_demo_seed loads it into the app's own tables, so a fresh database still
opens with the demo data.

Kept, empty, rather than deleted: databases that already ran it have it in
django_migrations, and 0025 depends on it.
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("meritrack", "0023_threepl_delivery_note_document"),
    ]

    operations = [
        migrations.RunPython(migrations.RunPython.noop, migrations.RunPython.noop),
    ]
