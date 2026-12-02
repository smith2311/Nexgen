"""Aggregates for the Real Estate dashboard.

One call returns every figure the page draws — KPI cards, five panels and the
action list. Derived live from the two tables, so a fresh import shows on the
next request.

Amounts are never summed across currencies. A total of "EUR 12,000 + INR
900,000 = 912,000" is meaningless, so every money figure is either reported per
currency or, where a single number is needed, left to the currency panels.
"""
from datetime import date, timedelta

from django.db.models import Count, DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from .. import constants as C
from ..models import RealEstateMaster, RealEstatePayment, overdue_q

ACTION_LIST_LIMIT = 10

_MONEY = DecimalField(max_digits=20, decimal_places=2)


def _zero():
    return Value(0, output_field=_MONEY)


# ─────────────────────────────────────────────
# FILTERS
# ─────────────────────────────────────────────
def _csv(params, key):
    """Multi-select arrives as a comma-separated list or as repeated params."""
    values = params.getlist(key) if hasattr(params, 'getlist') else []
    if len(values) == 1 and ',' in values[0]:
        values = values[0].split(',')
    if not values:
        raw = params.get(key) or ''
        values = raw.split(',') if raw else []
    return [v.strip() for v in values if v and v.strip()]


def _iso_date(params, key):
    """A YYYY-MM-DD filter value, or '' when absent or not a real date.

    Passed through unchecked, "2026-13-01" reached the DateField lookup and
    raised ValidationError — a 500 on the dashboard and its export.
    """
    raw = (params.get(key) or '').strip()
    try:
        return date.fromisoformat(raw).isoformat() if raw else ''
    except ValueError:
        return ''


def parse_filters(params):
    return {
        'countries': _csv(params, 'country'),
        'property_types': _csv(params, 'property_type'),
        'currencies': _csv(params, 'currency'),
        'lease_from': _iso_date(params, 'lease_from'),
        'lease_to': _iso_date(params, 'lease_to'),
    }


def _properties(f):
    qs = RealEstateMaster.objects.all()
    if f['countries']:
        qs = qs.filter(country__in=f['countries'])
    if f['property_types']:
        qs = qs.filter(property_type__in=f['property_types'])
    if f['currencies']:
        qs = qs.filter(currency__in=f['currencies'])
    if f['lease_from']:
        qs = qs.filter(lease_end_date__gte=f['lease_from'])
    if f['lease_to']:
        qs = qs.filter(lease_end_date__lte=f['lease_to'])
    return qs


def _payments(f, property_qs):
    """Invoices scoped to the same filters.

    Country and currency are matched on the invoice's own columns, but property
    type has no meaning on an invoice — it is applied by restricting to the
    properties that survived the master filter. The lease-end date range is a
    property attribute too, so it narrows the same way; an invoice date range
    would be a different filter and is not what the dashboard asks for.
    """
    qs = RealEstatePayment.objects.all()
    if f['countries']:
        qs = qs.filter(country__in=f['countries'])
    if f['currencies']:
        qs = qs.filter(currency__in=f['currencies'])
    if f['property_types'] or f['lease_from'] or f['lease_to']:
        qs = qs.filter(vendor__in=property_qs.values('pk'))
    return qs


# ─────────────────────────────────────────────
# KPI CARDS
# ─────────────────────────────────────────────
def _kpis(props, pays):
    today = timezone.localdate()
    horizon = today + timedelta(days=365)

    prop_agg = props.aggregate(
        total=Count('pk'),
        countries=Count('country', distinct=True),
        expiring=Count('pk', filter=Q(lease_end_date__gte=today,
                                      lease_end_date__lte=horizon)),
    )
    pay_agg = pays.aggregate(
        pending=Count('pk', filter=Q(payment_status=C.STATUS_PENDING)),
        overdue=Count('pk', filter=overdue_q(today)),
    )

    return {
        'total_properties': prop_agg['total'],
        'countries': prop_agg['countries'],
        # "Within the next 365 days" — an already-expired lease is not expiring,
        # it has expired, and it is counted in the Expired bucket instead.
        'expiring_12m': prop_agg['expiring'],
        'pending_payments': pay_agg['pending'],
        # A subset of pending, not a separate population — see the queryset docs.
        'overdue_payments': pay_agg['overdue'],
    }


