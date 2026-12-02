"""
epcg_license/views.py

Django port of docs/EPCG_Licence-App/EPCGLicenseApplication.aspx(.cs).

The legacy page was a single screen: a header card plus seven editable grids, with
one "Add New Row" button that appended a row to every grid, and one "Save" button.
That page is reproduced here 1:1 — the only structural difference is that the
ASP.NET AutoPostBack recalculations run in the browser instead of on the server
(see static/js/epcg_license/epcg.js), and the whole screen is saved in one POST.
"""
import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import models as dj_models
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from ui.decorators import uses_components

from .models import (
    EPCGAdditionalInfoA,
    EPCGAdditionalInfoB,
    EPCGApplication,
    EPCGCompany,
    EPCGDutyCalculation,
    EPCGMachineryDetail,
    EPCGPart2,
    EPCGPart3,
    EPCGPart4,
)

# Grid key (shared with epcg.js) → model. Order matters only for readability.
GRID_MODELS = {
    "machinery": EPCGMachineryDetail,
    "infoA": EPCGAdditionalInfoA,
    "infoB": EPCGAdditionalInfoB,
    "infoC": EPCGDutyCalculation,
    "part2": EPCGPart2,
    "part3": EPCGPart3,
    "part4": EPCGPart4,
}

# Header fields on EPCGApplication that come straight off the form.
HEADER_TEXT_FIELDS = [
    "indent_no",
    "purchase_order_no",
    "proforma_invoice_no",
    "supplier_name_address",
    "country",
    "port_name",
    "port_code",
]
HEADER_DATE_FIELDS = [
    "indent_date",
    "purchase_order_date",
    "proforma_invoice_date",
    "expected_delivery_date",
]

# Audit/base columns that are never edited through the grid UI.
_SKIP_FIELDS = {
    "id",
    "application",
    "row_no",
    "created_at",
    "updated_at",
    "created_by",
    "updated_by",
    "is_deleted",
    "deleted_by",
    "deleted_at",
}


# ─────────────────────────────────────────────────────────────────────────────
# ROLE-BASED ACCESS
# ─────────────────────────────────────────────────────────────────────────────
EPCG_MANAGER_GROUP = "EPCG-Manager"
EPCG_MEMBER_GROUP = "EPCG-Member"


def epcg_role(user):
    """Return 'manager' | 'member' | None."""
    if not user.is_authenticated:
        return None
    if user.is_superuser or user.groups.filter(name=EPCG_MANAGER_GROUP).exists():
        return "manager"
    if user.groups.filter(name=EPCG_MEMBER_GROUP).exists():
        return "member"
    return None


def _epcg_require(*roles):
    def decorator(view_fn):
        @wraps(view_fn)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect(f"{settings.LOGIN_URL}?next={request.path}")
            if epcg_role(request.user) not in roles:
                raise PermissionDenied("EPCG License access required")
            return view_fn(request, *args, **kwargs)

        return wrapper

    return decorator


# ─────────────────────────────────────────────────────────────────────────────
# PARSING HELPERS  (legacy GetDouble / DateTime.Parse equivalents)
# ─────────────────────────────────────────────────────────────────────────────
_DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m/%d/%Y", "%d-%b-%Y")


def parse_date(value):
    """Accept the <input type=date> ISO value and the legacy dd-MM-yyyy text."""
    if value in (None, ""):
        return None
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
        for fmt in _DATE_FORMATS:
            try:
                return datetime.strptime(value, fmt).date()
            except ValueError:
                continue
    return None


def parse_decimal(value):
    """Blank / unparseable → None (the legacy grid treated those as 0.000)."""
    if value in (None, ""):
        return None
    text = str(value).replace(",", "").strip()
    if text in ("", "-", "."):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _num_str(value):
    """Decimal → compact string for the browser ('1200.5000' → '1200.5')."""
    if value is None:
        return ""
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def row_fields(model):
    """Editable columns of a grid model, in declaration order."""
    return [
        f
        for f in model._meta.concrete_fields
        if f.name not in _SKIP_FIELDS
    ]


def serialize_row(instance, fields):
    data = {}
    for f in fields:
        value = getattr(instance, f.name)
        if isinstance(f, dj_models.DateField):
            data[f.name] = value.isoformat() if value else ""
        elif isinstance(f, dj_models.DecimalField):
            data[f.name] = _num_str(value)
        else:
            data[f.name] = value or ""
    return data


def apply_row(instance, fields, payload):
    for f in fields:
        if f.name not in payload:
            continue
        raw = payload.get(f.name)
        if isinstance(f, dj_models.DateField):
            setattr(instance, f.name, parse_date(raw))
        elif isinstance(f, dj_models.DecimalField):
            setattr(instance, f.name, parse_decimal(raw))
        else:
            text = "" if raw is None else str(raw).strip()
            if f.max_length:
                text = text[: f.max_length]
            setattr(instance, f.name, text)
    return instance


def _row_is_blank(payload):
    """A row the user never touched — the legacy page saved these too, we skip them."""
    return not any(str(v).strip() for v in payload.values() if v is not None)


