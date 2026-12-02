"""Make preexisting month baselines browsable without inventing upload history."""

import json

from django.core.serializers.json import DjangoJSONEncoder
from django.db import migrations


def backfill(apps, schema_editor):
    Record = apps.get_model("reconciliation", "ReconRecord")
    Monthly = apps.get_model("reconciliation", "ReconMonthlyRun")
    Item = apps.get_model("reconciliation", "ReconRunItem")
    from reconciliation import schema

    baselines = {
        (run.vertical_gstin, run.financial_year, run.month): run.pk
        for run in Monthly.objects.filter(upload_job__isnull=True).iterator()
    }
    pending = []
    for record in Record.objects.filter(IsDeleted=False).iterator(chunk_size=200):
        source_date = (record.GstDocumentDate or record.EINVDocumentDate
                       or record.EWBDocumentDate)
        if not source_date:
            continue
        year = source_date.year if source_date.month >= 4 else source_date.year - 1
        key = (record.EntityGstin or "", f"{year}-{(year + 1) % 100:02d}",
               source_date.month)
        monthly_id = baselines.get(key)
        if monthly_id is None:
            continue
        snapshot = json.loads(json.dumps({
            **{column: getattr(record, column) for column in schema.ALL_COLUMNS},
            "Presence": record.Presence,
            "ReasonRemark": record.ReasonRemark,
            "Segment": record.Segment,
            "Gstr1Section": record.Gstr1Section,
            "Health": record.Health,
            "MaxGap": record.MaxGap,
            "IsDeleted": record.IsDeleted,
            "SourceFile": record.SourceFile,
            "UploadedAt": record.UploadedAt,
            "ReconciledAt": record.ReconciledAt,
        }, cls=DjangoJSONEncoder))
        pending.append(Item(monthly_run_id=monthly_id, record_id=record.pk,
                            snapshot=snapshot))
        if len(pending) >= 200:
            Item.objects.bulk_create(pending, batch_size=200)
            pending.clear()
    if pending:
        Item.objects.bulk_create(pending, batch_size=200)


class Migration(migrations.Migration):
    dependencies = [("reconciliation", "0015_reconrunitem")]
    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
