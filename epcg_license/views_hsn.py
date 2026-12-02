"""EPCG HSN Master — the BCD / SWS / IGST / EIDC rates per HSN code.

Built the same way as the Port Master: one page with a list tab, a bulk
upload tab and an import preview, backed by small JSON endpoints. HSN code
plus country is the identity — a blank country is the rate for every
country, so one HSN may have one blank row and one row per named country.
A bulk upload row whose pair already exists updates that rate.

The lookup endpoint is what Part I calls when GST types an HSN; the matching
itself lives in services/hsn.py.
"""
import io
import json
import secrets

from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from logistics_performance.views import _read_uploaded_location_rows
from ui.decorators import uses_components

from . import countries, roles
from .models import EPCGHsnRate
from .services import hsn as hsn_service
from .views import parse_decimal

PERCENTS = ("bcd_percent", "sws_percent", "igst_percent", "eidc_percent")
FIELDS = ("hsn_code",) + PERCENTS + ("country",)
LABELS = {"hsn_code": "HSN Code", "bcd_percent": "BCD %", "sws_percent": "SWS %",
          "igst_percent": "IGST %", "eidc_percent": "EIDC %", "country": "Country"}
REQUIRED = ("hsn_code", "bcd_percent", "sws_percent", "igst_percent")
SESSION_KEY = "epcg_hsn_upload_preview"


def _payload(r):
    return {
        "id": r.id,
        "hsn_code": r.hsn_code,
        **{f: hsn_service.num(getattr(r, f)) for f in PERCENTS},
        "country": r.country,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }


def _clean(data):
    """Raw form / upload values -> (cleaned strings, errors)."""
    out = {f: str(data.get(f) or "").strip() for f in FIELDS}
    errors = {}
    out["hsn_code"] = hsn_service.normalise(out["hsn_code"])
    for f in REQUIRED:
        if not out[f]:
            errors[f] = ["This field is required"]
    if len(out["hsn_code"]) > 20:
        errors["hsn_code"] = ["At most 20 digits"]
    for f in PERCENTS:
        if not out[f] or f in errors:
            continue
        value = parse_decimal(out[f])
        if value is None:
            errors[f] = ["Must be a number"]
        elif not 0 <= value <= 100:
            errors[f] = ["Must be between 0 and 100"]
        else:
            out[f] = hsn_service.num(value)
    country = hsn_service.canonical_country(out["country"])
    if country is None:
        errors["country"] = ["Pick a country from the list, or leave blank for all"]
    else:
        out["country"] = country
    return out, errors


def _model_values(data):
    values = {"hsn_code": data["hsn_code"], "country": data["country"]}
    for f in PERCENTS:
        values[f] = parse_decimal(data[f])
    return values


def _existing(data, exclude_id=None):
    qs = EPCGHsnRate.objects.filter(hsn_code=data["hsn_code"],
                                    country__iexact=data["country"])
    if exclude_id:
        qs = qs.exclude(id=exclude_id)
    return qs.first()


def _duplicate_response(data):
    where = data["country"] or "all countries"
    return JsonResponse({"success": False,
                         "message": f"HSN {data['hsn_code']} already has a rate for {where}",
                         "errors": {"hsn_code": ["Already exists for this country"]}},
                        status=400)


def _body(request):
    try:
        return json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return None


# ── page ─────────────────────────────────────────────────────────────────────

@roles.epcg_require_role(roles.ROLE_ADMIN)
@uses_components("data_table", "adv_filter", "modal", "master_page")
def hsn_master(request):
    return render(request, "epcg_license/hsn_master.html", {
        "countries": countries.COUNTRIES,
    })


# ── CRUD ─────────────────────────────────────────────────────────────────────

@roles.epcg_api_require_role(roles.ROLE_ADMIN)
def hsn_list_api(request):
    search = (request.GET.get("search") or "").strip()
    qs = EPCGHsnRate.objects.all()
    if search:
        qs = qs.filter(Q(hsn_code__icontains=search) | Q(country__icontains=search))
    data = [_payload(r) for r in qs.order_by("hsn_code", "country")]
    return JsonResponse({
        "success": True, "total": len(data), "data": data,
        "stats": {
            "total": len(data),
            "hsn_codes": len({d["hsn_code"] for d in data}),
            "country_specific": sum(1 for d in data if d["country"]),
        },
    })


@roles.epcg_api_require_role(roles.ROLE_ADMIN)
def hsn_create_api(request):
    if request.method != "POST":
        return JsonResponse({"success": False, "message": "POST required"}, status=405)
    raw = _body(request)
    if raw is None:
        return JsonResponse({"success": False, "message": "Invalid JSON"}, status=400)
    data, errors = _clean(raw)
    if errors:
        return JsonResponse({"success": False, "message": "Validation failed",
                             "errors": errors}, status=400)
    if _existing(data):
        return _duplicate_response(data)

    username = request.user.username
    obj = EPCGHsnRate.objects.create(**_model_values(data), created_by=username,
                                     updated_by=username)
    return JsonResponse({"success": True, "message": "HSN rate created successfully",
                         "data": _payload(obj)}, status=201)


