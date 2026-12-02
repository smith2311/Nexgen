"""Real Estate Management — pages and JSON APIs.

The API shape follows the logistics masters exactly:

    api/<entity>/list|create|update/<id>|delete/<id>|upload|preview|confirm/

Pages render a shell; every table and chart is filled by fetch from these
endpoints. Permission is enforced per endpoint by roles.require — the UI hides
what a role cannot do, but the server is what decides.
"""
import json
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.db.models import Count, Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from ui.decorators import uses_components

from . import constants as C
from . import portfolio_columns as PC
from . import roles
from .models import (
    RealEstateAttachment, RealEstateAuditLog, RealEstateMaster,
    RealEstatePayment,
)
from .services import audit, dashboard as dashboard_service, excel, importer
from .services import portfolio, portfolio_local, portfolio_source

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

PAGE_SIZES = [25, 50, 100]
DEFAULT_PAGE_SIZE = 25

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


# ─────────────────────────────────────────────
# SHARED HELPERS
# ─────────────────────────────────────────────
def _json_body(request):
    try:
        return json.loads(request.body.decode('utf-8') or '{}'), None
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, 'Invalid JSON in the request body.'


def _fail(message, status=400, **extra):
    payload = {'success': False, 'message': message}
    payload.update(extra)
    return JsonResponse(payload, status=status)


def _dec(value, field):
    """(Decimal|None, error). Blank is absent, not zero."""
    if value in (None, '', 'null'):
        return None, None
    try:
        return Decimal(str(value).replace(',', '')), None
    except (InvalidOperation, ValueError):
        return None, '{} must be a number.'.format(field)


def _date(value, field):
    if value in (None, '', 'null'):
        return None, None
    if isinstance(value, date):
        return value, None
    text = str(value).strip()
    for fmt in ('%Y-%m-%d', '%d-%b-%Y', '%d/%m/%Y'):
        try:
            return datetime.strptime(text, fmt).date(), None
        except ValueError:
            continue
    return None, '{} is not a valid date.'.format(field)


