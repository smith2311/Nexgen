"""Aggregates for the Logistics Performance dashboard.

Everything is derived live from LogisticsPerformance plus the masters — no
stored snapshots — so a fresh upload shows on the next request.

The window is measured on billing_date, applied through the same
`apply_lp_filters` the five report APIs use. That is what lets the dashboard's
report cards carry their date range into the report they link to and land on
the same rows.

The payload is shaped for the client the way the grocery dashboard's is: one
call returns every number the page needs, KPIs are flat scalars, and each chart
is a plain list the renderer can hand straight to Chart.js.
"""
from datetime import date, timedelta

from django.db.models import Avg, Count, F, Max, Min, Q, Sum
from django.db.models.functions import Coalesce, TruncDay, TruncMonth, TruncWeek
from django.utils import timezone

from ..models import (
    CourierMaster, DivisionMaster, DomesticSalesCard,
    LogisticsPerformance, PincodeMaster, PlantMaster,
)
from . import perf_charts, report_summary
from .common import DELIVERED_Q, apply_lp_filters, safe_pct

# range key -> (label, day span, series grain)
RANGES = {
    '7d':  ('Last 7 days',   7,    TruncDay),
    '30d': ('Last 30 days',  30,   TruncWeek),
    '90d': ('Last 90 days',  90,   TruncWeek),
    'fy':  (None,            None, TruncMonth),   # label built from the FY itself
    'all': ('All time',      None, TruncMonth),   # span read from the data
}
DEFAULT_RANGE = '30d'

# The window is measured on this column throughout — see the module docstring
# and apply_lp_filters. dispatch_date is the semantically prettier answer but is
# populated on only a fraction of imported rows, and a dashboard that defaults
# to a near-empty column shows nothing and explains nothing.
DATE_FIELD = 'billing_date'

# The two columns a window can be measured on, and what to call them on screen.
# Offered as a choice rather than fixed because which one is populated varies by
# import: the UI shows each option's coverage so an empty range is self-explaining.
BASES = {
    'billing':  ('billing_date',  'Billing date'),
    'dispatch': ('dispatch_date', 'Dispatch date'),
}
DEFAULT_BASIS = 'billing'


def _basis_field(basis):
    return BASES.get(basis, BASES[DEFAULT_BASIS])[0]


# Legacy imports carry 1900-01-01 as a "no date" sentinel. Left in, it drags
# every all-time span back a century and makes the axis meaningless.
MIN_SANE_DATE = date(2000, 1, 1)

# dispatch_vs_delivery_tat is computed at upload and, where one of its dates is
# the 1900 sentinel, comes out absurd — the real table holds values from
# -45,987 to +39,159 days against a median of 2. Averaging those is meaningless,
# so anything outside 0..MAX_SANE_TAT is treated as a data error: excluded from
# the mean and the buckets, and counted so the UI can report it.
MAX_SANE_TAT = 180

# The Location Master's own baseline: anything over this many days in transit
# is flagged. Sent to the client so the legend, the bar colouring and the
# footnote all quote one number instead of three hard-coded fives.
HIGH_TAT_DAYS = 5

# Cost actually paid. actual_logistics_cost is basic + other and is filled by
# the upload; fall back to basic for rows loaded before that was calculated.
COST = Coalesce('actual_logistics_cost', 'basic_logistics_cost')

COURIER_LIMIT = 10
SPEND_LIMIT = 8
RECENT_LIMIT = 8


# ─────────────────────────────────────────────
# WINDOW
# ─────────────────────────────────────────────
def _fy_start(d):
    """Indian financial year starts 1 April."""
    return date(d.year if d.month >= 4 else d.year - 1, 4, 1)


def _window(key, field=DATE_FIELD):
    """(start, end, prev_start, prev_end).

    prev is the equal-length window immediately before, which is what every
    delta compares against; it is None for 'all', where there is no "before".
    """
    today = date.today()

    if key == 'all':
        first = (LogisticsPerformance.objects
                 .filter(**{field + '__gte': MIN_SANE_DATE})
                 .aggregate(v=Min(field))['v'])
        return (first or today), today, None, None

    if key == 'fy':
        start = _fy_start(today)
        prev_end = start - timedelta(days=1)
        return start, today, _fy_start(prev_end), prev_end

    span = RANGES[key][1]
    start = today - timedelta(days=span - 1)
    return start, today, start - timedelta(days=span), start - timedelta(days=1)


