import csv
import io
import json
import logging
import re
import secrets
from decimal import Decimal, InvalidOperation
from functools import wraps

from django.shortcuts import get_object_or_404, redirect, render
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.db.models import (
    Avg, Count, Max, Q, Sum, Case, When, F, Value,
    FloatField, IntegerField, ExpressionWrapper,
)
from django.db.models.functions import Coalesce, Trim, Upper
from django.db.models.functions import ExtractMonth, ExtractYear
from django.utils import timezone
from openpyxl import load_workbook, Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from datetime import date, timedelta
from django.conf import settings
from django.urls import reverse
from .models import LogisticsPerformance, LocationUpload, LPUpload, PincodeMaster, DomesticSalesCard, CourierMaster, DivisionMaster, ZoneMaster, ModeMaster, StateMaster, PlantMaster
from ui.decorators import uses_components

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────
# LP ROLE-BASED ACCESS CONTROL
# ─────────────────────────────────────────────

def _lp_role(user):
    """Return LP access role: 'super' | 'admin' | 'member' | None."""
    if not user.is_authenticated:
        return None
    if user.is_superuser or user.groups.filter(name='Logistics Performance').exists():
        return 'super'
    if user.groups.filter(name='LP-Admin').exists():
        return 'admin'
    if user.groups.filter(name='LP-Members').exists():
        return 'member'
    return None


def _lp_require(*roles):
    """Page-view decorator: redirect non-authorised users to LP home (or site root)."""
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if _lp_role(request.user) not in roles:
                return redirect('logistics:home')
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator


def _lp_api_require(*roles):
    """API-view decorator: return 403 JSON for unauthorised users."""
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if _lp_role(request.user) not in roles:
                return JsonResponse({'error': 'Permission denied'}, status=403)
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator


# ─────────────────────────────────────────────
# MODULE HOME (submodule selector — Warehouse Inspection style)
# ─────────────────────────────────────────────
def logistics_home(request):
    """Landing page: redirect users with no LP role back to the site root."""
    role = _lp_role(request.user)
    if role is None:
        return redirect('/')
    return render(request, 'logistics_performance/home.html', {'lp_role': role})


# ─────────────────────────────────────────────
# DASHBOARD
# ─────────────────────────────────────────────
@_lp_require('super', 'member')
@uses_components("master_page")
def master_dashboard(request):
    """Shell only.

    Every figure arrives from dashboard_api, so the page, its Refresh button
    and its Excel export all read one payload and cannot disagree. The old
    version computed two dozen counts here and rendered them into the template,
    which is why the page had no filters and no way to refresh without a
    reload.
    """
    return render(request, 'logistics_performance/master_dashboard.html', {
        'lp_role': _lp_role(request.user),
    })


@_lp_api_require('super', 'member')
def dashboard_api(request):
    """One call returns every KPI, chart, table and filter list the page needs."""
    from .services import dashboard as dashboard_service

    data = dashboard_service.build(
        range_key=request.GET.get('range') or dashboard_service.DEFAULT_RANGE,
        basis=request.GET.get('basis') or dashboard_service.DEFAULT_BASIS,
        tat_group_by=request.GET.get('group_by') or 'Division',
        params=request.GET,
        split_by_mode=request.GET.get('split_by_mode') == '1',
        # A range the user picked themselves is left alone even when it is
        # empty — that is an answer about their data, not a bug to paper over.
        auto_widen=not request.GET.get('range'),
    )
    return JsonResponse({'success': True, **data})


@_lp_api_require('super', 'member')
def dashboard_export(request):
    """The four charts as four sheets of one workbook.

    Built from the same dashboard_service.build() payload the screen drew
    rather than re-queried, so an exported workbook and the dashboard it came
    from can never disagree.
    """
    from .services import dashboard as dashboard_service

    data = dashboard_service.build(
        range_key=request.GET.get('range') or dashboard_service.DEFAULT_RANGE,
        basis=request.GET.get('basis') or dashboard_service.DEFAULT_BASIS,
        params=request.GET,
        split_by_mode=request.GET.get('split_by_mode') == '1',
        auto_widen=not request.GET.get('range'),
    )
    charts = data['charts']
    period = data['period_label']

    wb = Workbook()

    ws = wb.active
    ws.title = 'Company Performance'
    _excel_header_row(ws, ['#', 'Company', 'On Time', 'Delayed', 'Total',
                           'On Time %', 'Avg TAT (days)', 'Committed TAT (days)'])
    for i, r in enumerate(charts['company_performance']['rows'], 1):
        ws.append([i, r['label'], r['on_time'], r['delayed'], r['total'],
                   f"{r['on_time_pct']}%", r['avg_tat'], r['committed_tat']])
    _excel_autofit(ws)

    ws = wb.create_sheet('Company Cost')
    _excel_header_row(ws, ['#', 'Company', 'Logistics Spend', 'Sales Value',
                           'Share of Spend %', 'LC %', 'Budget LC %',
                           'Shipments', 'Cost / kg'])
    for i, r in enumerate(charts['company_cost']['rows'], 1):
        ws.append([i, r['label'], r['spend'], r['sales'], f"{r['share_pct']}%",
                   (f"{r['lc_pct']}%" if r['lc_pct'] is not None else '—'),
                   f"{r['budget_lc_pct']}%", r['shipments'], r['cost_per_kg']])
    _excel_autofit(ws)

    ws = wb.create_sheet('Courier Performance')
    _excel_header_row(ws, ['#', 'Courier', 'Mode', 'On Time', '+1 Day', '+2 Days',
                           '+3 Days', '+4 Days', '+5 Days & over', 'Grand Total',
                           'On Time %', 'Delay %', 'Avg TAT (days)'])
    for i, r in enumerate(charts['courier_performance']['rows'], 1):
        ws.append([i, r['courier'], r['mode'] or 'All modes',
                   r['d0'], r['d1'], r['d2'], r['d3'], r['d4'], r['d5'],
                   r['grand'], f"{r['on_time_pct']}%", f"{r['delay_pct']}%",
                   r['avg_tat']])
    _excel_autofit(ws)

    ws = wb.create_sheet('Courier Cost Contribution')
    _excel_header_row(ws, ['#', 'Courier', 'Logistics Spend', 'Share of Spend %',
                           'Chargeable Weight', 'Weight Share %', 'Sales Value',
                           'LC %', 'Shipments', 'Cost / kg'])
    for i, r in enumerate(charts['courier_cost']['rows'], 1):
        ws.append([i, r['label'], r['spend'], f"{r['share_pct']}%", r['weight'],
                   f"{r['weight_pct']}%", r['sales'],
                   (f"{r['lc_pct']}%" if r['lc_pct'] is not None else '—'),
                   r['shipments'], r['cost_per_kg']])
    # Couriers past the chart cut-off are one slice on screen; the workbook says
    # how much that slice is worth rather than dropping it.
    if charts['courier_cost']['others']:
        ws.append(['', 'Others (not charted)', charts['courier_cost']['others'],
                   f"{charts['courier_cost']['others_pct']}%"])
    _excel_autofit(ws)

    return _excel_response(
        wb, f'Logistics_Performance_Dashboard_{period.replace(" ", "_")}.xlsx')


# ─────────────────────────────────────────────
# LOCATION MASTER PAGE
# ─────────────────────────────────────────────
@_lp_require('super', 'admin')
@uses_components("data_table", "adv_filter", "modal", "master_page")
def pincode_master_list(request):

    queryset = PincodeMaster.objects.all()

    tat_gt = request.GET.get('tat_gt')

    if tat_gt:
        queryset = queryset.filter(tat__gt=tat_gt)

    context = {
        'pincodes': queryset,
        'total_count': queryset.count(),
        'active_count': queryset.filter(tat__gt=0).count(),
        'zones_count': queryset.values('state_name').distinct().count(),
        # Zones come from the Zone Master so the form only offers valid zones.
        'zones': list(ZoneMaster.objects.values_list('zone', flat=True)),
        # Modes come from the Mode Master so the form only offers valid modes.
        'modes': list(ModeMaster.objects.values_list('mode', flat=True)),
        # States come from the State Master so the form only offers valid states.
        'states': list(StateMaster.objects.values_list('state', flat=True)),
        # state -> zone, so picking a state fills its zone in the form.
        'state_zones': {s: z for s, z in StateMaster.objects.exclude(zone='')
                        .values_list('state', 'zone')},
    }

    return render(
        request,
        'logistics_performance/location_master.html',
        context
    )


def pincode_master_create(request):
    return HttpResponse(
        'Pincode master create page (not implemented yet)'
    )


def pincode_master_upload(request):
    return HttpResponse(
        'Pincode master upload page (not implemented yet)'
    )


def pincode_master_detail(request, pk):

    pincode = get_object_or_404(PincodeMaster, pk=pk)

    return HttpResponse(
        f'Pincode master detail page for pincode {pincode.pincode}'
    )


def pincode_master_edit(request, pk):

    pincode = get_object_or_404(PincodeMaster, pk=pk)

    return HttpResponse(
        f'Edit pincode master {pincode.pk} page (not implemented yet)'
    )


# ─────────────────────────────────────────────
# DOMESTIC SALES MASTER
# ─────────────────────────────────────────────
@_lp_require('super', 'admin')
@uses_components("data_table", "adv_filter", "modal", "master_page")
def domestic_sales_list(request):
    return render(request, 'logistics_performance/domestic_sales_master.html', {})


def domestic_sales_create(request):
    return HttpResponse(
        'Domestic sales create page (not implemented yet)'
    )


def domestic_sales_upload(request):
    return HttpResponse(
        'Domestic sales upload page (not implemented yet)'
    )


def domestic_sales_edit(request, pk):

    sales_card = get_object_or_404(
        DomesticSalesCard,
        pk=pk
    )

    return HttpResponse(
        f'Edit domestic sales card {sales_card.pk} page (not implemented yet)'
    )


# ─────────────────────────────────────────────
# DOMESTIC SALES TYPE MASTER APIs
# ─────────────────────────────────────────────
def sales_list_api(request):
    """List all sales cards with pagination and filtering"""
    search = request.GET.get('search', '').strip()
    page = int(request.GET.get('page', 1))
    per_page = int(request.GET.get('per_page', 15))

    queryset = DomesticSalesCard.objects.all()

    # Filter by search
    if search:
        queryset = queryset.filter(
            Q(division__icontains=search) |
            Q(sales_type__icontains=search) |
            Q(sales_type_description__icontains=search)
        )

    # Get total count
    total_count = queryset.count()

    # Pagination
    start = (page - 1) * per_page
    end = start + per_page
    sales_cards = queryset.order_by('-created_at')[start:end]

    # Serialize sales cards
    data = []
    for card in sales_cards:
        data.append({
            'id': card.id,
            'division': card.division,
            'sales_type': card.sales_type,
            'sales_type_description': card.sales_type_description,
            'pending_show': card.pending_show,
            'created_date': card.created_at.isoformat(),
            'updated_at': card.updated_at.isoformat(),
        })

    # Get stats
    stats = {
        'total': queryset.count(),
        'divisions': queryset.values('division').distinct().count(),
        'pending': queryset.filter(pending_show=True).count(),
    }

    return JsonResponse({
        "success": True,
        "count": len(data),
        "total": total_count,
        "page": page,
        "per_page": per_page,
        "data": data,
        "stats": stats
    })


def sales_create_api(request):
    """Create a new sales card"""
    if request.method != 'POST':
        return JsonResponse({
            "success": False,
            "message": "Create requires POST method",
            "errors": {}
        }, status=405)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({
            "success": False,
            "message": "Invalid JSON",
            "errors": {}
        }, status=400)

    # Validation
    errors = {}
    required_fields = ['division', 'sales_type']
    for field in required_fields:
        if not data.get(field):
            errors[field] = ['This field is required']

    if errors:
        return JsonResponse({
            "success": False,
            "message": "Validation failed",
            "errors": errors
        }, status=400)

    try:
        sales_card = DomesticSalesCard.objects.create(
            division=data.get('division', ''),
            sales_type=data.get('sales_type', ''),
            sales_type_description=data.get('sales_type_description', ''),
            pending_show=data.get('pending_show', False),
            created_by=request.user.username,
            updated_by=request.user.username,
        )

        return JsonResponse({
            "success": True,
            "message": "Sales card created successfully",
            "id": sales_card.id,
            "data": {
                'id': sales_card.id,
                'division': sales_card.division,
                'sales_type': sales_card.sales_type,
                'pending_show': sales_card.pending_show,
            }
        }, status=201)
    except Exception as e:
        return JsonResponse({
            "success": False,
            "message": f"Error creating sales card: {str(e)}",
            "errors": {}
        }, status=500)


def sales_update_api(request, id):
    """Update an existing sales card"""
    if request.method != 'PUT':
        return JsonResponse({
            "success": False,
            "message": "Update requires PUT method",
            "errors": {}
        }, status=405)

    try:
        sales_card = DomesticSalesCard.objects.get(id=id)
    except DomesticSalesCard.DoesNotExist:
        return JsonResponse({
            "success": False,
            "message": f"Sales card with ID {id} not found",
            "errors": {}
        }, status=404)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({
            "success": False,
            "message": "Invalid JSON",
            "errors": {}
        }, status=400)

    try:
        sales_card.division = data.get('division', sales_card.division)
        sales_card.sales_type = data.get('sales_type', sales_card.sales_type)
        sales_card.sales_type_description = data.get('sales_type_description', sales_card.sales_type_description)
        sales_card.pending_show = data.get('pending_show', sales_card.pending_show)
        sales_card.save()

        return JsonResponse({
            "success": True,
            "message": "Sales card updated successfully",
            "id": sales_card.id,
            "data": {
                'id': sales_card.id,
                'division': sales_card.division,
                'sales_type': sales_card.sales_type,
                'pending_show': sales_card.pending_show,
            }
        })
    except Exception as e:
        return JsonResponse({
            "success": False,
            "message": f"Error updating sales card: {str(e)}",
            "errors": {}
        }, status=500)


def sales_detail_api(request, id):
    """Get a single sales card detail"""
    try:
        sales_card = DomesticSalesCard.objects.get(id=id)
        return JsonResponse({
            "success": True,
            "data": {
                'id': sales_card.id,
                'division': sales_card.division,
                'sales_type': sales_card.sales_type,
                'sales_type_description': sales_card.sales_type_description,
                'pending_show': sales_card.pending_show,
                'created_date': sales_card.created_at.isoformat(),
                'updated_at': sales_card.updated_at.isoformat(),
            }
        })
    except DomesticSalesCard.DoesNotExist:
        return JsonResponse({
            "success": False,
            "message": f"Sales card with ID {id} not found",
            "errors": {}
        }, status=404)


def sales_delete_api(request, id):
    """Delete a sales card"""
    if request.method != 'DELETE':
        return JsonResponse({
            "success": False,
            "message": "Delete requires DELETE method",
            "errors": {}
        }, status=405)

    try:
        sales_card = DomesticSalesCard.objects.get(id=id)
        sales_type = sales_card.sales_type
        sales_card.soft_delete(request.user.username)

        return JsonResponse({
            "success": True,
            "message": f"Sales card '{sales_type}' deleted successfully"
        })
    except DomesticSalesCard.DoesNotExist:
        return JsonResponse({
            "success": False,
            "message": f"Sales card with ID {id} not found",
            "errors": {}
        }, status=404)
    except Exception as e:
        return JsonResponse({
            "success": False,
            "message": f"Error deleting sales card: {str(e)}",
            "errors": {}
        }, status=500)


def sales_upload_api(request):
    """Handle bulk upload of sales cards (CSV/Excel)"""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Upload must use POST'}, status=405)

    file_obj = request.FILES.get('file')
    if not file_obj:
        return JsonResponse({'success': False, 'message': 'No file uploaded'}, status=400)

    try:
        rows = _read_uploaded_location_rows(file_obj, file_obj.name)
    except ValueError as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)
    except Exception:
        return JsonResponse({'success': False, 'message': 'Could not parse uploaded file'}, status=400)

    preview_rows = _build_sales_preview(rows)
    token = secrets.token_urlsafe(16)
    request.session['sales_upload_preview'] = {
        'token': token,
        'rows': preview_rows,
        'created_at': timezone.now().isoformat(),
    }
    request.session.modified = True

    return JsonResponse({
        'success': True,
        'message': 'File parsed successfully',
        'token': token,
        'rows': preview_rows,
        'count': len(preview_rows),
    })


def sales_preview_api(request):
    """Get the preview of uploaded sales data"""
    preview = request.session.get('sales_upload_preview')
    if not preview:
        return JsonResponse({'success': False, 'message': 'No upload preview available'}, status=404)

    return JsonResponse({
        'success': True,
        'token': preview['token'],
        'rows': preview['rows'],
        'count': len(preview['rows']),
    })


def sales_confirm_api(request):
    """Confirm and import previewed sales data"""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Confirm must use POST'}, status=405)

    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid JSON payload'}, status=400)

    token = payload.get('token')
    preview = request.session.get('sales_upload_preview')
    if not preview or preview.get('token') != token:
        return JsonResponse({'success': False, 'message': 'Preview token not found or expired'}, status=400)

    imported = 0
    for row in preview['rows']:
        if row['status'] != 'ok':
            continue
        data = row['data']
        pending = str(data.get('pending_show', 'false')).strip().lower() in ('pending', 'true', 'yes', '1')
        # Revive a soft-deleted card (same division + sales_type) and overwrite; else create.
        existing = DomesticSalesCard.all_objects.filter(
            division__iexact=data.get('division', ''),
            sales_type__iexact=data.get('sales_type', ''),
            is_deleted=True,
        ).first()
        if existing:
            existing.division = data.get('division', '')
            existing.sales_type = data.get('sales_type', '')
            existing.sales_type_description = data.get('sales_type_description', '')
            existing.pending_show = pending
            existing.is_deleted = False
            existing.deleted_by = None
            existing.deleted_at = None
            existing.save()
        else:
            DomesticSalesCard.objects.create(
                division=data.get('division', ''),
                sales_type=data.get('sales_type', ''),
                sales_type_description=data.get('sales_type_description', ''),
                pending_show=pending,
            )
        imported += 1

    request.session.pop('sales_upload_preview', None)
    request.session.modified = True

    return JsonResponse({
        'success': True,
        'imported': imported,
        'skipped': len(preview['rows']) - imported,
        'total': len(preview['rows']),
    })


def _build_sales_preview(rows):
    """Build preview for sales upload"""
    preview_rows = []

    for idx, raw in enumerate(rows, start=2):
        data = {
            'division': (raw.get('division') or '').strip(),
            'sales_type': (raw.get('sales_type') or '').strip(),
            'sales_type_description': (raw.get('sales_type_description') or '').strip(),
            'pending_show': (raw.get('pending_show') or 'false').strip(),
        }
        errors = []

        if not data['division']:
            errors.append('Missing division')
        elif not DivisionMaster.objects.filter(
            division__iexact=data['division'], is_deleted=False
        ).filter(code=101).exists():
            errors.append('Division not in Division Master')
        if not data['sales_type']:
            errors.append('Missing sales_type')

        if errors:
            status = 'error'
            message = '; '.join(errors)
        else:
            status = 'ok'
            message = ''

        preview_rows.append({
            'row': idx,
            'status': status,
            'message': message,
            'data': data,
        })

    return preview_rows


# ─────────────────────────────────────────────
# LOCATION MASTER APIs
# ─────────────────────────────────────────────
def location_list_api(request):
    """List all locations with pagination and filtering"""
    search = request.GET.get('search', '').strip()
    zone = request.GET.get('zone', '').strip()
    page = int(request.GET.get('page', 1))
    per_page = int(request.GET.get('per_page', 15))

    queryset = PincodeMaster.objects.all()

    # Filter by search
    if search:
        queryset = queryset.filter(
            Q(name__icontains=search) |
            Q(location__icontains=search) |
            Q(city__icontains=search) |
            Q(pincode__icontains=search) |
            Q(courier_code__icontains=search) |
            Q(courier_name__icontains=search)

        )

    # Filter by zone
    if zone:
        queryset = queryset.filter(zone=zone)

    # Get total count before pagination
    total_count = queryset.count()

    # Pagination
    start = (page - 1) * per_page
    end = start + per_page
    locations = queryset.order_by('-updated_at')[start:end]

    # Serialize locations
    data = []
    for loc in locations:
        data.append({
            'id': loc.id,
            'name': loc.name,
            'location': loc.location,
            'state': loc.state,
            'state_name': loc.state_name,
            'zone': loc.zone,
            'pincode': loc.pincode,
            'courier_code': loc.courier_code,
            'courier_name': loc.courier_name,
            'mode': loc.mode,
            'service_type': loc.service_type,
            'tat': loc.tat,
            'rate': str(loc.rate),
            'min_weight': str(loc.min_weight) if loc.min_weight else None,
            'oda_nonoda': loc.oda_nonoda,
            'is_active': loc.is_active,
            'notes': loc.notes,
            'created_at': loc.created_at.isoformat(),
            'updated_at': loc.updated_at.isoformat(),
        })

    # Get stats
    stats = {
        'total': queryset.count(),
        'active': queryset.filter(is_active=True).count(),
        'zones': queryset.values('zone').distinct().count(),
        'states': queryset.values('state_name').distinct().count(),
    }

    return JsonResponse({
        "success": True,
        "count": len(data),
        "total": total_count,
        "page": page,
        "per_page": per_page,
        "data": data,
        "stats": stats
    })


def _zone_for_state(state):
    """
    The zone the State & Zone Master gives `state`, or None.

    None when the state is unknown or has no zone yet; the caller then keeps
    the zone it was given, so a state still waiting for its zone behaves
    exactly as before the two masters were merged.
    """
    if not state:
        return None
    return (StateMaster.objects.filter(state__iexact=state.strip())
            .exclude(zone='').values_list('zone', flat=True).first())


def location_create_api(request):
    """Create a new location record"""
    if request.method != 'POST':
        return JsonResponse({
            "success": False,
            "message": "Create requires POST method",
            "errors": {}
        }, status=405)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({
            "success": False,
            "message": "Invalid JSON",
            "errors": {}
        }, status=400)

    # The zone follows the state (State & Zone Master), whatever was sent.
    data['zone'] = _zone_for_state(data.get('state')) or data.get('zone')

    # Validation
    errors = {}
    # courier_code, not courier_name: the code identifies the courier and the
    # name is filled in from it below, so asking for the name would be asking
    # for something the server is about to overwrite.
    required_fields = ['name', 'state', 'courier_code', 'pincode', 'tat', 'rate', 'zone', 'mode', 'oda_nonoda']
    for field in required_fields:
        if not data.get(field):
            errors[field] = ['This field is required']

    courier_name = ''
    if data.get('courier_code'):
        courier_name, courier_error = _resolve_courier_name(data['courier_code'])
        if courier_error:
            errors['courier_code'] = [courier_error]

    if errors:
        return JsonResponse({
            "success": False,
            "message": "Validation failed",
            "errors": errors
        }, status=400)

    try:
        fields = dict(
            name=data.get('name', ''),
            location=data.get('location') or data.get('name', ''),
            state=data.get('state', ''),
            state_name=data.get('state_name') or data.get('state', ''),
            zone=data.get('zone', ''),
            pincode=data.get('pincode', ''),
            courier_code=data.get('courier_code', ''),
            courier_name=courier_name,
            mode=data.get('mode', ''),
            service_type=data.get('service_type', ''),
            tat=int(data.get('tat', 0)),
            rate=float(data.get('rate', 0)),
            min_weight=float(data.get('min_weight', 0)) if data.get('min_weight') else None,
            oda_nonoda=data.get('oda_nonoda', ''),
            is_active=data.get('is_active', True),
            notes=data.get('notes', ''),
        )
        # A soft-deleted match is left untouched (is_deleted stays True); a new
        # active row is inserted. Active duplicates are blocked by the partial
        # unique constraint.
        location = PincodeMaster.objects.create(**fields)

        return JsonResponse({
            "success": True,
            "message": "Location created successfully",
            "id": location.id,
            "data": {
                'id': location.id,
                'name': location.name,
                'location': location.location,
                'state_name': location.state_name,
                'zone': location.zone,
                'pincode': location.pincode,
                'is_active': location.is_active,
            }
        }, status=201)
    except Exception as e:
        return JsonResponse({
            "success": False,
            "message": f"Error creating location: {str(e)}",
            "errors": {}
        }, status=500)


def location_update_api(request, id):
    """Update an existing location record"""
    if request.method != 'PUT':
        return JsonResponse({
            "success": False,
            "message": "Update requires PUT method",
            "errors": {}
        }, status=405)

    try:
        location = PincodeMaster.objects.get(id=id)
    except PincodeMaster.DoesNotExist:
        return JsonResponse({
            "success": False,
            "message": f"Location with ID {id} not found",
            "errors": {}
        }, status=404)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({
            "success": False,
            "message": "Invalid JSON",
            "errors": {}
        }, status=400)

    # Same rule as create: a changed code re-decides the name, and a code the
    # master does not know is refused rather than stored.
    if data.get('courier_code'):
        resolved_name, courier_error = _resolve_courier_name(data['courier_code'])
        if courier_error:
            return JsonResponse({
                "success": False,
                "message": "Validation failed",
                "errors": {'courier_code': [courier_error]},
            }, status=400)
        data['courier_name'] = resolved_name

    try:
        # Update the location record
        location.name = data.get('name', location.name)
        location.location = data.get('location') or data.get('name', location.location)
        location.state = data.get('state', location.state)
        location.state_name = data.get('state_name') or data.get('state', location.state_name)
        # The zone follows the state (State & Zone Master), whatever was sent.
        location.zone = (_zone_for_state(location.state)
                         or data.get('zone', location.zone))
        location.pincode = data.get('pincode', location.pincode)
        location.courier_code = data.get('courier_code', location.courier_code)
        location.courier_name = data.get('courier_name', location.courier_name)
        location.mode = data.get('mode', location.mode)
        location.service_type = data.get('service_type', location.service_type)

        if data.get('tat') is not None:
            location.tat = int(data.get('tat'))
        if data.get('rate') is not None:
            location.rate = float(data.get('rate'))
        if data.get('min_weight') is not None:
            location.min_weight = float(data.get('min_weight')) if data.get('min_weight') else None

        location.oda_nonoda = data.get('oda_nonoda', location.oda_nonoda)
        location.is_active = data.get('is_active', location.is_active)
        location.notes = data.get('notes', location.notes)

        location.save()

        return JsonResponse({
            "success": True,
            "message": "Location updated successfully",
            "id": location.id,
            "data": {
                'id': location.id,
                'name': location.name,
                'location': location.location,
                'state_name': location.state_name,
                'zone': location.zone,
                'pincode': location.pincode,
                'is_active': location.is_active,
            }
        })
    except Exception as e:
        return JsonResponse({
            "success": False,
            "message": f"Error updating location: {str(e)}",
            "errors": {}
        }, status=500)


