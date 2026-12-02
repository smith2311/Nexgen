"""
The status rules agreed with the business on 1 Oct 2026, replacing SQL Query
18's step order. One status and one owner per line, decided by the furthest
document reached; before any document, a line that cannot be completed (TBM,
WIP) or has nothing yet is with Planning (PPIC). The rules reproduce the
business's corrected statuses and owners on every line of the 30 Sep review.

Step numbers now follow the order the rules are checked in, so this migration

* rewrites the nine status rules (the texts are the business's own; tracker
  aliases already entered are carried over to the step that took their place),
* removes the old step 99 ("In Progress"),
* re-applies the rules to every line of every stored dashboard — all their
  inputs are stored on the line — so old dashboards read the same as new ones.

The values are frozen here on purpose (a migration must not import code that
later changes); services/e2e.step_for is the live copy.
"""
import datetime as dt
from decimal import Decimal

from django.db import migrations

# step, condition, status, reason, owner, tracker status aliases, tracker owner aliases
RULES = [
    (1, "Delivered date after 01-01-1900 and shipment status not Cancel / Invoice Cancel",
     "Shipment Delivered", "Valid delivered date", "NA", "", "Closed"),
    (2, "Shipment status contains 'Transit', or an AWB exists without a valid delivered date",
     "In-Transit", "AWB issued, delivery not completed", "Logistics Team", "", ""),
    (3, "Invoice raised and no AWB yet (a dispatch date is not needed)",
     "AWB Pending from Logistics", "Invoice raised, AWB not received", "Logistics Team", "", ""),
    (4, "PFI raised and no invoice — subsidiary or not",
     "PFI Issued ~ Dispatch Confirmation Pending", "PFI issued, no invoice yet", "BES/Sales Team",
     "PFI Issued ~ Pending Sales Confirmation for Dispatch", ""),
    (5, "TBM qty > 0 (no PFI or invoice yet)",
     "TBM ~ RM not available", "Part of the quantity is TBM — order cannot be completed", "PPIC Team", "", ""),
    (6, "WIP qty > 0",
     "WIP ~ Code under manufacturing", "Code under manufacturing (WIP)", "PPIC Team", "", ""),
    (7, "Allocated qty > 0, Non-Subsidiary",
     "Allocation Shared - Awaiting Confirmation for sharing PFI", "Stock allocated, non-subsidiary — PFI to be shared",
     "BES/Sales Team",
     "Allocation report shared with BES/Sales ~ Awaiting input\nAllocation Shared - Awaiting Confirmation", ""),
    (8, "Allocated qty > 0, Subsidiary",
     "Dispatch Confirmation Pending ~ Subsidiary", "Stock allocated, subsidiary — dispatch to be confirmed",
     "BES/Sales Team",
     "Allocation report shared with BES/Sales ~ Awaiting input\nDispatch Confirmation Pending", ""),
    (9, "None of the above: no PFI, invoice, dispatch, allocation, WIP or TBM",
     "TBM ~ RM not available", "No PFI, invoice or dispatch — with Planning", "PPIC Team", "", ""),
]
#: new step ← the old step whose meaning it took over (for carrying tracker aliases).
FROM_OLD_STEP = {1: 1, 2: 2, 3: 3, 4: 6, 5: 9, 6: 8, 7: 4, 8: 5, 9: 99}

PLACEHOLDER_DATE = dt.date(1900, 1, 1)
CANCELLED = {"invoice cancel", "cancel"}


def _merge(*texts):
    out = []
    for text in texts:
        for line in (text or "").splitlines():
            if line.strip() and line.strip() not in out:
                out.append(line.strip())
    return "\n".join(out)


def _gt0(v):
    return v is not None and Decimal(v) > 0


def step_of(o):
    status = (o.shipment_status or "").strip().lower()
    valid_delivered = o.delivered_date is not None and o.delivered_date > PLACEHOLDER_DATE
    if valid_delivered and status not in CANCELLED:
        return 1
    if "transit" in status or (o.awb_number and not valid_delivered):
        return 2
    if o.invoice_no and not o.awb_number:
        return 3
    if o.pfi_number:
        return 4
    if _gt0(o.tbm_qty):
        return 5
    if _gt0(o.wip_qty):
        return 6
    if _gt0(o.allocated_qty):
        return 8 if o.sub_or_non_sub == "Subsidiary" else 7
    return 9


def seed_rules(apps, overwrite):
    """Create the nine rules; with ``overwrite`` also reset existing ones and
    drop steps that no longer exist (the migration), else leave them as they
    are (the setup_e2c command)."""
    Rule = apps.get_model("export_e2c", "E2EStatusRule")
    old = {r.step: (r.baseline_status_aliases, r.baseline_owner_aliases) for r in Rule.objects.all()}
    for step, condition, status, reason, owner, status_aliases, owner_aliases in RULES:
        prev = old.get(FROM_OLD_STEP[step], ("", ""))
        values = dict(condition=condition, status=status, reason=reason, owner=owner,
                      baseline_status_aliases=_merge(status_aliases, prev[0]),
                      baseline_owner_aliases=_merge(owner_aliases, prev[1]))
        if overwrite:
            Rule.objects.update_or_create(step=step, defaults=values)
        else:
            Rule.objects.get_or_create(step=step, defaults=values)
    if overwrite:
        Rule.objects.exclude(step__in=[r[0] for r in RULES]).delete()


def reapply(apps):
    """Re-label every stored line with the agreed rules."""
    Order = apps.get_model("export_e2c", "E2EOrder")
    Run = apps.get_model("export_e2c", "E2ERun")
    texts = {step: (status, reason, owner) for step, _, status, reason, owner, _, _ in RULES}
    batch = []
    for o in Order.objects.all().iterator(chunk_size=2000):
        o.step = step_of(o)
        o.status, o.reason, o.owner = texts[o.step]
        o.final_status = "Closed" if o.step == 1 else "Open"
        batch.append(o)
        if len(batch) >= 2000:
            Order.objects.bulk_update(batch, ["step", "status", "reason", "owner", "final_status"])
            batch = []
    if batch:
        Order.objects.bulk_update(batch, ["step", "status", "reason", "owner", "final_status"])
    for run in Run.objects.all():
        lines = Order.objects.filter(run=run)
        run.open_lines = lines.filter(final_status="Open").count()
        run.delivered_lines = lines.filter(step=1).count()
        run.save(update_fields=["open_lines", "delivered_lines"])


def forwards(apps, schema_editor):
    seed_rules(apps, overwrite=True)
    reapply(apps)


class Migration(migrations.Migration):

    dependencies = [
        ("export_e2c", "0008_e2e_names"),
    ]

    operations = [
        # Not reversible in data: the old rule texts are not kept.
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
