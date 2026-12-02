"""Filters and lookups shared by the report APIs and the dashboard.

These used to live as private helpers inside views.py. The dashboard now needs
the identical logic — same date column, same division translation, same
percentage rounding — because it renders summaries of the very reports those
helpers drive. Two copies would drift, and the first symptom of drift is a
dashboard tile and the report it links to disagreeing on the same number.

views.py imports from here and keeps its old private names as aliases, so no
call site inside it had to change.
"""
from django.db.models import Q

from ..models import DivisionMaster, ModeMaster

# ─────────────────────────────────────────────────────────────────────────────
# WHAT COUNTS AS DELIVERED
# ─────────────────────────────────────────────────────────────────────────────
# Defined here, once, because the dashboard KPI, the customer report and the
# Excel exports must all answer this identically — and the obvious answer is
# wrong on this table.
#
# delivery_date is populated on 1,766 of 231,555 live rows. Reading only that
# column reports 0.8% of shipments as delivered and the remaining 99.2% as
# never dispatched, which is not what happened: dispatch_vs_delivery_tat is
# populated on 223,186 rows that carry no dispatch date at all, and its values
# are ordinary transit times (0-5 days). Those parcels went out and arrived;
# the upload measured the journey and then failed to persist the two dates it
# measured it from.
#
# Where both are present the column equals delivery_date - dispatch_date on
# 1,516 of 1,567 rows, which is what justifies treating a measured transit
# time as evidence of delivery in its own right.
#
# Rows with neither are genuinely unknown. They are counted separately rather
# than assigned a status they have not earned.
DELIVERED_Q = Q(delivery_date__isnull=False) | Q(dispatch_vs_delivery_tat__isnull=False)

IN_TRANSIT_Q = Q(dispatch_date__isnull=False,
                 delivery_date__isnull=True,
                 dispatch_vs_delivery_tat__isnull=True)

# Fallback budget LC% used when a division has no budget_lc_percent set in the
# Division master (or isn't in the master at all).
DEFAULT_BUDGET_LC = 0.86


def safe_pct(num, den, dp=2):
    """Percentage that returns 0.0 rather than raising on an empty denominator."""
    if not den:
        return 0.0
    v = round((num / den) * 100, dp)
    return 0.0 if (v != v) else v   # NaN guard


def division_maps():
    """(budget, display, reverse) dicts read from the Division master.

    budget  : code -> budget LC%
    display : code -> label shown to users
    reverse : label -> code stored in the database
    """
    budget, display, reverse = {}, {}, {}
    try:
        # Newest first, so when one division appears under several companies
        # the most recently edited budget wins.
        for name, pct in (DivisionMaster.objects
                          .filter(is_deleted=False)
                          .order_by('-updated_at')
                          .values_list('division', 'budget_lc_percent')):
            if not name:
                continue
            display[name] = name
            reverse[name] = name
            if pct is not None and name not in budget:
                budget[name] = float(pct)
    except Exception:
        pass
    return budget, display, reverse


def budget_lc(division, budget_map=None):
    if budget_map is None:
        budget_map, _, _ = division_maps()
    return budget_map.get(division, DEFAULT_BUDGET_LC)


def division_label(code, display_map=None):
    """Code stored in the database -> label shown to users."""
    if display_map is None:
        _, display_map, _ = division_maps()
    return display_map.get(code, code)


def division_code(label, reverse_map=None):
    """Label shown to users -> code stored in the database."""
    if reverse_map is None:
        _, _, reverse_map = division_maps()
    return reverse_map.get(label, label)


def apply_lp_filters(qs, params, date_field='billing_date'):
    """Apply the standard report filters to a LogisticsPerformance queryset.

    The window is measured on billing_date by default. That is deliberate and
    load-bearing: dispatch_date is populated on only a small fraction of
    imported rows, so a window measured on it would hide almost everything. The
    dashboard uses this same function, which is why its date range and the
    report's date range select the same records.

    `date_field` exists for the dashboard's basis picker alone — it lets the
    user measure the window on dispatch_date instead and see for themselves how
    much of the table carries one. Every report call site keeps the default, so
    a report and the dashboard tile that links to it still agree.
    """
    date_from  = params.get('date_from')
    date_to    = params.get('date_to')
    division   = params.get('division')
    mode       = params.get('mode')
    courier    = params.get('courier')
    plant      = params.get('plant')
    sales_type = params.get('sales_type')

    if date_from:
        qs = qs.filter(**{date_field + '__gte': date_from})
    if date_to:
        qs = qs.filter(**{date_field + '__lte': date_to})
    if division:
        # Accept either the stored code (MILSPL) or the display label (MICRO).
        qs = qs.filter(division=division_code(division))
    if mode:
        if mode == 'Other':
            # Everything not covered by the Mode master.
            master_modes = list(ModeMaster.objects.filter(is_deleted=False)
                                .values_list('mode', flat=True))
            qs = qs.exclude(mode__in=master_modes)
        else:
            qs = qs.filter(mode=mode)
    if courier:
        qs = qs.filter(courier_name=courier)
    if plant:
        qs = qs.filter(plant_name=plant)
    if sales_type:
        qs = qs.filter(doc_type=sales_type)
    return qs