def _label(key, start, end):
    if key == 'fy':
        return 'FY {:02d}-{:02d} to date'.format(
            start.year % 100, (start.year + 1) % 100)
    if key == 'all':
        return 'All time ({} to {})'.format(start.isoformat(), end.isoformat())
    return RANGES[key][0]


def _scoped(start, end, field=DATE_FIELD, params=None):
    """The window as the reports themselves would select it.

    The dashboard's own dropdowns — company, mode, courier, plant — are the
    report filters, so they travel through the same apply_lp_filters the five
    report APIs use. That is what keeps a filtered dashboard and the report it
    links to selecting the same rows. The date range is ours and always
    overrides anything the caller passed under the same keys.
    """
    filters = dict(params.items()) if params else {}
    filters.update({'date_from': start.isoformat(), 'date_to': end.isoformat()})
    return apply_lp_filters(LogisticsPerformance.objects.all(),
                            filters, date_field=field)


# ─────────────────────────────────────────────
# HEADLINE NUMBERS  (shared by current + previous window)
# ─────────────────────────────────────────────
def _totals(qs):
    """One pass for every headline number.

    Separate queries here meant repeated sequential scans of a 200k-row window,
    twice over (current + previous). Filtered aggregates collapse it into a
    single statement.
    """
    agg = qs.aggregate(
        dispatched=Count('pk'),
        # DELIVERED_Q, not delivery_date alone: see the note on the constant.
        # Gating this on the date column reported 1,766 delivered out of
        # 231,540 dispatched and made the tile read as a total collapse of the
        # delivery network.
        delivered=Count('pk', filter=DELIVERED_Q),
        # Keyed on the TAT column itself, NOT on delivery_date. The import
        # fills dispatch_vs_delivery_tat on ~97% of rows but delivery_date on
        # <1%, so gating this on delivery_date would throw away almost every
        # value. The 0..MAX_SANE_TAT bound drops sentinel-derived nonsense in
        # both directions; without it a few century-long rows own the mean.
        tat=Avg('dispatch_vs_delivery_tat',
                filter=Q(dispatch_vs_delivery_tat__gte=0,
                         dispatch_vs_delivery_tat__lte=MAX_SANE_TAT)),
        spend=Sum(COST),
        sales=Sum('inv_value'),
        # Only rows carrying BOTH a cost and a chargeable weight can contribute
        # to a per-kg figure — weightless rows would deflate it.
        kg_cost=Sum(COST, filter=Q(ch_weight__gt=0)),
        kg_wt=Sum('ch_weight', filter=Q(ch_weight__gt=0) & (
            Q(actual_logistics_cost__isnull=False) |
            Q(basic_logistics_cost__isnull=False))),
    )
    per_kg = (agg['kg_cost'] / agg['kg_wt']) if agg['kg_wt'] else None
    spend = float(agg['spend'] or 0)
    sales = float(agg['sales'] or 0)

    return {
        'dispatched': agg['dispatched'],
        'delivered': agg['delivered'],
        'avg_tat': round(float(agg['tat']), 1) if agg['tat'] is not None else None,
        'cost_per_kg': round(float(per_kg), 2) if per_kg is not None else None,
        'spend': round(spend, 2),
        'sales': round(sales, 2),
        'lc_pct': safe_pct(spend, sales) if sales else None,
    }


def _pct_delta(now, before):
    """None when there is no baseline — the UI then hides the delta rather than
    printing a meaningless +100%."""
    if not before or now is None:
        return None
    return round((now - before) * 100.0 / before, 1)


