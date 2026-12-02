"""
Data migration: bring 3PL Consignment's rows over from MeriTrack.

Until this app existed, 3PL Consignment was a MeriTrack tab and its data lived
in meritrack_threepl* tables. This copies every row into the app's own tables
— ids kept, so every foreign key, link and bookmark still points at the same
thing — and then moves each id sequence past the copied rows. MeriTrack's
migration 0025 depends on this one and drops the old tables afterwards.

Done in SQL (INSERT … SELECT), not row by row: the uploads and documents keep
their files in binary columns, and a server-side copy never pulls them
through Python.

Guards:
  * the old and new tables must have exactly the same columns — a field added
    to one side only would otherwise be dropped silently, so it fails loudly;
  * nothing is copied into tables that already hold rows, so a re-run is
    harmless.

The reverse copies back into MeriTrack's tables (recreated empty by reversing
meritrack 0025 first), so rolling the migrations back loses nothing.
"""

from django.core.management.color import no_style
from django.db import migrations

# Old MeriTrack model → model here, parents before the rows that point at them.
MODELS = [
    ("ThreePLUpload", "Upload"),
    ("ThreePLConsignee", "Consignee"),
    ("ThreePLSalesperson", "Salesperson"),
    ("ThreePLDeliveryNote", "DeliveryNote"),
    ("ThreePLAccountSalesperson", "AccountSalesperson"),
    ("ThreePLShipmentLine", "ShipmentLine"),
    ("ThreePLDocument", "Document"),
    ("ThreePLConsumption", "Consumption"),
    ("ThreePLLotExpiry", "LotExpiry"),
]
TAG = "[threepl_consignment 0002]"


def _columns(model):
    return [f.column for f in model._meta.concrete_fields]


def _copy(apps, schema_editor, forward):
    connection = schema_editor.connection
    quote = schema_editor.quote_name
    pairs = [(apps.get_model("meritrack", old), apps.get_model("threepl_consignment", new)) for old, new in MODELS]
    if not forward:
        pairs = [(new, old) for old, new in pairs]

    sources, targets = [m for m, _ in pairs], [m for _, m in pairs]
    for source, target in pairs:
        if sorted(_columns(source)) != sorted(_columns(target)):
            raise RuntimeError(
                f"{TAG} {source._meta.db_table} and {target._meta.db_table} differ in columns: "
                f"{sorted(set(_columns(source)) ^ set(_columns(target)))}"
            )
    if any(t.objects.using(connection.alias).exists() for t in targets):
        print(f"{TAG} {'new' if forward else 'old'} tables already hold rows — nothing copied.")
        return
    if not any(s.objects.using(connection.alias).exists() for s in sources):
        return

    for source, target in pairs:
        columns = ", ".join(quote(c) for c in _columns(target))
        schema_editor.execute(
            f"INSERT INTO {quote(target._meta.db_table)} ({columns}) "
            f"SELECT {columns} FROM {quote(source._meta.db_table)}"
        )
        print(f"{TAG} {source._meta.db_table} → {target._meta.db_table}: "
              f"{target.objects.using(connection.alias).count()} rows")
    # Ids were copied as they were; new rows must be numbered after them.
    for sql in connection.ops.sequence_reset_sql(no_style(), targets):
        schema_editor.execute(sql)


def copy_forward(apps, schema_editor):
    _copy(apps, schema_editor, forward=True)


def copy_back(apps, schema_editor):
    _copy(apps, schema_editor, forward=False)


class Migration(migrations.Migration):

    dependencies = [
        ("threepl_consignment", "0001_initial"),
        # The last MeriTrack migration in which the old tables exist.
        ("meritrack", "0024_threepl_demo_seed"),
    ]

    operations = [
        migrations.RunPython(copy_forward, copy_back),
    ]
