"""One spelling, everywhere: "All Field Ok".

0017 renamed "All Filed Ok" on the live records and masters. Two places kept
the old spelling:

* records classified after 0017 by five classifier constants that still said
  "Filed" (fixed in classify.py) — so the pivot showed one bucket twice;
* saved history — month-wise upload snapshots and record revisions — which
  0017 never touched, so filtering the history by remark missed those rows.

This repeats 0017's rename on the live tables (idempotent) and applies it to
the ``ReasonRemark`` held inside each snapshot and revision. Only the label
changes; no verdict, amount or other value is rewritten.

Not reversed: putting the misspelling back would reintroduce the split.
"""
from django.db import migrations
from django.db.models import F, Value
from django.db.models.functions import Replace

OLD, NEW = "All Filed Ok", "All Field Ok"


def rename(apps, schema_editor):
    for model_name, field in (("ReconRecord", "ReasonRemark"),
                              ("ReconBillingType", "final_remark"),
                              ("ReconBillingType", "pending_remark"),
                              ("ReconReasonRule", "reason_remark")):
        model = apps.get_model("reconciliation", model_name)
        model.objects.filter(**{f"{field}__contains": OLD}).update(
            **{field: Replace(F(field), Value(OLD), Value(NEW))})

    for model_name, column in (("ReconRunItem", "snapshot"),
                               ("ReconRecordRevision", "previous_values")):
        model = apps.get_model("reconciliation", model_name)
        batch = []
        # __regex, not __contains: on a key inside a JSON field, __contains is
        # JSON containment — equality for a string — and would miss
        # "All Filed Ok-EWB-NA-CN". __regex compares the key's text.
        for row in model.objects.filter(
                **{f"{column}__ReasonRemark__regex": OLD}).only("pk", column).iterator(
                    chunk_size=500):
            data = getattr(row, column)
            data["ReasonRemark"] = data["ReasonRemark"].replace(OLD, NEW)
            batch.append(row)
            if len(batch) >= 500:
                model.objects.bulk_update(batch, [column])
                batch = []
        if batch:
            model.objects.bulk_update(batch, [column])


class Migration(migrations.Migration):

    dependencies = [("reconciliation", "0030_vertical_gstin_many_per_state")]

    operations = [migrations.RunPython(rename, migrations.RunPython.noop)]
