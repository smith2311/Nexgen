"""Preserve current access and index existing GST months for saved views."""

from django.conf import settings
from django.db import migrations
from django.db.models import Count, Q
from django.db.models.functions import Coalesce, ExtractMonth, ExtractYear


def seed(apps, schema_editor):
    User = apps.get_model(*settings.AUTH_USER_MODEL.split("."))
    Record = apps.get_model("reconciliation", "ReconRecord")
    Access = apps.get_model("reconciliation", "ReconUserAccess")
    Vertical = apps.get_model("reconciliation", "ReconUserVertical")
    Monthly = apps.get_model("reconciliation", "ReconMonthlyRun")

    entities = {}
    for gstin, name in Record.objects.exclude(EntityGstin="").values_list(
            "EntityGstin", "EntityName").distinct():
        entities.setdefault(gstin, name or "")

    users = User.objects.filter(
        Q(groups__name__in=("Recon-Admin", "Recon-User"))
        | Q(is_superuser=True)).distinct()
    for user in users.iterator():
        admin = user.is_superuser or user.groups.filter(name="Recon-Admin").exists()
        Access.objects.get_or_create(
            user_id=user.pk,
            defaults={"can_view": True, "can_upload": admin, "can_export": True})
        Vertical.objects.bulk_create([
            Vertical(user_id=user.pk, gstin=gstin, name=name)
            for gstin, name in entities.items()
        ], ignore_conflicts=True)

    # Historic uploads did not record a run per month. Seed one baseline row
    # per vertical/GST month, without claiming a specific upload job.
    rows = (Record.objects.filter(IsDeleted=False)
            .annotate(recon_date=Coalesce("GstDocumentDate", "EINVDocumentDate",
                                          "EWBDocumentDate"))
            .filter(recon_date__isnull=False)
            .annotate(recon_year=ExtractYear("recon_date"),
                      recon_month=ExtractMonth("recon_date"))
            .values("EntityGstin", "recon_year", "recon_month")
            .annotate(n=Count("id")))
    baseline = []
    for row in rows.iterator():
        year = row["recon_year"]
        month = row["recon_month"]
        fy = year if month >= 4 else year - 1
        baseline.append(Monthly(
            vertical_gstin=row["EntityGstin"] or "",
            financial_year=f"{fy}-{(fy + 1) % 100:02d}",
            month=month, record_count=row["n"],
        ))
        if len(baseline) >= 500:
            Monthly.objects.bulk_create(baseline)
            baseline.clear()
    if baseline:
        Monthly.objects.bulk_create(baseline)


class Migration(migrations.Migration):
    dependencies = [("reconciliation", "0013_reconimportjob_vertical_gstin_and_more")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
