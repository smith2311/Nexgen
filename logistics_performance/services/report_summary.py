"""Dashboard-sized summaries of the five Logistics Performance reports.

Each function here mirrors the aggregation of its full report API one-for-one —
same filters, same buckets, same rounding — and then truncates to what fits on
a dashboard card. The point is that a user can read a number here, click
through, and find the identical number at the top of the report. Anything that
had to be recomputed differently is called out in a comment where it happens.

The one number that is deliberately NOT reconciled is on-time delivery. The
dashboard meter and the TAT Report measure it against different columns; both
are correct for their own purpose and both are labelled with their basis. See
BASIS_NOTE_METER / BASIS_NOTE_TAT below, which the UI prints verbatim.
"""
from django.db.models import (
    Case, Count, ExpressionWrapper, F, IntegerField, Q, Sum, When,
)

from ..models import CourierMaster, PincodeMaster
from .common import budget_lc, division_label, division_maps, safe_pct

# How many rows each card shows. The full report is one click away, so a card
# that tried to show everything would just be a worse version of it.
CARD_ROWS = 6

# ── the two on-time definitions, stated where the UI can read them ──────────
#
# They answer different questions and can legitimately differ by several points
# on the same data:
#
#   meter — "did the parcel arrive by the date we promised?"  Compares the two
#           date columns directly. Only rows carrying BOTH dates can be judged,
#           and delivery_date is sparse in imported data, so its denominator is
#           small but its meaning is exact.
#
#   TAT   — "did transit take longer than the committed transit time?" Compares
#           two pre-computed day-count columns, which the import fills on
#           almost every row. Much larger denominator, and it is the figure the
#           business already signs off on in the TAT Report.
#
# Showing one and hiding the other would be tidier and less honest.
BASIS_NOTE_METER = ('Actual delivery date against the expected delivery date. '
                    'Only shipments carrying both dates are judged.')
BASIS_NOTE_TAT = ('TAT Report basis — actual transit days against committed '
                  'EDD days. Wider coverage, so this percentage will not match '
                  'the on-time meter exactly.')


# ─────────────────────────────────────────────
# 1 — TAT REPORT
# ─────────────────────────────────────────────
def tat(qs, group_by='Division'):
    """Hit/miss split, grouped the way report_tat_api groups it.

    Filters are copied from report_tat_api exactly, including the
    `dispatch_vs_edd_tat__gt=0` guard that drops rows with no committed TAT —
    without it, every such row scores as a hit and the percentage is inflated.
    """
    field_map = {'State': 'shipto_region', 'Zone': 'zone', 'Division': 'division'}
    db_field = field_map.get(group_by, 'division')

    scoped = (qs.filter(dispatch_vs_edd_tat__isnull=False,
                        dispatch_vs_delivery_tat__isnull=False,
                        dispatch_vs_edd_tat__gt=0)
                .exclude(**{db_field + '__isnull': True})
                .exclude(**{db_field: ''}))

    overall = scoped.aggregate(
        grand=Count('id'),
        hit=Count('id', filter=Q(dispatch_vs_delivery_tat__lte=F('dispatch_vs_edd_tat'))),
    )
    grand = overall['grand'] or 0
    hit = overall['hit'] or 0

    rows = (scoped.values(db_field)
                  .annotate(grand_total=Count('id'),
                            hit=Count('id', filter=Q(
                                dispatch_vs_delivery_tat__lte=F('dispatch_vs_edd_tat'))))
                  .order_by('-grand_total'))

    _, display_map, _ = division_maps()
    out = []
    for r in rows[:CARD_ROWS]:
        total = r['grand_total'] or 0
        h = r['hit'] or 0
        label = r[db_field] or '(blank)'
        if group_by == 'Division':
            label = division_label(label, display_map)
        out.append({
            'label': label,
            'hit': h,
            'miss': total - h,
            'total': total,
            'hit_pct': safe_pct(h, total, 1),
        })

    # Worst performer by hit-rate, but only among groups with enough volume to
    # mean anything — a lane with two shipments and one miss is not the story.
    ranked = [r for r in out if r['total'] >= 5]
    worst = min(ranked, key=lambda r: r['hit_pct']) if ranked else None

    return {
        'group_by': group_by,
        'hit': hit,
        'miss': grand - hit,
        'total': grand,
        'hit_pct': safe_pct(hit, grand, 1),
        'rows': out,
        'worst': worst,
        'basis_note': BASIS_NOTE_TAT,
    }