def location_delete_api(request, id):
    """Delete a location record"""
    if request.method != 'DELETE':
        return JsonResponse({
            "success": False,
            "message": "Delete requires DELETE method",
            "errors": {}
        }, status=405)

    try:
        location = PincodeMaster.objects.get(id=id)
        location_name = location.location
        location.soft_delete(request.user.username)

        return JsonResponse({
            "success": True,
            "message": f"Location '{location_name}' deleted successfully"
        })
    except PincodeMaster.DoesNotExist:
        return JsonResponse({
            "success": False,
            "message": f"Location with ID {id} not found",
            "errors": {}
        }, status=404)
    except Exception as e:
        return JsonResponse({
            "success": False,
            "message": f"Error deleting location: {str(e)}",
            "errors": {}
        }, status=500)


def _read_uploaded_location_rows(file_obj, filename):
    filename = filename or ''
    ext = filename.split('.')[-1].lower()

    if ext == 'csv':
        text = file_obj.read().decode('utf-8-sig', errors='replace')
        reader = csv.DictReader(io.StringIO(text))
        rows = []
        for row in reader:
            rows.append({
                (k or '').strip().lower(): (v or '').strip()
                for k, v in row.items()
            })
        return rows

    if ext in ('xlsx', 'xls'):
        wb = load_workbook(filename=io.BytesIO(file_obj.read()), read_only=True, data_only=True)
        ws = wb.active
        rows = []
        headers = [str(cell).strip().lower() if cell is not None else '' for cell in next(ws.iter_rows(min_row=1, max_row=1, values_only=True))]
        for row in ws.iter_rows(min_row=2, values_only=True):
            if not any(row):
                continue
            rows.append({
                headers[i] if i < len(headers) else f'col_{i}': str(value).strip() if value is not None else ''
                for i, value in enumerate(row)
            })
        return rows

    raise ValueError(f'Unsupported file type: {ext}')


def _normalize_location_row(row):
    def norm(value):
        return (value or '').strip()

    return {
        'name': norm(row.get('name') or row.get('location')),
        'state': norm(row.get('state')),
        'zone': norm(row.get('zone')),
        'courier_code': norm(row.get('courier_code')),
        'courier_name': norm(row.get('courier_name')),
        'mode': norm(row.get('mode')),
        'rate': norm(row.get('rate')),
        'tat': norm(row.get('tat')),
        'oda_nonoda': norm(row.get('oda_nonoda')),
        'pincode': norm(row.get('pincode')),
        'service_type': norm(row.get('service_type')),
        'min_weight': norm(row.get('min_weight')),
        'is_active': norm(row.get('is_active')),
    }


def _resolve_courier_name(code):
    """
    (name, error) for one courier code — the single-form counterpart of the
    upload's _canonical_courier.

    The form asks for the code and treats the name as display text, so the
    name it saves has to come from the same place the upload's does. The
    unique constraint is on (name, pincode, courier_code, mode), so a
    mistyped name no longer splits one location into two — but it would still
    store two spellings of one courier, which is what this prevents.

    A direct query rather than the preloaded map: this is one row, not
    600,000, and loading the whole master to answer one question would be the
    more expensive mistake.
    """
    names = list(CourierMaster.objects
                 .filter(is_deleted=False, courier_code__iexact=code)
                 .values_list('courier_name', flat=True))
    if not names:
        return None, "Courier code '%s' not in Courier Master" % code
    if len({n.strip().lower() for n in names}) > 1:
        return None, ("Courier code '%s' is in the Courier Master under more "
                      "than one name, so the name cannot be determined from "
                      "the code — fix the Courier Master first" % code)
    return names[0].strip(), None


def _location_incoming_values(data):
    """
    DB-writable values derived from one uploaded row.

    Excludes the key fields name/pincode/mode, and notes, which the upload
    never carries. courier_code is a key field but is listed anyway: a row
    matched case-insensitively can still be stored in a different case, and
    writing it back normalises the stored value to what the sheet says.

    courier_name is here BECAUSE it is no longer a key field. While it was
    one, it was written on insert and never touched again — which was
    harmless only because a change to it produced a different row entirely.
    Now that the code owns identity, the name is ordinary data and has to
    follow the Courier Master when that master is restyled.
    """
    return {
        'location': data.get('name') or data.get('location', ''),
        'courier_name': data.get('courier_name', ''),
        'state': data.get('state', ''),
        'state_name': data.get('state_name') or data.get('state', ''),
        'zone': data.get('zone', ''),
        'courier_code': data.get('courier_code', ''),
        'service_type': data.get('service_type', ''),
        'tat': int(data['tat']) if (data.get('tat') or '').isdigit() else 0,
        'rate': float(data['rate']) if data.get('rate') else 0.0,
        'min_weight': float(data['min_weight']) if data.get('min_weight') else None,
        'oda_nonoda': data.get('oda_nonoda', ''),
        'is_active': str(data.get('is_active', 'true')).lower() == 'true',
    }


def _location_row_differs(incoming, obj):
    """True if any non-key field on the uploaded row differs from the existing record."""
    for field, val in incoming.items():
        cur = getattr(obj, field, None)
        if field in ('rate', 'tat'):
            if float(cur or 0) != float(val or 0):
                return True
        elif field == 'min_weight':
            a = None if cur is None else float(cur)
            b = None if val is None else float(val)
            if a != b:
                return True
        elif field == 'is_active':
            if bool(cur) != bool(val):
                return True
        else:
            if (cur or '') != (val or ''):
                return True
    return False


def _build_location_preview(rows):
    # The same two structures the background import validates against, built
    # once here instead of a query per row. Imported locally because
    # location_import imports this module back.
    from .services.location_import import _courier_maps
    courier_names, courier_ambiguous = _courier_maps()
    state_zones = _state_zone_map()

    seen_keys = set()
    preview_rows = []

    for idx, raw in enumerate(rows, start=2):
        data = _normalize_location_row(raw)
        errors = []

        # The zone follows the state: the State & Zone Master's zone replaces
        # whatever the sheet says, so the column may be left empty. A state
        # with no zone there yet keeps the row's own zone, checked as before.
        data['zone'] = state_zones.get(data['state'].lower()) or data['zone']

        if not data['name']:
            errors.append('Missing name')

        # Pincode — required, exactly 6 digits, numbers only
        if not data['pincode']:
            errors.append('Missing pincode')
        else:
            pin = data['pincode']
            if pin.endswith('.0'):      # tolerate Excel numeric cells (380001.0)
                pin = pin[:-2]
            if not (pin.isdigit() and len(pin) == 6):
                errors.append("Pincode '%s' must be exactly 6 digits (numbers only)" % data['pincode'])
            # Canonical from here on, after the message above has quoted what
            # was actually typed. The duplicate key and the existing-record
            # lookup below both compare on pincode, and the import stores the
            # stripped value — so leaving '380001.0' in place here made the
            # preview miss every stored '380001' and report a create where the
            # import correctly performs an update.
            data['pincode'] = pin

        # TAT — whole number of days
        if data['tat'] and not data['tat'].replace('.0', '').isdigit():
            errors.append("Invalid tat '%s' (must be a whole number)" % data['tat'])

        # Rate — a non-negative number
        if data['rate']:
            try:
                if float(data['rate']) < 0:
                    errors.append("Rate '%s' cannot be negative" % data['rate'])
            except ValueError:
                errors.append("Invalid rate '%s' (must be a number)" % data['rate'])

        # Min weight — a non-negative number (optional)
        if data['min_weight']:
            try:
                if float(data['min_weight']) < 0:
                    errors.append("Min weight '%s' cannot be negative" % data['min_weight'])
            except ValueError:
                errors.append("Invalid min weight '%s' (must be a number)" % data['min_weight'])

        # Courier: the code decides. A name that disagrees with the master is
        # corrected below rather than failing the row, so only a missing,
        # unknown or ambiguous code can reject one — same rule as _validate.
        if not data['courier_code']:
            errors.append('Missing courier code')
        elif data['courier_code'].lower() in courier_ambiguous:
            errors.append("Courier code '%s' is in the Courier Master under "
                          "more than one name, so the name cannot be "
                          "determined from the code — fix the Courier Master "
                          "first" % data['courier_code'])
        elif data['courier_code'].lower() not in courier_names:
            errors.append("Courier code '%s' not in Courier Master"
                          % data['courier_code'])
        else:
            # Before the duplicate key is built, which includes courier_name.
            canonical = courier_names[data['courier_code'].lower()]
            if canonical != data['courier_name']:
                data['courier_name'] = canonical

        # Zone validation — the zone must exist in the Zone Master.
        if not data['zone']:
            errors.append('Missing zone')
        elif not ZoneMaster.objects.filter(zone__iexact=data['zone']).exists():
            errors.append("Zone '%s' not in Zone Master" % data['zone'])

        # Mode validation — the mode must exist in the Mode Master.
        if not data['mode']:
            errors.append('Missing mode')
        elif not ModeMaster.objects.filter(mode__iexact=data['mode']).exists():
            errors.append("Mode '%s' not in Mode Master" % data['mode'])

        # State validation — the state must exist in the State Master.
        if not data['state']:
            errors.append('Missing state')
        elif not StateMaster.objects.filter(state__iexact=data['state']).exists():
            errors.append("State '%s' not in State Master" % data['state'])

        # Duplicate = name + pincode + courier_code + mode all match.
        # The code, not the name: see _key in services.location_import.
        dup_key = (
            data['name'].lower(),
            data['pincode'].lower(),
            data['courier_code'].lower(),
            data['mode'].lower(),
        )
        duplicate_in_file = bool(data['pincode']) and dup_key in seen_keys
        if data['pincode']:
            seen_keys.add(dup_key)

        existing_obj = None
        if data['pincode']:
            existing_obj = PincodeMaster.objects.filter(
                name__iexact=data['name'],
                pincode=data['pincode'],
                courier_code__iexact=data['courier_code'],
                mode__iexact=data['mode'],
            ).first()

        if errors:
            status = 'error'
            message = '; '.join(errors)
        elif duplicate_in_file:
            # Same key (name + pincode + courier_name + mode) repeated within this file.
            status = 'duplicate'
            message = 'Duplicate row in file'
        elif existing_obj is not None:
            # Key matches an existing record — update only if other data changed.
            if _location_row_differs(_location_incoming_values(data), existing_obj):
                status = 'update'
                message = 'Will update existing record'
            else:
                status = 'duplicate'
                message = 'Already exists (no change)'
        else:
            status = 'ok'
            message = ''

        preview_rows.append({
            'row': idx,
            'status': status,
            'message': message,
            'data': data,
        })

    return preview_rows


def location_upload_api(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Upload must use POST'}, status=405)

    file_obj = request.FILES.get('file')
    if not file_obj:
        return JsonResponse({'success': False, 'message': 'No file uploaded'}, status=400)

    try:
        rows = _read_uploaded_location_rows(file_obj, file_obj.name)
    except ValueError as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)
    except Exception:
        return JsonResponse({'success': False, 'message': 'Could not parse uploaded file'}, status=400)

    # Past a certain size the preview stops being useful and starts being the
    # problem: 688,550 rows is 260 MB of JSON into one session row and the same
    # again to the browser, after minutes of validation the gateway will not
    # wait for. Those go to a background job the page can watch instead.
    # Everything smaller keeps the review-before-import flow unchanged.
    #
    # The background job is ALWAYS a check first — dry_run, writing nothing.
    # A large sheet used to import itself the moment it finished uploading,
    # which meant the one flow where a mistake is most expensive was also the
    # only flow with no chance to look at it. The page shows what the check
    # found and calls location_commit_api when the user decides to go ahead.
    limit = getattr(settings, 'LOCATION_SYNC_MAX_ROWS', 5000)
    if len(rows) > limit:
        return _start_location_background_import(request, file_obj, len(rows),
                                                 dry_run=True)

    preview_rows = _build_location_preview(rows)
    token = secrets.token_urlsafe(16)
    request.session['location_upload_preview'] = {
        'token': token,
        'rows': preview_rows,
        'created_at': timezone.now().isoformat(),
    }
    request.session.modified = True

    has_rejects = any(r['status'] == 'error' for r in preview_rows)
    return JsonResponse({
        'success': True,
        'message': 'File parsed successfully',
        'token': token,
        'rows': preview_rows,
        'count': len(preview_rows),
        # Same workbook the background check offers, built from this preview.
        'rejects_url': (reverse('logistics:location_preview_rejects_download')
                        if has_rejects else None),
    })


def _start_location_background_import(request, file_obj, row_count, dry_run=False):
    """
    Hand a large sheet to a worker and give the page something to poll.

    The file is saved first: the job outlives this request, and re-reading it
    from disk is what lets the import survive the user closing the tab.
    """
    from .tasks import dispatch_location_upload

    file_obj.seek(0)
    upload = LocationUpload.objects.create(
        original_name=file_obj.name[:255],
        total_rows=row_count,
        status=LocationUpload.Status.PENDING,
        phase=LocationUpload.Phase.QUEUED,
        dry_run=dry_run,
    )
    upload.file.save(file_obj.name, file_obj, save=True)

    username = getattr(request.user, 'username', None)
    mode = dispatch_location_upload(upload.pk, username)

    return JsonResponse({
        'success': True,
        'mode': 'background',
        'dispatch': mode,
        'upload_id': upload.pk,
        'count': row_count,
        'dry_run': dry_run,
        'message': (
            ('Checking %s rows — nothing is written until you press Import.'
             % f'{row_count:,}') if dry_run else
            ('Importing %s rows. You can leave this page open to watch it, '
             'or come back later — it keeps running.'
             % f'{row_count:,}')
        ),
    })


@_lp_api_require('super', 'admin')
def location_upload_status_api(request, pk):
    """Progress for one background import — polled by the upload screen."""
    # Local, like _courier_maps above: location_import imports this module
    # back, so the two only meet inside a call.
    from .services.location_import import SAMPLE_LIMIT

    upload = LocationUpload.objects.filter(pk=pk).first()
    if upload is None:
        return JsonResponse({'success': False, 'message': 'Upload not found'},
                            status=404)

    return JsonResponse({
        'success': True,
        'upload_id': upload.pk,
        'status': upload.status,
        'phase': upload.phase,
        'phase_label': upload.get_phase_display(),
        'progress_pct': upload.progress_pct,
        'processed_rows': upload.processed_rows,
        'total_rows': upload.total_rows,
        'created': upload.created_count,
        'updated': upload.updated_count,
        'unchanged': upload.unchanged_count,
        'duplicates': upload.duplicate_count,
        'errors': upload.error_count,
        'message': upload.message or '',
        'running': upload.is_running,
        'seconds': upload.duration_seconds,
        'dry_run': upload.dry_run,
        # Present only once the job has finished and something was rejected.
        'rejects_url': (
            reverse('logistics:location_rejects_download', args=[upload.pk])
            if upload.rejects_file else None
        ),
        # The duplicates and rejects the check found, for the review table.
        # Only on a finished check — during the run the list is still filling
        # and a half-built table reads as a result.
        'sample_rows': (
            upload.sample_rows
            if (upload.dry_run and not upload.is_running) else []
        ),
        'sample_total': (upload.updated_count + upload.duplicate_count
                         + upload.error_count),
        'sample_limit': SAMPLE_LIMIT,
        # A finished check with something worth writing is the only state the
        # Import button may appear in. Committing twice is stopped here as
        # well as in the button, because the button is not the only caller.
        'can_commit': bool(
            upload.dry_run
            and upload.status == LocationUpload.Status.COMPLETED
            and (upload.created_count or upload.updated_count)
            and not upload.commits.exclude(
                status=LocationUpload.Status.FAILED).exists()
        ),
        'writable': upload.created_count + upload.updated_count,
    })


@_lp_api_require('super', 'admin')
def location_commit_api(request, pk):
    """
    Turn a finished check into the real import.

    The file is already on disk from the check, so nothing is re-uploaded —
    a second job is created against the same file with dry_run off. Re-reading
    and re-validating costs one more pass, which is the price of not holding
    600,000 decided rows in memory between two requests; the alternative is a
    result set larger than the file it came from.

    Refuses anything but a completed check, and refuses a second commit of the
    same one, so a double-click cannot import a sheet twice.
    """
    if request.method != 'POST':
        return JsonResponse({'success': False,
                             'message': 'Commit must use POST'}, status=405)

    check = LocationUpload.objects.filter(pk=pk).first()
    if check is None:
        return JsonResponse({'success': False,
                             'message': 'Upload not found'}, status=404)
    if not check.dry_run:
        return JsonResponse({'success': False,
                             'message': 'That upload was already an import, '
                                        'not a check.'}, status=400)
    if check.status != LocationUpload.Status.COMPLETED:
        return JsonResponse({'success': False,
                             'message': 'The check has not finished yet.'},
                            status=409)

    existing = check.commits.exclude(
        status=LocationUpload.Status.FAILED).first()
    if existing is not None:
        return JsonResponse({
            'success': False,
            'message': 'This file has already been imported.',
            'upload_id': existing.pk,
        }, status=409)

    if not (check.created_count or check.updated_count):
        return JsonResponse({'success': False,
                             'message': 'The check found nothing to write.'},
                            status=400)

    from .tasks import dispatch_location_upload

    # Points at the same stored file rather than copying it: two rows, one
    # file, and the check keeps its own record of what it found.
    job = LocationUpload.objects.create(
        file=check.file.name,
        original_name=check.original_name,
        total_rows=check.total_rows,
        status=LocationUpload.Status.PENDING,
        phase=LocationUpload.Phase.QUEUED,
        dry_run=False,
        source_upload=check,
    )

    username = getattr(request.user, 'username', None)
    mode = dispatch_location_upload(job.pk, username)

    return JsonResponse({
        'success': True,
        'upload_id': job.pk,
        'dispatch': mode,
        'message': 'Importing %s rows.' % f'{check.created_count + check.updated_count:,}',
    })


@_lp_require('super', 'admin')
def location_rejects_download(request, pk):
    """
    The rejected rows of one import, as a workbook.

    A count tells someone there is a problem; this tells them which rows and
    why, in a file they can fix and send straight back.
    """
    upload = LocationUpload.objects.filter(pk=pk).first()
    if upload is None or not upload.rejects_file:
        raise Http404('No rejected rows were recorded for that upload.')

    return FileResponse(
        upload.rejects_file.open('rb'),
        as_attachment=True,
        filename='rejected_rows_%s.xlsx' % upload.pk,
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )


def location_preview_rejects_download(request):
    """
    The rejected rows of the preview in this session, as a workbook.

    The small-sheet counterpart of location_rejects_download: same columns,
    built from the rows the preview already decided, so nothing is re-read.
    """
    from .services.location_import import _RejectSheet

    preview = request.session.get('location_upload_preview') or {}
    rejects = _RejectSheet()
    for r in preview.get('rows', []):
        if r.get('status') == 'error':
            rejects.add(r.get('row'), r.get('message', ''), r.get('data') or {})
    if rejects.book is None:
        raise Http404('No rejected rows in the current preview.')

    buffer = io.BytesIO()
    rejects.book.save(buffer)
    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = 'attachment; filename="rejected_rows.xlsx"'
    return response


def location_preview_api(request):
    preview = request.session.get('location_upload_preview')
    if not preview:
        return JsonResponse({'success': False, 'message': 'No upload preview available'}, status=404)

    return JsonResponse({
        'success': True,
        'token': preview['token'],
        'rows': preview['rows'],
        'count': len(preview['rows']),
    })


def location_confirm_api(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Confirm must use POST'}, status=405)

    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid JSON payload'}, status=400)

    token = payload.get('token')
    preview = request.session.get('location_upload_preview')
    if not preview or preview.get('token') != token:
        return JsonResponse({'success': False, 'message': 'Preview token not found or expired'}, status=400)

    created = 0
    updated = 0
    # One transaction: a row that fails part-way through leaves nothing
    # written, rather than half the file imported and the preview still live.
    try:
        with transaction.atomic():
            for row in preview['rows']:
                if row['status'] not in ('ok', 'update'):
                    continue
                data = row['data']
                values = _location_incoming_values(data)

                # Match ACTIVE rows only. A soft-deleted match is ignored, so a new
                # active row is inserted and the deleted twin keeps is_deleted=True.
                obj = PincodeMaster.objects.filter(
                    name__iexact=data.get('name', ''),
                    pincode=data['pincode'],
                    courier_code__iexact=data.get('courier_code', ''),
                    mode__iexact=data.get('mode', ''),
                ).first()

                if obj is not None:
                    # Active match -> update only the non-key fields.
                    for field, value in values.items():
                        setattr(obj, field, value)
                    obj.save()
                    updated += 1
                else:
                    PincodeMaster.objects.create(
                        name=data.get('name', ''),
                        pincode=data['pincode'],
                        mode=data.get('mode', ''),
                        **values,
                    )
                    created += 1
    except Exception as exc:                      # noqa: BLE001 — reported to the page
        logger.exception('Location confirm import failed')
        return JsonResponse({
            'success': False,
            'message': 'Import failed — nothing was saved. %s: %s'
                       % (type(exc).__name__, exc),
        }, status=500)

    imported = created + updated
    request.session.pop('location_upload_preview', None)
    request.session.modified = True

    return JsonResponse({
        'success': True,
        'imported': imported,
        'created': created,
        'updated': updated,
        'skipped': len(preview['rows']) - imported,
        'total': len(preview['rows']),
    })


# ─────────────────────────────────────────────
# COURIER MASTER
# ─────────────────────────────────────────────
@_lp_require('super', 'admin')
@uses_components("data_table", "adv_filter", "modal", "master_page")
def courier_master_list(request):
    return render(request, 'logistics_performance/courier_master.html', {})


def courier_list_api(request):
    """List all couriers with pagination and search."""
    search = request.GET.get('search', '').strip()
    page = int(request.GET.get('page', 1))
    per_page = int(request.GET.get('per_page', 15))

    queryset = CourierMaster.objects.all()
    if search:
        queryset = queryset.filter(
            Q(courier_code__icontains=search) | Q(courier_name__icontains=search)
        )

    total_count = queryset.count()
    start = (page - 1) * per_page
    end = start + per_page
    couriers = queryset.order_by('-updated_at')[start:end]

    data = []
    for c in couriers:
        data.append({
            'id': c.id,
            'courier_code': c.courier_code,
            'courier_name': c.courier_name,
            'created_at': c.created_at.isoformat(),
            'updated_at': c.updated_at.isoformat(),
        })

    stats = {
        'total': total_count,
        'codes': queryset.values('courier_code').distinct().count(),
        'names': queryset.values('courier_name').distinct().count(),
    }

    return JsonResponse({
        "success": True,
        "count": len(data),
        "total": total_count,
        "page": page,
        "per_page": per_page,
        "data": data,
        "stats": stats,
    })


def courier_create_api(request):
    """Create a new courier record."""
    if request.method != 'POST':
        return JsonResponse({"success": False, "message": "Create requires POST method", "errors": {}}, status=405)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"success": False, "message": "Invalid JSON", "errors": {}}, status=400)

    errors = {}
    for field in ['courier_code', 'courier_name']:
        if not data.get(field):
            errors[field] = ['This field is required']
    if errors:
        return JsonResponse({"success": False, "message": "Validation failed", "errors": errors}, status=400)

    code = (data.get('courier_code') or '').strip()
    name = (data.get('courier_name') or '').strip()
    if CourierMaster.objects.filter(courier_code__iexact=code, courier_name__iexact=name).exists():
        return JsonResponse({
            "success": False, "message": "This courier already exists",
            "errors": {"courier_code": ["Already exists"]},
        }, status=400)

    try:
        # Revive a soft-deleted match (flag is_deleted back to False) instead of a duplicate insert
        courier = CourierMaster.all_objects.filter(courier_code__iexact=code, courier_name__iexact=name).first()
        if courier:
            courier.courier_code = code
            courier.courier_name = name
            courier.is_deleted = False
            courier.deleted_by = None
            courier.deleted_at = None
            courier.save()
        else:
            courier = CourierMaster.objects.create(courier_code=code, courier_name=name)
        return JsonResponse({
            "success": True, "message": "Courier created successfully", "id": courier.id,
            "data": {'id': courier.id, 'courier_code': courier.courier_code, 'courier_name': courier.courier_name},
        }, status=201)
    except Exception as e:
        return JsonResponse({"success": False, "message": f"Error creating courier: {str(e)}", "errors": {}}, status=500)


def courier_update_api(request, id):
    """Update an existing courier record."""
    if request.method != 'PUT':
        return JsonResponse({"success": False, "message": "Update requires PUT method", "errors": {}}, status=405)

    try:
        courier = CourierMaster.objects.get(id=id)
    except CourierMaster.DoesNotExist:
        return JsonResponse({"success": False, "message": f"Courier with ID {id} not found", "errors": {}}, status=404)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"success": False, "message": "Invalid JSON", "errors": {}}, status=400)

    code = (data.get('courier_code') or courier.courier_code).strip()
    name = (data.get('courier_name') or courier.courier_name).strip()
    if CourierMaster.objects.filter(
        courier_code__iexact=code, courier_name__iexact=name
    ).exclude(id=id).exists():
        return JsonResponse({
            "success": False, "message": "This courier already exists",
            "errors": {"courier_code": ["Already exists"]},
        }, status=400)

    try:
        courier.courier_code = code
        courier.courier_name = name
        courier.save()
        return JsonResponse({
            "success": True, "message": "Courier updated successfully", "id": courier.id,
            "data": {'id': courier.id, 'courier_code': courier.courier_code, 'courier_name': courier.courier_name},
        })
    except Exception as e:
        return JsonResponse({"success": False, "message": f"Error updating courier: {str(e)}", "errors": {}}, status=500)


def courier_delete_api(request, id):
    """Delete a courier record."""
    if request.method != 'DELETE':
        return JsonResponse({"success": False, "message": "Delete requires DELETE method", "errors": {}}, status=405)

    try:
        courier = CourierMaster.objects.get(id=id)
        label = f"{courier.courier_code} - {courier.courier_name}"
        courier.soft_delete(request.user.username)
        return JsonResponse({"success": True, "message": f"Courier '{label}' deleted successfully"})
    except CourierMaster.DoesNotExist:
        return JsonResponse({"success": False, "message": f"Courier with ID {id} not found", "errors": {}}, status=404)
    except Exception as e:
        return JsonResponse({"success": False, "message": f"Error deleting courier: {str(e)}", "errors": {}}, status=500)


def _normalize_courier_row(row):
    def norm(value):
        return (value or '').strip()
    return {
        'courier_code': norm(row.get('courier_code') or row.get('code')),
        'courier_name': norm(row.get('courier_name') or row.get('name')),
    }


def _build_courier_preview(rows):
    seen_keys = set()
    preview_rows = []

    for idx, raw in enumerate(rows, start=2):
        data = _normalize_courier_row(raw)
        errors = []
        if not data['courier_code']:
            errors.append('Missing courier_code')
        if not data['courier_name']:
            errors.append('Missing courier_name')

        dup_key = (data['courier_code'].lower(), data['courier_name'].lower())
        has_key = bool(data['courier_code'] and data['courier_name'])
        duplicate_in_file = has_key and dup_key in seen_keys
        if has_key:
            seen_keys.add(dup_key)

        exists_in_db = False
        if has_key:
            exists_in_db = CourierMaster.objects.filter(
                courier_code__iexact=data['courier_code'],
                courier_name__iexact=data['courier_name'],
            ).exists()

        if errors:
            status = 'error'
            message = '; '.join(errors)
        elif duplicate_in_file:
            status = 'duplicate'
            message = 'Duplicate row in file'
        elif exists_in_db:
            status = 'duplicate'
            message = 'Already exists'
        else:
            status = 'ok'
            message = ''

        preview_rows.append({'row': idx, 'status': status, 'message': message, 'data': data})

    return preview_rows