# ─────────────────────────────────────────────────────────────────────────────
# HOME — saved applications
# ─────────────────────────────────────────────────────────────────────────────
@_epcg_require("manager", "member")
@uses_components("data_table", "master_page")
def home(request):
    search = (request.GET.get("q") or "").strip()

    applications = EPCGApplication.objects.select_related("company")
    if search:
        applications = applications.filter(
            dj_models.Q(indent_no__icontains=search)
            | dj_models.Q(purchase_order_no__icontains=search)
            | dj_models.Q(proforma_invoice_no__icontains=search)
            | dj_models.Q(supplier_name_address__icontains=search)
            | dj_models.Q(country__icontains=search)
        )
    applications = list(applications)

    rows = []
    for app in applications:
        rows.append(
            {
                "app": app,
                "items": EPCGMachineryDetail.objects.filter(application=app).count(),
                "licenses": EPCGPart2.objects.filter(application=app)
                .exclude(license_no="")
                .count(),
            }
        )

    context = {
        "rows": rows,
        "search": search,
        "total_count": len(applications),
        "company_count": len({a.company_id for a in applications if a.company_id}),
        "item_count": EPCGMachineryDetail.objects.filter(
            application__in=applications
        ).count(),
        "can_delete": epcg_role(request.user) == "manager",
    }
    return render(request, "epcg_license/home.html", context)


# ─────────────────────────────────────────────────────────────────────────────
# APPLICATION FORM — the ported ASPX page
# ─────────────────────────────────────────────────────────────────────────────
@_epcg_require("manager", "member")
@uses_components("data_table", "master_page")
def application_form(request, pk=None):
    application = (
        get_object_or_404(EPCGApplication.objects.select_related("company"), pk=pk)
        if pk
        else None
    )

    if request.method == "POST":
        return _save_application(request, application)

    # LoadBlank*() in the legacy code seeded every grid with exactly one row.
    grids = {}
    for key, model in GRID_MODELS.items():
        fields = row_fields(model)
        if application:
            rows = [
                serialize_row(obj, fields)
                for obj in model.objects.filter(application=application)
            ]
        else:
            rows = []
        if not rows:
            rows = [{f.name: "" for f in fields}]
        grids[key] = rows

    header = dict.fromkeys(HEADER_TEXT_FIELDS + HEADER_DATE_FIELDS + ["company"], "")
    if application:
        for f in HEADER_TEXT_FIELDS:
            header[f] = getattr(application, f) or ""
        for f in HEADER_DATE_FIELDS:
            value = getattr(application, f)
            header[f] = value.isoformat() if value else ""
        header["company"] = str(application.company_id or "")

    context = {
        "application": application,
        "companies": EPCGCompany.objects.all(),
        "header": header,
        "grids": grids,
        "save_url": reverse("epcg:edit", args=[application.pk])
        if application
        else reverse("epcg:new"),
    }
    return render(request, "epcg_license/application_form.html", context)


def _apply_header(app, header):
    for field in HEADER_TEXT_FIELDS:
        text = str(header.get(field) or "").strip()
        model_field = EPCGApplication._meta.get_field(field)
        if model_field.max_length:
            text = text[: model_field.max_length]
        setattr(app, field, text)
    for field in HEADER_DATE_FIELDS:
        setattr(app, field, parse_date(header.get(field)))

    company_id = str(header.get("company") or "").strip()
    app.company = EPCGCompany.objects.filter(pk=company_id).first() if company_id else None
    return app


def _replace_grid_rows(app, model, rows):
    fields = row_fields(model)
    model.all_objects.filter(application=app).delete()
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict) or _row_is_blank(row):
            continue
        obj = apply_row(model(application=app, row_no=index), fields, row)
        obj.save()


def _save_application(request, application):
    """btnSave_Click — one transaction for the header and all seven grids."""
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except ValueError:  # includes UnicodeDecodeError
        return JsonResponse({"ok": False, "message": "Malformed request body."}, status=400)

    header = payload.get("header") or {}
    grids = payload.get("grids") or {}

    if not str(header.get("indent_no") or "").strip():
        return JsonResponse({"ok": False, "message": "Indent No is required."}, status=400)

    try:
        with transaction.atomic():
            app = _apply_header(application or EPCGApplication(), header)
            app.save()
            # Grids are edited wholesale in the browser, so the stored rows are
            # replaced by whatever the page posts back.
            for key, model in GRID_MODELS.items():
                _replace_grid_rows(app, model, grids.get(key) or [])
    except Exception as exc:  # surfaced by showError() in the legacy page
        return JsonResponse({"ok": False, "message": str(exc)}, status=400)

    return JsonResponse(
        {
            "ok": True,
            "id": app.pk,
            "url": reverse("epcg:edit", args=[app.pk]),
            "message": "Data saved successfully!",
        }
    )


# ─────────────────────────────────────────────────────────────────────────────
# DELETE (soft) — managers only
# ─────────────────────────────────────────────────────────────────────────────
@require_POST
@_epcg_require("manager")
def application_delete(request, pk):
    application = get_object_or_404(EPCGApplication, pk=pk)
    username = request.user.get_username()

    with transaction.atomic():
        for model in GRID_MODELS.values():
            model.objects.filter(application=application).update(
                is_deleted=True, deleted_by=username, deleted_at=timezone.now()
            )
        application.soft_delete(username=username)

    messages.success(
        request, f"Application {application.indent_no or application.pk} deleted."
    )
    return redirect("epcg:applications")