# ─────────────────────────────────────────────
# PANEL A — PORTFOLIO BY COUNTRY
# ─────────────────────────────────────────────
def _by_country(props):
    """One row per country and currency.

    Grouping on country alone would force a rent sum across mixed currencies for
    any country billing in more than one. Splitting by currency keeps every
    total addable; a country with one currency still renders as one row.
    """
    rows = (props.values('country', 'currency')
                 .annotate(properties=Count('pk'),
                           monthly_rent=Coalesce(Sum('monthly_rent'), _zero()))
                 .order_by('-properties', 'country'))

    out = [{'country': r['country'],
            'properties': r['properties'],
            'monthly_rent': float(r['monthly_rent'] or 0),
            'currency': r['currency'] or '—'} for r in rows]

    # The donut splits properties by country, so multi-currency countries have
    # to be recombined — counting them twice would inflate the ring.
    donut = {}
    for r in out:
        donut[r['country']] = donut.get(r['country'], 0) + r['properties']
    chart = sorted(({'name': k, 'value': v} for k, v in donut.items()),
                   key=lambda d: -d['value'])

    return {'rows': out, 'chart': chart}


# ─────────────────────────────────────────────
# PANEL B — LEASE EXPIRY PROFILE
# ─────────────────────────────────────────────
def _lease_profile(props):
    """All five buckets, always — an absent row would read as "none", not "empty"."""
    today = timezone.localdate()

    conditions = {}
    for key, _label, _view, _action, lo, hi in C.LEASE_BUCKETS:
        q = Q()
        # lo/hi are day offsets from today; convert to date bounds. A lower
        # bound on days is a lower bound on the date, and likewise for upper.
        if lo is not None:
            q &= Q(lease_end_date__gte=today + timedelta(days=lo))
        if hi is not None:
            q &= Q(lease_end_date__lte=today + timedelta(days=hi))
        conditions[key] = Count('pk', filter=q)

    agg = props.aggregate(**conditions)

    rows = []
    for key, label, view, action, _lo, _hi in C.LEASE_BUCKETS:
        rows.append({'key': key, 'label': label, 'properties': agg[key] or 0,
                     'management_view': view, 'action': action})

    return {'rows': rows,
            'chart': [{'name': r['label'], 'value': r['properties']} for r in rows],
            'total': sum(r['properties'] for r in rows)}


# ─────────────────────────────────────────────
# PANEL C — PAYMENT EXPOSURE BY CURRENCY
# ─────────────────────────────────────────────
def _exposure(pays):
    """Amount per currency, split across all four buckets.

    The specification asked for Paid and Pending only. With four statuses in
    play that would drop Overdue and Partially Paid invoices from the panel
    entirely and the columns would not add up to the invoice count, so every
    bucket gets a column and the row reconciles.
    """
    today = timezone.localdate()

    late_q = overdue_q(today)
    pending_q = Q(payment_status=C.STATUS_PENDING) & ~late_q

    rows = (pays.values('currency')
                .annotate(
                    invoices=Count('pk'),
                    paid=Coalesce(Sum('total_due', filter=Q(
                        payment_status=C.STATUS_PAID)), _zero()),
                    pending=Coalesce(Sum('total_due', filter=pending_q), _zero()),
                    overdue=Coalesce(Sum('total_due', filter=late_q), _zero()),
                    partial=Coalesce(Sum('total_due', filter=Q(
                        payment_status=C.STATUS_PARTIAL)), _zero()),
                    total=Coalesce(Sum('total_due'), _zero()))
                .order_by('-invoices'))

    return [{'currency': r['currency'] or '—',
             'invoices': r['invoices'],
             'paid': float(r['paid'] or 0),
             'pending': float(r['pending'] or 0),
             'overdue': float(r['overdue'] or 0),
             'partially_paid': float(r['partial'] or 0),
             'total': float(r['total'] or 0)} for r in rows]


# ─────────────────────────────────────────────
# PANEL D — PAYMENT STATUS
# ─────────────────────────────────────────────
def _status_split(pays):
    """Invoice counts per bucket, plus amounts per bucket per currency.

    `amount` alone would be a cross-currency sum, so it is reported as a
    breakdown the UI can render per currency. The counts and percentages are
    currency-agnostic and safe to total.
    """
    grouped = (pays.with_bucket()
                   .values('bucket', 'currency')
                   .annotate(invoices=Count('pk'),
                             amount=Coalesce(Sum('total_due'), _zero())))

    counts = {b['key']: 0 for b in C.BUCKETS}
    amounts = {b['key']: {} for b in C.BUCKETS}
    for g in grouped:
        key = g['bucket']
        if key not in counts:
            continue
        counts[key] += g['invoices']
        cur = g['currency'] or '—'
        amounts[key][cur] = amounts[key].get(cur, 0) + float(g['amount'] or 0)

    total = sum(counts.values())
    rows = []
    for b in C.BUCKETS:
        key = b['key']
        rows.append({
            'key': key,
            'status': b['label'],
            'tone': b['tone'],
            'invoices': counts[key],
            'pct': round(counts[key] * 100.0 / total, 1) if total else 0.0,
            'amounts': sorted(
                ({'currency': c, 'amount': a} for c, a in amounts[key].items()),
                key=lambda d: -d['amount']),
        })

    return {'rows': rows, 'total': total,
            'chart': [{'name': r['status'], 'value': r['invoices']} for r in rows]}