# ─────────────────────────────────────────────
# ON-TIME METER
# ─────────────────────────────────────────────
def _on_time(qs):
    """The date-against-date on-time split.

    A row can only be judged on-time if it carries an expected delivery date,
    so `judged` is the meter's real denominator and `no_edd` is reported rather
    than quietly folded in. This is the narrower of the two on-time definitions
    the page shows — report_summary.BASIS_NOTE_METER explains it to the user.
    """
    judged_q = Q(delivery_date__isnull=False, expected_delivery_date__isnull=False)
    agg = qs.aggregate(
        # DELIVERED_Q, not delivery_date alone: see the note on the constant.
        # Gating this on the date column reported 1,766 delivered out of
        # 231,540 dispatched and made the tile read as a total collapse of the
        # delivery network.
        delivered=Count('pk', filter=DELIVERED_Q),
        judged=Count('pk', filter=judged_q),
        within=Count('pk', filter=judged_q & Q(
            delivery_date__lte=F('expected_delivery_date'))),
    )
    n_judged = agg['judged']
    return {
        'within': agg['within'],
        'breached': n_judged - agg['within'],
        # within + breached + no_edd == delivered, so the three stats under the
        # meter always reconcile.
        'no_edd': agg['delivered'] - n_judged,
        'delivered': agg['delivered'],
        'judged': n_judged,
        'pct': round(agg['within'] * 100.0 / n_judged, 1) if n_judged else None,
        'basis_note': report_summary.BASIS_NOTE_METER,
    }


# ─────────────────────────────────────────────
# DAYS IN TRANSIT
# ─────────────────────────────────────────────
def _tat_buckets(qs):
    # Same reasoning as _totals: the TAT column stands on its own. Requiring
    # delivery_date here emptied the chart on real imported data.
    t = qs.filter(dispatch_vs_delivery_tat__isnull=False)
    a = t.aggregate(
        b0=Count('pk', filter=Q(dispatch_vs_delivery_tat__gte=0,
                                dispatch_vs_delivery_tat__lte=2)),
        b1=Count('pk', filter=Q(dispatch_vs_delivery_tat__gte=3,
                                dispatch_vs_delivery_tat__lte=5)),
        b2=Count('pk', filter=Q(dispatch_vs_delivery_tat__gte=6,
                                dispatch_vs_delivery_tat__lte=8)),
        b3=Count('pk', filter=Q(dispatch_vs_delivery_tat__gte=9,
                                dispatch_vs_delivery_tat__lte=MAX_SANE_TAT)),
        # Impossible in both directions: delivered before dispatch, or a
        # transit time longer than MAX_SANE_TAT. Counted, never folded into a
        # bucket — a 107-year row must not sit inside "9+ days".
        bad=Count('pk', filter=(Q(dispatch_vs_delivery_tat__lt=0) |
                                Q(dispatch_vs_delivery_tat__gt=MAX_SANE_TAT))),
    )
    buckets = [
        {'label': '0–2 days', 'count': a['b0'], 'high': False},
        {'label': '3–5 days', 'count': a['b1'], 'high': False},
        {'label': '6–8 days', 'count': a['b2'], 'high': True},
        {'label': '9+ days',  'count': a['b3'], 'high': True},
    ]
    total = sum(b['count'] for b in buckets)
    # Bars are scaled against the biggest bucket, not against the total, so a
    # four-way split does not render as four barely-visible slivers.
    peak = max([b['count'] for b in buckets] or [0])
    for b in buckets:
        b['pct'] = safe_pct(b['count'], total, 1)
        b['width'] = round(b['count'] * 100.0 / peak, 1) if peak else 0
    return {'buckets': buckets, 'total': total, 'anomalies': a['bad']}


# ─────────────────────────────────────────────
# TREND SERIES
# ─────────────────────────────────────────────
def _series(qs, trunc, field=DATE_FIELD):
    rows = (qs.annotate(bucket=trunc(field))
              .values('bucket')
              .annotate(dispatched=Count('pk'),
                        # DELIVERED_Q, not delivery_date alone: see the note on the constant.
        # Gating this on the date column reported 1,766 delivered out of
        # 231,540 dispatched and made the tile read as a total collapse of the
        # delivery network.
        delivered=Count('pk', filter=DELIVERED_Q),
                        tat=Avg('dispatch_vs_delivery_tat',
                                filter=Q(dispatch_vs_delivery_tat__gte=0,
                                         dispatch_vs_delivery_tat__lte=MAX_SANE_TAT)),
                        spend=Sum(COST),
                        kg_cost=Sum(COST, filter=Q(ch_weight__gt=0)),
                        kg_wt=Sum('ch_weight', filter=Q(ch_weight__gt=0)))
              .order_by('bucket'))

    out = []
    for r in rows:
        if not r['bucket']:
            continue
        per_kg = (r['kg_cost'] / r['kg_wt']) if r['kg_wt'] else None
        out.append({
            'label': r['bucket'].strftime('%d %b %y'),
            'dispatched': r['dispatched'],
            'delivered': r['delivered'],
            'avg_tat': round(float(r['tat']), 1) if r['tat'] is not None else 0,
            'spend': round(float(r['spend'] or 0), 2),
            'cost_per_kg': round(float(per_kg), 2) if per_kg is not None else 0,
        })
    return out


