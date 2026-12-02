"""
3PL Consignment has left MeriTrack for an app of its own (threepl_consignment).

threepl_consignment's migration 0002 has copied every row of these tables into
its own, ids kept; this drops MeriTrack's copies.

Whole models only, the rows that point at others first. The autodetector's
version removed the foreign keys as separate steps before deleting the models,
and that cannot run backwards: the shipment-line table came back before its
consignee column, with an index on that column. As plain DeleteModels, rolling
back to 0024 recreates each table complete — and threepl_consignment 0002's
reverse then copies the rows back into them.
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("meritrack", "0024_threepl_demo_seed"),
        # The rows are copied into the app's own tables before these are dropped.
        ("threepl_consignment", "0002_copy_from_meritrack"),
    ]

    operations = [
        migrations.DeleteModel(name="ThreePLAccountSalesperson"),
        migrations.DeleteModel(name="ThreePLDocument"),
        migrations.DeleteModel(name="ThreePLConsumption"),
        migrations.DeleteModel(name="ThreePLShipmentLine"),
        migrations.DeleteModel(name="ThreePLLotExpiry"),
        migrations.DeleteModel(name="ThreePLDeliveryNote"),
        migrations.DeleteModel(name="ThreePLSalesperson"),
        migrations.DeleteModel(name="ThreePLConsignee"),
        migrations.DeleteModel(name="ThreePLUpload"),
    ]
