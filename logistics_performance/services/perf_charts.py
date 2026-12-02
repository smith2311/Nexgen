"""The four charts the Logistics Performance dashboard is built around.

Each answers a question the business already asks in the report pack, so every
definition here is lifted from the report that owns it rather than re-invented:

  1  Company-wise service performance  <- TAT Report's hit/miss rule
  2  Company-wise logistics cost       <- Cost Report's LC% rule
  3  Courier-wise performance          <- Courier Performance's delay buckets
  4  Courier-wise cost contribution    <- LC Contribution's share-of-spend rule

A figure on a chart and the same figure in its report must agree; wherever a
chart had to narrow or widen the report's scope, the reason is in a comment at
the place it happens.

ON GROUPING BY A DIRTY COLUMN
The uploaded table stores courier and mode as free text, and the same courier
arrives under several spellings. Grouping on the raw column splits one courier
into several bars: BLUE DART EXPRESS LTD and Blue Dart Express Ltd are 80,449
rows between them, and shown separately neither one reads as the largest
carrier it actually is. So the two chart dimensions group on a normalised key
and display a canonical label. See `_norm_key` and `_label_map`.
"""
from django.db.models import (
    Avg, Case, Count, ExpressionWrapper, F, IntegerField, Q, Sum, When,
)
from django.db.models.functions import Coalesce, Trim, Upper

from ..models import LogisticsPerformance
from .common import budget_lc, division_label, division_maps, safe_pct

# Cost actually paid. actual_logistics_cost is basic + other and is filled by
# the upload; fall back to basic for rows loaded before that was calculated.
# Same expression dashboard.py uses, so spend never differs between panels.
COST = Coalesce('actual_logistics_cost', 'basic_logistics_cost')

# dispatch_vs_delivery_tat is computed at upload and, where one of its dates is
# the legacy 1900-01-01 sentinel, comes out absurd. Averaging those is
# meaningless, so anything outside 0..MAX_SANE_TAT is excluded from the mean.
MAX_SANE_TAT = 180

# Bars past this stop being readable and start being a table. The report is one
# click away, so a chart that tried to show everything would just be a worse
# version of it. Twelve clears the five divisions outright and covers every
# courier that carries a meaningful share.
TOP_N = 12

# Known misspellings of a mode that upper-casing alone will not merge. Kept as
# an explicit, visible table rather than fuzzy-matching, because a silent
# near-match rule would eventually merge two modes that are genuinely different.
# SURAFCE is 1,098 rows of SURFACE.
MODE_ALIASES = {
    'SURAFCE': 'SURFACE',
}


def _norm_key(field):
    """Grouping key for a free-text column: trimmed and upper-cased.

    Case and padding are the whole of the difference between the duplicate
    spellings in this table, so this merges them without any judgement about
    which names "look similar" — two names merge only if they are the same
    name.
    """
    return Upper(Trim(F(field)))


def _label_map(field):
    """Normalised key -> the spelling to display.

    The most frequently used spelling wins, so the label is the one staff
    already recognise from the source system rather than a title-cased
    invention. Reads the whole table, which is 47 rows for courier_name and
    a dozen for mode — cheap enough to do per request and always current.
    """
    rows = (LogisticsPerformance.objects
            .exclude(**{field + '__isnull': True}).exclude(**{field: ''})
            .values(field)
            .annotate(n=Count('pk'))
            .order_by('-n'))
    out = {}
    for r in rows:
        raw = (r[field] or '').strip()
        key = MODE_ALIASES.get(raw.upper(), raw.upper())
        # First one seen wins because the query is ordered by frequency.
        out.setdefault(key, raw)
    return out


def _judged(qs):
    """Rows that can be scored for on-time delivery.

    Both day-counts must be present, and dispatch_vs_edd_tat must be > 0 — a
    row with no committed TAT would otherwise score as a hit against zero and
    inflate every percentage. This is report_tat_api's filter, character for
    character: 150,157 of the table's 231,555 live rows qualify.
    """
    return qs.filter(dispatch_vs_edd_tat__isnull=False,
                     dispatch_vs_delivery_tat__isnull=False,
                     dispatch_vs_edd_tat__gt=0)