def _spark(series):
    """The trend re-shaped as one array per KPI key, which is what the tile
    renderer indexes into. Same numbers as `trend`, no second query."""
    keys = ('dispatched', 'delivered', 'avg_tat', 'spend', 'cost_per_kg')
    out = {'labels': [r['label'] for r in series]}
    for k in keys:
        out[k] = [r[k] for r in series]
    return out


# ─────────────────────────────────────────────
# COURIER PERFORMANCE TABLE
# ─────────────────────────────────────────────
def _initials(name):
    """Up to two letters for the courier avatar — 'Blue Dart' -> 'BD'."""
    parts = [w for w in str(name or '').split() if w]
    if not parts:
        return '?'
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[1][0]).upper()


def _couriers(qs):
    rows = (qs.exclude(courier_name__isnull=True).exclude(courier_name='')
              .values('courier_name')
              .annotate(
                  shipments=Count('pk'),
                  judged=Count('pk', filter=Q(dispatch_vs_edd_tat__isnull=False,
                                              dispatch_vs_delivery_tat__isnull=False,
                                              dispatch_vs_edd_tat__gt=0)),
                  within=Count('pk', filter=Q(dispatch_vs_edd_tat__isnull=False,
                                              dispatch_vs_delivery_tat__isnull=False,
                                              dispatch_vs_edd_tat__gt=0,
                                              dispatch_vs_delivery_tat__lte=F('dispatch_vs_edd_tat'))),
                  tat=Avg('dispatch_vs_delivery_tat',
                          filter=Q(dispatch_vs_delivery_tat__gte=0,
                                   dispatch_vs_delivery_tat__lte=MAX_SANE_TAT)),
                  cost=Sum(COST, filter=Q(ch_weight__gt=0)),
                  wt=Sum('ch_weight', filter=Q(ch_weight__gt=0)),
                  spend=Sum(COST))
              .order_by('-shipments'))

    out = []
    for r in rows[:COURIER_LIMIT]:
        out.append({
            'name': r['courier_name'],
            'initials': _initials(r['courier_name']),
            'shipments': r['shipments'],
            # Deliberately the TAT-Report definition, because this table sits
            # under the same heading as the Courier Performance report card and
            # the two must agree.
            'on_time': safe_pct(r['within'], r['judged'], 1) if r['judged'] else None,
            'avg_tat': round(float(r['tat']), 1) if r['tat'] is not None else None,
            'cost_per_kg': (round(float(r['cost'] / r['wt']), 2)
                            if r['wt'] and r['cost'] else None),
            'spend': round(float(r['spend'] or 0), 2),
        })

    # Surfaced in the panel subtitle so a truncated list never reads as if it
    # were the complete set.
    return {'rows': out, 'shown': len(out), 'total': rows.count()}


def _spend_by_courier(qs):
    rows = (qs.exclude(courier_name__isnull=True).exclude(courier_name='')
              .values('courier_name')
              .annotate(spend=Sum(COST))
              .filter(spend__gt=0)
              .order_by('-spend')[:SPEND_LIMIT])
    return [{'name': r['courier_name'], 'value': round(float(r['spend']), 2)}
            for r in rows]


# ─────────────────────────────────────────────
# RECENT SHIPMENTS
# ─────────────────────────────────────────────
def _recent():
    out = []
    for lp in (LogisticsPerformance.objects
               .only('docket_no', 'billing_doc', 'division', 'courier_name',
                     'delivery_date', 'expected_delivery_date', 'created_at')
               .order_by('-created_at')[:RECENT_LIMIT]):
        if lp.delivery_date and lp.expected_delivery_date:
            state = ('delivered' if lp.delivery_date <= lp.expected_delivery_date
                     else 'high_tat')
        elif lp.delivery_date:
            state = 'delivered'
        elif lp.expected_delivery_date:
            state = 'in_transit'
        else:
            state = 'no_edd'
        out.append({
            'docket': lp.docket_no or lp.billing_doc or '—',
            'division': lp.division or '—',
            'courier': lp.courier_name or '—',
            'state': state,
        })
    return out