@roles.epcg_api_require_role(roles.ROLE_ADMIN)
def hsn_update_api(request, pk):
    if request.method != "PUT":
        return JsonResponse({"success": False, "message": "PUT required"}, status=405)
    obj = EPCGHsnRate.objects.filter(pk=pk).first()
    if obj is None:
        return JsonResponse({"success": False, "message": "HSN rate not found"}, status=404)
    raw = _body(request)
    if raw is None:
        return JsonResponse({"success": False, "message": "Invalid JSON"}, status=400)
    data, errors = _clean(raw)
    if errors:
        return JsonResponse({"success": False, "message": "Validation failed",
                             "errors": errors}, status=400)
    if _existing(data, exclude_id=pk):
        return _duplicate_response(data)

    for field, value in _model_values(data).items():
        setattr(obj, field, value)
    obj.updated_by = request.user.username
    obj.save()
    return JsonResponse({"success": True, "message": "HSN rate updated successfully",
                         "data": _payload(obj)})


@roles.epcg_api_require_role(roles.ROLE_ADMIN)
def hsn_delete_api(request, pk):
    if request.method != "DELETE":
        return JsonResponse({"success": False, "message": "DELETE required"}, status=405)
    obj = EPCGHsnRate.objects.filter(pk=pk).first()
    if obj is None:
        return JsonResponse({"success": False, "message": "HSN rate not found"}, status=404)
    obj.soft_delete(request.user.username)
    return JsonResponse({"success": True,
                         "message": f"HSN {obj.hsn_code} ({obj.country or 'All countries'}) deleted"})


# ── bulk upload ──────────────────────────────────────────────────────────────

def _normalise_row(row):
    """Accept "BCD %", "bcd_percent" and "bcd" alike."""
    keyed = {}
    for k, v in row.items():
        key = (k or "").strip().lower().replace("%", " percent").replace(" ", "_")
        key = key.replace("__", "_").strip("_")
        if key in ("bcd", "sws", "igst", "eidc"):
            key += "_percent"
        if key in ("hsn", "hsn_no"):
            key = "hsn_code"
        keyed[key] = v
    return _clean(keyed)


def _build_preview(rows):
    """New pair -> ok. Known pair with different rates -> update.
    Known pair unchanged, or a pair repeated in the file -> duplicate."""
    existing = {(r.hsn_code, r.country.casefold()): r
                for r in EPCGHsnRate.objects.all()}
    seen = set()
    out = []
    for idx, raw in enumerate(rows, start=2):
        data, errors = _normalise_row(raw)
        key = (data["hsn_code"], data["country"].casefold())
        repeat = bool(data["hsn_code"]) and key in seen
        if data["hsn_code"]:
            seen.add(key)

        current = existing.get(key)
        if errors:
            status = "error"
            message = "; ".join(f"{LABELS[f]}: {msgs[0]}" for f, msgs in errors.items())
        elif repeat:
            status, message = "duplicate", "HSN and country repeated in file"
        elif current is None:
            status, message = "ok", ""
        else:
            changed = [LABELS[f] for f in PERCENTS
                       if hsn_service.num(getattr(current, f)) != data[f]]
            if changed:
                status = "update"
                message = "Will update " + ", ".join(changed)
            else:
                status, message = "duplicate", "Already exists (no change)"
        out.append({"row": idx, "status": status, "message": message,
                    "data": data})
    return out


@roles.epcg_api_require_role(roles.ROLE_ADMIN)
def hsn_upload_api(request):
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
def hsn_confirm_api(request):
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
            values = _model_values(row["data"])
            live = _existing(row["data"])
            if live is None:
                EPCGHsnRate.objects.create(**values, created_by=username,
                                           updated_by=username)
                created += 1
            else:
                for field, value in values.items():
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
def hsn_export(request):
    """Every rate, in the column layout the bulk upload accepts. HSN is
    written as text so a code with a leading zero keeps it."""
    wb = Workbook()
    ws = wb.active
    ws.title = "HSN Master"
    ws.append(list(FIELDS))
    fill = PatternFill(fill_type="solid", fgColor="1E3A8A")
    for cell in ws[1]:
        cell.fill = fill
        cell.font = Font(bold=True, color="FFFFFF")
    for col in "ABCDEF":
        ws.column_dimensions[col].width = 18
    ws.column_dimensions["F"].width = 28
    ws.freeze_panes = "A2"
    for r in EPCGHsnRate.objects.order_by("hsn_code", "country"):
        ws.append([r.hsn_code] + [getattr(r, f) for f in PERCENTS] + [r.country])
        ws.cell(row=ws.max_row, column=1).number_format = "@"

    buf = io.BytesIO()
    wb.save(buf)
    stamp = timezone.localtime().strftime("%Y%m%d_%H%M")
    response = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="epcg_hsn_master_{stamp}.xlsx"'
    return response


# ── Part I lookup ────────────────────────────────────────────────────────────

@require_GET
@roles.epcg_api_require_role(roles.ROLE_GST, roles.ROLE_ADMIN)
def hsn_lookup_api(request):
    """?country=China&hsn=84713010&hsn=85371000 -> the rates for each HSN
    (null where the master has none). Part I calls it when an HSN is typed
    or the sheet's PO country changes."""
    country = request.GET.get("country") or ""
    matcher = hsn_service.Matcher()
    return JsonResponse({
        "success": True,
        "rates": {code: matcher.rates(code, country)
                  for code in request.GET.getlist("hsn") if code},
    })