def _delay_buckets():
    """The Courier Performance report's six columns, as aggregate expressions."""
    return {
        'd0': Sum(Case(When(diff__lte=0, then=1), default=0, output_field=IntegerField())),
        'd1': Sum(Case(When(diff=1,      then=1), default=0, output_field=IntegerField())),
        'd2': Sum(Case(When(diff=2,      then=1), default=0, output_field=IntegerField())),
        'd3': Sum(Case(When(diff=3,      then=1), default=0, output_field=IntegerField())),
        'd4': Sum(Case(When(diff=4,      then=1), default=0, output_field=IntegerField())),
        'd5': Sum(Case(When(diff__gte=5, then=1), default=0, output_field=IntegerField())),
    }


# ─────────────────────────────────────────────
# 1 — COMPANY-WISE SERVICE PERFORMANCE
# ─────────────────────────────────────────────
def company_performance(qs):
    """On-time vs delayed shipments per company, plus actual against committed TAT.

    Rendered as a stacked bar (on-time / delayed) with on-time % on a second
    axis, so volume and quality are readable together — a company with four
    shipments and 100% on-time should not out-rank one with four thousand.
    """
    scoped = _judged(qs).exclude(division__isnull=True).exclude(division='')

    rows = (scoped.values('division')
            .annotate(
                total=Count('pk'),
                hit=Count('pk', filter=Q(
                    dispatch_vs_delivery_tat__lte=F('dispatch_vs_edd_tat'))),
                avg_tat=Avg('dispatch_vs_delivery_tat', filter=Q(
                    dispatch_vs_delivery_tat__gte=0,
                    dispatch_vs_delivery_tat__lte=MAX_SANE_TAT)),
                avg_edd=Avg('dispatch_vs_edd_tat', filter=Q(
                    dispatch_vs_edd_tat__lte=MAX_SANE_TAT)))
            .order_by('-total'))

    _, display, _ = division_maps()
    out = []
    for r in rows[:TOP_N]:
        total = r['total'] or 0
        hit = r['hit'] or 0
        out.append({
            'label': division_label(r['division'], display),
            'on_time': hit,
            'delayed': total - hit,
            'total': total,
            'on_time_pct': safe_pct(hit, total, 1),
            'avg_tat': round(float(r['avg_tat']), 1) if r['avg_tat'] is not None else None,
            'committed_tat': round(float(r['avg_edd']), 1) if r['avg_edd'] is not None else None,
        })

    agg = scoped.aggregate(
        total=Count('pk'),
        hit=Count('pk', filter=Q(
            dispatch_vs_delivery_tat__lte=F('dispatch_vs_edd_tat'))))

    # Worst performer, but only among companies with enough volume to mean
    # anything — a lane with two shipments and one miss is not the story.
    ranked = [r for r in out if r['total'] >= 5]
    worst = min(ranked, key=lambda r: r['on_time_pct']) if ranked else None

    return {
        'rows': out,
        'shown': len(out),
        'total': rows.count(),
        'judged': agg['total'] or 0,
        'on_time_pct': safe_pct(agg['hit'] or 0, agg['total'] or 0, 1),
        'worst': worst,
    }


