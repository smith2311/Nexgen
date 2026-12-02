"""
Seed the configurable E2E rules (from SQL Query 18), the owner teams they name
and the settings row. Idempotent and non-destructive: an existing rule or team
is never overwritten, so re-running after edits keeps the business's wording.

The values are frozen here on purpose (a data migration must not import code
that later changes). The baseline aliases are the labels the manual tracker
workbook uses (media/E2C/Data "E2E Order Track"); see ASSUMPTIONS.md A-6.
"""
from django.db import migrations

RULES = [
    # step, condition, status, reason, owner, tracker status aliases, tracker owner aliases
    (1, "Delivered date after 01-01-1900 and shipment status not Cancel / Invoice Cancel",
     "Shipment Delivered", "Valid DeliveredDate present", "NA", "", "Closed"),
    (2, "Shipment status contains 'Transit', or an AWB exists but no valid delivered date",
     "In-Transit", "AWB exists but delivery not completed", "Logistics Team", "", ""),
    (3, "Invoice and warehouse dispatch present, AWB missing",
     "AWB Pending from Logistics", "Dispatch done but AWB missing", "Logistics Team", "", ""),
    (4, "Allocated qty > 0, Non-Subsidiary, no PFI",
     "Allocation Shared - Awaiting Confirmation", "Allocation > 0, Non-Subsidiary, no PFI", "BES/Sales Team",
     "Allocation report shared with BES/Sales ~ Awaiting input", ""),
    (5, "Allocated qty > 0, Subsidiary (no PFI step), no invoice",
     "Dispatch Confirmation Pending", "Allocation > 0, Subsidiary, no Invoice", "BES/Sales Team",
     "Allocation report shared with BES/Sales ~ Awaiting input", ""),
    (6, "PFI present, Non-Subsidiary",
     "PFI Issued ~ Dispatch Confirmation Pending", "PFI generated for Non-Subsidiary", "BES/Sales Team",
     "PFI Issued ~ Pending Sales Confirmation for Dispatch", ""),
    (7, "WIP qty > 0 and PFI present",
     "Dispatch Confirmation Pending", "WIP with PFI", "BES/Sales Team", "", ""),
    (8, "WIP qty > 0",
     "WIP ~ Code under manufacturing", "Under manufacturing (WIP)", "PPIC Team", "", ""),
    (9, "Pending qty > 0, no allocation, no WIP, TBM qty > 0",
     "TBM ~ RM not available", "TBM required, no allocation/WIP", "PPIC Team", "", ""),
    (99, "None of the above",
     "In Progress", "No rule matched", "BES/Sales Team",
     "Update pending to share with BES/Sales", "Order Management"),
]

TEAMS = ["BES/Sales Team", "Logistics Team", "PPIC Team"]


def seed(apps, schema_editor):
    Rule = apps.get_model("export_e2c", "E2EStatusRule")
    for step, condition, status, reason, owner, status_aliases, owner_aliases in RULES:
        Rule.objects.get_or_create(step=step, defaults=dict(
            condition=condition, status=status, reason=reason, owner=owner,
            baseline_status_aliases=status_aliases, baseline_owner_aliases=owner_aliases,
        ))
    Team = apps.get_model("export_e2c", "OwnerTeam")
    for name in TEAMS:
        if not Team.objects.filter(name=name, is_deleted=False).exists():
            Team.objects.create(name=name)
    Config = apps.get_model("export_e2c", "E2EConfig")
    Config.objects.get_or_create(pk=1)


class Migration(migrations.Migration):

    dependencies = [
        ("export_e2c", "0004_config_baseline_alternates"),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