def courier_upload_api(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Upload must use POST'}, status=405)

    file_obj = request.FILES.get('file')
    if not file_obj:
        return JsonResponse({'success': False, 'message': 'No file uploaded'}, status=400)

    try:
        rows = _read_uploaded_location_rows(file_obj, file_obj.name)
    except ValueError as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)
    except Exception:
        return JsonResponse({'success': False, 'message': 'Could not parse uploaded file'}, status=400)

    preview_rows = _build_courier_preview(rows)
    token = secrets.token_urlsafe(16)
    request.session['courier_upload_preview'] = {
        'token': token,
        'rows': preview_rows,
        'created_at': timezone.now().isoformat(),
    }
    request.session.modified = True

    return JsonResponse({
        'success': True,
        'message': 'File parsed successfully',
        'token': token,
        'rows': preview_rows,
        'count': len(preview_rows),
    })


def courier_preview_api(request):
    preview = request.session.get('courier_upload_preview')
    if not preview:
        return JsonResponse({'success': False, 'message': 'No upload preview available'}, status=404)

    return JsonResponse({
        'success': True,
        'token': preview['token'],
        'rows': preview['rows'],
        'count': len(preview['rows']),
    })


def courier_confirm_api(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Confirm must use POST'}, status=405)

    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid JSON payload'}, status=400)

    token = payload.get('token')
    preview = request.session.get('courier_upload_preview')
    if not preview or preview.get('token') != token:
        return JsonResponse({'success': False, 'message': 'Preview token not found or expired'}, status=400)

    created = 0
    for row in preview['rows']:
        if row['status'] != 'ok':
            continue
        data = row['data']
        existing = CourierMaster.all_objects.filter(
            courier_code__iexact=data['courier_code'],
            courier_name__iexact=data['courier_name'],
        ).first()
        if existing is None:
            CourierMaster.objects.create(
                courier_code=data['courier_code'],
                courier_name=data['courier_name'],
            )
            created += 1
        elif existing.is_deleted:
            existing.courier_code = data['courier_code']
            existing.courier_name = data['courier_name']
            existing.is_deleted = False
            existing.deleted_by = None
            existing.deleted_at = None
            existing.save()
            created += 1
        # active duplicate -> keep current behavior (skip)

    request.session.pop('courier_upload_preview', None)
    request.session.modified = True

    return JsonResponse({
        'success': True,
        'imported': created,
        'created': created,
        'updated': 0,
        'skipped': len(preview['rows']) - created,
        'total': len(preview['rows']),
    })


# ─────────────────────────────────────────────
# DIVISION MASTER  (soft-delete + audit)
# ─────────────────────────────────────────────
def _current_username(request):
    u = getattr(request, 'user', None)
    if u is not None and getattr(u, 'is_authenticated', False):
        return u.get_username() or getattr(u, 'email', '') or ''
    return ''


@_lp_require('super', 'admin')
@uses_components("data_table", "adv_filter", "modal", "master_page")
def division_master_list(request):
    return render(request, 'logistics_performance/division_master.html', {})


def _parse_budget_lc(raw):
    """Budget LC% from user input: (Decimal|None, error|None). Blank is allowed."""
    if raw is None or str(raw).strip() == '':
        return None, None
    try:
        value = Decimal(str(raw).strip().rstrip('%').strip())
    except (InvalidOperation, ValueError):
        return None, 'Budget LC % must be a number'
    if not value.is_finite() or value < 0 or value > 100:
        return None, 'Budget LC % must be between 0 and 100'
    return value.quantize(Decimal('0.01')), None


def _budget_out(value):
    return float(value) if value is not None else None


def division_list_api(request):
    """List non-deleted divisions with pagination and search."""
    search = request.GET.get('search', '').strip()
    page = int(request.GET.get('page', 1))
    per_page = int(request.GET.get('per_page', 15))

    queryset = DivisionMaster.objects.filter(is_deleted=False).filter(code=101)
    if search:
        queryset = queryset.filter(
            Q(companyname__icontains=search) | Q(division__icontains=search)
        )

    total_count = queryset.count()
    start = (page - 1) * per_page
    end = start + per_page
    rows = queryset.order_by('-updated_at')[start:end]

    data = []
    for d in rows:
        data.append({
            'id': d.id,
            'companyname': d.companyname,
            'division': d.division,
            'code': d.code,
            'budget_lc_percent': _budget_out(d.budget_lc_percent),
            'created_by': d.created_by,
            'created_date': d.created_at.isoformat() if d.created_at else None,
            'modified_date': d.updated_at.isoformat() if d.updated_at else None,
        })

    stats = {
        'total': total_count,
        'companies': queryset.exclude(companyname__isnull=True).exclude(companyname='')
                            .values('companyname').distinct().count(),
        'divisions': queryset.values('division').distinct().count(),
    }

    return JsonResponse({
        "success": True, "count": len(data), "total": total_count,
        "page": page, "per_page": per_page, "data": data, "stats": stats,
    })


def division_create_api(request):
    if request.method != 'POST':
        return JsonResponse({"success": False, "message": "Create requires POST method", "errors": {}}, status=405)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"success": False, "message": "Invalid JSON", "errors": {}}, status=400)

    errors = {}
    for field in ['companyname', 'division', 'code']:
        if not data.get(field):
            errors[field] = ['This field is required']
    if errors:
        return JsonResponse({"success": False, "message": "Validation failed", "errors": errors}, status=400)

    cn = (data.get('companyname') or '').strip()
    dv = (data.get('division') or '').strip()
    try:
        cd = int(str(data.get('code')).strip())
    except (TypeError, ValueError):
        return JsonResponse({
            "success": False, "message": "Validation failed",
            "errors": {"code": ["Code must be a number"]},
        }, status=400)
    budget, budget_err = _parse_budget_lc(data.get('budget_lc_percent'))
    if budget_err:
        return JsonResponse({
            "success": False, "message": "Validation failed",
            "errors": {"budget_lc_percent": [budget_err]},
        }, status=400)
    if DivisionMaster.objects.filter(companyname__iexact=cn, division__iexact=dv, code=cd, is_deleted=False).filter(code=101).exists():
        return JsonResponse({
            "success": False, "message": "This division already exists",
            "errors": {"division": ["Already exists"]},
        }, status=400)

    try:
        obj = DivisionMaster.objects.create(
            companyname=cn, division=dv, code=cd, budget_lc_percent=budget,
            created_by=_current_username(request),
        )
        return JsonResponse({
            "success": True, "message": "Division created successfully", "id": obj.id,
            "data": {'id': obj.id, 'companyname': obj.companyname, 'division': obj.division, 'code': obj.code,
                     'budget_lc_percent': _budget_out(obj.budget_lc_percent)},
        }, status=201)
    except Exception as e:
        return JsonResponse({"success": False, "message": f"Error creating division: {str(e)}", "errors": {}}, status=500)


def division_update_api(request, id):
    if request.method != 'PUT':
        return JsonResponse({"success": False, "message": "Update requires PUT method", "errors": {}}, status=405)
    try:
        obj = DivisionMaster.objects.get(id=id, is_deleted=False)
    except DivisionMaster.DoesNotExist:
        return JsonResponse({"success": False, "message": f"Division with ID {id} not found", "errors": {}}, status=404)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"success": False, "message": "Invalid JSON", "errors": {}}, status=400)

    cn = (data.get('companyname') if data.get('companyname') is not None else obj.companyname or '').strip()
    dv = (data.get('division') or obj.division).strip()
    raw_code = data.get('code') if data.get('code') not in (None, '') else obj.code
    try:
        cd = int(str(raw_code).strip())
    except (TypeError, ValueError):
        return JsonResponse({
            "success": False, "message": "Validation failed",
            "errors": {"code": ["Code must be a number"]},
        }, status=400)
    if 'budget_lc_percent' in data:
        budget, budget_err = _parse_budget_lc(data.get('budget_lc_percent'))
        if budget_err:
            return JsonResponse({
                "success": False, "message": "Validation failed",
                "errors": {"budget_lc_percent": [budget_err]},
            }, status=400)
    else:
        budget = obj.budget_lc_percent
    if DivisionMaster.objects.filter(
        companyname__iexact=cn, division__iexact=dv, code=cd, is_deleted=False
    ).filter(code=101).exclude(id=id).exists():
        return JsonResponse({
            "success": False, "message": "This division already exists",
            "errors": {"division": ["Already exists"]},
        }, status=400)

    try:
        obj.companyname = cn
        obj.division = dv
        obj.code = cd
        obj.budget_lc_percent = budget
        obj.save()
        return JsonResponse({
            "success": True, "message": "Division updated successfully", "id": obj.id,
            "data": {'id': obj.id, 'companyname': obj.companyname, 'division': obj.division, 'code': obj.code,
                     'budget_lc_percent': _budget_out(obj.budget_lc_percent)},
        })
    except Exception as e:
        return JsonResponse({"success": False, "message": f"Error updating division: {str(e)}", "errors": {}}, status=500)


def division_delete_api(request, id):
    """Soft delete — never removes the row, just hides it from the UI."""
    if request.method != 'DELETE':
        return JsonResponse({"success": False, "message": "Delete requires DELETE method", "errors": {}}, status=405)
    try:
        obj = DivisionMaster.objects.get(id=id, is_deleted=False)
    except DivisionMaster.DoesNotExist:
        return JsonResponse({"success": False, "message": f"Division with ID {id} not found", "errors": {}}, status=404)
    try:
        label = f"{obj.companyname or ''} - {obj.division}".strip(' -')
        obj.soft_delete(_current_username(request))
        return JsonResponse({"success": True, "message": f"Division '{label}' removed successfully"})
    except Exception as e:
        return JsonResponse({"success": False, "message": f"Error removing division: {str(e)}", "errors": {}}, status=500)


def _normalize_division_row(row):
    def norm(value):
        return (value or '').strip()
    # Excel hands numbers over as floats, so 0 must not be read as blank.
    budget_raw = next((row.get(k) for k in ('budget_lc_percent', 'budget_lc', 'budget')
                       if row.get(k) not in (None, '')), '')
    budget_raw = str(budget_raw).strip()
    return {
        'companyname': norm(row.get('companyname') or row.get('company') or row.get('company_name')),
        'division': norm(row.get('division')),
        'code': norm(row.get('code')),
        'budget_lc_percent': budget_raw,
    }


def _build_division_preview(rows):
    seen_keys = set()
    preview_rows = []

    for idx, raw in enumerate(rows, start=2):
        data = _normalize_division_row(raw)
        errors = []
        if not data['companyname']:
            errors.append('Missing companyname')
        if not data['division']:
            errors.append('Missing division')
        if not data['code']:
            errors.append('Missing code')
        elif not str(data['code']).strip().isdigit():
            errors.append('Code must be a number')
        _, budget_err = _parse_budget_lc(data['budget_lc_percent'])
        if budget_err:
            errors.append(budget_err)

        dup_key = (data['companyname'].lower(), data['division'].lower(), str(data['code']).strip())
        has_key = bool(data['companyname'] and data['division'] and str(data['code']).strip().isdigit())
        duplicate_in_file = has_key and dup_key in seen_keys
        if has_key:
            seen_keys.add(dup_key)

        exists_in_db = False
        if has_key:
            exists_in_db = DivisionMaster.objects.filter(
                companyname__iexact=data['companyname'],
                division__iexact=data['division'],
                code=int(str(data['code']).strip()),
                is_deleted=False,
            ).exists()

        if errors:
            status = 'error'
            message = '; '.join(errors)
        elif duplicate_in_file:
            status = 'duplicate'
            message = 'Duplicate row in file'
        elif exists_in_db:
            status = 'duplicate'
            message = 'Already exists'
        else:
            status = 'ok'
            message = ''

        preview_rows.append({'row': idx, 'status': status, 'message': message, 'data': data})

    return preview_rows


def division_upload_api(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Upload must use POST'}, status=405)
    file_obj = request.FILES.get('file')
    if not file_obj:
        return JsonResponse({'success': False, 'message': 'No file uploaded'}, status=400)
    try:
        rows = _read_uploaded_location_rows(file_obj, file_obj.name)
    except ValueError as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)
    except Exception:
        return JsonResponse({'success': False, 'message': 'Could not parse uploaded file'}, status=400)

    preview_rows = _build_division_preview(rows)
    token = secrets.token_urlsafe(16)
    request.session['division_upload_preview'] = {
        'token': token, 'rows': preview_rows, 'created_at': timezone.now().isoformat(),
    }
    request.session.modified = True

    return JsonResponse({
        'success': True, 'message': 'File parsed successfully', 'token': token,
        'rows': preview_rows, 'count': len(preview_rows),
    })


def division_preview_api(request):
    preview = request.session.get('division_upload_preview')
    if not preview:
        return JsonResponse({'success': False, 'message': 'No upload preview available'}, status=404)
    return JsonResponse({
        'success': True, 'token': preview['token'],
        'rows': preview['rows'], 'count': len(preview['rows']),
    })


def division_confirm_api(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Confirm must use POST'}, status=405)
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid JSON payload'}, status=400)

    token = payload.get('token')
    preview = request.session.get('division_upload_preview')
    if not preview or preview.get('token') != token:
        return JsonResponse({'success': False, 'message': 'Preview token not found or expired'}, status=400)

    user = _current_username(request)
    created = 0
    for row in preview['rows']:
        if row['status'] != 'ok':
            continue
        data = row['data']
        code = int(str(data['code']).strip())
        budget, _ = _parse_budget_lc(data.get('budget_lc_percent'))
        # Revive a soft-deleted division (same companyname + division + code); else create.
        existing = DivisionMaster.all_objects.filter(
            companyname__iexact=data['companyname'], division__iexact=data['division'],
            code=code, is_deleted=True,
        ).first()
        if existing:
            existing.companyname = data['companyname']
            existing.division = data['division']
            existing.code = code
            existing.budget_lc_percent = budget
            existing.is_deleted = False
            existing.deleted_by = None
            existing.deleted_at = None
            existing.save()
        else:
            DivisionMaster.objects.create(
                companyname=data['companyname'], division=data['division'],
                code=code, budget_lc_percent=budget, created_by=user,
            )
        created += 1

    request.session.pop('division_upload_preview', None)
    request.session.modified = True

    return JsonResponse({
        'success': True, 'imported': created, 'created': created, 'updated': 0,
        'skipped': len(preview['rows']) - created, 'total': len(preview['rows']),
    })


# ─────────────────────────────────────────────
# ZONE MASTER
# ─────────────────────────────────────────────
@_lp_require('super', 'admin')
@uses_components("data_table", "adv_filter", "modal", "master_page")
def zone_master_list(request):
    # Zones are now maintained with their states in the State & Zone Master.
    return redirect('logistics:state_master_list')


def zone_list_api(request):
    """List all zones with pagination and search."""
    search = request.GET.get('search', '').strip()
    page = int(request.GET.get('page', 1))
    per_page = int(request.GET.get('per_page', 15))

    queryset = ZoneMaster.objects.all()
    if search:
        queryset = queryset.filter(zone__icontains=search)

    total_count = queryset.count()
    start = (page - 1) * per_page
    end = start + per_page
    zones = queryset.order_by('zone')[start:end]

    data = []
    for z in zones:
        data.append({
            'id': z.id,
            'zone': z.zone,
            'created_at': z.created_at.isoformat(),
            'updated_at': z.updated_at.isoformat(),
        })

    stats = {'total': total_count}

    return JsonResponse({
        "success": True, "count": len(data), "total": total_count,
        "page": page, "per_page": per_page, "data": data, "stats": stats,
    })


def zone_create_api(request):
    if request.method != 'POST':
        return JsonResponse({"success": False, "message": "Create requires POST method", "errors": {}}, status=405)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"success": False, "message": "Invalid JSON", "errors": {}}, status=400)

    zone = (data.get('zone') or '').strip()
    if not zone:
        return JsonResponse({"success": False, "message": "Validation failed",
                             "errors": {"zone": ["This field is required"]}}, status=400)
    if ZoneMaster.objects.filter(zone__iexact=zone).exists():
        return JsonResponse({"success": False, "message": "This zone already exists",
                             "errors": {"zone": ["Already exists"]}}, status=400)

    try:
        # Revive a soft-deleted match (flag is_deleted back to False) instead of a duplicate insert
        obj = ZoneMaster.all_objects.filter(zone__iexact=zone).first()
        if obj:
            obj.zone = zone
            obj.is_deleted = False
            obj.deleted_by = None
            obj.deleted_at = None
            obj.save()
        else:
            obj = ZoneMaster.objects.create(zone=zone)
        return JsonResponse({"success": True, "message": "Zone created successfully", "id": obj.id,
                             "data": {'id': obj.id, 'zone': obj.zone}}, status=201)
    except Exception as e:
        return JsonResponse({"success": False, "message": f"Error creating zone: {str(e)}", "errors": {}}, status=500)


def zone_update_api(request, id):
    if request.method != 'PUT':
        return JsonResponse({"success": False, "message": "Update requires PUT method", "errors": {}}, status=405)
    try:
        obj = ZoneMaster.objects.get(id=id)
    except ZoneMaster.DoesNotExist:
        return JsonResponse({"success": False, "message": f"Zone with ID {id} not found", "errors": {}}, status=404)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"success": False, "message": "Invalid JSON", "errors": {}}, status=400)

    zone = (data.get('zone') or obj.zone).strip()
    if ZoneMaster.objects.filter(zone__iexact=zone).exclude(id=id).exists():
        return JsonResponse({"success": False, "message": "This zone already exists",
                             "errors": {"zone": ["Already exists"]}}, status=400)
    try:
        obj.zone = zone
        obj.save()
        return JsonResponse({"success": True, "message": "Zone updated successfully", "id": obj.id,
                             "data": {'id': obj.id, 'zone': obj.zone}})
    except Exception as e:
        return JsonResponse({"success": False, "message": f"Error updating zone: {str(e)}", "errors": {}}, status=500)


def zone_delete_api(request, id):
    if request.method != 'DELETE':
        return JsonResponse({"success": False, "message": "Delete requires DELETE method", "errors": {}}, status=405)
    try:
        obj = ZoneMaster.objects.get(id=id)
        label = obj.zone
        obj.soft_delete(request.user.username)
        return JsonResponse({"success": True, "message": f"Zone '{label}' deleted successfully"})
    except ZoneMaster.DoesNotExist:
        return JsonResponse({"success": False, "message": f"Zone with ID {id} not found", "errors": {}}, status=404)
    except Exception as e:
        return JsonResponse({"success": False, "message": f"Error deleting zone: {str(e)}", "errors": {}}, status=500)


def _normalize_zone_row(row):
    return {'zone': (row.get('zone') or '').strip()}


def _build_zone_preview(rows):
    seen_keys = set()
    preview_rows = []
    for idx, raw in enumerate(rows, start=2):
        data = _normalize_zone_row(raw)
        errors = []
        if not data['zone']:
            errors.append('Missing zone')

        key = data['zone'].lower()
        duplicate_in_file = bool(data['zone']) and key in seen_keys
        if data['zone']:
            seen_keys.add(key)

        exists_in_db = bool(data['zone']) and ZoneMaster.objects.filter(zone__iexact=data['zone']).exists()

        if errors:
            status = 'error'
            message = '; '.join(errors)
        elif duplicate_in_file:
            status = 'duplicate'
            message = 'Duplicate row in file'
        elif exists_in_db:
            status = 'duplicate'
            message = 'Already exists'
        else:
            status = 'ok'
            message = ''

        preview_rows.append({'row': idx, 'status': status, 'message': message, 'data': data})

    return preview_rows


def zone_upload_api(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Upload must use POST'}, status=405)
    file_obj = request.FILES.get('file')
    if not file_obj:
        return JsonResponse({'success': False, 'message': 'No file uploaded'}, status=400)
    try:
        rows = _read_uploaded_location_rows(file_obj, file_obj.name)
    except ValueError as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)
    except Exception:
        return JsonResponse({'success': False, 'message': 'Could not parse uploaded file'}, status=400)

    preview_rows = _build_zone_preview(rows)
    token = secrets.token_urlsafe(16)
    request.session['zone_upload_preview'] = {
        'token': token, 'rows': preview_rows, 'created_at': timezone.now().isoformat(),
    }
    request.session.modified = True

    return JsonResponse({
        'success': True, 'message': 'File parsed successfully', 'token': token,
        'rows': preview_rows, 'count': len(preview_rows),
    })


def zone_preview_api(request):
    preview = request.session.get('zone_upload_preview')
    if not preview:
        return JsonResponse({'success': False, 'message': 'No upload preview available'}, status=404)
    return JsonResponse({
        'success': True, 'token': preview['token'],
        'rows': preview['rows'], 'count': len(preview['rows']),
    })


def _revive_or_create_simple(model, field, value):
    """Single-unique-field masters (zone/mode/state): revive a soft-deleted
    match (overwrite the value) or create new. Returns True if a row was
    created or revived, False if an ACTIVE duplicate already existed (skip)."""
    existing = model.all_objects.filter(**{field + '__iexact': value}).first()
    if existing is None:
        model.objects.create(**{field: value})
        return True
    if existing.is_deleted:
        setattr(existing, field, value)
        existing.is_deleted = False
        existing.deleted_by = None
        existing.deleted_at = None
        existing.save()
        return True
    return False  # active duplicate -> keep current behavior (skip)


def zone_confirm_api(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Confirm must use POST'}, status=405)
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid JSON payload'}, status=400)

    token = payload.get('token')
    preview = request.session.get('zone_upload_preview')
    if not preview or preview.get('token') != token:
        return JsonResponse({'success': False, 'message': 'Preview token not found or expired'}, status=400)

    created = 0
    for row in preview['rows']:
        if row['status'] != 'ok':
            continue
        if _revive_or_create_simple(ZoneMaster, 'zone', row['data']['zone']):
            created += 1

    request.session.pop('zone_upload_preview', None)
    request.session.modified = True

    return JsonResponse({
        'success': True, 'imported': created, 'created': created, 'updated': 0,
        'skipped': len(preview['rows']) - created, 'total': len(preview['rows']),
    })


# ─────────────────────────────────────────────
# MODE MASTER
# ─────────────────────────────────────────────
@_lp_require('super', 'admin')
@uses_components("data_table", "adv_filter", "modal", "master_page")
def mode_master_list(request):
    return render(request, 'logistics_performance/mode_master.html', {})


def mode_list_api(request):
    """List all modes with pagination and search."""
    search = request.GET.get('search', '').strip()
    page = int(request.GET.get('page', 1))
    per_page = int(request.GET.get('per_page', 15))

    queryset = ModeMaster.objects.all()
    if search:
        queryset = queryset.filter(mode__icontains=search)

    total_count = queryset.count()
    start = (page - 1) * per_page
    end = start + per_page
    modes = queryset.order_by('mode')[start:end]

    data = [{
        'id': m.id,
        'mode': m.mode,
        'created_at': m.created_at.isoformat(),
        'updated_at': m.updated_at.isoformat(),
    } for m in modes]

    return JsonResponse({
        "success": True, "count": len(data), "total": total_count,
        "page": page, "per_page": per_page, "data": data, "stats": {'total': total_count},
    })


def mode_create_api(request):
    if request.method != 'POST':
        return JsonResponse({"success": False, "message": "Create requires POST method", "errors": {}}, status=405)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"success": False, "message": "Invalid JSON", "errors": {}}, status=400)

    mode = (data.get('mode') or '').strip()
    if not mode:
        return JsonResponse({"success": False, "message": "Validation failed",
                             "errors": {"mode": ["This field is required"]}}, status=400)
    if ModeMaster.objects.filter(mode__iexact=mode).exists():
        return JsonResponse({"success": False, "message": "This mode already exists",
                             "errors": {"mode": ["Already exists"]}}, status=400)

    try:
        # Revive a soft-deleted match (flag is_deleted back to False) instead of a duplicate insert
        obj = ModeMaster.all_objects.filter(mode__iexact=mode).first()
        if obj:
            obj.mode = mode
            obj.is_deleted = False
            obj.deleted_by = None
            obj.deleted_at = None
            obj.save()
        else:
            obj = ModeMaster.objects.create(mode=mode)
        return JsonResponse({"success": True, "message": "Mode created successfully", "id": obj.id,
                             "data": {'id': obj.id, 'mode': obj.mode}}, status=201)
    except Exception as e:
        return JsonResponse({"success": False, "message": f"Error creating mode: {str(e)}", "errors": {}}, status=500)


def mode_update_api(request, id):
    if request.method != 'PUT':
        return JsonResponse({"success": False, "message": "Update requires PUT method", "errors": {}}, status=405)
    try:
        obj = ModeMaster.objects.get(id=id)
    except ModeMaster.DoesNotExist:
        return JsonResponse({"success": False, "message": f"Mode with ID {id} not found", "errors": {}}, status=404)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"success": False, "message": "Invalid JSON", "errors": {}}, status=400)

    mode = (data.get('mode') or obj.mode).strip()
    if ModeMaster.objects.filter(mode__iexact=mode).exclude(id=id).exists():
        return JsonResponse({"success": False, "message": "This mode already exists",
                             "errors": {"mode": ["Already exists"]}}, status=400)
    try:
        obj.mode = mode
        obj.save()
        return JsonResponse({"success": True, "message": "Mode updated successfully", "id": obj.id,
                             "data": {'id': obj.id, 'mode': obj.mode}})
    except Exception as e:
        return JsonResponse({"success": False, "message": f"Error updating mode: {str(e)}", "errors": {}}, status=500)


def mode_delete_api(request, id):
    if request.method != 'DELETE':
        return JsonResponse({"success": False, "message": "Delete requires DELETE method", "errors": {}}, status=405)
    try:
        obj = ModeMaster.objects.get(id=id)
        label = obj.mode
        obj.soft_delete(request.user.username)
        return JsonResponse({"success": True, "message": f"Mode '{label}' deleted successfully"})
    except ModeMaster.DoesNotExist:
        return JsonResponse({"success": False, "message": f"Mode with ID {id} not found", "errors": {}}, status=404)
    except Exception as e:
        return JsonResponse({"success": False, "message": f"Error deleting mode: {str(e)}", "errors": {}}, status=500)


def _normalize_mode_row(row):
    return {'mode': (row.get('mode') or '').strip()}


def _build_mode_preview(rows):
    seen_keys = set()
    preview_rows = []
    for idx, raw in enumerate(rows, start=2):
        data = _normalize_mode_row(raw)
        errors = []
        if not data['mode']:
            errors.append('Missing mode')

        key = data['mode'].lower()
        duplicate_in_file = bool(data['mode']) and key in seen_keys
        if data['mode']:
            seen_keys.add(key)

        exists_in_db = bool(data['mode']) and ModeMaster.objects.filter(mode__iexact=data['mode']).exists()

        if errors:
            status = 'error'
            message = '; '.join(errors)
        elif duplicate_in_file:
            status = 'duplicate'
            message = 'Duplicate row in file'
        elif exists_in_db:
            status = 'duplicate'
            message = 'Already exists'
        else:
            status = 'ok'
            message = ''

        preview_rows.append({'row': idx, 'status': status, 'message': message, 'data': data})

    return preview_rows