# ─────────────────────────────────────────────
# 2 — COMPANY-WISE LOGISTICS COST
# ─────────────────────────────────────────────
def company_cost(qs):
    """Freight spend per company, with LC% against the budget figure.

    Bars are absolute spend, the overlaid line is LC% — they answer different
    questions and the Cost Report shows both for the same reason.
    """
    scoped = qs.exclude(division__isnull=True).exclude(division='')

    rows = (scoped.values('division')
            .annotate(spend=Sum(COST),
                      sales=Sum('inv_value'),
                      shipments=Count('pk'),
                      wt=Sum('ch_weight', filter=Q(ch_weight__gt=0)))
            .filter(spend__gt=0)
            .order_by('-spend'))

    grand = scoped.aggregate(spend=Sum(COST), sales=Sum('inv_value'))
    total_spend = float(grand['spend'] or 0)
    total_sales = float(grand['sales'] or 0)

    budget_map, display, _ = division_maps()
    out = []
    for r in rows[:TOP_N]:
        spend = float(r['spend'] or 0)
        sales = float(r['sales'] or 0)
        wt = float(r['wt'] or 0)
        budget = budget_lc(r['division'], budget_map)
        # A company with no invoice value has no meaningful LC% — printing 0%
        # there reads as free freight, so it is left unknown instead.
        lc_pct = safe_pct(spend, sales) if sales > 0 else None
        out.append({
            'label': division_label(r['division'], display),
            'spend': round(spend, 2),
            'sales': round(sales, 2),
            'shipments': r['shipments'],
            'share_pct': safe_pct(spend, total_spend),
            'lc_pct': lc_pct,
            'budget_lc_pct': budget,
            'over_budget': (lc_pct is not None and lc_pct > budget),
            'cost_per_kg': round(spend / wt, 2) if wt else None,
        })

    return {
        'rows': out,
        'shown': len(out),
        'total': rows.count(),
        'total_spend': round(total_spend, 2),
        'total_sales': round(total_sales, 2),
        'overall_lc_pct': safe_pct(total_spend, total_sales),
        'overall_budget_pct': budget_lc('', budget_map),
        'over_budget_count': sum(1 for r in out if r['over_budget']),
    }


# ─────────────────────────────────────────────
# 3 — COURIER-WISE PERFORMANCE  (all modes)
# ─────────────────────────────────────────────
def courier_performance(qs, split_by_mode=False):
    """Delay-bucket split per courier — on time, +1d … +5d and beyond.

    report_courier_api splits by year+month+courier+mode because that report is
    a month-by-month grid. A dashboard wants the position right now, so this
    collapses the months and keeps the courier dimension. The bucket boundaries
    are identical, so a courier's on-time % here equals the volume-weighted
    average of its rows in the report.

    split_by_mode=True adds mode back as a second key — that is the "all mode"
    breakdown, off by default because it multiplies the bar count.
    """
    scoped = (_judged(qs)
              .exclude(courier_name__isnull=True).exclude(courier_name='')
              .annotate(diff=ExpressionWrapper(
                  F('dispatch_vs_delivery_tat') - F('dispatch_vs_edd_tat'),
                  output_field=IntegerField()),
                  ckey=_norm_key('courier_name'),
                  mkey=_norm_key('mode')))

    keys = ['ckey', 'mkey'] if split_by_mode else ['ckey']
    buckets = _delay_buckets()

    rows = (scoped.values(*keys)
            .annotate(grand=Count('pk'),
                      avg_tat=Avg('dispatch_vs_delivery_tat', filter=Q(
                          dispatch_vs_delivery_tat__gte=0,
                          dispatch_vs_delivery_tat__lte=MAX_SANE_TAT)),
                      **buckets)
            .order_by('-grand'))

    courier_labels = _label_map('courier_name')
    mode_labels = _label_map('mode')

    out = []
    for r in rows[:TOP_N]:
        grand = r['grand'] or 0
        if not grand:
            continue
        d = {k: (r[k] or 0) for k in ('d0', 'd1', 'd2', 'd3', 'd4', 'd5')}
        ckey = r['ckey'] or ''
        courier = courier_labels.get(ckey, ckey or '(blank)')
        label = courier
        mode = None
        if split_by_mode:
            mkey = MODE_ALIASES.get(r['mkey'] or '', r['mkey'] or '')
            mode = mode_labels.get(mkey, mkey or '—')
            label = '{} · {}'.format(courier, mode)
        out.append({
            'label': label,
            'courier': courier,
            'mode': mode,
            'grand': grand,
            'on_time_pct': safe_pct(d['d0'], grand, 1),
            'delay_pct': safe_pct(grand - d['d0'], grand, 1),
            'avg_tat': round(float(r['avg_tat']), 1) if r['avg_tat'] is not None else None,
            **d,
        })

    totals = scoped.aggregate(grand=Count('pk'), **buckets)
    grand = totals['grand'] or 0

    return {
        'rows': out,
        'shown': len(out),
        'total': rows.count(),
        'split_by_mode': split_by_mode,
        'grand': grand,
        'on_time_pct': safe_pct(totals['d0'] or 0, grand, 1),
        # Legend and stack order come from one list, so a colour cannot drift
        # from the series it labels.
        'buckets': [
            {'key': 'd0', 'label': 'On time',        'count': totals['d0'] or 0, 'late': False},
            {'key': 'd1', 'label': '+1 day',         'count': totals['d1'] or 0, 'late': True},
            {'key': 'd2', 'label': '+2 days',        'count': totals['d2'] or 0, 'late': True},
            {'key': 'd3', 'label': '+3 days',        'count': totals['d3'] or 0, 'late': True},
            {'key': 'd4', 'label': '+4 days',        'count': totals['d4'] or 0, 'late': True},
            {'key': 'd5', 'label': '+5 days & over', 'count': totals['d5'] or 0, 'late': True},
        ],
    }


