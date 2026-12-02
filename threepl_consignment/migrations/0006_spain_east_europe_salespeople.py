"""
Data migration: the Spain and East Europe accounts added to the salesperson CSV.

threepl_consignment/fixtures/salesperson_accounts.csv gained 198 hospitals from
two new "Healthcare provider" files:

  * Spain Accounts and Contacts 1.xlsx — 75 Spanish hospitals, owned by
    Beatriz Sanchez Celada and Carmen Sarmentera (both new to the master);
  * Hospital List EE.xlsx — 123 hospitals in Hungary, Bulgaria, Croatia,
    Serbia and Montenegro, whose owners are already in the master.

This runs 0005's load() again, so the 3PL consignees of those countries get
their country-wise owner: Meril Healthcare Spain SL, the Hungarian
distributors and hospitals, MAGDALENA ULAGANJA. An account someone assigned
on the dashboard keeps its owner.

Same work as `python manage.py threepl_load_salespeople`.
Skipped on a test database (the tests start from empty tables).
"""

import importlib

from django.db import migrations

seed = importlib.import_module("threepl_consignment.migrations.0005_real_salespeople")


class Migration(migrations.Migration):

    dependencies = [
        ("threepl_consignment", "0005_real_salespeople"),
    ]

    operations = [
        migrations.RunPython(seed.forwards, migrations.RunPython.noop),
    ]