def mode_upload_api(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Upload must use POST'}, status=405)
    file_obj = request.FILES.get('file')
    if not file_obj:
        return JsonResponse({'success': False, 'message': 'No file uploaded'}, status=400)
    try:
        rows = _read_uploaded_location_rows(file_obj, file_obj.name)
    except ValueError as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)
    except Exception:
        return JsonResponse({'success': False, 'message': 'Could not parse uploaded file'}, status=400)

    preview_rows = _build_mode_preview(rows)
    token = secrets.token_urlsafe(16)
    request.session['mode_upload_preview'] = {
        'token': token, 'rows': preview_rows, 'created_at': timezone.now().isoformat(),
    }
    request.session.modified = True

    return JsonResponse({
        'success': True, 'message': 'File parsed successfully', 'token': token,
        'rows': preview_rows, 'count': len(preview_rows),
    })


def mode_preview_api(request):
    preview = request.session.get('mode_upload_preview')
    if not preview:
        return JsonResponse({'success': False, 'message': 'No upload preview available'}, status=404)
    return JsonResponse({
        'success': True, 'token': preview['token'],
        'rows': preview['rows'], 'count': len(preview['rows']),
    })


def mode_confirm_api(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Confirm must use POST'}, status=405)
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid JSON payload'}, status=400)

    token = payload.get('token')
    preview = request.session.get('mode_upload_preview')
    if not preview or preview.get('token') != token:
        return JsonResponse({'success': False, 'message': 'Preview token not found or expired'}, status=400)

    created = 0
    for row in preview['rows']:
        if row['status'] != 'ok':
            continue
        if _revive_or_create_simple(ModeMaster, 'mode', row['data']['mode']):
            created += 1

    request.session.pop('mode_upload_preview', None)
    request.session.modified = True

    return JsonResponse({
        'success': True, 'imported': created, 'created': created, 'updated': 0,
        'skipped': len(preview['rows']) - created, 'total': len(preview['rows']),
    })


# ─────────────────────────────────────────────
# STATE MASTER
# ─────────────────────────────────────────────
@_lp_require('super', 'admin')
@uses_components("data_table", "adv_filter", "modal", "master_page")
def state_master_list(request):
    # Known zones, offered as suggestions in the add/edit form.
    return render(request, 'logistics_performance/state_master.html', {
        'zones': list(ZoneMaster.objects.order_by('zone').values_list('zone', flat=True)),
    })


def _ensure_zone(zone):
    """
    Make `zone` an active Zone Master entry and return its stored spelling.

    The State & Zone Master is where zones are now entered, but the Zone
    Master is still the list the Location and Logistics Performance checks
    and the filter dropdowns read. Adding every state's zone to it keeps all
    of those working without each of them learning about states.
    """
    _revive_or_create_simple(ZoneMaster, 'zone', zone)
    return (ZoneMaster.objects.filter(zone__iexact=zone)
            .values_list('zone', flat=True).first()) or zone


def _state_zone_map():
    """state (lower-cased) -> zone, for every active state that has a zone."""
    return {
        (s or '').strip().lower(): z
        for s, z in StateMaster.objects.exclude(zone='').values_list('state', 'zone')
        if s
    }


def _state_payload(s):
    return {
        'id': s.id,
        'state': s.state,
        'zone': s.zone,
        'created_at': s.created_at.isoformat(),
        'updated_at': s.updated_at.isoformat(),
    }


def state_list_api(request):
    """List all states with their zones, with pagination and search."""
    search = request.GET.get('search', '').strip()
    page = int(request.GET.get('page', 1))
    per_page = int(request.GET.get('per_page', 15))

    queryset = StateMaster.objects.all()
    if search:
        queryset = queryset.filter(Q(state__icontains=search) | Q(zone__icontains=search))

    total_count = queryset.count()
    start = (page - 1) * per_page
    end = start + per_page
    data = [_state_payload(s) for s in queryset.order_by('state')[start:end]]

    stats = {
        'total': total_count,
        'zones': queryset.exclude(zone='').values('zone').distinct().count(),
        'unmapped': queryset.filter(zone='').count(),
    }

    return JsonResponse({
        "success": True, "count": len(data), "total": total_count,
        "page": page, "per_page": per_page, "data": data, "stats": stats,
    })


def _state_form_errors(state, zone):
    errors = {}
    if not state:
        errors['state'] = ['This field is required']
    if not zone:
        errors['zone'] = ['This field is required']
    return errors


def state_create_api(request):
    if request.method != 'POST':
        return JsonResponse({"success": False, "message": "Create requires POST method", "errors": {}}, status=405)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"success": False, "message": "Invalid JSON", "errors": {}}, status=400)

    state = (data.get('state') or '').strip()
    zone = (data.get('zone') or '').strip()
    errors = _state_form_errors(state, zone)
    if errors:
        return JsonResponse({"success": False, "message": "Validation failed", "errors": errors}, status=400)
    if StateMaster.objects.filter(state__iexact=state).exists():
        return JsonResponse({"success": False, "message": "This state already exists",
                             "errors": {"state": ["Already exists"]}}, status=400)

    try:
        with transaction.atomic():
            zone = _ensure_zone(zone)
            # Revive a soft-deleted match (flag is_deleted back to False) instead of a duplicate insert
            obj = StateMaster.all_objects.filter(state__iexact=state).first()
            if obj:
                obj.state = state
                obj.zone = zone
                obj.is_deleted = False
                obj.deleted_by = None
                obj.deleted_at = None
                obj.save()
            else:
                obj = StateMaster.objects.create(state=state, zone=zone)
        return JsonResponse({"success": True, "message": "State created successfully", "id": obj.id,
                             "data": _state_payload(obj)}, status=201)
    except Exception as e:
        return JsonResponse({"success": False, "message": f"Error creating state: {str(e)}", "errors": {}}, status=500)


def state_update_api(request, id):
    if request.method != 'PUT':
        return JsonResponse({"success": False, "message": "Update requires PUT method", "errors": {}}, status=405)
    try:
        obj = StateMaster.objects.get(id=id)
    except StateMaster.DoesNotExist:
        return JsonResponse({"success": False, "message": f"State with ID {id} not found", "errors": {}}, status=404)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"success": False, "message": "Invalid JSON", "errors": {}}, status=400)

    state = (data.get('state') or obj.state).strip()
    zone = (data.get('zone') or obj.zone or '').strip()
    errors = _state_form_errors(state, zone)
    if errors:
        return JsonResponse({"success": False, "message": "Validation failed", "errors": errors}, status=400)
    if StateMaster.objects.filter(state__iexact=state).exclude(id=id).exists():
        return JsonResponse({"success": False, "message": "This state already exists",
                             "errors": {"state": ["Already exists"]}}, status=400)
    try:
        with transaction.atomic():
            obj.zone = _ensure_zone(zone)
            obj.state = state
            obj.save()
        return JsonResponse({"success": True, "message": "State updated successfully", "id": obj.id,
                             "data": _state_payload(obj)})
    except Exception as e:
        return JsonResponse({"success": False, "message": f"Error updating state: {str(e)}", "errors": {}}, status=500)


def state_delete_api(request, id):
    if request.method != 'DELETE':
        return JsonResponse({"success": False, "message": "Delete requires DELETE method", "errors": {}}, status=405)
    try:
        obj = StateMaster.objects.get(id=id)
        label = obj.state
        obj.soft_delete(request.user.username)
        return JsonResponse({"success": True, "message": f"State '{label}' deleted successfully"})
    except StateMaster.DoesNotExist:
        return JsonResponse({"success": False, "message": f"State with ID {id} not found", "errors": {}}, status=404)
    except Exception as e:
        return JsonResponse({"success": False, "message": f"Error deleting state: {str(e)}", "errors": {}}, status=500)


def _normalize_state_row(row):
    return {
        'state': (row.get('state') or '').strip(),
        'zone': (row.get('zone') or '').strip(),
    }


def _build_state_preview(rows):
    """
    New state -> 'ok'. Known state whose zone changes -> 'update'.
    Known state with the same zone, or a repeat within the file -> 'duplicate'.
    """
    existing = {
        (s or '').lower(): z or ''
        for s, z in StateMaster.objects.values_list('state', 'zone')
    }
    seen_keys = set()
    preview_rows = []
    for idx, raw in enumerate(rows, start=2):
        data = _normalize_state_row(raw)
        errors = []
        if not data['state']:
            errors.append('Missing state')
        if not data['zone']:
            errors.append('Missing zone')

        key = data['state'].lower()
        duplicate_in_file = bool(data['state']) and key in seen_keys
        if data['state']:
            seen_keys.add(key)

        if errors:
            status = 'error'
            message = '; '.join(errors)
        elif duplicate_in_file:
            status = 'duplicate'
            message = 'Duplicate row in file'
        elif key not in existing:
            status = 'ok'
            message = ''
        elif existing[key].lower() != data['zone'].lower():
            status = 'update'
            message = "Zone will change from '%s' to '%s'" % (existing[key] or '—', data['zone'])
        else:
            status = 'duplicate'
            message = 'Already exists (no change)'

        preview_rows.append({'row': idx, 'status': status, 'message': message, 'data': data})

    return preview_rows


def state_upload_api(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Upload must use POST'}, status=405)
    file_obj = request.FILES.get('file')
    if not file_obj:
        return JsonResponse({'success': False, 'message': 'No file uploaded'}, status=400)
    try:
        rows = _read_uploaded_location_rows(file_obj, file_obj.name)
    except ValueError as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)
    except Exception:
        return JsonResponse({'success': False, 'message': 'Could not parse uploaded file'}, status=400)

    preview_rows = _build_state_preview(rows)
    token = secrets.token_urlsafe(16)
    request.session['state_upload_preview'] = {
        'token': token, 'rows': preview_rows, 'created_at': timezone.now().isoformat(),
    }
    request.session.modified = True

    return JsonResponse({
        'success': True, 'message': 'File parsed successfully', 'token': token,
        'rows': preview_rows, 'count': len(preview_rows),
    })


def state_preview_api(request):
    preview = request.session.get('state_upload_preview')
    if not preview:
        return JsonResponse({'success': False, 'message': 'No upload preview available'}, status=404)
    return JsonResponse({
        'success': True, 'token': preview['token'],
        'rows': preview['rows'], 'count': len(preview['rows']),
    })


def state_confirm_api(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Confirm must use POST'}, status=405)
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid JSON payload'}, status=400)

    token = payload.get('token')
    preview = request.session.get('state_upload_preview')
    if not preview or preview.get('token') != token:
        return JsonResponse({'success': False, 'message': 'Preview token not found or expired'}, status=400)

    created = updated = 0
    with transaction.atomic():
        for row in preview['rows']:
            if row['status'] not in ('ok', 'update'):
                continue
            state = row['data']['state']
            zone = _ensure_zone(row['data']['zone'])
            obj = StateMaster.all_objects.filter(state__iexact=state).first()
            if obj is None:
                StateMaster.objects.create(state=state, zone=zone)
                created += 1
                continue
            was_deleted = obj.is_deleted
            if obj.is_deleted:
                obj.state = state
                obj.is_deleted = False
                obj.deleted_by = None
                obj.deleted_at = None
            obj.zone = zone
            obj.save()
            if was_deleted:
                created += 1
            else:
                updated += 1

    request.session.pop('state_upload_preview', None)
    request.session.modified = True

    return JsonResponse({
        'success': True, 'imported': created + updated, 'created': created, 'updated': updated,
        'skipped': len(preview['rows']) - created - updated, 'total': len(preview['rows']),
    })


# ─────────────────────────────────────────────
# PLANT MASTER
# ─────────────────────────────────────────────
@_lp_require('super', 'admin')
@uses_components("data_table", "adv_filter", "modal", "master_page")
def plant_master_list(request):
    return render(request, 'logistics_performance/plant_master.html', {})


def _plant_dup_qs(qs, name, address):
    """Filter a PlantMaster queryset to the duplicate-key match: a plant is a
    duplicate only when BOTH plant_name AND plant_address are the same
    (case-insensitive). Empty/blank address is treated as a single 'no address'
    bucket so NULL and '' don't count as different plants."""
    qs = qs.filter(plant_name__iexact=name)
    address = (address or '').strip()
    if address:
        qs = qs.filter(plant_address__iexact=address)
    else:
        qs = qs.filter(Q(plant_address__isnull=True) | Q(plant_address=''))
    return qs


def plant_list_api(request):
    """List all plants with pagination and search."""
    search = request.GET.get('search', '').strip()
    page = int(request.GET.get('page', 1))
    per_page = int(request.GET.get('per_page', 15))

    queryset = PlantMaster.objects.all()
    if search:
        queryset = queryset.filter(
            Q(plant_name__icontains=search) |
            Q(plant_company__icontains=search) |
            Q(plant_email__icontains=search)
        )

    total_count = queryset.count()
    start = (page - 1) * per_page
    end = start + per_page
    plants = queryset.order_by('plant_name')[start:end]

    data = [{
        'id': p.id,
        'plant_name': p.plant_name,
        'plant_email': p.plant_email or '',
        'plant_company': p.plant_company or '',
        'plant_address': p.plant_address or '',
        'created_at': p.created_at.isoformat(),
        'updated_at': p.updated_at.isoformat(),
    } for p in plants]

    return JsonResponse({
        "success": True, "count": len(data), "total": total_count,
        "page": page, "per_page": per_page, "data": data, "stats": {'total': total_count},
    })


def plant_create_api(request):
    if request.method != 'POST':
        return JsonResponse({"success": False, "message": "Create requires POST method", "errors": {}}, status=405)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"success": False, "message": "Invalid JSON", "errors": {}}, status=400)

    name = (data.get('plant_name') or '').strip()
    address = (data.get('plant_address') or '').strip()
    if not name:
        return JsonResponse({"success": False, "message": "Validation failed",
                             "errors": {"plant_name": ["This field is required"]}}, status=400)
    if _plant_dup_qs(PlantMaster.objects, name, address).exists():
        return JsonResponse({"success": False, "message": "This plant (same name & address) already exists",
                             "errors": {"plant_name": ["Already exists for this address"]}}, status=400)

    fields = {
        'plant_email':   (data.get('plant_email') or '').strip() or None,
        'plant_company': (data.get('plant_company') or '').strip() or None,
        'plant_address': address or None,
    }
    try:
        # Revive a soft-deleted match (same name + address) instead of a duplicate insert.
        obj = _plant_dup_qs(PlantMaster.all_objects, name, address).first()
        if obj:
            obj.plant_name = name
            for k, v in fields.items():
                setattr(obj, k, v)
            obj.is_deleted = False
            obj.deleted_by = None
            obj.deleted_at = None
            obj.save()
        else:
            obj = PlantMaster.objects.create(plant_name=name, **fields)
        return JsonResponse({"success": True, "message": "Plant created successfully", "id": obj.id,
                             "data": {'id': obj.id, 'plant_name': obj.plant_name}}, status=201)
    except Exception as e:
        return JsonResponse({"success": False, "message": f"Error creating plant: {str(e)}", "errors": {}}, status=500)


def plant_update_api(request, id):
    if request.method != 'PUT':
        return JsonResponse({"success": False, "message": "Update requires PUT method", "errors": {}}, status=405)
    try:
        obj = PlantMaster.objects.get(id=id)
    except PlantMaster.DoesNotExist:
        return JsonResponse({"success": False, "message": f"Plant with ID {id} not found", "errors": {}}, status=404)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"success": False, "message": "Invalid JSON", "errors": {}}, status=400)

    name = (data.get('plant_name') or obj.plant_name).strip()
    address = (data.get('plant_address') or '').strip()
    if _plant_dup_qs(PlantMaster.objects, name, address).exclude(id=id).exists():
        return JsonResponse({"success": False, "message": "This plant (same name & address) already exists",
                             "errors": {"plant_name": ["Already exists for this address"]}}, status=400)
    try:
        obj.plant_name    = name
        obj.plant_email   = (data.get('plant_email') or '').strip() or None
        obj.plant_company = (data.get('plant_company') or '').strip() or None
        obj.plant_address = address or None
        obj.save()
        return JsonResponse({"success": True, "message": "Plant updated successfully", "id": obj.id,
                             "data": {'id': obj.id, 'plant_name': obj.plant_name}})
    except Exception as e:
        return JsonResponse({"success": False, "message": f"Error updating plant: {str(e)}", "errors": {}}, status=500)


def plant_delete_api(request, id):
    if request.method != 'DELETE':
        return JsonResponse({"success": False, "message": "Delete requires DELETE method", "errors": {}}, status=405)
    try:
        obj = PlantMaster.objects.get(id=id)
        label = obj.plant_name
        obj.soft_delete(request.user.username)
        return JsonResponse({"success": True, "message": f"Plant '{label}' deleted successfully"})
    except PlantMaster.DoesNotExist:
        return JsonResponse({"success": False, "message": f"Plant with ID {id} not found", "errors": {}}, status=404)
    except Exception as e:
        return JsonResponse({"success": False, "message": f"Error deleting plant: {str(e)}", "errors": {}}, status=500)


def _normalize_plant_row(row):
    return {
        'plant_name':    (row.get('plant name') or row.get('plant_name') or row.get('plantname') or '').strip(),
        'plant_email':   (row.get('plant email') or row.get('plant_email') or row.get('plantemail') or '').strip(),
        'plant_company': (row.get('plant company') or row.get('plant_company') or row.get('plantcompany') or '').strip(),
        'plant_address': (row.get('plant address') or row.get('plant_address') or row.get('plantaddress') or '').strip(),
    }


def _build_plant_preview(rows):
    seen_keys = set()
    preview_rows = []
    for idx, raw in enumerate(rows, start=2):
        data = _normalize_plant_row(raw)
        errors = []
        if not data['plant_name']:
            errors.append('Missing plant name')

        # Duplicate key = plant_name + plant_address (both must match).
        key = (data['plant_name'].lower(), data['plant_address'].lower())
        duplicate_in_file = bool(data['plant_name']) and key in seen_keys
        if data['plant_name']:
            seen_keys.add(key)

        exists_in_db = bool(data['plant_name']) and _plant_dup_qs(
            PlantMaster.objects, data['plant_name'], data['plant_address']).exists()

        if errors:
            status = 'error'
            message = '; '.join(errors)
        elif duplicate_in_file:
            status = 'duplicate'
            message = 'Duplicate row in file'
        elif exists_in_db:
            status = 'duplicate'
            message = 'Already exists'
        else:
            status = 'ok'
            message = ''

        preview_rows.append({'row': idx, 'status': status, 'message': message, 'data': data})

    return preview_rows


def plant_upload_api(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Upload must use POST'}, status=405)
    file_obj = request.FILES.get('file')
    if not file_obj:
        return JsonResponse({'success': False, 'message': 'No file uploaded'}, status=400)
    try:
        rows = _read_uploaded_location_rows(file_obj, file_obj.name)
    except ValueError as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)
    except Exception:
        return JsonResponse({'success': False, 'message': 'Could not parse uploaded file'}, status=400)

    preview_rows = _build_plant_preview(rows)
    token = secrets.token_urlsafe(16)
    request.session['plant_upload_preview'] = {
        'token': token, 'rows': preview_rows, 'created_at': timezone.now().isoformat(),
    }
    request.session.modified = True

    return JsonResponse({
        'success': True, 'message': 'File parsed successfully', 'token': token,
        'rows': preview_rows, 'count': len(preview_rows),
    })


def plant_preview_api(request):
    preview = request.session.get('plant_upload_preview')
    if not preview:
        return JsonResponse({'success': False, 'message': 'No upload preview available'}, status=404)
    return JsonResponse({
        'success': True, 'token': preview['token'],
        'rows': preview['rows'], 'count': len(preview['rows']),
    })