# ─────────────────────────────────────────────
# NETWORK COVERAGE  (master data — not window-filtered)
# ─────────────────────────────────────────────
def _coverage():
    return [
        # Distinct pincodes, not rows: one pincode has a row per courier+mode.
        {'label': 'Pincodes', 'icon': 'fa-map-pin', 'url_key': 'pincode_list',
         'value': PincodeMaster.objects.values('pincode').distinct().count()},
        {'label': 'States', 'icon': 'fa-map', 'url_key': 'pincode_list',
         'value': (PincodeMaster.objects.exclude(state_name='')
                   .values('state_name').distinct().count())},
        {'label': 'Couriers', 'icon': 'fa-truck', 'url_key': 'courier_master',
         'value': CourierMaster.objects.count()},
        {'label': 'Dispatch plants', 'icon': 'fa-industry', 'url_key': 'plant_master',
         'value': PlantMaster.objects.count()},
    ]


# ─────────────────────────────────────────────
# MASTER DATA HEALTH
# ─────────────────────────────────────────────
def _health(qs):
    """What the shipments in this window reference versus what the masters hold.

    The differences are computed as SQL anti-joins. An earlier version pulled
    every master key into Python sets — ~800k rows for a 200k-row window, which
    cost seconds. `exclude(field__in=<subquery>)` keeps it in the database and
    returns only the count.
    """
    shipped = qs.exclude(pincode__isnull=True).exclude(pincode='')
    pincode_gaps = (shipped
                    .exclude(pincode__in=PincodeMaster.objects.values('pincode'))
                    .values('pincode').distinct().count())

    seen = qs.exclude(courier_code__isnull=True).exclude(courier_code='')
    courier_gaps = (seen
                    .exclude(courier_code__in=CourierMaster.objects
                             .values('courier_code'))
                    .values('courier_code').distinct().count())

    div_gaps = (DomesticSalesCard.objects
                .exclude(division__in=DivisionMaster.objects.values('division'))
                .values('division').distinct().count())

    sales_pending = DomesticSalesCard.objects.filter(pending_show=True).count()

    # `base` is how many rows the master itself holds. Without it an EMPTY
    # master reports "Healthy" — vacuously true (nothing references it) but it
    # reads as reassurance, which is worse than saying nothing.
    return [
        {'name': 'Location Master', 'count': pincode_gaps, 'unit': 'gaps',
         'url_key': 'pincode_list', 'base': PincodeMaster.objects.count(),
         'ok_note': 'Every shipped pincode resolves',
         'bad_note': 'pincodes shipped to but not priced'},
        {'name': 'Courier Master', 'count': courier_gaps, 'unit': 'gaps',
         'url_key': 'courier_master', 'base': CourierMaster.objects.count(),
         'ok_note': 'Every courier code is registered',
         'bad_note': 'courier codes seen in uploads only'},
        {'name': 'Division Master', 'count': div_gaps, 'unit': 'gaps',
         'url_key': 'division_master', 'base': DivisionMaster.objects.count(),
         'ok_note': 'All card divisions are mapped',
         'bad_note': 'sales-card divisions with no master row'},
        {'name': 'Sales Type Master', 'count': sales_pending, 'unit': 'pending',
         'url_key': 'sales_list', 'base': DomesticSalesCard.objects.count(),
         'ok_note': 'Nothing awaiting review',
         'bad_note': 'cards awaiting division mapping'},
    ]


# ─────────────────────────────────────────────
# DATASET SHAPE  (why a panel is empty)
# ─────────────────────────────────────────────
def _dataset(in_window, basis=DEFAULT_BASIS):
    """Enough context for the UI to explain an empty dashboard.

    Several causes look identical on screen otherwise: nothing uploaded at all,
    rows outside the chosen window, and rows with no date on the column the
    window is measured on — which belong to no range at all. Coverage for BOTH
    bases is reported, so the picker can show each option's share and the zero
    state can point at the one that would actually return rows.
    """
    field, label = BASES.get(basis, BASES[DEFAULT_BASIS])
    agg = LogisticsPerformance.objects.aggregate(
        total=Count('pk'),
        dated=Count(field),
        has_billing=Count('billing_date'),
        has_dispatch=Count('dispatch_date'),
        first=Min(field, filter=Q(**{field + '__gte': MIN_SANE_DATE})),
        last=Max(field, filter=Q(**{field + '__gte': MIN_SANE_DATE})),
    )
    total = agg['total']
    return {
        'total': total,
        'in_window': in_window,
        'basis': basis if basis in BASES else DEFAULT_BASIS,
        'basis_label': label,
        # Rows carrying a date on the active column. Everything else is
        # invisible in every range.
        'covered': agg['dated'],
        'undated': total - agg['dated'],
        'has_billing': agg['has_billing'],
        'has_dispatch': agg['has_dispatch'],
        'coverage_pct': safe_pct(agg['dated'], total, 1),
        'span_min': agg['first'].isoformat() if agg['first'] else None,
        'span_max': agg['last'].isoformat() if agg['last'] else None,
    }


