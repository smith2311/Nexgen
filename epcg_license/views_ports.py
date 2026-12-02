"""EPCG Port Master — the ports offered on the Part B port dropdown.

Built the same way as the Logistics Performance masters (State & Zone Master
is the model): one page with a list tab, a bulk upload tab and an import
preview, backed by small JSON endpoints. Port code is the identity — a second
port with the same code is refused in any letter case, and a bulk upload row
whose code already exists updates that port instead of adding another.
"""
import io
import json
import secrets

from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from logistics_performance.models import StateMaster
from logistics_performance.views import _read_uploaded_location_rows
from ui.decorators import uses_components

from . import roles
from .models import EPCGPort

FIELDS = ("port_code", "port_name", "category", "state")
LABELS = {"port_code": "Port Code", "port_name": "Port Name",
          "category": "Category", "state": "State"}
REQUIRED = ("port_code", "port_name")
DEFAULT_CATEGORIES = ("Sea", "Air", "ICD", "Land")
SESSION_KEY = "epcg_port_upload_preview"


def _payload(p):
    return {
        "id": p.id,
        "port_code": p.port_code,
        "port_name": p.port_name,
        "category": p.category,
        "state": p.state,
        "is_active": p.is_active,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
    }


def _clean(data):
    out = {f: (data.get(f) or "").strip() for f in FIELDS}
    out["port_code"] = out["port_code"].upper()
    return out


def _form_errors(data):
    return {f: ["This field is required"] for f in REQUIRED if not data[f]}


def _categories():
    seen = list(EPCGPort.objects.exclude(category="")
                .values_list("category", flat=True).distinct())
    return sorted(set(seen) | set(DEFAULT_CATEGORIES), key=str.lower)


# ── page ─────────────────────────────────────────────────────────────────────

@roles.epcg_require_role(roles.ROLE_ADMIN)
@uses_components("data_table", "adv_filter", "modal", "master_page")
def port_master(request):
    return render(request, "epcg_license/port_master.html", {
        "categories": _categories(),
        "states": list(StateMaster.objects.order_by("state")
                       .values_list("state", flat=True)),
    })


# ── CRUD ─────────────────────────────────────────────────────────────────────

@roles.epcg_api_require_role(roles.ROLE_ADMIN)
def port_list_api(request):
    search = (request.GET.get("search") or "").strip()
    qs = EPCGPort.objects.all()
    if search:
        qs = qs.filter(Q(port_code__icontains=search)
                       | Q(port_name__icontains=search)
                       | Q(category__icontains=search)
                       | Q(state__icontains=search))
    data = [_payload(p) for p in qs.order_by("port_name")]
    return JsonResponse({
        "success": True, "total": len(data), "data": data,
        "stats": {
            "total": len(data),
            "categories": len({d["category"] for d in data if d["category"]}),
            "states": len({d["state"] for d in data if d["state"]}),
        },
    })


def _body(request):
    try:
        return json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return None


def _duplicate(code, exclude_id=None):
    qs = EPCGPort.objects.filter(port_code__iexact=code)
    if exclude_id:
        qs = qs.exclude(id=exclude_id)
    return qs.exists()


def _duplicate_response():
    return JsonResponse({"success": False,
                         "message": "A port with this code already exists",
                         "errors": {"port_code": ["Already exists"]}},
                        status=400)


@roles.epcg_api_require_role(roles.ROLE_ADMIN)
def port_create_api(request):
    if request.method != "POST":
        return JsonResponse({"success": False, "message": "POST required"}, status=405)
    raw = _body(request)
    if raw is None:
        return JsonResponse({"success": False, "message": "Invalid JSON"}, status=400)
    data = _clean(raw)
    errors = _form_errors(data)
    if errors:
        return JsonResponse({"success": False, "message": "Validation failed",
                             "errors": errors}, status=400)
    if _duplicate(data["port_code"]):
        return _duplicate_response()

    with transaction.atomic():
        obj = _revive_or_create(data, request.user.username)
    return JsonResponse({"success": True, "message": "Port created successfully",
                         "data": _payload(obj)}, status=201)


def _revive_or_create(data, username):
    """A soft-deleted port keeps its code (the column is unique), so adding it
    again brings that row back instead of failing on the constraint."""
    obj = EPCGPort.all_objects.filter(port_code__iexact=data["port_code"]).first()
    if obj is None:
        return EPCGPort.objects.create(**data, created_by=username,
                                       updated_by=username)
    for field, value in data.items():
        setattr(obj, field, value)
    obj.is_deleted = False
    obj.deleted_by = None
    obj.deleted_at = None
    obj.is_active = True
    obj.updated_by = username
    obj.save()
    return obj


@roles.epcg_api_require_role(roles.ROLE_ADMIN)
def port_update_api(request, pk):
    if request.method != "PUT":
        return JsonResponse({"success": False, "message": "PUT required"}, status=405)
    obj = EPCGPort.objects.filter(pk=pk).first()
    if obj is None:
        return JsonResponse({"success": False, "message": "Port not found"}, status=404)
    raw = _body(request)
    if raw is None:
        return JsonResponse({"success": False, "message": "Invalid JSON"}, status=400)
    data = _clean(raw)
    errors = _form_errors(data)
    if errors:
        return JsonResponse({"success": False, "message": "Validation failed",
                             "errors": errors}, status=400)
    if _duplicate(data["port_code"], exclude_id=pk):
        return _duplicate_response()
    # A soft-deleted port still holds its code in the unique column.
    if EPCGPort.all_objects.filter(port_code__iexact=data["port_code"]) \
            .exclude(pk=pk).exists():
        return JsonResponse({
            "success": False,
            "message": "This code belongs to a deleted port. Add it again to "
                       "restore that port instead.",
            "errors": {"port_code": ["Used by a deleted port"]}}, status=400)

    for field, value in data.items():
        setattr(obj, field, value)
    obj.updated_by = request.user.username
    obj.save()
    return JsonResponse({"success": True, "message": "Port updated successfully",
                         "data": _payload(obj)})