# ─────────────────────────────────────────────
# PANEL E — ALERTS & DATA QUALITY
# ─────────────────────────────────────────────
def _alerts(props, pays):
    today = timezone.localdate()

    overdue = pays.filter(overdue_q(today)).count()
    expiring_90 = props.filter(lease_end_date__gte=today,
                               lease_end_date__lte=today + timedelta(days=90)).count()
    # Null and zero both mean "no rent recorded" for the purposes of this alert.
    missing_rent = props.filter(Q(monthly_rent__isnull=True)
                                | Q(monthly_rent=0)).count()
    missing_currency = props.filter(Q(currency__isnull=True)
                                    | Q(currency='')).count()

    return [
        {'key': 'overdue', 'label': 'Overdue pending invoices', 'value': overdue,
         'icon': 'fas fa-circle-exclamation', 'tone': 'red'},
        {'key': 'expiring_90', 'label': 'Leases expiring ≤ 90 days',
         'value': expiring_90, 'icon': 'fas fa-hourglass-half', 'tone': 'amber'},
        {'key': 'missing_rent', 'label': 'Properties missing rent',
         'value': missing_rent, 'icon': 'fas fa-indian-rupee-sign', 'tone': 'amber'},
        {'key': 'missing_currency', 'label': 'Properties missing currency',
         'value': missing_currency, 'icon': 'fas fa-coins', 'tone': 'amber'},
    ]


# ─────────────────────────────────────────────
# ACTION LIST — UPCOMING LEASE EXPIRIES
# ─────────────────────────────────────────────
def _action_list(props, limit=ACTION_LIST_LIMIT):
    """Soonest expiries first, expired leases included.

    Expired ones sort to the top because their day count is negative, which is
    the right order for an action list — the overdue work comes before the
    merely urgent.
    """
    today = timezone.localdate()
    rows = []
    for p in (props.exclude(lease_end_date__isnull=True)
                   .order_by('lease_end_date')[:limit]):
        days_left = (p.lease_end_date - today).days
        label, tone = C.priority_for(days_left)
        rows.append({
            'id': p.pk,
            'country': p.country,
            'city': p.city,
            'property_type': p.property_type,
            'landlord_vendor': p.landlord_vendor,
            'lease_end_date': p.lease_end_date.isoformat(),
            'days_left': days_left,
            'monthly_rent': float(p.monthly_rent) if p.monthly_rent is not None else None,
            'currency': p.currency or '—',
            'priority': label,
            'priority_tone': tone,
        })
    return rows


# ─────────────────────────────────────────────
# FILTER OPTIONS
# ─────────────────────────────────────────────
def filter_options():
    """Only values that actually occur, so no filter can select an empty set."""
    return {
        'countries': sorted(filter(None, RealEstateMaster.objects
                                   .values_list('country', flat=True).distinct())),
        'property_types': sorted(filter(None, RealEstateMaster.objects
                                        .values_list('property_type', flat=True).distinct())),
        'currencies': sorted(set(
            list(filter(None, RealEstateMaster.objects
                        .values_list('currency', flat=True).distinct()))
            + list(filter(None, RealEstatePayment.objects
                          .values_list('currency', flat=True).distinct())))),
    }


# ─────────────────────────────────────────────
# ENTRY POINT
# ─────────────────────────────────────────────
def build(params):
    f = parse_filters(params)
    props = _properties(f)
    pays = _payments(f, props)

    return {
        'as_of': timezone.localdate().isoformat(),
        'generated_at': timezone.now().isoformat(),
        'filters': f,
        'options': filter_options(),
        'kpis': _kpis(props, pays),
        'by_country': _by_country(props),
        'lease_profile': _lease_profile(props),
        'exposure': _exposure(pays),
        'status_split': _status_split(pays),
        'alerts': _alerts(props, pays),
        'action_list': _action_list(props),
        'buckets': C.BUCKETS,
    }