# ─────────────────────────────────────────────
# FILTER OPTIONS  (the dropdowns above the charts)
# ─────────────────────────────────────────────
def _filter_options():
    """Company / mode / courier / plant lists for the filter bar.

    Read from the same masters the report page reads, so the dashboard offers
    exactly the choices the report offers and a filter carried from one to the
    other always resolves. Courier and mode are de-duplicated case-insensitively
    for the same reason perf_charts groups on a normalised key: the raw column
    holds BLUE DART EXPRESS LTD and Blue Dart Express Ltd as separate strings,
    and a dropdown listing both makes the user pick which half of a courier
    they want to see.
    """
    lp = LogisticsPerformance.objects.all()

    divisions = sorted(set(filter(None, DivisionMaster.objects
                                  .filter(is_deleted=False, code=101)
                                  .values_list('division', flat=True))))
    if not divisions:
        divisions = sorted(filter(None, lp.values_list('division', flat=True).distinct()))

    def _distinct_ci(field, master=None):
        seen, out = set(), []
        values = list(master) if master is not None else list(
            lp.exclude(**{field + '__isnull': True}).exclude(**{field: ''})
              .values_list(field, flat=True).distinct())
        for v in sorted(filter(None, values)):
            key = str(v).strip().upper()
            if key and key not in seen:
                seen.add(key)
                out.append(v)
        return out

    return {
        'divisions': divisions,
        'modes': _distinct_ci('mode'),
        'couriers': _distinct_ci('courier_name'),
        'plants': _distinct_ci('plant_name'),
    }


# ─────────────────────────────────────────────
# EMPTY-WINDOW FALLBACK
# ─────────────────────────────────────────────
# Ranges from newest to widest. A dashboard that opens on an empty window shows
# nothing and explains nothing, and that is not a hypothetical: this table's
# most recent billing_date trails the current date by months, so every one of
# 7d / 30d / 90d selects zero rows while 'all' selects 231,540. Rather than
# default to 'all' — which would be wrong once the data is current again — the
# default widens only as far as it must, and the payload says that it did so
# the UI can tell the user which window they are actually looking at.
RANGE_LADDER = ['7d', '30d', '90d', 'fy', 'all']


def _widen_to_data(key, field, params):
    """(key, fell_back_from) — the first range at or below `key` holding rows."""
    try:
        start = RANGE_LADDER.index(key)
    except ValueError:
        return key, None
    for candidate in RANGE_LADDER[start:]:
        s, e, _, _ = _window(candidate, field)
        if _scoped(s, e, field, params).exists():
            return candidate, (key if candidate != key else None)
    # Nothing anywhere. Hand back the widest so _dataset can explain why.
    return RANGE_LADDER[-1], key


# ─────────────────────────────────────────────
# PUBLIC ENTRY POINT
# ─────────────────────────────────────────────
def _kpi(key, label, value, fmt, good_up, delta_pct=None, delta_abs=None):
    return {
        'key': key, 'label': label, 'value': value, 'format': fmt,
        'good_up': good_up, 'delta_pct': delta_pct, 'delta_abs': delta_abs,
    }