def plant_confirm_api(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Confirm must use POST'}, status=405)
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid JSON payload'}, status=400)

    token = payload.get('token')
    preview = request.session.get('plant_upload_preview')
    if not preview or preview.get('token') != token:
        return JsonResponse({'success': False, 'message': 'Preview token not found or expired'}, status=400)

    created = 0
    for row in preview['rows']:
        if row['status'] != 'ok':
            continue
        d = row['data']
        extra = {
            'plant_email':   d.get('plant_email') or None,
            'plant_company': d.get('plant_company') or None,
            'plant_address': d.get('plant_address') or None,
        }
        existing = _plant_dup_qs(PlantMaster.all_objects, d['plant_name'], d['plant_address']).first()
        if existing is None:
            PlantMaster.objects.create(plant_name=d['plant_name'], **extra)
            created += 1
        elif existing.is_deleted:
            existing.plant_name = d['plant_name']
            for k, v in extra.items():
                setattr(existing, k, v)
            existing.is_deleted = False
            existing.deleted_by = None
            existing.deleted_at = None
            existing.save()
            created += 1

    request.session.pop('plant_upload_preview', None)
    request.session.modified = True

    return JsonResponse({
        'success': True, 'imported': created, 'created': created, 'updated': 0,
        'skipped': len(preview['rows']) - created, 'total': len(preview['rows']),
    })


# ─────────────────────────────────────────────
# LOGISTICS PERFORMANCE — PAGE
# ─────────────────────────────────────────────
@_lp_require('super', 'member')
@uses_components("data_table", "adv_filter", "modal")
def logistics_performance_list(request):
    return render(request, 'logistics_performance/logistics_performance_upload.html', {})


def _lp_fmt_date(d):
    """Format a date as e.g. '30 Apr 2026', or None if empty."""
    return d.strftime('%d %b %Y') if d else None


def _lp_fmt_inr(val):
    """Format a number as Indian-grouped currency e.g. '₹1,70,000', or None if empty."""
    if val is None or val == '':
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return str(val)
    neg = num < 0
    whole = int(round(abs(num)))
    s = str(whole)
    if len(s) > 3:
        last3 = s[-3:]
        rest = s[:-3]
        groups = []
        while len(rest) > 2:
            groups.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.insert(0, rest)
        s = ','.join(groups) + ',' + last3
    return ('-' if neg else '') + '₹' + s


def _lp_fmt_days(val):
    """Format an integer day count as e.g. '3 days' / '1 day', or None if empty."""
    if val is None or val == '':
        return None
    suffix = 'day' if val in (1, -1) else 'days'
    return f'{val} {suffix}'


@_lp_require('super', 'member')
def lp_detail_page(request, pk):
    """Full detail view for a single logistics performance record (opens as its own page)."""
    r = get_object_or_404(LogisticsPerformance, pk=pk)

    sections = [
        {
            'title': 'Shipment Info', 'icon': 'fas fa-truck', 'calc': False,
            'fields': [
                ('Location', r.location),
                ('Plant Name', r.plant_name),
                ('Billing Doc', r.billing_doc),
                ('Billing Date', _lp_fmt_date(r.billing_date)),
                ('Invoice Value', _lp_fmt_inr(r.inv_value)),
                ('Doc Type', r.doc_type),
                ('Billed Qty', r.billed_qty),
                ('Zone', r.zone),
                ('Division', r.division)
            ],
        },
        {
            'title': 'Ship-to Details', 'icon': 'fas fa-map-marker-alt', 'calc': False,
            'fields': [
                ('Shipto Party', r.shipto_party),
                ('Shipto Name', r.shipto_name),
                ('Shipto City', r.shipto_city),
                ('Shipto Region', r.shipto_region),
                ('Pincode', r.pincode),
            ],
        },
        {
            'title': 'Courier & Delivery', 'icon': 'fas fa-shipping-fast', 'calc': False,
            'fields': [
                ('Courier No', r.courier_no),
                ('Courier Code', r.courier_code),
                ('Courier Name', r.courier_name),
                ('Docket No', r.docket_no),
                ('Mode', r.mode),
                ('Boxes', r.boxes),
                ('Chargeable Weight', str(r.ch_weight) if r.ch_weight is not None else None),
                ('Dispatch Date', _lp_fmt_date(r.dispatch_date)),
                ('Delivery Date', _lp_fmt_date(r.delivery_date)),
            ],
        },
        {
            'title': 'Cost & Remarks', 'icon': 'fas fa-rupee-sign', 'calc': False,
            'fields': [
                ('Basic Logistics Cost', _lp_fmt_inr(r.basic_logistics_cost)),
                ('Other Charges', _lp_fmt_inr(r.other_charges)),
                ('Cost Center', r.cost_center),
                ('Remarks / Delay Reason', r.remarks),
            ],
        },
        {
            'title': 'Auto-Calculated Metrics', 'icon': 'fas fa-magic', 'calc': True,
            'fields': [
                ('TAT (from Master)', _lp_fmt_days(r.tat_from_master)),
                ('Expected Delivery Date', _lp_fmt_date(r.expected_delivery_date)),
                ('Dispatch vs EDD TAT', _lp_fmt_days(r.dispatch_vs_edd_tat)),
                ('Dispatch vs Delivery TAT', _lp_fmt_days(r.dispatch_vs_delivery_tat)),
                ('Actual Logistics Cost', _lp_fmt_inr(r.actual_logistics_cost)),
            ],
        },
        {
            'title': 'Record Info', 'icon': 'fas fa-info-circle', 'calc': False,
            'fields': [
                ('Creator', r.creator),
                ('Created At', _lp_fmt_date(r.created_at) if r.created_at else None),
                ('Last Updated', _lp_fmt_date(r.updated_at) if r.updated_at else None),
            ],
        },
    ]

    division_badge = 'badge-' + r.division.lower() if r.division else 'badge-muted'

    return render(request, 'logistics_performance/lp_detail.html', {
        'r': r,
        'sections': sections,
        'division_badge': division_badge,
    })


# ─────────────────────────────────────────────
# LOGISTICS PERFORMANCE — HELPERS
# ─────────────────────────────────────────────
# Layouts tried in order. Day-first comes before month-first, so an ambiguous
# 01-05-2026 is 1 May (as Indian SAP exports write it); 05/13/2026 still
# reads as 13 May because no month 13 exists.
_LP_DATE_FORMATS = (
    '%Y-%m-%d', '%Y/%m/%d', '%Y.%m.%d',
    '%d-%m-%Y', '%d/%m/%Y', '%d.%m.%Y', '%d %m %Y',
    '%d-%m-%y', '%d/%m/%y', '%d.%m.%y',
    '%d-%b-%Y', '%d %b %Y', '%d-%b-%y', '%d %b %y', '%d/%b/%Y',
    '%d-%B-%Y', '%d %B %Y', '%d %B, %Y',
    '%b %d %Y', '%b %d, %Y', '%B %d %Y', '%B %d, %Y',
    '%m/%d/%Y', '%m-%d-%Y', '%m/%d/%y',
    '%Y%m%d', '%d%m%Y',
)

# Excel stores a date cell as a day count from 1899-12-30. Only counts in this
# range (1954-2119) are taken as dates, so an ordinary number is not.
_LP_EXCEL_SERIAL = (20000, 80000)


def _lp_excel_serial_date(number):
    lo, hi = _LP_EXCEL_SERIAL
    if lo <= number <= hi:
        return date(1899, 12, 30) + timedelta(days=int(number))
    return None


def _parse_lp_date(val):
    """
    A date from whatever an upload or form sends, or None when it is blank or
    not a date.

    Accepts date / datetime objects (Excel date cells), text with or without
    a time ('2026-05-01 00:00:00', '01/05/2026 10:30 AM', '2026-05-01T10:00'),
    Excel serial numbers ('46143'), and any common layout: 01-05-2026,
    01/05/2026, 01.05.2026, 2026-05-01, 1-May-2026, 1 May 2026, May 1, 2026,
    20260501. Where day and month could be swapped, day comes first.
    """
    from datetime import datetime as _dt

    if val is None:
        return None
    if isinstance(val, _dt):
        return val.date()
    if isinstance(val, date):
        return val
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return _lp_excel_serial_date(val)

    text = str(val).strip()
    if not text or text.lower() in ('nan', 'nat', 'none', 'null', 'na', 'n/a', '-', '--'):
        return None

    # An Excel serial number that arrived as text.
    if re.fullmatch(r'\d{5}(\.\d+)?', text):
        return _lp_excel_serial_date(float(text))

    # Drop a time part — this is what an Excel date cell becomes as text.
    day_part = re.split(r'(?:T|\s+)\d{1,2}:\d{2}', text, maxsplit=1)[0].strip()
    day_part = re.sub(r'\s+', ' ', day_part)

    for fmt in _LP_DATE_FORMATS:
        try:
            return _dt.strptime(day_part, fmt).date()
        except ValueError:
            continue

    # Anything else a person might type ('1st May 2026', 'Friday 1 May 2026').
    # Parsed twice with different defaults: if the answers differ, the text
    # was missing a day, month or year and is not a full date.
    try:
        from dateutil import parser as _du
        a = _du.parse(text, dayfirst=True, default=_dt(2000, 1, 1))
        b = _du.parse(text, dayfirst=True, default=_dt(2001, 2, 2))
        if a.date() == b.date():
            return a.date()
    except (ValueError, OverflowError, TypeError, ImportError):
        pass
    return None


def _count_working_days(start_date, end_date):
    """
    Count the number of non-Sunday days between start_date (exclusive) and end_date (inclusive).
    Returns int.
    """
    if not start_date or not end_date or start_date >= end_date:
        return 0

    count = 0
    current = start_date + timedelta(days=1)
    while current <= end_date:
        if current.weekday() != 6:   # 6 = Sunday
            count += 1
        current += timedelta(days=1)
    return count


def _calc_edd(dispatch_date, tat):
    """
    Calculate Expected Delivery Date from dispatch_date + tat days,
    skipping Sundays in between.
    Returns date or None.
    """
    if not dispatch_date or tat is None:
        return None
    try:
        tat = int(tat)
    except (ValueError, TypeError):
        return None

    current = dispatch_date
    days_added = 0
    while days_added < tat:
        current += timedelta(days=1)
        if current.weekday() != 6:   # 6 = Sunday
            days_added += 1
    return current


def _get_master_data_by_courier(courier_code, mode, courier_name=None):
    """
    Look up TAT and courier_name from PincodeMaster using courier_code or courier_name and optional mode.
    Returns tuple (tat, courier_name) or (None, None).
    """
    if not courier_code and not courier_name:
        return None, None
    try:
        if courier_code:
            qs = PincodeMaster.objects.filter(courier_code__iexact=courier_code.strip())
        else:
            qs = PincodeMaster.objects.filter(courier_name__iexact=courier_name.strip())

        if mode:
            mode = mode.strip()
            qs_mode = qs.filter(mode__iexact=mode)
            if qs_mode.exists():
                qs = qs_mode
            else:
                qs_blank = qs.filter(Q(mode__isnull=True) | Q(mode__exact=''))
                if qs_blank.exists():
                    qs = qs_blank

        obj = qs.first()
        if obj:
            return obj.tat, obj.courier_name
        return None, None
    except Exception:
        return None, None


def _get_tat_from_master(courier_code, mode, courier_name=None):
    """
    Look up TAT from PincodeMaster using courier_code or courier_name and optional mode.
    Returns int or None.
    """
    tat, _ = _get_master_data_by_courier(courier_code, mode, courier_name)
    return tat


def _compute_lp_fields(data, master_lookup=None):
    """
    Given a normalised row dict, fill in the 4 calculated fields in-place.
    Mutates and returns data.

    master_lookup replaces _get_master_data_by_courier — the bulk import
    passes a cached one so a courier is looked up once, not once per row.
    """
    dispatch_date   = _parse_lp_date(data.get('dispatch_date'))
    delivery_date   = _parse_lp_date(data.get('delivery_date'))
    courier_code    = data.get('courier_code') or data.get('courier_partner_code') or ''
    courier_name    = data.get('courier_name') or ''
    mode            = data.get('mode') or ''

    # Fetch TAT and courier_name from master
    tat, master_courier_name = (master_lookup or _get_master_data_by_courier)(
        courier_code, mode, courier_name)

    # Use courier_name from master if not provided in input
    if master_courier_name and not courier_name:
        courier_name = master_courier_name
        data['courier_name'] = courier_name

    edd = _calc_edd(dispatch_date, tat)

    # Calculate TAT differences excluding Sundays
    dispatch_vs_edd = None
    if edd and dispatch_date:
        dispatch_vs_edd = _count_working_days(dispatch_date, edd)

    dispatch_vs_delivery = None
    if delivery_date and dispatch_date:
        dispatch_vs_delivery = _count_working_days(dispatch_date, delivery_date)

    data['tat_from_master']          = tat
    data['expected_delivery_date']   = edd.isoformat() if edd else None
    data['dispatch_vs_edd_tat']      = dispatch_vs_edd
    data['dispatch_vs_delivery_tat'] = dispatch_vs_delivery

    # Actual logistics cost = basic logistics cost + other charges
    def _num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None
    basic = _num(data.get('basic_logistics_cost'))
    other = _num(data.get('other_charges'))
    if basic is None and other is None:
        data['actual_logistics_cost'] = None
    else:
        data['actual_logistics_cost'] = (basic or 0) + (other or 0)
    return data


def _normalize_lp_row(raw):
    """Map raw header keys (from Excel) to model field names."""
    def n(v): return str(v).strip() if v is not None else ''

    return {
        'division':         n(raw.get('division')),
        'location':         n(raw.get('location')),
        'plant_name':       n(raw.get('plant-name') or raw.get('plant_name')),
        'billing_doc':      n(raw.get('billing doc') or raw.get('billing_doc')),
        'billing_date':     n(raw.get('billing date') or raw.get('billing_date')),
        'inv_value':        n(raw.get('inv value') or raw.get('inv_value')),
        'doc_type':         n(raw.get('doc. type') or raw.get('doc_type')),
        'billed_qty':       n(raw.get('billed qty') or raw.get('billed_qty')),
        'shipto_party':     n(raw.get('shipto-party') or raw.get('shipto_party')),
        'shipto_name':      n(raw.get('shipto-name') or raw.get('shipto_name')),
        'shipto_city':      n(raw.get('shipto-city') or raw.get('shipto_city')),
        'pincode':          n(raw.get('pincode')),
        'courier_no':       n(raw.get('currier no') or raw.get('courier no') or raw.get('courier_no')),
        'courier_code':     n(raw.get('currier partner code') or raw.get('courier partner code') or raw.get('courier code') or raw.get('courier_code')),
        'courier_name':     n(raw.get('currier name') or raw.get('courier name') or raw.get('courier_name')),
        'docket_no':        n(raw.get('docket no') or raw.get('docket_no')),
        'mode':             n(raw.get('mode(surface/air/train)') or raw.get('mode') or raw.get('transport mode') or raw.get('transport_mode')),
        'boxes':            n(raw.get('boxes')),
        'ch_weight':        n(raw.get('ch weight') or raw.get('ch_weight')),
        'dispatch_date':    n(raw.get('dispatch date') or raw.get('dispatch_date')),
        'delivery_date':    n(raw.get('delivery date') or raw.get('delivery_date')),
        'basic_logistics_cost': n(raw.get('basic logistics cost') or raw.get('basic_logistics_cost')),
        'other_charges':    n(raw.get('other charges') or raw.get('other_charges')),
        'remarks':          n(raw.get('remarks/delay reason') or raw.get('remarks')),
        'cost_center':      n(raw.get('cost center') or raw.get('cost_center')),
        'shipto_region':    n(raw.get('shipto-region') or raw.get('shipto_region')),
        'zone':             n(raw.get('zone')),
        'creator':          n(raw.get('creator')),
    }


def _load_lp_masters():
    """
    Every lookup the row checks need, loaded once.

    The checks used to ask the database five questions per row, which is fine
    for a few hundred rows and minutes of round trips for a large sheet. The
    sets hold exactly what the old iexact filters matched against: the active
    rows of each master, compared case-insensitively.
    """
    def lowered(values):
        return {v.lower() for v in values if v}

    return {
        'plants':    lowered(PlantMaster.objects.values_list('plant_name', flat=True)),
        'divisions': lowered(DivisionMaster.objects.filter(is_deleted=False)
                             .values_list('division', flat=True)),
        'zones':     lowered(ZoneMaster.objects.values_list('zone', flat=True)),
        'modes':     lowered(ModeMaster.objects.values_list('mode', flat=True)),
        'sales_types': {
            (d.lower(), t.lower())
            for d, t in DomesticSalesCard.objects.values_list('division', 'sales_type')
            if d and t
        },
    }


def _validate_lp_row(data, masters):
    """
    The reasons one normalised row cannot be imported; empty if it can.

    Shared by the small-sheet preview and the background check, so the two
    cannot disagree about what a bad row is. May fill in billed_qty, which
    defaults to 1 when missing.
    """
    errors = []

    # ── Required text fields (just need a value) ──
    for key, label in [
        ('location', 'location'),
        ('billing_doc', 'billing doc'), ('billing_date', 'billing date'),
        ('doc_type', 'doc type'), ('shipto_party', 'shipto-party'),
        ('shipto_name', 'shipto-name'), ('shipto_city', 'shipto-city'),
        ('docket_no', 'docket no'),
    ]:
        if not data.get(key):
            errors.append('Missing %s' % label)

    # Plant — required + must exist in Plant Master (else the row is rejected)
    if not data['plant_name']:
        errors.append('Missing plant-name')
    elif data['plant_name'].lower() not in masters['plants']:
        errors.append("Plant '%s' not in Plant Master" % data['plant_name'])

    # Division — required + must exist in Division Master
    if not data['division']:
        errors.append('Missing division')
    elif data['division'].lower() not in masters['divisions']:
        errors.append("Division '%s' not in Division Master" % data['division'])

    # Zone — required + must exist in Zone Master
    if not data['zone']:
        errors.append('Missing zone')
    elif data['zone'].lower() not in masters['zones']:
        errors.append("Zone '%s' not in Zone Master" % data['zone'])

    # Mode — required + must exist in Mode Master
    if not data['mode']:
        errors.append('Missing mode')
    elif data['mode'].lower() not in masters['modes']:
        errors.append("Mode '%s' not in Mode Master" % data['mode'])

    # Doc type — must be a valid Sales Type for this division (Sales Type Master)
    if (data['doc_type'] and data['division']
            and (data['division'].lower(), data['doc_type'].lower())
            not in masters['sales_types']):
        errors.append("Doc type '%s' not a valid Sales Type for division '%s'"
                      % (data['doc_type'], data['division']))

    # Pincode — required, exactly 6 digits
    if not data['pincode']:
        errors.append('Missing pincode')
    else:
        pin = data['pincode']
        if pin.endswith('.0'):      # tolerate Excel numeric cells
            pin = pin[:-2]
        if not (pin.isdigit() and len(pin) == 6):
            errors.append("Pincode '%s' must be exactly 6 digits" % data['pincode'])

    # Invoice value — required, numeric (negative allowed)
    if not data['inv_value']:
        errors.append('Missing invoice value')
    else:
        try:
            float(data['inv_value'])
        except ValueError:
            errors.append("Invalid invoice value '%s' (must be a number)" % data['inv_value'])

    # Dates — any layout is accepted (see _parse_lp_date) and stored as
    # YYYY-MM-DD from here on. Only text that is not a date at all is
    # rejected, so a row is never saved with its date silently blank.
    for key, label in (('billing_date', 'billing date'),
                       ('dispatch_date', 'dispatch date'),
                       ('delivery_date', 'delivery date')):
        if data.get(key):
            parsed = _parse_lp_date(data[key])
            if parsed is None:
                errors.append("Invalid %s '%s' (not a recognisable date)"
                              % (label, data[key]))
            else:
                data[key] = parsed.isoformat()

    # Billed qty — optional; default to 1 if missing. Any number is accepted:
    # negative (returns / credit notes), positive or decimal. Only text that
    # is not a number at all is rejected — it could not be stored.
    if not data['billed_qty']:
        data['billed_qty'] = '1'
    else:
        try:
            float(data['billed_qty'])
        except ValueError:
            errors.append("Invalid billed qty '%s' (must be a number)" % data['billed_qty'])

    return errors


# The fields that make two rows the same line: Docket No + Billing Doc +
# Billing Date + Inv Value + Doc. Type + Billed Qty. One billing doc can carry
# several lines under one docket, so docket + billing doc alone merged lines
# that are really different.
LP_KEY_FIELDS = ('docket_no', 'billing_doc', 'billing_date', 'inv_value',
                 'doc_type', 'billed_qty')


def _lp_key_num(value, places):
    """A number as the database would store it, so '100', '100.0' and
    Decimal('100.00') compare equal. Unparseable text is kept as text."""
    from decimal import Decimal, InvalidOperation
    if value in (None, ''):
        return ''
    try:
        return str(Decimal(str(value).strip()).quantize(Decimal(places)).normalize())
    except (InvalidOperation, ValueError):
        return str(value).strip()


def _lp_key_parts(docket, billing, billing_date, inv_value, doc_type, billed_qty):
    if not docket or not billing:
        return None
    if isinstance(billing_date, date):
        day = billing_date.isoformat()
    else:
        parsed = _parse_lp_date(billing_date) if billing_date else None
        day = parsed.isoformat() if parsed else str(billing_date or '').strip()
    return (
        str(docket),
        str(billing),
        day,
        _lp_key_num(inv_value, '0.01'),          # stored with 2 decimals
        str(doc_type or '').strip().lower(),
        _lp_key_num(billed_qty, '0.001'),        # stored with 3 decimals
    )


def _lp_key(data):
    """
    What makes an upload row the same line as another row in the file, or as
    a stored record: the six LP_KEY_FIELDS, compared as they would be stored.
    None when Docket No or Billing Doc is blank — such a row can never be
    matched, so it is always a new record.
    """
    return _lp_key_parts(*(data.get(f, '') for f in LP_KEY_FIELDS))


def _lp_key_of(obj):
    """The same key, for a stored LogisticsPerformance record."""
    return _lp_key_parts(*(getattr(obj, f) for f in LP_KEY_FIELDS))


def _lp_existing_keys(keys):
    """The keys among ``keys`` already stored, active records only."""
    dockets = sorted({k[0] for k in keys})
    found = set()
    for i in range(0, len(dockets), 1000):
        for values in (LogisticsPerformance.objects
                       .filter(docket_no__in=dockets[i:i + 1000])
                       .values_list(*LP_KEY_FIELDS)):
            key = _lp_key_parts(*values)
            if key is not None:
                found.add(key)
    return found


def _lp_row_status(errors, key, seen, existing):
    """
    One row's outcome, in the same four words the Location Master preview uses.

    A key is remembered only for a row that will be written, so a rejected
    first copy does not turn a good second copy into a duplicate.
    """
    if errors:
        return 'error', '; '.join(errors)
    if key is not None and key in seen:
        return 'duplicate', ('Duplicate row in file — same Docket No, Billing '
                             'Doc, Billing Date, Inv Value, Doc. Type and Billed Qty')
    if key is not None:
        seen.add(key)
        if key in existing:
            return 'update', 'Will update existing record'
    return 'ok', ''


def _build_lp_preview(rows):
    masters = _load_lp_masters()
    parsed = []

    for idx, raw in enumerate(rows, start=2):
        data = _normalize_lp_row(raw)

        # Skip completely blank rows — don't show them as "Missing ..." errors
        if not any(str(v).strip() for v in data.values()):
            continue

        errors = _validate_lp_row(data, masters)

        # Compute calculated fields
        _compute_lp_fields(data)
        parsed.append((idx, data, errors))

    existing = _lp_existing_keys(
        [k for k in (_lp_key(d) for _, d, _ in parsed) if k is not None])

    preview_rows = []
    seen = set()
    for idx, data, errors in parsed:
        status, message = _lp_row_status(errors, _lp_key(data), seen, existing)
        preview_rows.append({
            'row':     idx,
            'status':  status,
            'message': message,
            'data':    data,
        })

    return preview_rows


# ─────────────────────────────────────────────
# LOGISTICS PERFORMANCE — APIs
# ─────────────────────────────────────────────
def lp_list_api(request):
    search   = request.GET.get('search', '').strip()
    page     = int(request.GET.get('page', 1))
    per_page = int(request.GET.get('per_page', 15))

    qs = LogisticsPerformance.objects.all()

    if search:
        qs = qs.filter(
            Q(division__icontains=search)   |
            Q(location__icontains=search)   |
            Q(docket_no__icontains=search)  |
            Q(shipto_name__icontains=search) |
            Q(shipto_city__icontains=search) |
            Q(billing_doc__icontains=search)
        )

    total = qs.count()
    start = (page - 1) * per_page
    records = qs.order_by('-created_at')[start:start + per_page]

    data = []
    for r in records:
        data.append({
            'id':                       r.id,
            'division':                 r.division,
            'location':                 r.location,
            'plant_name':               r.plant_name,
            'billing_doc':              r.billing_doc,
            'billing_date':             r.billing_date.isoformat() if r.billing_date else None,
            'inv_value':                str(r.inv_value or ''),
            'doc_type':                 r.doc_type,
            'billed_qty':               r.billed_qty,
            'shipto_party':             r.shipto_party,
            'shipto_name':              r.shipto_name,
            'shipto_city':              r.shipto_city,
            'pincode':                  r.pincode,
            'courier_no':               r.courier_no,
            'courier_code':             r.courier_code,
            'courier_name':             r.courier_name,
            'docket_no':                r.docket_no,
            'mode':                     r.mode,
            'boxes':                    r.boxes,
            'ch_weight':                str(r.ch_weight or ''),
            'dispatch_date':            r.dispatch_date.isoformat() if r.dispatch_date else None,
            'delivery_date':            r.delivery_date.isoformat() if r.delivery_date else None,
            'basic_logistics_cost':     str(r.basic_logistics_cost or ''),
            'other_charges':            str(r.other_charges or ''),
            'remarks':                  r.remarks,
            'cost_center':              r.cost_center,
            'shipto_region':            r.shipto_region,
            'zone':                     r.zone,
            'creator':                  r.creator,
            # Calculated
            'tat_from_master':          r.tat_from_master,
            'expected_delivery_date':   r.expected_delivery_date.isoformat() if r.expected_delivery_date else None,
            'dispatch_vs_edd_tat':      r.dispatch_vs_edd_tat,
            'dispatch_vs_delivery_tat': r.dispatch_vs_delivery_tat,
            'actual_logistics_cost':    str(r.actual_logistics_cost or ''),
        })

    # Live, full-table stats (over the whole filtered queryset, not just this page)
    # so the header cards reflect real totals instead of the loaded slice.
    stats = {
        'total':     total,
        'divisions': qs.values('division').distinct().count(),
        'with_edd':  qs.filter(expected_delivery_date__isnull=False).count(),
        'delivered': qs.filter(delivery_date__isnull=False).count(),
    }

    return JsonResponse({'success': True, 'data': data, 'total': total,
                         'page': page, 'per_page': per_page, 'stats': stats})


def lp_create_api(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'POST required'}, status=405)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid JSON'}, status=400)

    _compute_lp_fields(data)

    try:
        obj = LogisticsPerformance.objects.create(
            division=data.get('division', ''),
            location=data.get('location', ''),
            plant_name=data.get('plant_name', ''),
            billing_doc=data.get('billing_doc', ''),
            billing_date=_parse_lp_date(data.get('billing_date')),
            inv_value=data.get('inv_value') or None,
            doc_type=data.get('doc_type', ''),
            billed_qty=data['billed_qty'] if data.get('billed_qty') not in (None, '') else None,
            shipto_party=data.get('shipto_party', ''),
            shipto_name=data.get('shipto_name', ''),
            shipto_city=data.get('shipto_city', ''),
            pincode=data.get('pincode', ''),
            courier_no=data.get('courier_no', ''),
            courier_code=data.get('courier_code', ''),
            courier_name=data.get('courier_name', ''),
            docket_no=data.get('docket_no', ''),
            mode=data.get('mode', ''),
            boxes=int(data['boxes']) if data.get('boxes') else None,
            ch_weight=data.get('ch_weight') or None,
            dispatch_date=_parse_lp_date(data.get('dispatch_date')),
            delivery_date=_parse_lp_date(data.get('delivery_date')),
            basic_logistics_cost=data.get('basic_logistics_cost') or None,
            other_charges=data.get('other_charges') or None,
            remarks=data.get('remarks', ''),
            cost_center=data.get('cost_center', ''),
            shipto_region=data.get('shipto_region', ''),
            zone=data.get('zone', ''),
            creator=request.user.get_full_name() or request.user.username,
            tat_from_master=data.get('tat_from_master'),
            expected_delivery_date=_parse_lp_date(data.get('expected_delivery_date')),
            dispatch_vs_edd_tat=data.get('dispatch_vs_edd_tat'),
            dispatch_vs_delivery_tat=data.get('dispatch_vs_delivery_tat'),
            actual_logistics_cost=data.get('actual_logistics_cost'),
        )
        return JsonResponse({'success': True, 'id': obj.id}, status=201)
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


def lp_update_api(request, id):
    if request.method != 'PUT':
        return JsonResponse({'success': False, 'message': 'PUT required'}, status=405)
    try:
        obj = LogisticsPerformance.objects.get(id=id)
    except LogisticsPerformance.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Not found'}, status=404)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid JSON'}, status=400)

    # Carry forward the costs the edit form may not send, so actual cost
    # (basic + other) recomputes from the full picture, not basic-only.
    if data.get('basic_logistics_cost') in (None, ''):
        data['basic_logistics_cost'] = obj.basic_logistics_cost
    if data.get('other_charges') in (None, ''):
        data['other_charges'] = obj.other_charges

    # Recompute calculated fields whenever courier_code / mode / dates change
    _compute_lp_fields(data)

    for field in ['division', 'location', 'plant_name', 'billing_doc', 'doc_type', 'shipto_party',
                  'shipto_name', 'shipto_city', 'pincode', 'courier_no', 'courier_code', 'courier_name',
                  'docket_no', 'mode', 'remarks', 'cost_center', 'shipto_region', 'zone', 'creator']:
        if field in data:
            setattr(obj, field, data[field])

    for date_field in ['billing_date', 'dispatch_date', 'delivery_date', 'expected_delivery_date']:
        if date_field in data:
            setattr(obj, date_field, _parse_lp_date(data[date_field]))

    for dec_field in ['inv_value', 'billed_qty', 'ch_weight', 'basic_logistics_cost', 'other_charges', 'actual_logistics_cost']:
        if data.get(dec_field) not in (None, ''):
            setattr(obj, dec_field, data[dec_field])

    for int_field in ['boxes', 'tat_from_master', 'dispatch_vs_edd_tat', 'dispatch_vs_delivery_tat']:
        if data.get(int_field) is not None:
            setattr(obj, int_field, data[int_field])

    obj.save()
    return JsonResponse({'success': True, 'id': obj.id})


def lp_delete_api(request, id):
    if request.method != 'DELETE':
        return JsonResponse({'success': False, 'message': 'DELETE required'}, status=405)
    try:
        obj = LogisticsPerformance.objects.get(id=id)
        obj.soft_delete(request.user.username)
        return JsonResponse({'success': True, 'message': 'Record deleted'})
    except LogisticsPerformance.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Not found'}, status=404)
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