# ─────────────────────────────────────────────
# 2 — COST REPORT
# ─────────────────────────────────────────────
def cost(qs):
    """Actual LC% against budget LC%, per division — report_cost_api's default view."""
    rows = (qs.values('division')
              .annotate(total_sales=Sum('inv_value'),
                        lc_basic=Sum('basic_logistics_cost'),
                        lc_other=Sum('other_charges'))
              .order_by('-total_sales'))

    budget_map, display_map, _ = division_maps()

    out, sales_all, actual_all, over_count = [], 0.0, 0.0, 0
    for r in rows:
        div = r.get('division') or ''
        sales = float(r['total_sales'] or 0)
        actual = float(r['lc_basic'] or 0) + float(r['lc_other'] or 0)
        # A division with no sales value has no meaningful LC% — including it
        # would put a 0% bar next to real ones and read as excellent.
        if sales <= 0:
            continue

        budget = budget_lc(div, budget_map)
        actual_pct = safe_pct(actual, sales)
        sales_all += sales
        actual_all += actual
        if actual_pct > budget:
            over_count += 1

        out.append({
            'division': division_label(div, display_map),
            'total_sales': round(sales, 2),
            'actual_lc': round(actual, 2),
            'actual_lc_pct': actual_pct,
            'budget_lc_pct': budget,
            'diff_pct': round(budget - actual_pct, 2),
            # Positive means "under budget by this many rupees".
            'abs_amount': round(((sales * budget) / 100) - actual, 2),
        })

    overall_pct = safe_pct(actual_all, sales_all)
    overall_budget = budget_lc('', budget_map)

    return {
        'rows': out[:CARD_ROWS],
        'division_count': len(out),
        'over_budget_count': over_count,
        'total_sales': round(sales_all, 2),
        'total_lc': round(actual_all, 2),
        'overall_lc_pct': overall_pct,
        'overall_budget_pct': overall_budget,
        'overall_diff_pct': round(overall_budget - overall_pct, 2),
    }


# ─────────────────────────────────────────────
# 3 — COURIER PERFORMANCE
# ─────────────────────────────────────────────
def courier(qs):
    """Delay buckets per courier.

    report_courier_api splits by year+month+courier+mode because the report is
    a month-by-month grid. A dashboard card wants the position right now, so
    this collapses the same buckets across the whole window and keeps only the
    courier dimension. The bucket boundaries are identical, so a courier's
    on-time percentage here equals the volume-weighted average of its rows in
    the report.
    """
    scoped = (qs.filter(dispatch_vs_edd_tat__isnull=False,
                        dispatch_vs_delivery_tat__isnull=False,
                        dispatch_vs_edd_tat__gt=0,
                        courier_name__isnull=False)
                .exclude(courier_name='')
                .annotate(diff=ExpressionWrapper(
                    F('dispatch_vs_delivery_tat') - F('dispatch_vs_edd_tat'),
                    output_field=IntegerField())))

    bucket_aggs = {
        'd0': Sum(Case(When(diff__lte=0, then=1), default=0, output_field=IntegerField())),
        'd1': Sum(Case(When(diff=1, then=1), default=0, output_field=IntegerField())),
        'd2': Sum(Case(When(diff=2, then=1), default=0, output_field=IntegerField())),
        'd3': Sum(Case(When(diff=3, then=1), default=0, output_field=IntegerField())),
        'd4': Sum(Case(When(diff=4, then=1), default=0, output_field=IntegerField())),
        'd5': Sum(Case(When(diff__gte=5, then=1), default=0, output_field=IntegerField())),
    }

    rows = (scoped.values('courier_name')
                  .annotate(grand=Count('id'), **bucket_aggs)
                  .order_by('-grand'))

    out = []
    for r in rows[:CARD_ROWS]:
        grand = r['grand'] or 0
        if not grand:
            continue
        d = {k: (r[k] or 0) for k in ('d0', 'd1', 'd2', 'd3', 'd4', 'd5')}
        out.append({
            'courier': r['courier_name'],
            'grand': grand,
            'ontime_pct': safe_pct(d['d0'], grand, 1),
            **d,
        })

    totals = scoped.aggregate(grand=Count('id'), **bucket_aggs)
    grand = totals['grand'] or 0

    return {
        'rows': out,
        'courier_count': rows.count(),
        'grand': grand,
        'buckets': [
            {'label': 'On time', 'key': 'd0', 'count': totals['d0'] or 0, 'late': False},
            {'label': '1 day late', 'key': 'd1', 'count': totals['d1'] or 0, 'late': True},
            {'label': '2 days late', 'key': 'd2', 'count': totals['d2'] or 0, 'late': True},
            {'label': '3 days late', 'key': 'd3', 'count': totals['d3'] or 0, 'late': True},
            {'label': '4 days late', 'key': 'd4', 'count': totals['d4'] or 0, 'late': True},
            {'label': '5+ days late', 'key': 'd5', 'count': totals['d5'] or 0, 'late': True},
        ],
        'ontime_pct': safe_pct(totals['d0'] or 0, grand, 1),
    }