def build(range_key=DEFAULT_RANGE, basis=DEFAULT_BASIS, tat_group_by='Division',
          params=None, split_by_mode=False, auto_widen=True):
    """Every number the dashboard shows, in the shape the renderer reads.

    The keys here are the client's contract: flat `period_label` / `range` /
    `basis` at the top, KPIs as an ordered list of tiles (the renderer walks the
    list rather than naming each metric), and `spark` keyed by tile so a tile
    and its sparkline cannot drift apart.
    """
    key = range_key if range_key in RANGES else DEFAULT_RANGE
    basis = basis if basis in BASES else DEFAULT_BASIS
    field = _basis_field(basis)

    # Widen an empty default rather than render a blank page. Only when the
    # caller did not pin a range: an explicitly chosen empty window is an
    # answer, and silently replacing it would hide it.
    widened_from = None
    if auto_widen:
        key, widened_from = _widen_to_data(key, field, params)

    start, end, prev_start, prev_end = _window(key, field)
    trunc = RANGES[key][2]

    qs = _scoped(start, end, field, params)
    now = _totals(qs)

    # 'all' has no preceding window, so every delta is genuinely unknowable
    # rather than zero. _pct_delta returns None for a falsy baseline.
    if prev_start is None:
        before = {k: None for k in now}
    else:
        before = _totals(_scoped(prev_start, prev_end, field, params))

    tat_delta = None
    if now['avg_tat'] is not None and before['avg_tat'] is not None:
        tat_delta = round(now['avg_tat'] - before['avg_tat'], 1)

    on_time = _on_time(qs)
    reports = report_summary.build(qs, tat_group_by)
    health = _health(qs)
    trend = _series(qs, trunc, field)
    label = _label(key, start, end)

    return {
        'as_of': timezone.now().isoformat(),

        # Flat, because the renderer prints these straight into the header.
        'range': key,
        'basis': basis,
        'period_label': label,
        # Set when the requested window held nothing and this one was
        # substituted, so the header can say so instead of quietly lying about
        # which period the figures cover.
        'widened_from': widened_from,
        'widened_from_label': ((RANGES[widened_from][0] or 'FY to date')
                               if widened_from else None),
        'period': {
            'range': key,
            'label': label,
            'start': start.isoformat(),
            'end': end.isoformat(),
        },
        'ranges': [{'key': k, 'label': (v[0] or 'FY to date')}
                   for k, v in RANGES.items()],
        'bases': [{'key': k, 'label': v[1]} for k, v in BASES.items()],

        'max_sane_tat': MAX_SANE_TAT,
        'high_tat_days': HIGH_TAT_DAYS,

        # Ordered tiles. On deltas: a count rising is good, a transit time or a
        # cost rising is not — `good_up` is what colours the arrow, so the
        # renderer never has to know which metric it is looking at. TAT carries
        # an absolute delta because "+0.4 days" reads where "+9%" does not.
        'kpis': [
            _kpi('dispatched', 'Shipments dispatched', now['dispatched'],
                 'int', True,
                 delta_pct=_pct_delta(now['dispatched'], before['dispatched'])),
            _kpi('delivered', 'Delivered', now['delivered'],
                 'int', True,
                 delta_pct=_pct_delta(now['delivered'], before['delivered'])),
            _kpi('avg_tat', 'Average transit time', now['avg_tat'],
                 'days', False,
                 delta_abs=tat_delta),
            _kpi('spend', 'Logistics spend', now['spend'],
                 'money', False,
                 delta_pct=_pct_delta(now['spend'], before['spend'])),
        ],
        'spark': _spark(trend),

        # Secondary figures the panels and report cards read by name.
        'totals': {
            'on_time_pct': on_time['pct'],
            'tat_hit_pct': reports['tat']['hit_pct'],
            'cost_per_kg': now['cost_per_kg'],
            'cost_per_kg_delta': _pct_delta(now['cost_per_kg'],
                                            before['cost_per_kg']),
            'lc_pct': now['lc_pct'],
            'budget_lc_pct': reports['cost']['overall_budget_pct'],
            'unmapped_pincodes': reports['pincode']['unmapped'],
            'master_gaps': sum(h['count'] for h in health),
        },

        'trend': trend,
        'tat': _tat_buckets(qs),
        'on_time': on_time,
        'couriers': _couriers(qs),
        'spend_by_courier': _spend_by_courier(qs),
        'coverage': _coverage(),
        'recent': _recent(),
        'health': health,
        'reports': reports,
        'dataset': _dataset(now['dispatched'], basis),

        # The four charts the page is built around. Kept in their own module
        # because each mirrors a report, and that correspondence is easier to
        # audit when it is not buried among the window arithmetic.
        'charts': perf_charts.build(qs, split_by_mode),
        'split_by_mode': split_by_mode,
        'filters': _filter_options(),
    }