def lp_bulk_delete_api(request):
    """Soft-delete multiple records at once. Body: {"ids": [1, 2, 3]}."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'POST required'}, status=405)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid JSON'}, status=400)

    ids = data.get('ids') or []
    if not isinstance(ids, list) or not ids:
        return JsonResponse({'success': False, 'message': 'No ids provided'}, status=400)
    try:
        ids = [int(i) for i in ids]
    except (TypeError, ValueError):
        return JsonResponse({'success': False, 'message': 'Invalid id list'}, status=400)

    try:
        username = request.user.username
        deleted = 0
        for obj in LogisticsPerformance.objects.filter(id__in=ids):
            obj.soft_delete(username)
            deleted += 1
        return JsonResponse({'success': True, 'deleted': deleted,
                             'message': f'{deleted} record(s) deleted'})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


def lp_upload_api(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'POST required'}, status=405)
    file_obj = request.FILES.get('file')
    if not file_obj:
        return JsonResponse({'success': False, 'message': 'No file uploaded'}, status=400)
    try:
        rows = _read_uploaded_location_rows(file_obj, file_obj.name)   # reuse existing parser
    except ValueError as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=400)
    except Exception:
        return JsonResponse({'success': False, 'message': 'Could not parse file'}, status=400)

    # Same split as the Location Master upload: past this size the preview is
    # a session row and a response too big to be useful, built by a request
    # the gateway will not wait for. Those are checked by a background job
    # that writes nothing — the page watches it, then offers Import.
    limit = getattr(settings, 'LP_SYNC_MAX_ROWS', 5000)
    if len(rows) > limit:
        return _start_lp_background_import(request, file_obj, len(rows),
                                           dry_run=True)

    preview_rows = _build_lp_preview(rows)
    token = secrets.token_urlsafe(16)
    request.session['lp_upload_preview'] = {
        'token': token,
        'rows':  preview_rows,
        'created_at': timezone.now().isoformat(),
    }
    request.session.modified = True

    has_rejects = any(r['status'] == 'error' for r in preview_rows)
    return JsonResponse({
        'success': True,
        'message': 'File parsed successfully',
        'token':   token,
        'rows':    preview_rows,
        'count':   len(preview_rows),
        'rejects_url': (reverse('logistics:lp_preview_rejects_download')
                        if has_rejects else None),
    })


def _start_lp_background_import(request, file_obj, row_count, dry_run=False):
    """Save the sheet, create the job row, hand it to a worker."""
    from .tasks import dispatch_lp_upload

    file_obj.seek(0)
    upload = LPUpload.objects.create(
        original_name=file_obj.name[:255],
        total_rows=row_count,
        status=LPUpload.Status.PENDING,
        phase=LPUpload.Phase.QUEUED,
        dry_run=dry_run,
    )
    upload.file.save(file_obj.name, file_obj, save=True)

    mode = dispatch_lp_upload(upload.pk, getattr(request.user, 'username', None),
                              _lp_creator(request))

    return JsonResponse({
        'success': True,
        'mode': 'background',
        'dispatch': mode,
        'upload_id': upload.pk,
        'count': row_count,
        'dry_run': dry_run,
        'message': 'Checking %s rows — nothing is written until you press Import.'
                   % f'{row_count:,}',
    })


def _lp_creator(request):
    """The name an import stamps on the rows it writes, as lp_confirm_api did."""
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return ''
    return user.get_full_name() or user.username


@_lp_api_require('super', 'member')
def lp_upload_status_api(request, pk):
    """Progress for one background LP check or import — polled by the page."""
    from .services.location_import import SAMPLE_LIMIT

    upload = LPUpload.objects.filter(pk=pk).first()
    if upload is None:
        return JsonResponse({'success': False, 'message': 'Upload not found'},
                            status=404)

    return JsonResponse({
        'success': True,
        'upload_id': upload.pk,
        'status': upload.status,
        'phase': upload.phase,
        'phase_label': upload.get_phase_display(),
        'progress_pct': upload.progress_pct,
        'processed_rows': upload.processed_rows,
        'total_rows': upload.total_rows,
        'created': upload.created_count,
        'updated': upload.updated_count,
        'duplicates': upload.duplicate_count,
        'errors': upload.error_count,
        'message': upload.message or '',
        'running': upload.is_running,
        'seconds': upload.duration_seconds,
        'dry_run': upload.dry_run,
        'rejects_url': (
            reverse('logistics:lp_rejects_download', args=[upload.pk])
            if upload.rejects_file else None
        ),
        # Only on a finished check: a half-built list reads as a result.
        'sample_rows': (
            upload.sample_rows
            if (upload.dry_run and not upload.is_running) else []
        ),
        'sample_total': (upload.updated_count + upload.duplicate_count
                         + upload.error_count),
        'sample_limit': SAMPLE_LIMIT,
        'can_commit': bool(
            upload.dry_run
            and upload.status == LPUpload.Status.COMPLETED
            and (upload.created_count or upload.updated_count)
            and not upload.commits.exclude(
                status=LPUpload.Status.FAILED).exists()
        ),
        'writable': upload.created_count + upload.updated_count,
    })


@_lp_api_require('super', 'member')
def lp_commit_api(request, pk):
    """
    Turn a finished check into the real import — the Confirm Import button for
    a large sheet. A second job against the same saved file, dry_run off.
    Refuses anything but a completed check, and a second commit of it.
    """
    if request.method != 'POST':
        return JsonResponse({'success': False,
                             'message': 'Commit must use POST'}, status=405)

    check = LPUpload.objects.filter(pk=pk).first()
    if check is None:
        return JsonResponse({'success': False,
                             'message': 'Upload not found'}, status=404)
    if not check.dry_run:
        return JsonResponse({'success': False,
                             'message': 'That upload was already an import, '
                                        'not a check.'}, status=400)
    if check.status != LPUpload.Status.COMPLETED:
        return JsonResponse({'success': False,
                             'message': 'The check has not finished yet.'},
                            status=409)

    existing = check.commits.exclude(status=LPUpload.Status.FAILED).first()
    if existing is not None:
        return JsonResponse({
            'success': False,
            'message': 'This file has already been imported.',
            'upload_id': existing.pk,
        }, status=409)

    if not (check.created_count or check.updated_count):
        return JsonResponse({'success': False,
                             'message': 'The check found nothing to write.'},
                            status=400)

    from .tasks import dispatch_lp_upload

    job = LPUpload.objects.create(
        file=check.file.name,
        original_name=check.original_name,
        total_rows=check.total_rows,
        status=LPUpload.Status.PENDING,
        phase=LPUpload.Phase.QUEUED,
        dry_run=False,
        source_upload=check,
    )
    mode = dispatch_lp_upload(job.pk, getattr(request.user, 'username', None),
                              _lp_creator(request))

    return JsonResponse({
        'success': True,
        'upload_id': job.pk,
        'dispatch': mode,
        'message': 'Importing %s rows.'
                   % f'{check.created_count + check.updated_count:,}',
    })


# The rejects workbook — the uploader's own columns with the row and reason in
# front, so it can be fixed in Excel and uploaded again.
LP_REJECT_HEADERS = [
    'Row', 'Reason',
    'division', 'location', 'plant_name', 'billing_doc', 'billing_date',
    'inv_value', 'doc_type', 'billed_qty', 'shipto_party', 'shipto_name',
    'shipto_city', 'pincode', 'courier_no', 'courier_code', 'courier_name',
    'docket_no', 'mode', 'boxes', 'ch_weight', 'dispatch_date', 'delivery_date',
    'basic_logistics_cost', 'other_charges', 'remarks', 'cost_center',
    'shipto_region', 'zone',
]


@_lp_require('super', 'member')
def lp_rejects_download(request, pk):
    """The rejected rows of one background LP check or import, as a workbook."""
    upload = LPUpload.objects.filter(pk=pk).first()
    if upload is None or not upload.rejects_file:
        raise Http404('No rejected rows were recorded for that upload.')

    return FileResponse(
        upload.rejects_file.open('rb'),
        as_attachment=True,
        filename='lp_rejected_rows_%s.xlsx' % upload.pk,
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )


def lp_preview_rejects_download(request):
    """The rejected rows of the small-sheet preview in this session."""
    from .services.location_import import _RejectSheet

    preview = request.session.get('lp_upload_preview') or {}
    rejects = _RejectSheet(LP_REJECT_HEADERS)
    for r in preview.get('rows', []):
        if r.get('status') == 'error':
            rejects.add(r.get('row'), r.get('message', ''), r.get('data') or {})
    if rejects.book is None:
        raise Http404('No rejected rows in the current preview.')

    buffer = io.BytesIO()
    rejects.book.save(buffer)
    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = 'attachment; filename="lp_rejected_rows.xlsx"'
    return response


def lp_preview_api(request):
    preview = request.session.get('lp_upload_preview')
    if not preview:
        return JsonResponse({'success': False, 'message': 'No preview available'}, status=404)
    return JsonResponse({'success': True, 'token': preview['token'], 'rows': preview['rows'], 'count': len(preview['rows'])})


def _lp_model_fields(d, creator):
    """
    LogisticsPerformance field values for one previewed row, except the
    Docket No + Billing Doc key. Shared by the confirm view and the bulk job.
    """
    def safe_dec(v): return v if v not in ('', None) else None

    def safe_int(v):
        try: return int(v) if v not in ('', None) else None
        except (TypeError, ValueError): return None

    return dict(
        division=d.get('division', ''),
        location=d.get('location', ''),
        plant_name=d.get('plant_name', ''),
        billing_date=_parse_lp_date(d.get('billing_date')),
        inv_value=safe_dec(d.get('inv_value')),
        doc_type=d.get('doc_type', ''),
        billed_qty=safe_dec(d.get('billed_qty')),
        shipto_party=d.get('shipto_party', ''),
        shipto_name=d.get('shipto_name', ''),
        shipto_city=d.get('shipto_city', ''),
        pincode=d.get('pincode', ''),
        courier_no=d.get('courier_no', ''),
        courier_code=d.get('courier_code', ''),
        courier_name=d.get('courier_name', ''),
        mode=d.get('mode', ''),
        boxes=safe_int(d.get('boxes')),
        ch_weight=safe_dec(d.get('ch_weight')),
        dispatch_date=_parse_lp_date(d.get('dispatch_date')),
        delivery_date=_parse_lp_date(d.get('delivery_date')),
        basic_logistics_cost=safe_dec(d.get('basic_logistics_cost')),
        other_charges=safe_dec(d.get('other_charges')),
        remarks=d.get('remarks', ''),
        cost_center=d.get('cost_center', ''),
        shipto_region=d.get('shipto_region', ''),
        zone=d.get('zone', ''),
        creator=creator,
        tat_from_master=safe_int(d.get('tat_from_master')),
        expected_delivery_date=_parse_lp_date(d.get('expected_delivery_date')),
        dispatch_vs_edd_tat=safe_int(d.get('dispatch_vs_edd_tat')),
        dispatch_vs_delivery_tat=safe_int(d.get('dispatch_vs_delivery_tat')),
        actual_logistics_cost=safe_dec(d.get('actual_logistics_cost')),
    )


def lp_confirm_api(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'POST required'}, status=405)
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid JSON'}, status=400)

    token   = payload.get('token')
    preview = request.session.get('lp_upload_preview')
    if not preview or preview.get('token') != token:
        return JsonResponse({'success': False, 'message': 'Token not found or expired'}, status=400)

    creator = _lp_creator(request)
    imported = 0
    # One transaction: a row that fails part-way through leaves nothing
    # written, rather than half the file imported and the preview still live.
    try:
        with transaction.atomic():
            for row in preview['rows']:
                # 'update' rows are the ones matching a stored Docket No +
                # Billing Doc; they were imported (as updates) before the
                # preview could tell them apart. Duplicates in the file and
                # rejects are skipped.
                if row['status'] not in ('ok', 'update'):
                    continue
                d = row['data']
                docket = d.get('docket_no', '')
                billing = d.get('billing_doc', '')
                fields = _lp_model_fields(d, creator)

                # Re-upload: if a record with the same six key fields
                # (LP_KEY_FIELDS) already exists, update it instead of
                # inserting a duplicate. Narrowed by the indexed docket +
                # billing doc, then compared on the full key. If docket or
                # billing doc is blank we can't match reliably, so insert as a
                # new record. Active rows only (the default manager).
                existing = None
                key = _lp_key(d)
                if key is not None:
                    existing = next(
                        (obj for obj in LogisticsPerformance.objects.filter(
                            docket_no=docket, billing_doc=billing)
                         if _lp_key_of(obj) == key),
                        None)
                if existing:
                    for field_name, value in fields.items():
                        setattr(existing, field_name, value)
                    existing.save()
                else:
                    LogisticsPerformance.objects.create(
                        docket_no=docket, billing_doc=billing, **fields,
                    )
                imported += 1
    except Exception as exc:                      # noqa: BLE001 — reported to the page
        logger.exception('LP confirm import failed')
        return JsonResponse({
            'success': False,
            'message': 'Import failed — nothing was saved. %s: %s'
                       % (type(exc).__name__, exc),
        }, status=500)

    request.session.pop('lp_upload_preview', None)
    request.session.modified = True

    return JsonResponse({
        'success':  True,
        'imported': imported,
        'skipped':  len(preview['rows']) - imported,
        'total':    len(preview['rows']),
    })


# ─────────────────────────────────────────────────────────────
# PENDING RECORDS
# ─────────────────────────────────────────────────────────────

def lp_pending_api(request):
    """Return records whose doc_type maps to a pending_show=True sales type
    and have at least one of dispatch_date, delivery_date, basic_logistics_cost missing."""
    pending_doc_types = DomesticSalesCard.objects.filter(pending_show=True).values_list('sales_type', flat=True)

    qs = LogisticsPerformance.objects.filter(
        doc_type__in=pending_doc_types
    ).filter(
        Q(dispatch_date__isnull=True) |
        Q(delivery_date__isnull=True) |
        Q(basic_logistics_cost__isnull=True)
    ).order_by('-id')

    data = []
    for r in qs:
        pending = []
        if not r.dispatch_date:         pending.append('Dispatch Date')
        if not r.delivery_date:         pending.append('Delivery Date')
        if not r.basic_logistics_cost:  pending.append('Logistics Cost')

        data.append({
            'id':                   r.id,
            'division':             r.division,
            'location':             r.location,
            'plant_name':           r.plant_name,
            'billing_doc':          r.billing_doc,
            'billing_date':         r.billing_date.isoformat() if r.billing_date else None,
            'shipto_name':          r.shipto_name,
            'shipto_city':          r.shipto_city,
            'docket_no':            r.docket_no,
            'courier_name':         r.courier_name,
            'mode':                 r.mode,
            'dispatch_date':        r.dispatch_date.isoformat() if r.dispatch_date else None,
            'delivery_date':        r.delivery_date.isoformat() if r.delivery_date else None,
            'basic_logistics_cost': str(r.basic_logistics_cost or ''),
            'remarks':              r.remarks,
            'cost_center':          r.cost_center,
            'creator':              r.creator,
            'zone':                 r.zone,
            'pending_fields':       pending,
        })

    return JsonResponse({'success': True, 'data': data, 'total': len(data)})


def lp_pending_export_api(request):
    """Download all pending records as an Excel file ready to be filled in."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment

    pending_doc_types = DomesticSalesCard.objects.filter(pending_show=True).values_list('sales_type', flat=True)

    qs = LogisticsPerformance.objects.filter(
        doc_type__in=pending_doc_types
    ).filter(
        Q(dispatch_date__isnull=True) |
        Q(delivery_date__isnull=True) |
        Q(basic_logistics_cost__isnull=True)
    ).order_by('-id')

    wb = Workbook()
    ws = wb.active
    ws.title = 'Pending Records'

    headers = [
        'ID', 'Division', 'Location', 'Plant Name', 'Billing Doc',
        'Billing Date', 'Shipto Name', 'Shipto City', 'Docket No',
        'Courier Name', 'Mode', 'Dispatch Date', 'Delivery Date',
        'Basic Logistics Cost', 'Remarks', 'Cost Center',
        'Creator', 'Zone',
    ]

    header_fill   = PatternFill('solid', fgColor='1E3A5F')
    pending_fill  = PatternFill('solid', fgColor='FFF3CD')
    header_font   = Font(bold=True, color='FFFFFF', size=10)
    pending_font  = Font(bold=True, color='856404', size=10)
    pending_cols  = {'Dispatch Date', 'Delivery Date', 'Basic Logistics Cost'}

    for col_idx, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_idx, value=h)
        if h in pending_cols:
            cell.fill   = pending_fill
            cell.font   = pending_font
        else:
            cell.fill   = header_fill
            cell.font   = header_font
        cell.alignment = Alignment(horizontal='center', vertical='center')

    for r in qs:
        ws.append([
            r.id,
            r.division or '',
            r.location or '',
            r.plant_name or '',
            r.billing_doc or '',
            r.billing_date.isoformat() if r.billing_date else '',
            r.shipto_name or '',
            r.shipto_city or '',
            r.docket_no or '',
            r.courier_name or '',
            r.mode or '',
            r.dispatch_date.isoformat() if r.dispatch_date else '',
            r.delivery_date.isoformat() if r.delivery_date else '',
            str(r.basic_logistics_cost) if r.basic_logistics_cost else '',
            r.remarks or '',
            r.cost_center or '',
            r.creator or '',
            r.zone or '',
        ])

    # Auto-fit columns
    for col in ws.columns:
        max_len = max((len(str(c.value or '')) for c in col), default=0)
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 30)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    response = HttpResponse(
        buf.read(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = 'attachment; filename="pending_logistics_records.xlsx"'
    return response


def lp_pending_update_upload_api(request):
    """Parse an uploaded Excel/CSV of pending records and store a preview in session."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'POST required'}, status=405)

    file_obj = request.FILES.get('file')
    if not file_obj:
        return JsonResponse({'success': False, 'message': 'No file uploaded'}, status=400)

    try:
        rows = _read_uploaded_location_rows(file_obj, file_obj.name)
    except ValueError as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=400)
    except Exception:
        return JsonResponse({'success': False, 'message': 'Could not parse file'}, status=400)

    preview_rows = []
    for idx, raw in enumerate(rows, start=2):
        def n(v): return str(v).strip() if v not in (None, '') else ''

        row_id = n(raw.get('id') or raw.get('ID'))
        if not row_id:
            preview_rows.append({'row': idx, 'status': 'error', 'message': 'Missing ID column', 'data': {}})
            continue

        try:
            rec_id = int(row_id)
        except ValueError:
            preview_rows.append({'row': idx, 'status': 'error', 'message': f'Invalid ID: {row_id}', 'data': {}})
            continue

        try:
            obj = LogisticsPerformance.objects.get(id=rec_id)
        except LogisticsPerformance.DoesNotExist:
            preview_rows.append({'row': idx, 'status': 'error', 'message': f'ID {rec_id} not found', 'data': {'id': rec_id}})
            continue

        dispatch_date_raw    = n(raw.get('dispatch date') or raw.get('Dispatch Date') or raw.get('dispatch_date'))
        delivery_date_raw    = n(raw.get('delivery date') or raw.get('Delivery Date') or raw.get('delivery_date'))
        logistics_cost_raw   = n(raw.get('basic logistics cost') or raw.get('Basic Logistics Cost') or raw.get('basic_logistics_cost'))

        changes = {}
        if dispatch_date_raw:
            parsed = _parse_lp_date(dispatch_date_raw)
            if parsed:
                changes['dispatch_date'] = parsed.isoformat()
        if delivery_date_raw:
            parsed = _parse_lp_date(delivery_date_raw)
            if parsed:
                changes['delivery_date'] = parsed.isoformat()
        if logistics_cost_raw:
            changes['basic_logistics_cost'] = logistics_cost_raw

        if not changes:
            preview_rows.append({'row': idx, 'status': 'skip', 'message': 'No new values provided', 'data': {'id': rec_id, 'docket_no': obj.docket_no}})
            continue

        preview_rows.append({
            'row':    idx,
            'status': 'ok',
            'data': {
                'id':         rec_id,
                'division':   obj.division,
                'location':   obj.location,
                'docket_no':  obj.docket_no,
                'billing_doc': obj.billing_doc,
                'current': {
                    'dispatch_date':        obj.dispatch_date.isoformat() if obj.dispatch_date else None,
                    'delivery_date':        obj.delivery_date.isoformat() if obj.delivery_date else None,
                    'basic_logistics_cost': str(obj.basic_logistics_cost or ''),
                },
                'changes': changes,
            },
        })

    token = secrets.token_urlsafe(16)
    request.session['lp_pending_update_preview'] = {
        'token': token,
        'rows':  preview_rows,
    }
    request.session.modified = True

    return JsonResponse({
        'success': True,
        'token':   token,
        'rows':    preview_rows,
        'count':   len(preview_rows),
    })


def lp_pending_update_confirm_api(request):
    """Apply the pending update (fill in missing fields for matched records)."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'POST required'}, status=405)

    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid JSON'}, status=400)

    token   = payload.get('token')
    preview = request.session.get('lp_pending_update_preview')
    if not preview or preview.get('token') != token:
        return JsonResponse({'success': False, 'message': 'Token not found or expired'}, status=400)

    updated = 0
    for row in preview['rows']:
        if row['status'] != 'ok':
            continue
        d = row['data']
        changes = d.get('changes', {})
        try:
            obj = LogisticsPerformance.objects.get(id=d['id'])
        except LogisticsPerformance.DoesNotExist:
            continue

        if 'dispatch_date' in changes:
            obj.dispatch_date = _parse_lp_date(changes['dispatch_date'])
        if 'delivery_date' in changes:
            obj.delivery_date = _parse_lp_date(changes['delivery_date'])
        if 'basic_logistics_cost' in changes:
            try:
                obj.basic_logistics_cost = changes['basic_logistics_cost']
            except Exception:
                pass

        # Recompute calculated fields
        update_data = {
            'dispatch_date': obj.dispatch_date.isoformat() if obj.dispatch_date else None,
            'delivery_date': obj.delivery_date.isoformat() if obj.delivery_date else None,
            'courier_code':  obj.courier_code or '',
            'courier_name':  obj.courier_name or '',
            'mode':          obj.mode or '',
            'basic_logistics_cost': obj.basic_logistics_cost,
            'other_charges':        obj.other_charges,
        }
        _compute_lp_fields(update_data)
        obj.tat_from_master          = update_data.get('tat_from_master')
        obj.expected_delivery_date   = _parse_lp_date(update_data.get('expected_delivery_date'))
        obj.dispatch_vs_edd_tat      = update_data.get('dispatch_vs_edd_tat')
        obj.dispatch_vs_delivery_tat = update_data.get('dispatch_vs_delivery_tat')
        obj.actual_logistics_cost    = update_data.get('actual_logistics_cost')

        obj.save()
        updated += 1

    request.session.pop('lp_pending_update_preview', None)
    request.session.modified = True

    return JsonResponse({
        'success': True,
        'updated': updated,
        'skipped': len(preview['rows']) - updated,
        'total':   len(preview['rows']),
    })


# ─────────────────────────────────────────────────────────────────────────────
# LOGISTICS PERFORMANCE REPORT
# ─────────────────────────────────────────────────────────────────────────────

# Budget LC %, division display names and the division list all come from the
# Division master table (budget_lc_percent). The shared helpers live in
# services.common so the dashboard, report and export all agree.
from .services.common import (  # noqa: E402
    budget_lc as _budget_lc,
    division_maps as _division_maps,
)


def _division_label(code, display_map=None):
    """Code stored in DB -> label shown to users (e.g. MILSPL -> MICRO)."""
    if display_map is None:
        _, display_map, _ = _division_maps()
    return display_map.get(code, code)


def _division_code(label, reverse_map=None):
    """Label shown to users -> code stored in DB (e.g. MICRO -> MILSPL)."""
    if reverse_map is None:
        _, _, reverse_map = _division_maps()
    return reverse_map.get(label, label)


def _safe_pct(num, den, dp=2):
    if not den:
        return 0.0
    v = round((num / den) * 100, dp)
    return 0.0 if (v != v) else v   # NaN guard


def _apply_lp_filters(qs, params):
    """Apply common filters from request GET params to a LogisticsPerformance queryset."""
    date_from   = params.get('date_from')
    date_to     = params.get('date_to')
    division    = params.get('division')
    mode        = params.get('mode')
    courier     = params.get('courier')
    plant       = params.get('plant')
    sales_type  = params.get('sales_type')

    if date_from:
        qs = qs.filter(billing_date__gte=date_from)
    if date_to:
        qs = qs.filter(billing_date__lte=date_to)
    if division:
        # Accept either the stored code (MILSPL) or the display label (MICRO).
        qs = qs.filter(division=_division_code(division))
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


@_lp_require('super', 'admin', 'member')
@uses_components("data_table", "modal", "master_page")
def logistics_performance_report_page(request):
    """Render the report page, passing dropdown options to the template."""

    lp = LogisticsPerformance.objects.all()

    # Divisions come from the Division master (non-deleted, distinct).
    try:
        divisions = sorted(set(filter(None,
            DivisionMaster.objects.filter(is_deleted=False).filter(code=101)
            .values_list('division', flat=True))))
    except Exception:
        divisions = []
    if not divisions:   # fallback if master is empty / table not migrated yet
        divisions = sorted(filter(None, lp.values_list('division', flat=True).distinct()))
    # Modes come from the Mode master (authoritative list). Any mode present in the
    # data but missing from the master is collapsed into a single "Other" option.
    try:
        modes = sorted(set(filter(None,
            ModeMaster.objects.filter(is_deleted=False).values_list('mode', flat=True))))
    except Exception:
        modes = []
    lp_modes = set(filter(None, lp.values_list('mode', flat=True).distinct()))
    if not modes:   # fallback if master is empty / table not migrated yet
        modes = sorted(lp_modes)
    else:
        master_set = {m.strip().lower() for m in modes}
        if any(m.strip().lower() not in master_set for m in lp_modes):
            modes.append('Other')
    couriers    = sorted(filter(None, lp.values_list('courier_name', flat=True).distinct()))
    plants      = sorted(filter(None, lp.values_list('plant_name',  flat=True).distinct()))
    locations   = sorted(filter(None,
                    PincodeMaster.objects.values_list('location', flat=True).distinct()))
    # Modes available for the Pincode Search tab come from the pincode rate master.
    pincode_modes = sorted(filter(None,
                    PincodeMaster.objects.filter(is_active=True)
                    .values_list('mode', flat=True).distinct()))
    sales_types = sorted(filter(None,
                    DomesticSalesCard.objects.values_list('sales_type_description', flat=True).distinct()))

    # Division -> plants map, so the Plant dropdown can be filtered by Division.
    plant_map = {}
    for div, plant in lp.values_list('division', 'plant_name').distinct():
        if not div or not plant:
            continue
        plant_map.setdefault(div, set()).add(plant)
    plant_map = {div: sorted(ps) for div, ps in plant_map.items()}

    return render(request, 'logistics_performance/logistics_performance_report.html', {
        'divisions_json':   json.dumps(divisions),
        'modes_json':       json.dumps(modes),
        'couriers_json':    json.dumps(couriers),
        'plants_json':      json.dumps(plants),
        'plant_map_json':   json.dumps(plant_map),
        'pincode_modes_json': json.dumps(pincode_modes),
        'locations_json':   json.dumps(locations),
        'sales_types_json': json.dumps(sales_types),
    })


# ── Report: header stats ──────────────────────────────────────────────────────

def report_stats_api(request):
    """Overall statistics shown in the page header."""
    qs = _apply_lp_filters(LogisticsPerformance.objects.all(), request.GET)

    total      = qs.count()
    # hit  = actual delivery TAT <= expected EDD TAT  (both non-null)
    tat_qs = qs.filter(
        dispatch_vs_delivery_tat__isnull=False,
        dispatch_vs_edd_tat__isnull=False,
        dispatch_vs_edd_tat__gt=0,
    )
    on_time    = tat_qs.filter(dispatch_vs_delivery_tat__lte=F('dispatch_vs_edd_tat')).count()
    delayed    = tat_qs.filter(dispatch_vs_delivery_tat__gt =F('dispatch_vs_edd_tat')).count()
    pending    = qs.filter(
        Q(dispatch_date__isnull=True) | Q(delivery_date__isnull=True)
    ).count()

    return JsonResponse({
        'success': True,
        'stats': {
            'total':   total,
            'on_time': on_time,
            'delayed': delayed,
            'pending': pending,
        }
    })


# ── Report: TAT (State / Zone / Division) ─────────────────────────────────────

def report_tat_api(request):
    """
    TAT performance summary.
    ?group_by=State|Zone|Division  (default Division)
    Plus standard filters.
    """
    group_by = request.GET.get('group_by', 'Division')
    field_map = {
        'State':    'shipto_region',
        'Zone':     'zone',
        'Division': 'division',
    }
    db_field = field_map.get(group_by, 'division')

    qs = _apply_lp_filters(LogisticsPerformance.objects.all(), request.GET)
    qs = qs.filter(
        dispatch_vs_edd_tat__isnull=False,
        dispatch_vs_delivery_tat__isnull=False,
        dispatch_vs_edd_tat__gt=0,
    ).exclude(**{f'{db_field}__isnull': True}).exclude(**{f'{db_field}': ''})

    rows = qs.values(db_field).annotate(
        grand_total=Count('id'),
        hit=Sum(Case(
            When(dispatch_vs_delivery_tat__lte=F('dispatch_vs_edd_tat'), then=1),
            default=0, output_field=IntegerField()
        )),
        miss=Sum(Case(
            When(dispatch_vs_delivery_tat__gt=F('dispatch_vs_edd_tat'), then=1),
            default=0, output_field=IntegerField()
        )),
    ).order_by(db_field)

    _, display_map, _ = _division_maps()
    data = []
    for r in rows:
        grand = r['grand_total'] or 0
        hit   = r['hit']         or 0
        miss  = r['miss']        or 0
        label = r[db_field] or '(blank)'
        # Only the Division grouping needs the code->display translation.
        if group_by == 'Division':
            label = _division_label(label, display_map)
        data.append({
            'label':       label,
            'hit':         hit,
            'miss':        miss,
            'grand_total': grand,
            'hit_pct':     _safe_pct(hit,  grand),
            'miss_pct':    _safe_pct(miss, grand),
            'grand_pct':   round(_safe_pct(hit, grand) + _safe_pct(miss, grand), 2),
        })

    return JsonResponse({'success': True, 'group_by': group_by, 'data': data})


# ── Report: Cost (Division / Mode / State) ─────────────────────────────────────

def report_cost_api(request):
    """
    Logistics cost vs budget.
    ?view_by=Division|Mode|State  (default Division)
    """
    view_by  = request.GET.get('view_by', 'Division')
    field_map = {
        'Division': ['division'],
        'Mode':     ['division', 'mode'],
        'State':    ['division', 'shipto_region'],
    }
    group_fields = field_map.get(view_by, ['division'])

    qs = _apply_lp_filters(LogisticsPerformance.objects.all(), request.GET)

    # Sales type multi-filter: descriptions → actual SAP doc-type codes via DomesticSalesCard
    sales_types = request.GET.get('sales_types', '').strip()
    if sales_types:
        st_list = [s.strip() for s in sales_types.split(',') if s.strip()]
        if st_list:
            # Translate description labels to the SAP codes stored in doc_type
            type_codes = list(DomesticSalesCard.objects.filter(
                sales_type_description__in=st_list
            ).values_list('sales_type', flat=True).distinct())
            if type_codes:
                qs = qs.filter(doc_type__in=type_codes)

    rows = qs.values(*group_fields).annotate(
        total_sales    = Sum('inv_value'),
        total_lc_basic = Sum('basic_logistics_cost'),
        total_lc_other = Sum('other_charges'),
    ).order_by(*group_fields)

    budget_map, display_map, _ = _division_maps()
    data = []
    for r in rows:
        div    = r.get('division') or ''
        sales  = float(r['total_sales']    or 0)
        lc_b   = float(r['total_lc_basic'] or 0)
        lc_o   = float(r['total_lc_other'] or 0)
        actual = lc_b + lc_o
        budget = _budget_lc(div, budget_map)
        actual_pct = _safe_pct(actual, sales)
        abs_amount = round(((sales * budget) / 100) - actual, 2)

        entry = {
            'division':    _division_label(div, display_map),
            'total_sales': round(sales,  2),
            'actual_lc':   round(actual, 2),
            'actual_lc_pct':  actual_pct,
            'budget_lc_pct':  budget,
            'diff_pct':       round(budget - actual_pct, 2),
            'abs_amount':     abs_amount,
        }
        if view_by == 'Mode':
            entry['mode']  = r.get('mode') or '(blank)'
        if view_by == 'State':
            entry['state'] = r.get('shipto_region') or 'Other Region'

        data.append(entry)

    return JsonResponse({'success': True, 'view_by': view_by, 'data': data})


# ── Report: Courier-wise delivery performance ──────────────────────────────────

def report_courier_api(request):
    """
    Monthly courier-wise delivery bucket counts (on-time, 1-day delay … 5+ days).
    """
    qs = _apply_lp_filters(LogisticsPerformance.objects.all(), request.GET)
    qs = qs.filter(
        dispatch_vs_edd_tat__isnull=False,
        dispatch_vs_delivery_tat__isnull=False,
        dispatch_vs_edd_tat__gt=0,
        courier_name__isnull=False,
    ).exclude(courier_name='')

    qs = qs.annotate(
        diff=ExpressionWrapper(
            F('dispatch_vs_delivery_tat') - F('dispatch_vs_edd_tat'),
            output_field=IntegerField()
        ),
        yr=ExtractYear('billing_date'),
        mo=ExtractMonth('billing_date'),
    )

    rows = qs.values('yr', 'mo', 'courier_name', 'mode').annotate(
        d0=Sum(Case(When(diff__lte=0, then=1), default=0, output_field=IntegerField())),
        d1=Sum(Case(When(diff=1,     then=1), default=0, output_field=IntegerField())),
        d2=Sum(Case(When(diff=2,     then=1), default=0, output_field=IntegerField())),
        d3=Sum(Case(When(diff=3,     then=1), default=0, output_field=IntegerField())),
        d4=Sum(Case(When(diff=4,     then=1), default=0, output_field=IntegerField())),
        d5=Sum(Case(When(diff__gte=5, then=1), default=0, output_field=IntegerField())),
    ).order_by('yr', 'mo', 'courier_name', 'mode')

    MONTHS = ['', 'January', 'February', 'March', 'April', 'May', 'June',
              'July', 'August', 'September', 'October', 'November', 'December']
    data = []
    for r in rows:
        d0 = r['d0'] or 0; d1 = r['d1'] or 0; d2 = r['d2'] or 0
        d3 = r['d3'] or 0; d4 = r['d4'] or 0; d5 = r['d5'] or 0
        grand = d0 + d1 + d2 + d3 + d4 + d5
        if not grand:
            continue
        mo = r['mo'] or 0
        data.append({
            'year':       r['yr'],
            'month_num':  mo,
            'month_name': MONTHS[mo] if mo else '—',
            'courier':    r['courier_name'],
            'mode':       r['mode'] or '—',
            'd0': d0, 'd1': d1, 'd2': d2, 'd3': d3, 'd4': d4, 'd5': d5,
            'grand':      grand,
            'ontime_pct': _safe_pct(d0, grand, 1),
            'delay_pct':  _safe_pct(d1+d2+d3+d4+d5, grand, 1),
        })

    # Service type lookup from PincodeMaster
    courier_names = list({r['courier'] for r in data})
    svc_map = {}
    for pm in (PincodeMaster.objects
               .filter(courier_name__in=courier_names)
               .exclude(service_type__isnull=True)
               .exclude(service_type='')
               .values('courier_name', 'service_type')
               .distinct()):
        if pm['courier_name'] not in svc_map:
            svc_map[pm['courier_name']] = pm['service_type']
    for r in data:
        r['service_type'] = svc_map.get(r['courier'], '')

    return JsonResponse({'success': True, 'data': data})


# ── Report: Courier LC contribution ────────────────────────────────────────────

def report_lc_api(request):
    """
    Per-courier logistics cost contribution & weight share.
    Requires date_from / date_to.
    """
    qs = _apply_lp_filters(LogisticsPerformance.objects.all(), request.GET)
    qs = qs.filter(courier_name__isnull=False).exclude(courier_name='')

    # Totals
    totals = qs.aggregate(
        total_lc_basic=Sum('basic_logistics_cost'),
        total_lc_other=Sum('other_charges'),
        total_weight  =Sum('ch_weight'),
        total_sales   =Sum('inv_value'),
    )
    total_lc    = float(totals['total_lc_basic'] or 0) + float(totals['total_lc_other'] or 0)
    total_wt    = float(totals['total_weight']   or 0)
    total_sales = float(totals['total_sales']    or 0)

    rows = qs.values('courier_name').annotate(
        sale_val  = Sum('inv_value'),
        lc_basic  = Sum('basic_logistics_cost'),
        lc_other  = Sum('other_charges'),
        wt        = Sum('ch_weight'),
    ).order_by('-lc_basic')

    data = []
    for r in rows:
        sv   = float(r['sale_val']  or 0)
        lcfv = float(r['lc_basic']  or 0) + float(r['lc_other'] or 0)
        wt   = float(r['wt']        or 0)
        data.append({
            'courier':     r['courier_name'],
            'sale_value':  round(sv,   2),
            'lc_fv':       round(lcfv, 2),
            'biz_pct':     _safe_pct(lcfv, total_lc),
            'lc_pct':      _safe_pct(lcfv, sv) if sv else 0,
            'weight':      round(wt, 2),
            'weight_pct':  _safe_pct(wt, total_wt),
        })

    return JsonResponse({
        'success': True,
        'data': data,
        'totals': {
            'total_lc':    round(total_lc,    2),
            'total_wt':    round(total_wt,    2),
            'total_sales': round(total_sales, 2),
        }
    })


# ── Report: Pincode search ──────────────────────────────────────────────────────

def report_pincode_api(request):
    """
    Look up rate, TAT and business allocation for a given pincode.
    ?pincode=XXX  &mode=  &location=  &weight=  &date_from=  &date_to=
    """
    from django.db.models import Sum

    pincode  = (request.GET.get('pincode') or '').strip()
    mode     = (request.GET.get('mode')    or '').strip()
    location = (request.GET.get('location') or '').strip()
    weight   = float(request.GET.get('weight') or 0)
    date_from = request.GET.get('date_from')
    date_to   = request.GET.get('date_to')

    if not pincode:
        return JsonResponse({'success': False, 'message': 'Pincode is required'}, status=400)

    pm_qs = PincodeMaster.objects.filter(pincode=pincode, is_active=True)
    if mode:
        pm_qs = pm_qs.filter(mode__iexact=mode)
    if location:
        # Ahmedabad → Vapi (legacy mapping)
        loc = 'Vapi' if location == 'Ahmedabad' else location
        pm_qs = pm_qs.filter(location__iexact=loc)
    pm_qs = pm_qs.order_by('tat')

    rows = []
    for pm in pm_qs:
        rate    = float(pm.rate)
        min_wt  = float(pm.min_weight or 0)
        amount  = (weight * rate) if weight > min_wt else (min_wt * rate)

        # Business allocation
        lp_qs = LogisticsPerformance.objects.filter(
            pincode=pincode,
            mode__iexact=pm.mode or '',
            courier_name__iexact=pm.courier_name,
        )
        if date_from:
            lp_qs = lp_qs.filter(billing_date__gte=date_from)
        if date_to:
            lp_qs = lp_qs.filter(billing_date__lte=date_to)
        biz_alloc = lp_qs.aggregate(
            total=Sum('basic_logistics_cost')
        )['total'] or 0

        rows.append({
            'courier_name': pm.courier_name,
            'courier_code': pm.courier_code,
            'mode':         pm.mode,
            'rate':         rate,
            'min_weight':   min_wt,
            'tat':          pm.tat,
            'oda_nonoda':   pm.oda_nonoda,
            'zone':         pm.zone,
            'amount':       round(amount, 2),
            'biz_alloc':    round(float(biz_alloc), 2),
            'service_type': pm.service_type,
        })

    # Min-rate and min-TAT highlighting
    if rows:
        all_amounts = [r['amount'] for r in rows]
        all_tats    = [r['tat']    for r in rows]
        sorted_amts = sorted(set(all_amounts))
        sorted_tats = sorted(set(all_tats))
        min_amt  = sorted_amts[0] if sorted_amts else None
        sec_amt  = sorted_amts[1] if len(sorted_amts) > 1 else None
        min_tat  = sorted_tats[0] if sorted_tats else None
        sec_tat  = sorted_tats[1] if len(sorted_tats) > 1 else None
        for r in rows:
            r['amt_rank'] = (
                'best'   if r['amount'] == min_amt else
                'second' if r['amount'] == sec_amt else 'normal'
            )
            r['tat_rank'] = (
                'best'   if r['tat'] == min_tat else
                'second' if r['tat'] == sec_tat else 'normal'
            )

    return JsonResponse({
        'success':  True,
        'data':     rows,
    })


# ─────────────────────────────────────────────────────────────────────────────
# TAT DRILL-DOWN DETAIL API
# ─────────────────────────────────────────────────────────────────────────────

def report_tat_detail_api(request):
    """
    Return individual LP records for a TAT drill-down.
    ?group_by=Division|Zone|State  &label=MEPL  &result=hit|miss  + standard filters
    """
    group_by = request.GET.get('group_by', 'Division')
    label    = request.GET.get('label', '')
    result   = request.GET.get('result', 'hit')   # 'hit' or 'miss'

    field_map = {
        'State':    'shipto_region',
        'Zone':     'zone',
        'Division': 'division',
    }
    db_field = field_map.get(group_by, 'division')

    qs = _apply_lp_filters(LogisticsPerformance.objects.all(), request.GET)
    qs = qs.filter(
        dispatch_vs_edd_tat__isnull=False,
        dispatch_vs_delivery_tat__isnull=False,
        dispatch_vs_edd_tat__gt=0,
    )

    if label:
        # Translate the display label (e.g. MICRO) back to the stored code (MILSPL)
        db_label = _division_code(label) if db_field == 'division' else label
        qs = qs.filter(**{db_field: db_label})

    if result == 'hit':
        qs = qs.filter(dispatch_vs_delivery_tat__lte=F('dispatch_vs_edd_tat'))
    else:
        qs = qs.filter(dispatch_vs_delivery_tat__gt=F('dispatch_vs_edd_tat'))

    qs = qs.order_by('-billing_date')

    data = []
    for r in qs:
        data.append({
            'division':                 r.division or '',
            'location':                 r.location or '',
            'plant_name':               r.plant_name or '',
            'billing_doc':              r.billing_doc or '',
            'billing_date':             r.billing_date.isoformat() if r.billing_date else '',
            'inv_value':                str(r.inv_value or ''),
            'shipto_name':              r.shipto_name or '',
            'shipto_city':              r.shipto_city or '',
            'shipto_region':            r.shipto_region or '',
            'zone':                     r.zone or '',
            'courier_name':             r.courier_name or '',
            'docket_no':                r.docket_no or '',
            'mode':                     r.mode or '',
            'dispatch_date':            r.dispatch_date.isoformat() if r.dispatch_date else '',
            'expected_delivery_date':   r.expected_delivery_date.isoformat() if r.expected_delivery_date else '',
            'delivery_date':            r.delivery_date.isoformat() if r.delivery_date else '',
            'dispatch_vs_edd_tat':      r.dispatch_vs_edd_tat,
            'dispatch_vs_delivery_tat': r.dispatch_vs_delivery_tat,
            'remarks':                  r.remarks or '',
        })

    return JsonResponse({'success': True, 'data': data, 'count': len(data)})


# ─────────────────────────────────────────────────────────────────────────────
# COURIER DRILL-DOWN DETAIL API
# ─────────────────────────────────────────────────────────────────────────────

def report_courier_detail_api(request):
    """
    Return individual LP records for a courier delay-bucket drill-down.
    ?courier=  &month=  &year=  &mode=  &bucket=0..5  + standard filters
    bucket: 0=ontime(diff<=0), 1=diff=1, 2=diff=2, 3=diff=3, 4=diff=4, 5=diff>=5
    """
    courier = request.GET.get('courier', '')
    month   = request.GET.get('month')
    year    = request.GET.get('year')
    mode    = request.GET.get('mode', '')
    bucket  = request.GET.get('bucket')

    qs = _apply_lp_filters(LogisticsPerformance.objects.all(), request.GET)
    qs = qs.filter(
        dispatch_vs_edd_tat__isnull=False,
        dispatch_vs_delivery_tat__isnull=False,
        dispatch_vs_edd_tat__gt=0,
        courier_name__isnull=False,
    ).exclude(courier_name='')

    if courier:
        qs = qs.filter(courier_name=courier)
    if month:
        try:
            qs = qs.filter(billing_date__month=int(month))
        except (ValueError, TypeError):
            pass
    if year:
        try:
            qs = qs.filter(billing_date__year=int(year))
        except (ValueError, TypeError):
            pass
    if mode and mode != '—':
        qs = qs.filter(mode=mode)

    qs = qs.annotate(
        diff=ExpressionWrapper(
            F('dispatch_vs_delivery_tat') - F('dispatch_vs_edd_tat'),
            output_field=IntegerField()
        )
    )

    if bucket is not None:
        try:
            b = int(bucket)
            if b == 0:
                qs = qs.filter(diff__lte=0)
            elif b == 5:
                qs = qs.filter(diff__gte=5)
            else:
                qs = qs.filter(diff=b)
        except (ValueError, TypeError):
            pass

    qs = qs.order_by('-billing_date')

    data = []
    for r in qs:
        data.append({
            'division':                 r.division or '',
            'location':                 r.location or '',
            'plant_name':               r.plant_name or '',
            'billing_doc':              r.billing_doc or '',
            'billing_date':             r.billing_date.isoformat() if r.billing_date else '',
            'inv_value':                str(r.inv_value or ''),
            'shipto_name':              r.shipto_name or '',
            'shipto_city':              r.shipto_city or '',
            'shipto_region':            r.shipto_region or '',
            'zone':                     r.zone or '',
            'courier_name':             r.courier_name or '',
            'docket_no':                r.docket_no or '',
            'mode':                     r.mode or '',
            'dispatch_date':            r.dispatch_date.isoformat() if r.dispatch_date else '',
            'expected_delivery_date':   r.expected_delivery_date.isoformat() if r.expected_delivery_date else '',
            'delivery_date':            r.delivery_date.isoformat() if r.delivery_date else '',
            'dispatch_vs_edd_tat':      r.dispatch_vs_edd_tat,
            'dispatch_vs_delivery_tat': r.dispatch_vs_delivery_tat,
            'remarks':                  r.remarks or '',
        })

    return JsonResponse({'success': True, 'data': data, 'count': len(data)})


# ─────────────────────────────────────────────────────────────────────────────
# EXPORT HELPERS
# ─────────────────────────────────────────────────────────────────────────────

def _excel_header_row(ws, headers, fg='1E3A8A'):
    """Write a styled header row to the worksheet."""
    ws.append(headers)
    hdr_fill = PatternFill(fill_type='solid', fgColor=fg)
    hdr_font = Font(bold=True, color='FFFFFF')
    hdr_align = Alignment(horizontal='center', vertical='center')
    for cell in ws[1]:
        cell.fill  = hdr_fill
        cell.font  = hdr_font
        cell.alignment = hdr_align


def _excel_autofit(ws):
    """Auto-fit column widths (capped at 40)."""
    for col in ws.columns:
        max_len = max((len(str(cell.value or '')) for cell in col), default=8)
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 40)


def _tat_status(edd, actual):
    """Delivery status label used in the raw export sheets (mirrors the legacy report)."""
    if edd is None or actual is None:
        return 'NA'
    diff = actual - edd
    if diff <= 0:
        return 'OK'
    if diff == 1:
        return '1 Day Delay'
    if diff <= 4:
        return f'{diff} Days Delay'
    return '5 and More Days Delay'


# Column layout shared by every raw detail sheet (header + per-record value extractor)
_DETAIL_HEADERS = [
    '#', 'Division', 'Location', 'Plant', 'Billing Doc', 'Billing Date', 'Inv Value',
    'Ship To', 'City', 'Region', 'Zone', 'Courier', 'Docket No', 'Mode', 'Boxes',
    'Ch. Weight', 'Dispatch Date', 'Expected Delivery', 'Delivery Date',
    'EDD TAT', 'Actual TAT', 'Delay Status', 'Remarks',
]


def _detail_row(r, idx):
    """Build one raw-detail row list for the Excel export (order matches _DETAIL_HEADERS)."""
    return [
        idx,
        r.division or '',
        r.location or '',
        r.plant_name or '',
        r.billing_doc or '',
        r.billing_date.isoformat() if r.billing_date else '',
        float(r.inv_value) if r.inv_value is not None else '',
        r.shipto_name or '',
        r.shipto_city or '',
        r.shipto_region or '',
        r.zone or '',
        r.courier_name or '',
        r.docket_no or '',
        r.mode or '',
        r.boxes if r.boxes is not None else '',
        float(r.ch_weight) if r.ch_weight is not None else '',
        r.dispatch_date.isoformat() if r.dispatch_date else '',
        r.expected_delivery_date.isoformat() if r.expected_delivery_date else '',
        r.delivery_date.isoformat() if r.delivery_date else '',
        r.dispatch_vs_edd_tat if r.dispatch_vs_edd_tat is not None else '',
        r.dispatch_vs_delivery_tat if r.dispatch_vs_delivery_tat is not None else '',
        _tat_status(r.dispatch_vs_edd_tat, r.dispatch_vs_delivery_tat),
        r.remarks or '',
    ]


def _add_detail_sheet(wb, qs, title):
    """Append a raw individual-records sheet (mirrors the legacy '…All' export sheet)."""
    ws = wb.create_sheet(title)
    _excel_header_row(ws, _DETAIL_HEADERS)
    for i, r in enumerate(qs, 1):
        ws.append(_detail_row(r, i))
    _excel_autofit(ws)
    return ws


def _excel_response(wb, filename):
    """Return an HttpResponse that downloads the workbook."""
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    resp = HttpResponse(
        buf.read(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    resp['Content-Disposition'] = f'attachment; filename="{filename}"'
    return resp


# ─────────────────────────────────────────────────────────────────────────────
# TAT EXPORT
# ─────────────────────────────────────────────────────────────────────────────

def report_tat_export(request):
    """Download TAT summary as Excel."""
    group_by = request.GET.get('group_by', 'Division')
    field_map = {'State': 'shipto_region', 'Zone': 'zone', 'Division': 'division'}
    db_field  = field_map.get(group_by, 'division')

    qs = _apply_lp_filters(LogisticsPerformance.objects.all(), request.GET)
    qs = qs.filter(
        dispatch_vs_edd_tat__isnull=False,
        dispatch_vs_delivery_tat__isnull=False,
        dispatch_vs_edd_tat__gt=0,
    ).exclude(**{f'{db_field}__isnull': True}).exclude(**{f'{db_field}': ''})

    rows = qs.values(db_field).annotate(
        grand_total=Count('id'),
        hit=Sum(Case(When(dispatch_vs_delivery_tat__lte=F('dispatch_vs_edd_tat'), then=1), default=0, output_field=IntegerField())),
        miss=Sum(Case(When(dispatch_vs_delivery_tat__gt=F('dispatch_vs_edd_tat'), then=1), default=0, output_field=IntegerField())),
    ).order_by(db_field)

    wb = Workbook()
    ws = wb.active
    ws.title = f'TAT_{group_by}'

    _excel_header_row(ws, ['#', group_by, 'Met', 'Not Met', 'Grand Total', 'Met %', 'Not Met %', 'Total %'])

    _, display_map, _ = _division_maps()
    for i, r in enumerate(rows, 1):
        grand = r['grand_total'] or 0
        hit   = r['hit']         or 0
        miss  = r['miss']        or 0
        label = r[db_field] or '(blank)'
        if group_by == 'Division':
            label = _division_label(label, display_map)
        ws.append([
            i, label, hit, miss, grand,
            f"{_safe_pct(hit,  grand)}%",
            f"{_safe_pct(miss, grand)}%",
            f"{round(_safe_pct(hit, grand) + _safe_pct(miss, grand), 2)}%",
        ])

    _excel_autofit(ws)

    # Second sheet: the individual records behind the summary so the drill-down
    # list is exported alongside the totals (matches the legacy report).
    _add_detail_sheet(wb, qs.order_by('-billing_date'), 'Detail Records')

    return _excel_response(wb, f'TAT_Report_{group_by}.xlsx')


# ─────────────────────────────────────────────────────────────────────────────
# COST EXPORT
# ─────────────────────────────────────────────────────────────────────────────

def report_cost_export(request):
    """Download Cost report (all 3 views in one workbook) as Excel."""
    def _cost_qs(group_fields):
        qs = _apply_lp_filters(LogisticsPerformance.objects.all(), request.GET)
        sales_types = request.GET.get('sales_types', '').strip()
        if sales_types:
            st_list = [s.strip() for s in sales_types.split(',') if s.strip()]
            if st_list:
                type_codes = list(DomesticSalesCard.objects.filter(
                    sales_type_description__in=st_list
                ).values_list('sales_type', flat=True).distinct())
                if type_codes:
                    qs = qs.filter(doc_type__in=type_codes)
        return qs.values(*group_fields).annotate(
            total_sales    = Sum('inv_value'),
            total_lc_basic = Sum('basic_logistics_cost'),
            total_lc_other = Sum('other_charges'),
        ).order_by(*group_fields)

    budget_map, display_map, _ = _division_maps()
    wb = Workbook()

    # Sheet 1 — Division
    ws1 = wb.active
    ws1.title = 'Division'
    _excel_header_row(ws1, ['#', 'Division', 'Total Sales (INR)', 'Actual LC (INR)',
                             'Actual LC %', 'Budget LC %', 'Difference %', 'Abs Amount (INR)'])
    for i, r in enumerate(_cost_qs(['division']), 1):
        div    = r.get('division') or ''
        sales  = float(r['total_sales']    or 0)
        actual = float(r['total_lc_basic'] or 0) + float(r['total_lc_other'] or 0)
        budget = _budget_lc(div, budget_map)
        actual_pct = _safe_pct(actual, sales)
        ws1.append([i, _division_label(div, display_map), round(sales, 2), round(actual, 2),
                    f"{actual_pct}%", f"{budget}%",
                    f"{round(budget - actual_pct, 2)}%",
                    round(((sales * budget) / 100) - actual, 2)])
    _excel_autofit(ws1)

    # Sheet 2 — Mode
    ws2 = wb.create_sheet('Mode')
    _excel_header_row(ws2, ['#', 'Division', 'Mode', 'Total Sales (INR)', 'Actual LC (INR)',
                             'Actual LC %', 'Budget LC %', 'Abs Amount (INR)'])
    for i, r in enumerate(_cost_qs(['division', 'mode']), 1):
        div    = r.get('division') or ''
        sales  = float(r['total_sales']    or 0)
        actual = float(r['total_lc_basic'] or 0) + float(r['total_lc_other'] or 0)
        budget = _budget_lc(div, budget_map)
        actual_pct = _safe_pct(actual, sales)
        ws2.append([i, _division_label(div, display_map), r.get('mode') or '(blank)',
                    round(sales, 2), round(actual, 2),
                    f"{actual_pct}%", f"{budget}%",
                    round(((sales * budget) / 100) - actual, 2)])
    _excel_autofit(ws2)

    # Sheet 3 — State
    ws3 = wb.create_sheet('State')
    _excel_header_row(ws3, ['#', 'State', 'Division', 'Total Sales (INR)', 'Actual LC (INR)',
                             'Actual LC %', 'Budget LC %', 'Abs Amount (INR)'])
    for i, r in enumerate(_cost_qs(['division', 'shipto_region']), 1):
        div    = r.get('division') or ''
        sales  = float(r['total_sales']    or 0)
        actual = float(r['total_lc_basic'] or 0) + float(r['total_lc_other'] or 0)
        budget = _budget_lc(div, budget_map)
        actual_pct = _safe_pct(actual, sales)
        ws3.append([i, r.get('shipto_region') or 'Other Region', _division_label(div, display_map),
                    round(sales, 2), round(actual, 2),
                    f"{actual_pct}%", f"{budget}%",
                    round(((sales * budget) / 100) - actual, 2)])
    _excel_autofit(ws3)

    return _excel_response(wb, 'Cost_Report.xlsx')


# ─────────────────────────────────────────────────────────────────────────────
# COURIER EXPORT
# ─────────────────────────────────────────────────────────────────────────────

def report_courier_export(request):
    """Download Courier performance report as Excel."""
    qs = _apply_lp_filters(LogisticsPerformance.objects.all(), request.GET)
    qs = qs.filter(
        dispatch_vs_edd_tat__isnull=False,
        dispatch_vs_delivery_tat__isnull=False,
        dispatch_vs_edd_tat__gt=0,
        courier_name__isnull=False,
    ).exclude(courier_name='').annotate(
        diff=ExpressionWrapper(F('dispatch_vs_delivery_tat') - F('dispatch_vs_edd_tat'), output_field=IntegerField()),
        yr=ExtractYear('billing_date'),
        mo=ExtractMonth('billing_date'),
    )

    rows = qs.values('yr', 'mo', 'courier_name', 'mode').annotate(
        d0=Sum(Case(When(diff__lte=0, then=1), default=0, output_field=IntegerField())),
        d1=Sum(Case(When(diff=1,     then=1), default=0, output_field=IntegerField())),
        d2=Sum(Case(When(diff=2,     then=1), default=0, output_field=IntegerField())),
        d3=Sum(Case(When(diff=3,     then=1), default=0, output_field=IntegerField())),
        d4=Sum(Case(When(diff=4,     then=1), default=0, output_field=IntegerField())),
        d5=Sum(Case(When(diff__gte=5, then=1), default=0, output_field=IntegerField())),
    ).order_by('yr', 'mo', 'courier_name', 'mode')

    MONTHS = ['', 'January', 'February', 'March', 'April', 'May', 'June',
              'July', 'August', 'September', 'October', 'November', 'December']

    wb = Workbook()
    ws = wb.active
    ws.title = 'Courier Performance'
    _excel_header_row(ws, ['#', 'Month', 'Year', 'Courier', 'Mode',
                            'On Time', '+1 Day', '+2 Days', '+3 Days', '+4 Days', '+5 Days',
                            'Grand Total', 'On Time %', 'Delay %'])

    i = 0
    for r in rows:
        d0 = r['d0'] or 0; d1 = r['d1'] or 0; d2 = r['d2'] or 0
        d3 = r['d3'] or 0; d4 = r['d4'] or 0; d5 = r['d5'] or 0
        grand = d0+d1+d2+d3+d4+d5
        if not grand:
            continue
        i += 1
        mo = r['mo'] or 0
        ws.append([
            i, MONTHS[mo] if mo else '—', r['yr'],
            r['courier_name'], r['mode'] or '—',
            d0, d1, d2, d3, d4, d5, grand,
            f"{_safe_pct(d0, grand, 1)}%",
            f"{_safe_pct(d1+d2+d3+d4+d5, grand, 1)}%",
        ])

    _excel_autofit(ws)

    # Second sheet: the individual records behind the summary (matches the legacy
    # "Courier Wise All" sheet) so the drill-down number list is exported too.
    _add_detail_sheet(wb, qs.order_by('-billing_date'), 'Detail Records')

    return _excel_response(wb, 'Courier_Performance_Report.xlsx')


# ─────────────────────────────────────────────────────────────────────────────
# LC CONTRIBUTION EXPORT
# ─────────────────────────────────────────────────────────────────────────────

def report_lc_export(request):
    """Download LC Contribution report as Excel."""
    qs = _apply_lp_filters(LogisticsPerformance.objects.all(), request.GET)
    qs = qs.filter(courier_name__isnull=False).exclude(courier_name='')

    totals = qs.aggregate(
        total_lc_basic=Sum('basic_logistics_cost'),
        total_lc_other=Sum('other_charges'),
        total_weight  =Sum('ch_weight'),
        total_sales   =Sum('inv_value'),
    )
    total_lc = float(totals['total_lc_basic'] or 0) + float(totals['total_lc_other'] or 0)
    total_wt = float(totals['total_weight']   or 0)

    rows = qs.values('courier_name').annotate(
        sale_val = Sum('inv_value'),
        lc_basic = Sum('basic_logistics_cost'),
        lc_other = Sum('other_charges'),
        wt       = Sum('ch_weight'),
    ).order_by('-lc_basic')

    wb = Workbook()
    ws = wb.active
    ws.title = 'LC Contribution'
    _excel_header_row(ws, ['#', 'Courier Name', 'Sale Value (INR)', 'LC Freight Value (INR)',
                            'Biz Contribution %', 'LC %', 'Weight (kg)', 'Weight %'])

    for i, r in enumerate(rows, 1):
        sv   = float(r['sale_val']  or 0)
        lcfv = float(r['lc_basic'] or 0) + float(r['lc_other'] or 0)
        wt   = float(r['wt']       or 0)
        ws.append([
            i, r['courier_name'],
            round(sv, 2), round(lcfv, 2),
            f"{_safe_pct(lcfv, total_lc)}%",
            f"{_safe_pct(lcfv, sv) if sv else 0}%",
            round(wt, 2),
            f"{_safe_pct(wt, total_wt)}%",
        ])

    _excel_autofit(ws)
    return _excel_response(wb, 'LC_Contribution_Report.xlsx')


# ─────────────────────────────────────────────────────────────────────────────
# MASTER EXPORT — every active row of a master, in its upload-template layout
# ─────────────────────────────────────────────────────────────────────────────
#
# The headers are the exact keys each upload parser reads (the _normalize_*_row
# functions and _build_sales_preview), so an exported file can be edited and
# uploaded straight back. Change a parser's header and its entry here with it.

def _num(value):
    """Decimal/None → float/'' so Excel stores a number, not text."""
    return float(value) if value is not None else ''


# master slug → (model, file name, headers, values() fields, row builder)
_MASTER_EXPORTS = {
    'location': (
        PincodeMaster, 'Location_Master',
        ['name', 'state', 'zone', 'pincode', 'courier_code', 'courier_name',
         'mode', 'rate', 'tat', 'oda_nonoda', 'min_weight', 'service_type',
         'is_active'],
        ('name', 'location', 'state', 'state_name', 'zone', 'pincode',
         'courier_code', 'courier_name', 'mode', 'rate', 'tat', 'oda_nonoda',
         'min_weight', 'service_type', 'is_active'),
        lambda r: [
            r['name'] or r['location'] or '', r['state'] or r['state_name'] or '',
            r['zone'] or '', r['pincode'] or '', r['courier_code'] or '',
            r['courier_name'] or '', r['mode'] or '', _num(r['rate']),
            r['tat'] if r['tat'] is not None else '', r['oda_nonoda'] or '',
            _num(r['min_weight']), r['service_type'] or '',
            'true' if r['is_active'] else 'false',
        ],
    ),
    'sales': (
        DomesticSalesCard, 'Domestic_Sales_Type_Master',
        ['division', 'sales_type', 'sales_type_description', 'pending_show'],
        ('division', 'sales_type', 'sales_type_description', 'pending_show'),
        lambda r: [
            r['division'] or '', r['sales_type'] or '',
            r['sales_type_description'] or '',
            'pending' if r['pending_show'] else 'active',
        ],
    ),
    'courier': (
        CourierMaster, 'Courier_Master',
        ['courier_code', 'courier_name'],
        ('courier_code', 'courier_name'),
        lambda r: [r['courier_code'] or '', r['courier_name'] or ''],
    ),
    'division': (
        DivisionMaster, 'Division_Master',
        ['companyname', 'division', 'code', 'budget_lc_percent'],
        ('companyname', 'division', 'code', 'budget_lc_percent'),
        lambda r: [r['companyname'] or '', r['division'] or '', r['code'],
                   _budget_out(r['budget_lc_percent'])],
    ),
    'zone': (ZoneMaster, 'Zone_Master', ['zone'], ('zone',),
             lambda r: [r['zone'] or '']),
    'mode': (ModeMaster, 'Mode_Master', ['mode'], ('mode',),
             lambda r: [r['mode'] or '']),
    'state': (StateMaster, 'State_Zone_Master', ['state', 'zone'], ('state', 'zone'),
              lambda r: [r['state'] or '', r['zone'] or '']),
    'plant': (
        PlantMaster, 'Plant_Master',
        ['plant name', 'plant company', 'plant email', 'plant address'],
        ('plant_name', 'plant_company', 'plant_email', 'plant_address'),
        lambda r: [
            r['plant_name'] or '', r['plant_company'] or '',
            r['plant_email'] or '', r['plant_address'] or '',
        ],
    ),
}


def master_export(request, master):
    """Download one master as .xlsx in the layout its upload screen accepts.

    Write-only mode streams rows instead of holding a cell object per value:
    the Location Master runs to hundreds of thousands of rows, which a normal
    workbook would hold in memory several times over.
    """
    from openpyxl.cell import WriteOnlyCell

    spec = _MASTER_EXPORTS.get(master)
    if spec is None:
        raise Http404('Unknown master')
    model, file_label, headers, fields, build_row = spec

    wb = Workbook(write_only=True)
    ws = wb.create_sheet(file_label.replace('_', ' ')[:31])
    ws.freeze_panes = 'A2'
    for i, h in enumerate(headers):
        ws.column_dimensions[chr(ord('A') + i)].width = max(len(h) + 6, 16)

    hdr_fill = PatternFill(fill_type='solid', fgColor='1E3A8A')
    hdr_font = Font(bold=True, color='FFFFFF')
    hdr_row = []
    for h in headers:
        cell = WriteOnlyCell(ws, value=h)
        cell.fill = hdr_fill
        cell.font = hdr_font
        hdr_row.append(cell)
    ws.append(hdr_row)

    rows = model.objects.order_by('id').values(*fields).iterator(chunk_size=5000)
    for r in rows:
        ws.append(build_row(r))

    stamp = timezone.localtime().strftime('%Y%m%d_%H%M')
    return _excel_response(wb, f'{file_label}_{stamp}.xlsx')


# ─────────────────────────────────────────────────────────────────────────────
# APPLY LP RBAC TO ALL API VIEWS
# (module-level reassignment so urls.py picks up the wrapped versions)
# ─────────────────────────────────────────────────────────────────────────────

_ADMIN_APIS = [
    # Sales Type Master
    'sales_list_api', 'sales_create_api', 'sales_update_api', 'sales_detail_api',
    'sales_delete_api', 'sales_upload_api', 'sales_preview_api', 'sales_confirm_api',
    # Location Master
    'location_list_api', 'location_create_api', 'location_update_api',
    'location_delete_api', 'location_upload_api', 'location_preview_api', 'location_confirm_api',
    # Courier Master
    'courier_list_api', 'courier_create_api', 'courier_update_api',
    'courier_delete_api', 'courier_upload_api', 'courier_preview_api', 'courier_confirm_api',
    # Division Master
    'division_list_api', 'division_create_api', 'division_update_api',
    'division_delete_api', 'division_upload_api', 'division_preview_api', 'division_confirm_api',
    # Zone Master
    'zone_list_api', 'zone_create_api', 'zone_update_api',
    'zone_delete_api', 'zone_upload_api', 'zone_preview_api', 'zone_confirm_api',
    # Mode Master
    'mode_list_api', 'mode_create_api', 'mode_update_api',
    'mode_delete_api', 'mode_upload_api', 'mode_preview_api', 'mode_confirm_api',
    # State Master
    'state_list_api', 'state_create_api', 'state_update_api',
    'state_delete_api', 'state_upload_api', 'state_preview_api', 'state_confirm_api',
    # Plant Master
    'plant_list_api', 'plant_create_api', 'plant_update_api',
    'plant_delete_api', 'plant_upload_api', 'plant_preview_api', 'plant_confirm_api',
    # Excel export of any master above
    'master_export',
]

_MEMBER_APIS = [
    'lp_list_api', 'lp_create_api', 'lp_update_api', 'lp_delete_api',
    'lp_bulk_delete_api', 'lp_upload_api', 'lp_preview_api', 'lp_confirm_api',
    'lp_pending_api', 'lp_pending_export_api',
    'lp_pending_update_upload_api', 'lp_pending_update_confirm_api',
]

_SHARED_APIS = [
    'report_stats_api', 'report_tat_api', 'report_cost_api',
    'report_courier_api', 'report_lc_api', 'report_pincode_api',
    'report_tat_detail_api', 'report_courier_detail_api',
    'report_tat_export', 'report_cost_export', 'report_courier_export', 'report_lc_export',
]

_g = globals()
for _name in _ADMIN_APIS:
    _g[_name] = _lp_api_require('super', 'admin')(_g[_name])
for _name in _MEMBER_APIS:
    _g[_name] = _lp_api_require('super', 'member')(_g[_name])
for _name in _SHARED_APIS:
    _g[_name] = _lp_api_require('super', 'admin', 'member')(_g[_name])


# ═════════════════════════════════════════════════════════════════════════════
# REPORT: CUSTOMER-WISE / DISPATCH-WISE DELIVERY
# ═════════════════════════════════════════════════════════════════════════════
#
# Two decisions here were forced by the shape of the data rather than chosen,
# and both are worth knowing before changing anything:
#
# 1. A DISPATCH IS A SHIPMENT ROW, NOT A dispatch_date.
#    dispatch_date is populated on 1,776 of 231,555 live rows — 0.8%. A report
#    that required one would show a fraction of a percent of the business and
#    read as though almost nothing had ever shipped. docket_no is present on
#    every row, so each row is treated as one dispatch and dispatch_date is
#    shown where it exists. `dispatch_dated` in the payload reports that
#    coverage so the UI can state it, rather than let a blank column imply a
#    problem with the report.
#
# 2. THE CUSTOMER KEY IS shipto_party, WITH A NAME GROUPING OFFERED ALONGSIDE.
#    shipto_party is the account code and is the accounting-correct customer.
#    But a handful of short codes are pooled walk-in accounts — party 9913
#    alone carries 1,494 different ship-to names — so grouping only by party
#    would bury 1,494 customers under one row. group_by=name regroups on the
#    ship-to name for exactly those cases. Neither grouping is right for every
#    row, so both are offered and each is labelled.

# Ship-to values differ only by case and padding across rows for the same
# customer, the same way courier names do, so both groupings key on a
# normalised value. Grouping on the raw column would split one customer in two.
_CUSTOMER_GROUPS = {
    'party': 'shipto_party',
    'name':  'shipto_name',
}

# 8,507 parties is more than a table should hand a browser in one response.
_CUSTOMER_PAGE = 200

# Customers per sheet, and dispatch lines beneath them, in the Excel export.
#
# The detail sheet needs a ceiling because it is a per-shipment listing: the
# top 1,000 parties alone carry 173,588 dispatches between them, which took
# openpyxl past two minutes to write and would have produced a workbook nobody
# could open. The cap is stated in the sheet when it bites, so a truncated
# export announces itself instead of looking complete.
_EXPORT_CUSTOMERS = 1000
_EXPORT_DETAIL_ROWS = 50000

# Every sort that can produce a NULL states where the NULLs go, because
# PostgreSQL's defaults put them exactly where they are least wanted: NULLS
# FIRST on DESC. Sum() returns NULL for a customer with no cost recorded at
# all, so a plain '-cost' opened the report on a page of customers who had
# spent nothing and buried the expensive ones.
#
# on_time sorts on the annotated ratio rather than the rounded percentage the
# rows carry, because that percentage is computed in Python and the database
# cannot order by it. Ascending, so the worst performers come first — that is
# what the report is for — with the unscoreable ones last.
_CUSTOMER_SORTS = {
    'dispatches': F('dispatches').desc(),
    'delivered':  F('delivered').desc(),
    'on_time':    F('on_time_ratio').asc(nulls_last=True),
    'cost':       F('cost').desc(nulls_last=True),
    'inv_value':  F('inv_value').desc(nulls_last=True),
    'avg_tat':    F('avg_tat').desc(nulls_last=True),
}


# The delivered / in-transit rules live in services.common so the dashboard
# KPI, this report and both exports cannot drift apart. The comment on
# DELIVERED_Q explains why the obvious delivery_date test is wrong here.
from .services.common import DELIVERED_Q as _DELIVERED, IN_TRANSIT_Q as _IN_TRANSIT


def _customer_status_counts():
    """Delivered / in transit / not recorded, derived from dates and transit time."""
    return {
        'delivered':   Count('pk', filter=_DELIVERED),
        'in_transit':  Count('pk', filter=_IN_TRANSIT & ~_DELIVERED),
        'unknown':     Count('pk', filter=~_DELIVERED & ~_IN_TRANSIT),
        # Coverage of the two literal date columns, kept separate so the UI can
        # explain a mostly-blank Dispatch Date column without it being confused
        # for a delivery problem.
        'dispatch_dated': Count('pk', filter=Q(dispatch_date__isnull=False)),
        'delivery_dated': Count('pk', filter=Q(delivery_date__isnull=False)),
    }


@_lp_api_require('super', 'member')
def report_customer_api(request):
    """Customer-wise, dispatch-wise delivery performance.

    Two levels behind one endpoint, because they are the same report at two
    zoom levels and splitting them would let their filters drift apart:

      ?level=customer  (default) — one row per customer
      ?level=dispatch&key=...    — the individual dispatches behind that row
    """
    qs = _apply_lp_filters(LogisticsPerformance.objects.all(), request.GET)
    group_by = request.GET.get('group_by', 'party')
    field = _CUSTOMER_GROUPS.get(group_by, 'shipto_party')
    level = request.GET.get('level', 'customer')

    if level == 'dispatch':
        return _customer_dispatch_detail(qs, field, request.GET.get('key') or '')

    scoped = (qs.exclude(**{field + '__isnull': True}).exclude(**{field: ''})
                .annotate(gkey=Upper(Trim(F(field)))))

    search = (request.GET.get('search') or '').strip()
    if search:
        # Both columns are searched whichever the grouping is — users look a
        # customer up by whichever of the two they happen to have to hand.
        scoped = scoped.filter(Q(shipto_name__icontains=search) |
                               Q(shipto_party__icontains=search))

    rows = (scoped.values('gkey')
            .annotate(
                city=Max('shipto_city'),
                region=Max('shipto_region'),
                party=Max('shipto_party'),
                name=Max('shipto_name'),
                name_variants=Count('shipto_name', distinct=True),
                dispatches=Count('pk'),
                judged=Count('pk', filter=Q(dispatch_vs_edd_tat__gt=0,
                                            dispatch_vs_delivery_tat__isnull=False)),
                on_time=Count('pk', filter=Q(
                    dispatch_vs_edd_tat__gt=0,
                    dispatch_vs_delivery_tat__isnull=False,
                    dispatch_vs_delivery_tat__lte=F('dispatch_vs_edd_tat'))),
                # Clamped for the same reason the dashboard clamps it: rows
                # built off the 1900-01-01 sentinel produce transit times in
                # the tens of thousands of days and wreck any mean they enter.
                avg_tat=Avg('dispatch_vs_delivery_tat', filter=Q(
                    dispatch_vs_delivery_tat__gte=0,
                    dispatch_vs_delivery_tat__lte=180)),
                boxes=Sum('boxes'),
                weight=Sum('ch_weight'),
                inv_value=Sum('inv_value'),
                cost=Sum(Coalesce('actual_logistics_cost', 'basic_logistics_cost')),
                **_customer_status_counts())
            # Sortable form of the on-time rate. Null rather than zero where
            # nothing can be scored, so "no committed TAT on file" sorts to the
            # end instead of impersonating the worst performer in the company.
            .annotate(on_time_ratio=Case(
                When(judged=0, then=Value(None)),
                default=ExpressionWrapper(F('on_time') * 100.0 / F('judged'),
                                          output_field=FloatField()),
                output_field=FloatField())))

    total_customers = rows.count()
    sort = _CUSTOMER_SORTS.get(request.GET.get('sort', 'dispatches'),
                               _CUSTOMER_SORTS['dispatches'])
    try:
        limit = min(int(request.GET.get('limit', _CUSTOMER_PAGE)), 1000)
    except (TypeError, ValueError):
        limit = _CUSTOMER_PAGE

    data = []
    for r in rows.order_by(sort, '-dispatches')[:limit]:
        dispatches = r['dispatches'] or 0
        inv = float(r['inv_value'] or 0)
        cost = float(r['cost'] or 0)
        data.append({
            'key':   r['gkey'],
            'party': r['party'] or '—',
            'name':  r['name'] or '—',
            # Only meaningful under the party grouping, where it warns that one
            # row is covering several distinct ship-to names.
            'name_variants': r['name_variants'] if group_by == 'party' else 1,
            'city':   r['city'] or '—',
            'region': r['region'] or '—',
            'dispatches':     dispatches,
            'delivered':      r['delivered'],
            'in_transit':     r['in_transit'],
            'unknown':        r['unknown'],
            'dispatch_dated': r['dispatch_dated'],
            'delivery_dated': r['delivery_dated'],
            'delivered_pct':  _safe_pct(r['delivered'], dispatches, 1),
            # Judged on the same rule as every other on-time figure in this
            # module. Left unknown rather than 0% where nothing the customer
            # received carries a committed TAT — 0% would read as total failure.
            'on_time_pct': (_safe_pct(r['on_time'], r['judged'], 1)
                            if r['judged'] else None),
            'judged':    r['judged'],
            'avg_tat':   round(float(r['avg_tat']), 1) if r['avg_tat'] is not None else None,
            'boxes':     r['boxes'] or 0,
            'weight':    round(float(r['weight'] or 0), 2),
            'inv_value': round(inv, 2),
            'cost':      round(cost, 2),
            'lc_pct':    _safe_pct(cost, inv) if inv > 0 else None,
        })

    totals = scoped.aggregate(
        dispatches=Count('pk'),
        inv_value=Sum('inv_value'),
        cost=Sum(Coalesce('actual_logistics_cost', 'basic_logistics_cost')),
        **_customer_status_counts())
    t_inv = float(totals['inv_value'] or 0)
    t_cost = float(totals['cost'] or 0)

    return JsonResponse({
        'success': True,
        'level': 'customer',
        'group_by': group_by,
        'data': data,
        'shown': len(data),
        'total_customers': total_customers,
        'truncated': total_customers > len(data),
        'totals': {
            'dispatches':     totals['dispatches'] or 0,
            'delivered':      totals['delivered'] or 0,
            'in_transit':     totals['in_transit'] or 0,
            'unknown':        totals['unknown'] or 0,
            'delivery_dated': totals['delivery_dated'] or 0,
            # Coverage of the dispatch-date column, so the UI can say why that
            # column is mostly blank instead of leaving it looking broken.
            'dispatch_dated': totals['dispatch_dated'] or 0,
            'dispatch_dated_pct': _safe_pct(totals['dispatch_dated'] or 0,
                                            totals['dispatches'] or 0, 1),
            'inv_value': round(t_inv, 2),
            'cost':      round(t_cost, 2),
            'lc_pct':    _safe_pct(t_cost, t_inv) if t_inv > 0 else None,
        },
    })


def _customer_dispatch_detail(qs, field, key):
    """Every dispatch for one customer, newest first."""
    if not key:
        return JsonResponse({'success': True, 'level': 'dispatch', 'data': []})

    rows = (qs.annotate(gkey=Upper(Trim(F(field))))
              .filter(gkey=key)
              .order_by(F('dispatch_date').desc(nulls_last=True),
                        '-billing_date')[:2000])

    data = []
    for r in rows:
        delay = None
        if r.dispatch_vs_delivery_tat is not None and r.dispatch_vs_edd_tat:
            delay = r.dispatch_vs_delivery_tat - r.dispatch_vs_edd_tat
        data.append({
            'billing_doc':   r.billing_doc or '—',
            'billing_date':  r.billing_date.isoformat() if r.billing_date else None,
            'docket_no':     r.docket_no or '—',
            'division':      r.division or '—',
            'courier':       r.courier_name or '—',
            'mode':          r.mode or '—',
            'shipto_name':   r.shipto_name or '—',
            'shipto_city':   r.shipto_city or '—',
            'pincode':       r.pincode or '—',
            'dispatch_date': r.dispatch_date.isoformat() if r.dispatch_date else None,
            'edd':           r.expected_delivery_date.isoformat() if r.expected_delivery_date else None,
            'delivery_date': r.delivery_date.isoformat() if r.delivery_date else None,
            'committed_tat': r.dispatch_vs_edd_tat,
            'actual_tat':    r.dispatch_vs_delivery_tat,
            'delay_days':    delay,
            'status':        ('Delivered' if (r.delivery_date or
                                              r.dispatch_vs_delivery_tat is not None)
                              else 'In Transit' if r.dispatch_date
                              else 'Not Recorded'),
            'on_time':   (None if delay is None else delay <= 0),
            'boxes':     r.boxes or 0,
            'ch_weight': float(r.ch_weight or 0),
            'inv_value': float(r.inv_value or 0),
            'cost':      float(r.actual_logistics_cost or r.basic_logistics_cost or 0),
        })

    return JsonResponse({'success': True, 'level': 'dispatch',
                         'key': key, 'data': data, 'shown': len(data)})


@_lp_api_require('super', 'member')
def report_customer_export(request):
    """Customer summary and the dispatch lines behind it, as two sheets."""
    qs = _apply_lp_filters(LogisticsPerformance.objects.all(), request.GET)
    group_by = request.GET.get('group_by', 'party')
    field = _CUSTOMER_GROUPS.get(group_by, 'shipto_party')

    # Reuse the API so the workbook and the screen cannot compute the summary
    # two different ways. Ask for every customer, not just the page on screen.
    params = request.GET.copy()
    params['level'] = 'customer'
    params['limit'] = str(_EXPORT_CUSTOMERS)
    request.GET = params
    payload = json.loads(report_customer_api(request).content)

    wb = Workbook()
    ws = wb.active
    ws.title = 'Customer Summary'
    _excel_header_row(ws, [
        '#', 'Ship-to Party', 'Customer Name', 'City', 'Region', 'Dispatches',
        'Delivered', 'In Transit', 'Not Recorded', 'Delivered %', 'On Time %',
        'Avg TAT (days)', 'Boxes', 'Ch. Weight', 'Invoice Value',
        'Logistics Cost', 'LC %'])
    for i, r in enumerate(payload['data'], 1):
        ws.append([
            i, r['party'], r['name'], r['city'], r['region'], r['dispatches'],
            r['delivered'], r['in_transit'], r['unknown'],
            '{}%'.format(r['delivered_pct']),
            ('{}%'.format(r['on_time_pct']) if r['on_time_pct'] is not None else '—'),
            r['avg_tat'], r['boxes'], r['weight'], r['inv_value'], r['cost'],
            ('{}%'.format(r['lc_pct']) if r['lc_pct'] is not None else '—'),
        ])
    _excel_autofit(ws)

    # Dispatch-level lines for the customers on the summary sheet, so the two
    # sheets describe the same set rather than the second quietly covering more.
    keys = [r['key'] for r in payload['data']]
    detail = (qs.annotate(gkey=Upper(Trim(F(field))))
                .filter(gkey__in=keys)
                .order_by('gkey', F('dispatch_date').desc(nulls_last=True)))

    total_lines = detail.count()
    ws = _add_detail_sheet(wb, detail[:_EXPORT_DETAIL_ROWS], 'Dispatch Detail')
    if total_lines > _EXPORT_DETAIL_ROWS:
        # Said in the sheet itself, because a workbook that silently stops at
        # 50,000 rows is indistinguishable from one that covered everything.
        ws.append([])
        ws.append(['Showing the first {:,} of {:,} dispatch lines. '
                   'Narrow the date range or filter to a company or courier '
                   'to export the rest.'.format(_EXPORT_DETAIL_ROWS, total_lines)])

    return _excel_response(wb, 'Customer_Dispatch_Delivery_Report.xlsx')