# ─────────────────────────────────────────────
# 4 — LC CONTRIBUTION
# ─────────────────────────────────────────────
def lc(qs):
    """Which couriers absorb the freight spend, and what share of weight they carry."""
    scoped = qs.filter(courier_name__isnull=False).exclude(courier_name='')

    totals = scoped.aggregate(lc_basic=Sum('basic_logistics_cost'),
                              lc_other=Sum('other_charges'),
                              weight=Sum('ch_weight'),
                              sales=Sum('inv_value'))
    total_lc = float(totals['lc_basic'] or 0) + float(totals['lc_other'] or 0)
    total_wt = float(totals['weight'] or 0)
    total_sales = float(totals['sales'] or 0)

    rows = (scoped.values('courier_name')
                  .annotate(sale_val=Sum('inv_value'),
                            lc_basic=Sum('basic_logistics_cost'),
                            lc_other=Sum('other_charges'),
                            wt=Sum('ch_weight'))
                  .order_by('-lc_basic'))

    out = []
    for r in rows[:CARD_ROWS]:
        sv = float(r['sale_val'] or 0)
        lcfv = float(r['lc_basic'] or 0) + float(r['lc_other'] or 0)
        wt = float(r['wt'] or 0)
        out.append({
            'courier': r['courier_name'],
            'sale_value': round(sv, 2),
            'lc_fv': round(lcfv, 2),
            'biz_pct': safe_pct(lcfv, total_lc),
            'lc_pct': safe_pct(lcfv, sv) if sv else 0,
            'weight': round(wt, 2),
            'weight_pct': safe_pct(wt, total_wt),
        })

    # Share of spend the top three couriers account for. A high number is a
    # concentration risk worth seeing without opening the report.
    top3 = round(sum(r['biz_pct'] for r in out[:3]), 2)

    return {
        'rows': out,
        'courier_count': rows.count(),
        'total_lc': round(total_lc, 2),
        'total_wt': round(total_wt, 2),
        'total_sales': round(total_sales, 2),
        'top3_share': top3,
    }


# ─────────────────────────────────────────────
# 5 — PINCODE SEARCH
# ─────────────────────────────────────────────
def pincode(qs):
    """Reach of the pincode network, plus how much of it this window actually used.

    Pincode Search is a lookup rather than an aggregate, so there is no summary
    table to shrink. What is useful on a dashboard is whether the master can
    answer the lookup at all: how many pincodes are priced, how many were
    shipped to, and how many were shipped to without a master row — those are
    exactly the lookups that will come back empty.
    """
    priced = PincodeMaster.objects.values('pincode').distinct().count()
    states = (PincodeMaster.objects.exclude(state_name='')
              .values('state_name').distinct().count())
    couriers = CourierMaster.objects.count()

    shipped_qs = qs.exclude(pincode__isnull=True).exclude(pincode='')
    shipped = shipped_qs.values('pincode').distinct().count()
    # SQL anti-join. Pulling both key sets into Python cost seconds on a
    # 200k-row window; this returns a single count from the database.
    unmapped = (shipped_qs
                .exclude(pincode__in=PincodeMaster.objects.values('pincode'))
                .values('pincode').distinct().count())

    return {
        'priced': priced,
        'states': states,
        'couriers': couriers,
        'shipped': shipped,
        'unmapped': unmapped,
        'mapped_pct': safe_pct(shipped - unmapped, shipped, 1),
    }


# ─────────────────────────────────────────────
# ENTRY POINT
# ─────────────────────────────────────────────
def build(qs, tat_group_by='Division'):
    """All five summaries from one already-filtered queryset."""
    return {
        'tat': tat(qs, tat_group_by),
        'cost': cost(qs),
        'courier': courier(qs),
        'lc': lc(qs),
        'pincode': pincode(qs),
    }