def _paginate(qs, request):
    try:
        page = max(1, int(request.GET.get('page', 1)))
    except (TypeError, ValueError):
        page = 1
    try:
        size = int(request.GET.get('page_size', DEFAULT_PAGE_SIZE))
    except (TypeError, ValueError):
        size = DEFAULT_PAGE_SIZE
    if size not in PAGE_SIZES:
        size = DEFAULT_PAGE_SIZE

    count = qs.count()
    start = (page - 1) * size
    return qs[start:start + size], {
        'page': page, 'page_size': size, 'count': count,
        'pages': max(1, -(-count // size)),
    }


def _sort(qs, request, allowed, default):
    """Order by the requested column, or by ``default`` exactly as written.

    The default used to have its sign stripped and ``dir`` (default 'asc')
    applied, so the Payment Tracker's '-invoice_date' opened oldest-first. And
    'pk' breaks ties: country, currency and status repeat across many rows, and
    without a unique last key Postgres may order equal rows differently on each
    page's query — rows then show on two pages, or on none.
    """
    field = (request.GET.get('sort') or '').lstrip('-')
    if field in allowed:
        order = ('-' if request.GET.get('dir') == 'desc' else '') + field
    else:
        order = default
    return qs.order_by(order, 'pk')


def _multi(request, key):
    raw = request.GET.get(key, '')
    return [v.strip() for v in raw.split(',') if v.strip()]


def _fmt_date(value):
    """DD-MMM-YYYY, the module's display format everywhere."""
    return value.strftime('%d-%b-%Y') if value else ''


# ─────────────────────────────────────────────
# PAGES
# ─────────────────────────────────────────────
def _page_context(request, active):
    return {
        're_role': roles.role_for(request.user),
        're_can': roles.capabilities_for(request.user),
        'active_section': active,
        'constants': {
            'countries': C.COUNTRIES,
            'currencies': C.CURRENCIES,
            'property_types': C.PROPERTY_TYPES,
            'units': C.UNITS,
            'payment_methods': C.PAYMENT_METHODS,
            'payment_statuses': C.PAYMENT_STATUSES,
            'buckets': C.BUCKETS,
            'page_sizes': PAGE_SIZES,
        },
    }


@roles.require('view')
@uses_components("data_table", "master_page")
def home(request):
    return render(request, 'real_estate/home.html', _page_context(request, 'home'))


@roles.require('view')
# "modal": the per-chart settings card on the portfolio half is the shared
# lmodal- component, and without it declared the card never becomes visible.
@uses_components("data_table", "modal", "master_page")
def dashboard_page(request):
    context = _page_context(request, 'dashboard')
    context['portfolio'] = {
        'filters': PC.PORTFOLIO_FILTERS,
        'dimensions': PC.PORTFOLIO_DIMENSIONS,
        'chart_types': PC.CHART_TYPES,
        'metrics': PC.PORTFOLIO_METRICS,
        'orders': PC.PORTFOLIO_ORDERS,
        'limits': PC.PANEL_LIMITS,
        'default_panels': PC.PORTFOLIO_DEFAULT_PANELS,
        'cards': PC.PORTFOLIO_CARDS,
    }
    return render(request, 'real_estate/dashboard.html', context)


@roles.require('view')
@uses_components("data_table", "adv_filter", "modal", "master_page")
def master_page(request):
    context = _page_context(request, 'master')
    context['live_columns'] = PC.LIVE_COLUMNS
    return render(request, 'real_estate/master_page.html', context)


@roles.require('view')
@uses_components("data_table", "adv_filter", "modal", "master_page")
def payments_page(request):
    return render(request, 'real_estate/payment_tracker.html',
                  _page_context(request, 'payments'))


# ─────────────────────────────────────────────
# DASHBOARD API
# ─────────────────────────────────────────────
@roles.require('view')
def dashboard_api(request):
    return JsonResponse(dashboard_service.build(request.GET))


# ─────────────────────────────────────────────
# PORTFOLIO API — the RealEstateHandler.ashx register
# ─────────────────────────────────────────────
# The cards / panel / filters trio gsp_dashboard.js expects, in the same
# shapes as the Global Service Procurement endpoints.

# ``source`` on a portfolio request: the dashboard's All / Live / Uploaded
# switch. Anything else is All.
SOURCE_LIVE, SOURCE_UPLOADED = 'live', 'uploaded'


def _portfolio_rows(request, source=None):
    """The rows ``source`` asks for (default: the request's ``source``) —
    the register, the uploaded Real Estate Master rows, or both — or a
    JsonResponse saying why the register could not be read.

    Uploaded alone still works with the register down: its rent is then
    converted at the last rates the register gave."""
    if source is None:
        source = (request.GET.get('source') or '').strip().lower()
    try:
        fresh = request.GET.get('fresh') == '1'
        # Rows first: a fresh fetch_rows is what clears the "service down"
        # flag, and lookups read before it failed fast against the stale flag
        # and cached the fallback names for another minute.
        live = portfolio_source.fetch_rows(fresh=fresh)
        if fresh:
            portfolio_source.fetch_lookups(fresh=True)
        rates = portfolio_local.inr_rates(live)
    except portfolio_source.PortfolioSourceError as exc:
        if source != SOURCE_UPLOADED:
            return None, JsonResponse({'success': False, 'detail': str(exc)},
                                      status=502)
        live, rates = [], portfolio_local.last_rates()
    if source == SOURCE_LIVE:
        return live, None
    uploaded = portfolio_local.rows(portfolio_source.fetch_lookups(), rates)
    return (uploaded if source == SOURCE_UPLOADED else live + uploaded), None


@roles.require('view')
def portfolio_cards_api(request):
    rows, error = _portfolio_rows(request)
    if error:
        return error
    rows = portfolio.apply_filters(rows, request.GET, PC.PORTFOLIO_FILTERS)
    return JsonResponse({'success': True, 'cards': portfolio.cards(rows),
                         'as_of': timezone.localdate().isoformat()})


@roles.require('view')
def portfolio_panel_api(request):
    """One chart. ``dimension`` is resolved against PORTFOLIO_DIMENSIONS and
    ``limit`` against PANEL_LIMITS, never trusted off the query string."""
    specs = {d['name']: d for d in PC.PORTFOLIO_DIMENSIONS}
    name = (request.GET.get('dimension') or '').strip()
    dimension = specs.get(name)
    if dimension is None:
        return JsonResponse(
            {'success': False,
             'detail': 'Not something this dashboard can group by: "{}".'
                       .format(name or '(nothing)')}, status=400)

    order = (request.GET.get('order') or '').strip()
    if order not in PC.PORTFOLIO_ORDER_NAMES:
        order = dimension.get('order')

    try:
        limit = int(request.GET.get('limit') or 0)
    except ValueError:
        limit = 0
    limit = limit if limit in PC.PANEL_LIMITS else None

    rows, error = _portfolio_rows(request)
    if error:
        return error
    rows = portfolio.apply_filters(rows, request.GET, PC.PORTFOLIO_FILTERS)
    payload = portfolio.panel(rows, dimension, order=order, limit=limit,
                              lookups=portfolio_source.fetch_lookups())
    payload['success'] = True
    payload['as_of'] = timezone.localdate().isoformat()
    return JsonResponse(payload)


@roles.require('view')
def portfolio_filters_api(request):
    rows, error = _portfolio_rows(request, source='')
    if error:
        return error
    return JsonResponse(portfolio.filter_options(
        rows, PC.PORTFOLIO_FILTERS, lookups=portfolio_source.fetch_lookups()))


# ─────────────────────────────────────────────
# REAL ESTATE MASTER — LIVE DATA (the register, as a table)
# ─────────────────────────────────────────────
# The register is a few hundred rows, so the table gets all of it at once and
# searches, filters, sorts and pages in the browser.

def _live_rows(request):
    rows, error = _portfolio_rows(request, source=SOURCE_LIVE)
    if error:
        return None, error
    return portfolio.table_rows(rows, portfolio_source.fetch_lookups()), None


@roles.require('view')
def master_live_api(request):
    rows, error = _live_rows(request)
    if error:
        return error
    return JsonResponse({'success': True, 'data': rows, 'count': len(rows),
                         'as_of': timezone.localtime().isoformat()})


@roles.require('export')
def master_live_export_api(request):
    """The Live Data tab as the page shows it: its search, ticked filters
    (``f_<column key>``, one parameter per value) and sort. With none of
    those, the whole register."""
    rows, error = _live_rows(request)
    if error:
        return error
    rows = portfolio.filter_table_rows(
        rows, PC.LIVE_COLUMNS,
        search=request.GET.get('search', ''),
        filters={c['key']: request.GET.getlist('f_' + c['key'])
                 for c in PC.LIVE_COLUMNS if c.get('filter')},
        sort=request.GET.get('sort', ''),
        direction=request.GET.get('dir', 'asc'))
    headers = ['Sr. No.'] + [c['label'] for c in PC.LIVE_COLUMNS]
    table = [[i] + [r[c['key']] for c in PC.LIVE_COLUMNS]
             for i, r in enumerate(rows, start=1)]
    buf = excel.workbook_response([('Real Estate Live Data', headers, table)])
    return _xlsx(buf, 'real_estate_live_{}.xlsx'.format(
        timezone.localdate().isoformat()))


# ─────────────────────────────────────────────
# REAL ESTATE MASTER — CRUD
# ─────────────────────────────────────────────
MASTER_SORTS = {
    'id', 'country', 'city', 'subsidiary', 'property_type', 'landlord_vendor',
    'space_area', 'unit', 'lease_end_date', 'monthly_rent', 'currency',
    'payment_method',
}

MASTER_TEXT_FIELDS = ['country', 'city', 'subsidiary', 'property_type',
                      'landlord_vendor', 'unit', 'currency', 'payment_method']


def _attachment_count(obj):
    """From the list query's annotation when it has one; a detail view's single
    row falls back to counting. Every list row used to run its own COUNT —
    a 100-row page was 102 queries."""
    count = getattr(obj, 'attachment_count', None)
    return obj.attachments.count() if count is None else count


def _master_json(p):
    return {
        'id': p.pk,
        'country': p.country,
        'city': p.city,
        'subsidiary': p.subsidiary,
        'property_type': p.property_type,
        'landlord_vendor': p.landlord_vendor,
        'space_area': float(p.space_area) if p.space_area is not None else None,
        'unit': p.unit,
        'lease_end_date': p.lease_end_date.isoformat() if p.lease_end_date else None,
        'lease_end_display': _fmt_date(p.lease_end_date),
        'days_left': p.days_left,
        'priority': p.priority,
        'priority_tone': p.priority_tone,
        'monthly_rent': float(p.monthly_rent) if p.monthly_rent is not None else None,
        'currency': p.currency,
        'payment_method': p.payment_method,
        'attachments': _attachment_count(p),
    }


def _master_filtered(request):
    """Uploaded Data narrowed and ordered by the request's search, filters
    and sort — shared by the table and its export so the two cannot drift."""
    qs = RealEstateMaster.objects.all()

    search = (request.GET.get('search') or '').strip()
    if search:
        q = Q()
        for field in MASTER_TEXT_FIELDS:
            q |= Q(**{field + '__icontains': search})
        qs = qs.filter(q)

    for key, field in (('country', 'country'),
                       ('property_type', 'property_type'),
                       ('currency', 'currency'),
                       ('payment_method', 'payment_method')):
        values = _multi(request, key)
        if values:
            qs = qs.filter(**{field + '__in': values})

    lease_from, _ = _date(request.GET.get('lease_from'), 'Lease from')
    lease_to, _ = _date(request.GET.get('lease_to'), 'Lease to')
    if lease_from:
        qs = qs.filter(lease_end_date__gte=lease_from)
    if lease_to:
        qs = qs.filter(lease_end_date__lte=lease_to)

    return _sort(qs, request, MASTER_SORTS, 'country')


@roles.require('view')
def master_list_api(request):
    page, meta = _paginate(
        _master_filtered(request).annotate(attachment_count=Count('attachments')),
        request)

    return JsonResponse({'success': True,
                         'data': [_master_json(p) for p in page],
                         'meta': meta})


def _read_master_payload(body):
    """(fields, errors) from a create/update payload."""
    errors = {}
    out = {}

    for field, label in (('country', 'Country'), ('city', 'City'),
                         ('landlord_vendor', 'Landlord / Vendor')):
        value = (body.get(field) or '').strip()
        if not value:
            errors[field] = '{} is required.'.format(label)
        out[field] = value

    ptype = (body.get('property_type') or '').strip()
    if not ptype:
        errors['property_type'] = 'Property Type is required.'
    elif ptype not in C.PROPERTY_TYPES:
        errors['property_type'] = 'Unknown property type.'
    out['property_type'] = ptype

    lease_end, err = _date(body.get('lease_end_date'), 'Lease End Date')
    if err:
        errors['lease_end_date'] = err
    elif not lease_end:
        errors['lease_end_date'] = 'Lease End Date is required.'
    out['lease_end_date'] = lease_end

    if out.get('country') and out['country'] not in C.COUNTRIES:
        errors['country'] = 'Unknown country.'

    out['subsidiary'] = (body.get('subsidiary') or '').strip()

    for field, label, allowed in (('unit', 'Unit', C.UNITS),
                                  ('currency', 'Currency', C.CURRENCIES),
                                  ('payment_method', 'Payment Method',
                                   C.PAYMENT_METHODS)):
        value = (body.get(field) or '').strip()
        if value and value not in allowed:
            errors[field] = 'Unknown {}.'.format(label.lower())
        out[field] = value

    for field, label in (('space_area', 'Space / Area'),
                         ('monthly_rent', 'Monthly Rent')):
        value, err = _dec(body.get(field), label)
        if err:
            errors[field] = err
        elif value is not None and value < 0:
            errors[field] = '{} cannot be negative.'.format(label)
        out[field] = value

    return out, errors


@roles.require('create')
@require_http_methods(['POST'])
def master_create_api(request):
    body, err = _json_body(request)
    if err:
        return _fail(err)

    fields, errors = _read_master_payload(body)
    if errors:
        return _fail('Please correct the highlighted fields.', errors=errors)

    obj = RealEstateMaster(created_by=request.user, updated_by=request.user,
                           **fields)
    obj.save()
    audit.log(RealEstateAuditLog.ENTITY_PROPERTY,
              RealEstateAuditLog.ACTION_CREATE, request.user,
              instance=obj, after=audit.snapshot(obj))

    return JsonResponse({'success': True, 'data': _master_json(obj)}, status=201)


@roles.require('edit')
@require_http_methods(['POST', 'PUT', 'PATCH'])
def master_update_api(request, id):
    obj = get_object_or_404(RealEstateMaster, pk=id)
    body, err = _json_body(request)
    if err:
        return _fail(err)

    fields, errors = _read_master_payload(body)
    if errors:
        return _fail('Please correct the highlighted fields.', errors=errors)

    before = audit.snapshot(obj)
    for key, value in fields.items():
        setattr(obj, key, value)
    obj.updated_by = request.user
    obj.save()

    audit.log_update(RealEstateAuditLog.ENTITY_PROPERTY, request.user, obj, before)
    return JsonResponse({'success': True, 'data': _master_json(obj)})


@roles.require('view')
def master_detail_api(request, id):
    obj = get_object_or_404(RealEstateMaster, pk=id)
    data = _master_json(obj)
    data['attachment_list'] = [_attachment_json(a) for a in obj.attachments.all()]
    data['payment_count'] = obj.payments.count()
    return JsonResponse({'success': True, 'data': data})


@roles.require('delete')
@require_http_methods(['POST', 'DELETE'])
def master_delete_api(request, id):
    obj = get_object_or_404(RealEstateMaster, pk=id)

    # PROTECT on the payment foreign key would raise here; catching it first
    # turns a 500 into an explanation the user can act on.
    linked = obj.payments.count()
    if linked:
        return _fail(
            'This property has {} invoice(s) in the Payment Tracker. Delete '
            'those first, or keep the property for the audit trail.'.format(linked),
            status=409)

    before = audit.snapshot(obj)
    label, pk = str(obj), obj.pk
    obj.delete()

    audit.log(RealEstateAuditLog.ENTITY_PROPERTY,
              RealEstateAuditLog.ACTION_DELETE, request.user,
              before=before, object_id=pk, object_label=label)
    return JsonResponse({'success': True})


# ─────────────────────────────────────────────
# PAYMENT TRACKER — CRUD
# ─────────────────────────────────────────────
PAYMENT_SORTS = {
    'id', 'country', 'city', 'invoice_no', 'invoice_date', 'payment_due_date',
    'payment_date', 'rent_period', 'due_amount', 'total_due', 'currency',
    'payment_status', 'vendor__landlord_vendor',
}


def _payment_json(p):
    return {
        'id': p.pk,
        'vendor_id': p.vendor_id,
        'vendor': p.vendor.landlord_vendor if p.vendor_id else '',
        'country': p.country,
        'city': p.city,
        'invoice_no': p.invoice_no,
        'invoice_date': p.invoice_date.isoformat() if p.invoice_date else None,
        'invoice_date_display': _fmt_date(p.invoice_date),
        'payment_due_date': p.payment_due_date.isoformat() if p.payment_due_date else None,
        'payment_due_display': _fmt_date(p.payment_due_date),
        'payment_date': p.payment_date.isoformat() if p.payment_date else None,
        'payment_date_display': _fmt_date(p.payment_date),
        'rent_period': p.rent_period,
        'due_amount': float(p.due_amount or 0),
        'tax_raw': p.tax_raw,
        'tax_amount': float(p.tax_amount) if p.tax_amount is not None else None,
        'vat_percent': float(p.vat_percent) if p.vat_percent is not None else None,
        'other_charges_raw': p.other_charges_raw,
        'other_charges_amount': (float(p.other_charges_amount)
                                 if p.other_charges_amount is not None else None),
        'total_due': float(p.total_due or 0),
        'currency': p.currency,
        'payment_status': p.payment_status,
        # What the badge shows — derived, and the only status the UI displays.
        'status_bucket': p.status_bucket,
        'status_label': p.status_label,
        'status_tone': p.status_tone,
        'is_overdue': p.is_overdue,
        'days_overdue': p.days_overdue,
        'remarks': p.remarks,
        'attachments': _attachment_count(p),
    }


def _payment_filtered(request):
    """The Payment Tracker narrowed and ordered by the request's search,
    filters and sort — shared by the table and its export, as
    _master_filtered is for the Uploaded Data tab. The export used to read
    every invoice whatever the screen was filtered to."""
    qs = RealEstatePayment.objects.select_related('vendor')

    search = (request.GET.get('search') or '').strip()
    if search:
        qs = qs.filter(Q(invoice_no__icontains=search)
                       | Q(country__icontains=search)
                       | Q(city__icontains=search)
                       | Q(rent_period__icontains=search)
                       | Q(remarks__icontains=search)
                       | Q(vendor__landlord_vendor__icontains=search))

    for key, field in (('country', 'country'), ('currency', 'currency')):
        values = _multi(request, key)
        if values:
            qs = qs.filter(**{field + '__in': values})

    vendors = _multi(request, 'vendor')
    if vendors:
        qs = qs.filter(vendor__landlord_vendor__in=vendors)

    # Display buckets, not stored values — see RealEstatePaymentQuerySet.
    buckets = _multi(request, 'status')
    if buckets:
        qs = qs.in_buckets(buckets)

    for prefix, field in (('invoice', 'invoice_date'),
                          ('due', 'payment_due_date'),
                          ('paid', 'payment_date')):
        start, _ = _date(request.GET.get(prefix + '_from'), prefix)
        end, _ = _date(request.GET.get(prefix + '_to'), prefix)
        if start:
            qs = qs.filter(**{field + '__gte': start})
        if end:
            qs = qs.filter(**{field + '__lte': end})

    return _sort(qs, request, PAYMENT_SORTS, '-invoice_date')


@roles.require('view')
def payment_list_api(request):
    page, meta = _paginate(
        _payment_filtered(request).annotate(attachment_count=Count('attachments')),
        request)

    return JsonResponse({'success': True,
                         'data': [_payment_json(p) for p in page],
                         'meta': meta})


def _read_payment_payload(body, instance=None):
    errors = {}
    out = {}

    prop_id = body.get('vendor_id') or body.get('vendor')
    if not prop_id:
        errors['vendor_id'] = 'Vendor is required.'
    elif not str(prop_id).isdigit():
        errors['vendor_id'] = 'That vendor is not in the Real Estate Master.'
    else:
        prop = RealEstateMaster.objects.filter(pk=prop_id).first()
        if prop is None:
            errors['vendor_id'] = 'That vendor is not in the Real Estate Master.'
        else:
            out['vendor'] = prop

    invoice_no = (body.get('invoice_no') or '').strip()
    if not invoice_no:
        errors['invoice_no'] = 'Invoice No. is required.'
    out['invoice_no'] = invoice_no

    # Unique per vendor, enforced by a database constraint too. Checking here
    # turns an IntegrityError into a message pointing at the right field.
    if invoice_no and out.get('vendor'):
        clash = RealEstatePayment.objects.filter(
            vendor=out['vendor'], invoice_no=invoice_no)
        if instance is not None:
            clash = clash.exclude(pk=instance.pk)
        if clash.exists():
            errors['invoice_no'] = 'This vendor already has an invoice with that number.'

    invoice_date, err = _date(body.get('invoice_date'), 'Invoice Date')
    if err:
        errors['invoice_date'] = err
    elif not invoice_date:
        errors['invoice_date'] = 'Invoice Date is required.'
    out['invoice_date'] = invoice_date

    for field, label in (('payment_due_date', 'Payment Due Date'),
                         ('payment_date', 'Payment Date')):
        value, err = _date(body.get(field), label)
        if err:
            errors[field] = err
        out[field] = value

    if (out.get('invoice_date') and out.get('payment_date')
            and out['payment_date'] < out['invoice_date']):
        errors['payment_date'] = 'Payment Date cannot be before the Invoice Date.'

    currency = (body.get('currency') or '').strip()
    if not currency:
        errors['currency'] = 'Currency is required.'
    elif currency not in C.CURRENCIES:
        errors['currency'] = 'Unknown currency.'
    out['currency'] = currency

    status = (body.get('payment_status') or C.STATUS_PENDING).strip()
    if status not in C.PAYMENT_STATUSES:
        errors['payment_status'] = 'Unknown payment status.'
    out['payment_status'] = status

    due, err = _dec(body.get('due_amount'), 'Due Amount')
    if err:
        errors['due_amount'] = err
    elif due is None:
        errors['due_amount'] = 'Due Amount is required.'
    elif due < 0:
        errors['due_amount'] = 'Due Amount cannot be negative.'
    out['due_amount'] = due if due is not None else Decimal('0')

    vat, err = _dec(body.get('vat_percent'), 'VAT %')
    if err:
        errors['vat_percent'] = err
    out['vat_percent'] = vat

    # Free text on purpose — "Included" is a legitimate value. The model derives
    # the numeric half and recalculates total_due on save.
    out['tax_raw'] = (body.get('tax_raw') or '').strip()
    out['other_charges_raw'] = (body.get('other_charges_raw') or '').strip()

    out['country'] = (body.get('country') or '').strip()
    out['city'] = (body.get('city') or '').strip()
    out['rent_period'] = (body.get('rent_period') or '').strip()
    out['remarks'] = (body.get('remarks') or '').strip()

    return out, errors


@roles.require('create')
@require_http_methods(['POST'])
def payment_create_api(request):
    body, err = _json_body(request)
    if err:
        return _fail(err)

    fields, errors = _read_payment_payload(body)
    if errors:
        return _fail('Please correct the highlighted fields.', errors=errors)

    obj = RealEstatePayment(created_by=request.user, updated_by=request.user,
                            **fields)
    obj.save()
    audit.log(RealEstateAuditLog.ENTITY_PAYMENT,
              RealEstateAuditLog.ACTION_CREATE, request.user,
              instance=obj, after=audit.snapshot(obj))

    return JsonResponse({'success': True, 'data': _payment_json(obj)}, status=201)


@roles.require('edit')
@require_http_methods(['POST', 'PUT', 'PATCH'])
def payment_update_api(request, id):
    obj = get_object_or_404(RealEstatePayment, pk=id)
    body, err = _json_body(request)
    if err:
        return _fail(err)

    fields, errors = _read_payment_payload(body, instance=obj)
    if errors:
        return _fail('Please correct the highlighted fields.', errors=errors)

    before = audit.snapshot(obj)
    for key, value in fields.items():
        setattr(obj, key, value)
    obj.updated_by = request.user
    obj.save()

    audit.log_update(RealEstateAuditLog.ENTITY_PAYMENT, request.user, obj, before)
    return JsonResponse({'success': True, 'data': _payment_json(obj)})


@roles.require('view')
def payment_detail_api(request, id):
    obj = get_object_or_404(
        RealEstatePayment.objects.select_related('vendor'), pk=id)
    data = _payment_json(obj)
    data['attachment_list'] = [_attachment_json(a) for a in obj.attachments.all()]
    return JsonResponse({'success': True, 'data': data})


@roles.require('delete')
@require_http_methods(['POST', 'DELETE'])
def payment_delete_api(request, id):
    obj = get_object_or_404(RealEstatePayment, pk=id)
    before = audit.snapshot(obj)
    label, pk = str(obj), obj.pk
    obj.delete()

    audit.log(RealEstateAuditLog.ENTITY_PAYMENT,
              RealEstateAuditLog.ACTION_DELETE, request.user,
              before=before, object_id=pk, object_label=label)
    return JsonResponse({'success': True})


@roles.require('delete')
@require_http_methods(['POST'])
def payment_bulk_delete_api(request):
    body, err = _json_body(request)
    if err:
        return _fail(err)

    ids = body.get('ids') or []
    if not isinstance(ids, list):
        ids = []
    # Ids that are not whole numbers are dropped: pk__in=['x'] raised a 500.
    ids = [int(i) for i in ids if str(i).isdigit()]
    if not ids:
        return _fail('Select at least one invoice to delete.')

    rows = list(RealEstatePayment.objects.filter(pk__in=ids))
    for obj in rows:
        audit.log(RealEstateAuditLog.ENTITY_PAYMENT,
                  RealEstateAuditLog.ACTION_DELETE, request.user,
                  before=audit.snapshot(obj), object_id=obj.pk,
                  object_label=str(obj), notes='Bulk delete')

    deleted = RealEstatePayment.objects.filter(
        pk__in=[o.pk for o in rows]).delete()[0]
    return JsonResponse({'success': True, 'deleted': deleted})


# ─────────────────────────────────────────────
# VENDOR LOOKUP
# ─────────────────────────────────────────────
@roles.require('view')
def vendor_lookup_api(request):
    """Properties for the Payment Tracker's vendor picker.

    Returns the country and city too, so choosing a vendor can fill those in and
    the pairing always matches a real property.
    """
    qs = RealEstateMaster.objects.all()
    search = (request.GET.get('search') or '').strip()
    if search:
        qs = qs.filter(Q(landlord_vendor__icontains=search)
                       | Q(city__icontains=search)
                       | Q(country__icontains=search))

    return JsonResponse({'success': True, 'data': [
        {'id': p.pk, 'vendor': p.landlord_vendor, 'country': p.country,
         'city': p.city, 'currency': p.currency,
         'label': '{} — {}, {}'.format(p.landlord_vendor, p.city, p.country)}
        for p in qs.order_by('landlord_vendor', 'city')[:500]
    ]})


# ─────────────────────────────────────────────
# ATTACHMENTS
# ─────────────────────────────────────────────
ALLOWED_ATTACHMENT_TYPES = {
    'application/pdf', 'image/jpeg', 'image/png', 'image/webp',
    'application/msword',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
}
ALLOWED_ATTACHMENT_EXT = {'.pdf', '.jpg', '.jpeg', '.png', '.webp', '.doc', '.docx'}


def _attachment_json(a):
    return {
        'id': a.pk,
        'name': a.original_name or a.file.name,
        # The download view, never the file's own /media/ address: attachments
        # are private and need the 'view' permission (attachment_download_api).
        'url': reverse('real_estate:attachment_download', args=[a.pk]) if a.file else '',
        'size': a.size_bytes,
        'uploaded_at': a.uploaded_at.isoformat(),
        'uploaded_by': (a.uploaded_by.get_full_name() or a.uploaded_by.username)
                        if a.uploaded_by else '',
    }


@roles.require('attach')
@require_http_methods(['POST'])
def attachment_upload_api(request, kind, id):
    if kind not in (RealEstateAttachment.KIND_PROPERTY,
                    RealEstateAttachment.KIND_PAYMENT):
        return _fail('Unknown attachment type.', status=404)

    upload = request.FILES.get('file')
    if upload is None:
        return _fail('No file was received.')
    if upload.size > MAX_UPLOAD_BYTES:
        return _fail('Files must be 10 MB or smaller.')

    name = (upload.name or '').lower()
    if not any(name.endswith(ext) for ext in ALLOWED_ATTACHMENT_EXT):
        return _fail('Only PDF, Word and image files can be attached.')

    fields = {'kind': kind, 'file': upload,
              'original_name': upload.name[:255],
              'content_type': getattr(upload, 'content_type', '')[:100],
              'size_bytes': upload.size, 'uploaded_by': request.user}

    if kind == RealEstateAttachment.KIND_PROPERTY:
        owner = get_object_or_404(RealEstateMaster, pk=id)
        fields['estate'] = owner
        entity = RealEstateAuditLog.ENTITY_PROPERTY
    else:
        owner = get_object_or_404(RealEstatePayment, pk=id)
        fields['payment'] = owner
        entity = RealEstateAuditLog.ENTITY_PAYMENT

    attachment = RealEstateAttachment.objects.create(**fields)
    audit.log(entity, RealEstateAuditLog.ACTION_UPLOAD, request.user,
              instance=owner, notes='Attached {}'.format(attachment.original_name),
              after={'attachment': attachment.original_name})

    return JsonResponse({'success': True, 'data': _attachment_json(attachment)},
                        status=201)


@roles.require('view')
def attachment_download_api(request, id):
    """Hand out one attachment to someone allowed to view the module.

    Leases and invoices are stored under media/private/, which the public
    /media/ route refuses, so this is the only way to them. Opened inline so a
    PDF or image shows in the browser tab the link opens.
    """
    attachment = get_object_or_404(RealEstateAttachment, pk=id)
    if not attachment.file:
        raise Http404
    try:
        handle = attachment.file.open('rb')
    except FileNotFoundError:
        raise Http404
    return FileResponse(
        handle, filename=attachment.original_name or attachment.file.name.rsplit('/', 1)[-1],
        content_type=attachment.content_type or None,
    )


@roles.require('attach')
@require_http_methods(['POST', 'DELETE'])
def attachment_delete_api(request, id):
    attachment = get_object_or_404(RealEstateAttachment, pk=id)
    entity = (RealEstateAuditLog.ENTITY_PROPERTY if attachment.estate_id
              else RealEstateAuditLog.ENTITY_PAYMENT)
    owner_id = attachment.estate_id or attachment.payment_id
    name = attachment.original_name

    # The file goes with the row, on commit (models._remove_attachment_file).
    attachment.delete()

    audit.log(entity, RealEstateAuditLog.ACTION_UPLOAD, request.user,
              object_id=owner_id, notes='Removed attachment {}'.format(name),
              before={'attachment': name})
    return JsonResponse({'success': True})


# ─────────────────────────────────────────────
# EXCEL — TEMPLATES
# ─────────────────────────────────────────────
def _xlsx(buf, filename):
    # Streamed from the buffer: getvalue() made a second full copy of the file.
    return FileResponse(buf, as_attachment=True, filename=filename, content_type=XLSX)


@roles.require('view')
def master_template_api(request):
    return _xlsx(excel.master_template(), 'real_estate_master_template.xlsx')


@roles.require('view')
def payment_template_api(request):
    return _xlsx(excel.payment_template(), 'payment_tracker_template.xlsx')


# ─────────────────────────────────────────────
# EXCEL — UPLOAD / PREVIEW / CONFIRM
# ─────────────────────────────────────────────
def _handle_upload(request, session_key, parser):
    upload = request.FILES.get('file')
    if upload is None:
        return _fail('No file was received.')
    if upload.size > MAX_UPLOAD_BYTES:
        return _fail('Files must be 10 MB or smaller.')
    if not upload.name.lower().endswith(('.xlsx', '.xlsm')):
        return _fail('Please upload an .xlsx file created from the template.')

    rows, error = parser(upload)
    if error:
        return _fail(error)

    token = importer.stage(request, session_key, rows, upload.name)
    return JsonResponse({'success': True, 'token': token,
                         'filename': upload.name,
                         'summary': importer.summarise(rows),
                         'rows': rows})


def _handle_preview(request, session_key):
    rows, filename, error = importer.staged(
        request, session_key, request.GET.get('token'))
    if error:
        return _fail(error, status=404)
    return JsonResponse({'success': True, 'filename': filename,
                         'summary': importer.summarise(rows), 'rows': rows})


def _handle_confirm(request, session_key, committer, label):
    body, err = _json_body(request)
    if err:
        return _fail(err)

    rows, filename, error = importer.staged(request, session_key,
                                            body.get('token'))
    if error:
        return _fail(error)

    try:
        result = committer(rows, request.user, filename)
    except Exception as exc:
        # A last-resort net. Per-row savepoints inside the committer already
        # absorb a single bad row; anything reaching here is a whole-batch
        # problem, and the user still deserves a sentence rather than a 500
        # page the UI can only render as "The import failed."
        return _fail('The import could not be completed: {}'.format(
            str(exc).splitlines()[0][:200] if str(exc) else exc.__class__.__name__),
            status=500)

    importer.clear(request, session_key)

    failures = result.get('failures') or []
    message = '{} imported, {} skipped into {}.'.format(
        result['imported'], result['skipped'], label)
    if failures:
        message += ' {} row(s) were rejected by the database.'.format(len(failures))

    return JsonResponse({
        'success': True,
        'imported': result['imported'],
        'skipped': result['skipped'],
        'failures': failures,
        'message': message,
    })


@roles.require('import')
@require_http_methods(['POST'])
def master_upload_api(request):
    return _handle_upload(request, importer.SESSION_KEY_MASTER,
                          importer.parse_master)


@roles.require('import')
def master_preview_api(request):
    return _handle_preview(request, importer.SESSION_KEY_MASTER)


@roles.require('import')
@require_http_methods(['POST'])
def master_confirm_api(request):
    return _handle_confirm(request, importer.SESSION_KEY_MASTER,
                           importer.commit_master, 'Real Estate Master')


@roles.require('import')
@require_http_methods(['POST'])
def payment_upload_api(request):
    return _handle_upload(request, importer.SESSION_KEY_PAYMENT,
                          importer.parse_payments)


@roles.require('import')
def payment_preview_api(request):
    return _handle_preview(request, importer.SESSION_KEY_PAYMENT)


@roles.require('import')
@require_http_methods(['POST'])
def payment_confirm_api(request):
    return _handle_confirm(request, importer.SESSION_KEY_PAYMENT,
                           importer.commit_payments, 'the Payment Tracker')


# ─────────────────────────────────────────────
# EXCEL — EXPORTS
# ─────────────────────────────────────────────
@roles.require('export')
def master_export_api(request):
    headers = ['Sr. No.'] + [c['header'] for c in excel.MASTER_COLUMNS] + [
        'Days Left', 'Priority']

    rows = []
    for p in _master_filtered(request):
        rows.append([
            p.pk, p.country, p.city, p.subsidiary, p.property_type,
            p.landlord_vendor,
            float(p.space_area) if p.space_area is not None else None, p.unit,
            _fmt_date(p.lease_end_date),
            float(p.monthly_rent) if p.monthly_rent is not None else None,
            p.currency, p.payment_method, p.days_left, p.priority,
        ])

    buf = excel.workbook_response([('Real Estate Master', headers, rows)])
    return _xlsx(buf, 'real_estate_master_{}.xlsx'.format(
        timezone.localdate().isoformat()))


@roles.require('export')
def payment_export_api(request):
    headers = (['Sr. No.', 'Country', 'City', 'Vendor', 'Invoice No.',
                'Invoice Date', 'Payment Due Date', 'Payment Date',
                'Rent Period', 'Due Amount', 'Tax / VAT', 'VAT %',
                'Other Charges', 'Total Due', 'Currency', 'Payment Status',
                'Remarks'])

    rows = []
    # The screen's selection — search, filters and sort — like the master
    # export. iterator(): an export is one pass, so rows are not cached.
    for p in _payment_filtered(request).iterator(chunk_size=2000):
        rows.append([
            p.pk, p.country, p.city,
            p.vendor.landlord_vendor if p.vendor_id else '',
            p.invoice_no, _fmt_date(p.invoice_date),
            _fmt_date(p.payment_due_date), _fmt_date(p.payment_date),
            p.rent_period, float(p.due_amount or 0), p.tax_raw,
            float(p.vat_percent) if p.vat_percent is not None else None,
            p.other_charges_raw, float(p.total_due or 0), p.currency,
            # The derived label, not the stored value — an export that said
            # "Pending" for a row the screen shows as "Overdue" would be wrong.
            p.status_label, p.remarks,
        ])

    buf = excel.workbook_response([('Payment Tracker', headers, rows)])
    return _xlsx(buf, 'payment_tracker_{}.xlsx'.format(
        timezone.localdate().isoformat()))


@roles.require('export')
def dashboard_export_api(request):
    """Every dashboard panel as one workbook, one sheet per panel."""
    d = dashboard_service.build(request.GET)
    sheets = []

    sheets.append(('Summary', ['Metric', 'Value'], [
        ['As of', d['as_of']],
        ['Total Properties', d['kpis']['total_properties']],
        ['Countries', d['kpis']['countries']],
        ['Expiring within 12 months', d['kpis']['expiring_12m']],
        ['Pending Payments', d['kpis']['pending_payments']],
        ['Overdue Payments (subset of pending)', d['kpis']['overdue_payments']],
    ]))

    sheets.append(('Portfolio by Country',
                   ['Country', 'Properties', 'Monthly Rent', 'Currency'],
                   [[r['country'], r['properties'], r['monthly_rent'],
                     r['currency']] for r in d['by_country']['rows']]))

    sheets.append(('Lease Expiry Profile',
                   ['Lease Bucket', 'Properties', 'Management View', 'Action'],
                   [[r['label'], r['properties'], r['management_view'],
                     r['action']] for r in d['lease_profile']['rows']]))

    sheets.append(('Exposure by Currency',
                   ['Currency', 'Invoices', 'Paid', 'Pending', 'Overdue',
                    'Partially Paid', 'Total'],
                   [[r['currency'], r['invoices'], r['paid'], r['pending'],
                     r['overdue'], r['partially_paid'], r['total']]
                    for r in d['exposure']]))

    status_rows = []
    for r in d['status_split']['rows']:
        amounts = ', '.join('{} {:,.2f}'.format(a['currency'], a['amount'])
                            for a in r['amounts']) or '—'
        status_rows.append([r['status'], r['invoices'], amounts, r['pct']])
    sheets.append(('Payment Status',
                   ['Status', 'Invoices', 'Amount', '% of Invoices'],
                   status_rows))

    sheets.append(('Alerts', ['Alert', 'Count'],
                   [[a['label'], a['value']] for a in d['alerts']]))

    sheets.append(('Upcoming Expiries',
                   ['Country', 'City', 'Property Type', 'Landlord / Vendor',
                    'Lease End Date', 'Days Left', 'Monthly Rent', 'Currency',
                    'Priority'],
                   [[r['country'], r['city'], r['property_type'],
                     r['landlord_vendor'],
                     _fmt_date(date.fromisoformat(r['lease_end_date'])),
                     r['days_left'], r['monthly_rent'], r['currency'],
                     r['priority']] for r in d['action_list']]))

    buf = excel.workbook_response(sheets)
    return _xlsx(buf, 'real_estate_dashboard_{}.xlsx'.format(d['as_of']))


# ─────────────────────────────────────────────
# AUDIT
# ─────────────────────────────────────────────
@roles.require('view')
def audit_api(request):
    qs = RealEstateAuditLog.objects.select_related('performed_by')

    entity = request.GET.get('entity')
    if entity:
        qs = qs.filter(entity=entity)
    object_id = request.GET.get('object_id')
    if object_id:
        # A non-numeric id matches nothing, rather than raising a 500.
        qs = qs.filter(object_id=object_id) if object_id.isdigit() else qs.none()

    page, meta = _paginate(qs, request)
    return JsonResponse({'success': True, 'meta': meta, 'data': [{
        'id': a.pk,
        'entity': a.entity,
        'object_id': a.object_id,
        'object_label': a.object_label,
        'action': a.action,
        'action_label': a.get_action_display(),
        'by': ((a.performed_by.get_full_name() or a.performed_by.username)
               if a.performed_by else 'System'),
        'at': a.timestamp.isoformat(),
        'before': a.before,
        'after': a.after,
        'notes': a.notes,
        'filename': a.filename,
        'counts': {'imported': a.rows_imported, 'skipped': a.rows_skipped,
                   'failed': a.rows_failed},
    } for a in page]})
