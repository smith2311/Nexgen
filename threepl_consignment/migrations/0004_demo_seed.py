"""
Data migration: seed 3PL Consignment with its demo dataset.

Reads from:  threepl_consignment/fixtures/threepl_demo.json.gz

The Shipments Report as uploaded (522 lines, 15 hospitals), the demo
salesperson master and account assignments, the DEMO_ delivery notes, proofs
of delivery and usage forms, and two recorded surgery uses — so the module
opens with data on a database that has none.

This used to be MeriTrack's migration 0024 (now a no-op); it moved here with
the module. The fixture still names the models as they were called inside
MeriTrack (ThreePLUpload …), mapped to this app's names below.

Skips entirely when any 3PL upload, line, salesperson or use already exists —
which includes every database whose data 0002 copied over from MeriTrack —
and on a test database (the tests start from empty tables). Links to users are
left empty; user ids differ between databases. To take the demo out again:
`python manage.py threepl_demo_data --flush` removes the salespeople,
assignments and DEMO_ documents, and the upload can be deleted from Upload
history.
"""

import base64
import gzip
import json
import os
from decimal import Decimal

from django.db import migrations
from django.utils.dateparse import parse_date, parse_datetime, parse_time

FIXTURE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fixtures", "threepl_demo.json.gz")
GUARDS = ("Upload", "ShipmentLine", "Salesperson", "Consumption")
TAG = "[threepl_consignment 0004]"


def _model_name(fixture_name):
    """ThreePLUpload (MeriTrack's name, as the fixture has it) → Upload."""
    return fixture_name[len("ThreePL"):] if fixture_name.startswith("ThreePL") else fixture_name


def _python(field, value):
    if value is None:
        return None
    kind = field.get_internal_type()
    if kind == "BinaryField":
        return base64.b64decode(value)
    if kind == "DateTimeField":
        return parse_datetime(value)
    if kind == "DateField":
        return parse_date(value)
    if kind == "TimeField":
        return parse_time(value)
    if kind == "DecimalField":
        return Decimal(value)
    return value


def load(apps, alias):
    """Load the dataset into empty 3PL tables. Returns False (and loads nothing) when any are in use."""
    if any(apps.get_model("threepl_consignment", name).objects.using(alias).exists() for name in GUARDS):
        print(f"{TAG} 3PL data already present — nothing seeded.")
        return False
    with gzip.open(FIXTURE, "rb") as fh:
        data = json.loads(fh.read().decode("utf-8"))

    ids = {}  # model → {id in the fixture: id here}
    for block in data["models"]:
        name = _model_name(block["model"])
        model = apps.get_model("threepl_consignment", name)
        manager = model.objects.using(alias)
        fields = {f.name: f for f in model._meta.concrete_fields}
        ids[name] = mapping = {}
        for row in block["rows"]:
            values, stamps = {}, {}
            for field_name, raw in row["fields"].items():
                field = fields[field_name]
                if field.is_relation:
                    values[field.attname] = None if raw is None else ids[field.related_model.__name__][raw]
                    continue
                values[field_name] = _python(field, raw)
                if getattr(field, "auto_now", False) or getattr(field, "auto_now_add", False):
                    stamps[field_name] = values[field_name]
            obj = manager.create(**values)
            if stamps:  # create() stamps these with now; keep the dataset's own times
                manager.filter(pk=obj.pk).update(**stamps)
            mapping[row["id"]] = obj.pk
        print(f"{TAG} {name}: {len(block['rows'])} rows")
    return True


def seed(apps, schema_editor):
    connection = schema_editor.connection
    if connection.settings_dict["NAME"].startswith("test_"):
        return
    load(apps, connection.alias)


class Migration(migrations.Migration):

    dependencies = [
        ("threepl_consignment", "0003_access_group"),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