# ─────────────────────────────────────────────
# 4 — COURIER-WISE COST CONTRIBUTION
# ─────────────────────────────────────────────
def courier_cost(qs):
    """Which couriers absorb the freight spend, and what they charge per kg.

    Doughnut of share-of-spend with a companion table, matching the LC
    Contribution report. Couriers past TOP_N are rolled into one "Others"
    slice rather than dropped, so the ring always totals 100%.
    """
    scoped = (qs.exclude(courier_name__isnull=True).exclude(courier_name='')
                .annotate(ckey=_norm_key('courier_name')))

    totals = scoped.aggregate(spend=Sum(COST),
                              wt=Sum('ch_weight', filter=Q(ch_weight__gt=0)),
                              sales=Sum('inv_value'))
    total_spend = float(totals['spend'] or 0)
    total_wt = float(totals['wt'] or 0)

    rows = (scoped.values('ckey')
            .annotate(spend=Sum(COST),
                      sales=Sum('inv_value'),
                      shipments=Count('pk'),
                      wt=Sum('ch_weight', filter=Q(ch_weight__gt=0)))
            .filter(spend__gt=0)
            .order_by('-spend'))

    labels = _label_map('courier_name')
    out = []
    for r in rows[:TOP_N]:
        spend = float(r['spend'] or 0)
        sales = float(r['sales'] or 0)
        wt = float(r['wt'] or 0)
        ckey = r['ckey'] or ''
        out.append({
            'label': labels.get(ckey, ckey or '(blank)'),
            'spend': round(spend, 2),
            'sales': round(sales, 2),
            'shipments': r['shipments'],
            'share_pct': safe_pct(spend, total_spend),
            'weight': round(wt, 2),
            'weight_pct': safe_pct(wt, total_wt),
            'lc_pct': safe_pct(spend, sales) if sales > 0 else None,
            'cost_per_kg': round(spend / wt, 2) if wt else None,
        })

    listed = sum(r['spend'] for r in out)
    others = round(total_spend - listed, 2)

    return {
        'rows': out,
        'shown': len(out),
        'total': rows.count(),
        'total_spend': round(total_spend, 2),
        'total_weight': round(total_wt, 2),
        # Only present when it is non-trivial; a 0.00 "Others" slice is noise.
        'others': others if others > 0.01 else None,
        'others_pct': safe_pct(others, total_spend) if others > 0.01 else None,
        # Share the top three absorb. A high number is a concentration risk
        # worth seeing without opening the report.
        'top3_share': round(sum(r['share_pct'] for r in out[:3]), 2),
    }


# ─────────────────────────────────────────────
# ENTRY POINT
# ─────────────────────────────────────────────
def build(qs, split_by_mode=False):
    """All four charts from one already-filtered queryset."""
    return {
        'company_performance': company_performance(qs),
        'company_cost': company_cost(qs),
        'courier_performance': courier_performance(qs, split_by_mode),
        'courier_cost': courier_cost(qs),
    }