@roles.epcg_api_require_role(roles.ROLE_ADMIN)
def port_delete_api(request, pk):
    if request.method != "DELETE":
        return JsonResponse({"success": False, "message": "DELETE required"}, status=405)
    obj = EPCGPort.objects.filter(pk=pk).first()
    if obj is None:
        return JsonResponse({"success": False, "message": "Port not found"}, status=404)
    obj.soft_delete(request.user.username)
    return JsonResponse({"success": True,
                         "message": f"Port '{obj.port_name}' deleted successfully"})


# ── bulk upload ──────────────────────────────────────────────────────────────

def _normalise_row(row):
    """Accept "Port Code", "port code" and "port_code" alike."""
    keyed = {(k or "").strip().lower().replace(" ", "_"): v
             for k, v in row.items()}
    return _clean(keyed)


def _build_preview(rows):
    """New code -> ok. Known code with different details -> update.
    Known code unchanged, or a code repeated in the file -> duplicate."""
    existing = {p.port_code.upper(): p for p in EPCGPort.objects.all()}
    seen = set()
    out = []
    for idx, raw in enumerate(rows, start=2):
        data = _normalise_row(raw)
        missing = [LABELS[f] for f in REQUIRED if not data[f]]
        code = data["port_code"]
        repeat = bool(code) and code in seen
        if code:
            seen.add(code)

        current = existing.get(code)
        if missing:
            status, message = "error", "Missing " + ", ".join(missing)
        elif repeat:
            status, message = "duplicate", "Port code repeated in file"
        elif current is None:
            status, message = "ok", ""
        else:
            changed = [LABELS[f] for f in FIELDS[1:]
                       if (getattr(current, f) or "") != data[f]]
            if changed:
                status = "update"
                message = "Will update " + ", ".join(changed)
            else:
                status, message = "duplicate", "Already exists (no change)"
        out.append({"row": idx, "status": status, "message": message,
                    "data": data})
    return out


@roles.epcg_api_require_role(roles.ROLE_ADMIN)
def port_upload_api(request):
    if request.method != "POST":
        return JsonResponse({"success": False, "message": "POST required"}, status=405)
    file_obj = request.FILES.get("file")
    if not file_obj:
        return JsonResponse({"success": False, "message": "No file uploaded"}, status=400)
    try:
        rows = _read_uploaded_location_rows(file_obj, file_obj.name)
    except ValueError as exc:
        return JsonResponse({"success": False, "message": str(exc)}, status=400)
    except Exception:
        return JsonResponse({"success": False,
                             "message": "Could not parse uploaded file"}, status=400)

    preview = _build_preview(rows)
    token = secrets.token_urlsafe(16)
    request.session[SESSION_KEY] = {"token": token, "rows": preview}
    request.session.modified = True
    return JsonResponse({"success": True, "token": token, "rows": preview,
                         "count": len(preview)})


@roles.epcg_api_require_role(roles.ROLE_ADMIN)
def port_confirm_api(request):
    if request.method != "POST":
        return JsonResponse({"success": False, "message": "POST required"}, status=405)
    raw = _body(request) or {}
    preview = request.session.get(SESSION_KEY)
    if not preview or preview.get("token") != raw.get("token"):
        return JsonResponse({"success": False,
                             "message": "Preview token not found or expired"},
                            status=400)

    created = updated = 0
    username = request.user.username
    with transaction.atomic():
        for row in preview["rows"]:
            if row["status"] not in ("ok", "update"):
                continue
            data = row["data"]
            live = EPCGPort.objects.filter(port_code__iexact=data["port_code"]).first()
            if live is None:
                _revive_or_create(data, username)
                created += 1
            else:
                for field, value in data.items():
                    setattr(live, field, value)
                live.updated_by = username
                live.save()
                updated += 1

    request.session.pop(SESSION_KEY, None)
    request.session.modified = True
    total = len(preview["rows"])
    return JsonResponse({"success": True, "created": created, "updated": updated,
                         "skipped": total - created - updated, "total": total})


# ── export ───────────────────────────────────────────────────────────────────

@roles.epcg_require_role(roles.ROLE_ADMIN)
def port_export(request):
    """Every port, in the column layout the bulk upload accepts."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Port Master"
    ws.append(list(FIELDS))
    fill = PatternFill(fill_type="solid", fgColor="1E3A8A")
    for cell in ws[1]:
        cell.fill = fill
        cell.font = Font(bold=True, color="FFFFFF")
    for col in "ABCD":
        ws.column_dimensions[col].width = 24
    ws.freeze_panes = "A2"
    for row in EPCGPort.objects.order_by("port_name").values_list(*FIELDS):
        ws.append(list(row))

    buf = io.BytesIO()
    wb.save(buf)
    stamp = timezone.localtime().strftime("%Y%m%d_%H%M")
    response = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="epcg_port_master_{stamp}.xlsx"'
    return response
