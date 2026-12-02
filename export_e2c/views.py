"""
export_e2c/views.py

Screens:

  * home           — Generate: one box per file (All Order Dump, Maximum SAP
                     Allocation, Billing for Automation, Export Shipment Master)
                     and the history of stored sessions
  * generate       — read the files, build the report, store the session
  * run_dashboard  — one session in tabs: Dashboard (status summary in lakh
                     under nine filters, with its own two-sheet export),
                     Pending (owner drill-down), Order lines (filterable list,
                     ageing), Shipments (every shipment in the Merigate file,
                     where it is and which order lines it serves) and Insights
                     (journey, charts, country pivot)
  * run_line       — one order line's journey, opened in a dialog
  * run_export     — the session's order lines or shipments as Excel
  * run_delete     — remove a session (its creator or E2E-Admin)
  * live_shipments — Export Shipment: Merigate's whole register, live from
                     ExportShipmentDataHandler.ashx, not tied to a session —
                     search, filters, a row's every field, and an Excel in the
                     Export Shipment Master's layout that uploads straight back
  * latest         — the newest session
  * upload_detail  — how one file was read: column matches, row issues, JSON
  * baseline_*     — compare a session with the manual Excel tracker
  * settings_page  — status texts and owners, owner teams, ageing, billing
                     types, reference lists (LOB, alternate codes)   [E2E-Admin]

Access: module entry via access.can_access_e2c; settings, the reference lists
and deleting another user's session need access.is_e2c_admin.
"""
from __future__ import annotations

import datetime as dt
import json
from urllib.parse import urlencode
from decimal import Decimal
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Max, Min, Q, Sum
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .access import can_access_e2c, is_e2c_admin
from .datasets import DATASETS, MASTER_KINDS, SESSION_KINDS
from .forms import ConfigForm, OwnerTeamFormSet, StatusRuleFormSet
from .models import (
    AllOrder, BaselineCheck, E2CUpload, E2EConfig, E2EOrder, E2ERun, E2EStatusRule, OwnerTeam, ShipmentDelivery,
)
from .services import baseline, e2e, exports, lob, runs, shipment_source, workflow
from .services.ingest import process_upload

K = E2CUpload.Kind
RUN_UPLOADS = ("orders_upload", "allocation_upload", "billing_upload", "shipment_upload")


def e2c_required(view):
    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        if can_access_e2c(request.user):
            return view(request, *args, **kwargs)
        raise PermissionDenied("You don't have access to Export E2E.")
    return wrapper


def e2c_admin_required(view):
    @wraps(view)
    @e2c_required
    def wrapper(request, *args, **kwargs):
        if is_e2c_admin(request.user):
            return view(request, *args, **kwargs)
        raise PermissionDenied("This needs the E2E-Admin role.")
    return wrapper


def _xlsx(buf, name):
    resp = HttpResponse(buf.getvalue(), content_type=exports.XLSX)
    resp["Content-Disposition"] = f'attachment; filename="{name}_{exports.stamp()}.xlsx"'
    return resp


def _runs():
    return E2ERun.objects.select_related(*RUN_UPLOADS)


def _can_delete(user, run):
    return is_e2c_admin(user) or (run.created_by and run.created_by == user.username)


def _page_query(request, *drop):
    q = request.GET.copy()
    for k in ("page", *drop):
        q.pop(k, None)
    return q.urlencode()


# ── GENERATE ─────────────────────────────────────────────────────────────────
def _home_context(request, errors=None):
    errors = errors or {}
    history = list(_runs()[:25])
    for r in history:
        r.can_delete = _can_delete(request.user, r)
    in_latest = history[0].sources if history else {}
    slots = []
    for k in SESSION_KINDS:
        last = runs.latest_upload(k)
        # "In the latest dashboard" or "kept from a failed attempt" — the page
        # only allows generating from reused files when one of them is new.
        slots.append({"ds": DATASETS[k], "last": last, "error": errors.get(k),
                      "in_latest": runs.same_file(last, in_latest.get(k))})
    return {
        "slots": slots,
        "history": history,
        "latest": history[0] if history else None,
        "is_admin": is_e2c_admin(request.user),
        "my_teams": sorted(workflow.owner_labels_for(request.user)),
    }


@e2c_required
def home(request):
    return render(request, "export_e2c/home.html", _home_context(request))


@e2c_required
@require_POST
def generate(request):
    files = {k: request.FILES.get(k) for k in SESSION_KINDS}
    outcome = runs.generate(files, request.user.username)
    if outcome.run is None:
        if outcome.problem:
            messages.error(request, outcome.problem)
        else:
            messages.error(request, "The dashboard was not generated — see the highlighted file(s). Files that "
                                    "were read are kept; you only need to choose the ones marked.")
        return render(request, "export_e2c/home.html", _home_context(request, outcome.errors), status=200)
    messages.success(request, f"Dashboard generated: {outcome.run.order_lines:,} order line(s) and "
                              f"{outcome.run.shipments:,} shipment(s).")
    return redirect("e2c:run_dashboard", pk=outcome.run.pk)


@e2c_required
def latest(request):
    run = _runs().first()
    if run is None:
        messages.info(request, "No dashboard yet — upload the four files and press Generate.")
        return redirect("e2c:home")
    return redirect(f"{reverse('e2c:run_dashboard', args=[run.pk])}?{request.GET.urlencode()}")


@e2c_required
@require_POST
def run_delete(request, pk):
    run = get_object_or_404(E2ERun, pk=pk)
    if not _can_delete(request.user, run):
        raise PermissionDenied("Only the session's creator or an E2E-Admin can delete it.")
    label = f"{timezone.localtime(run.created_at):%d %b %Y %H:%M}"
    removed = runs.delete_run(run)
    messages.success(request, f"Deleted the session of {label}"
                     + (f" and {len(removed)} file(s) no other session used." if removed else "."))
    return redirect("e2c:home")


# ── ORDER LINES ──────────────────────────────────────────────────────────────
def _age(o, today=None):
    """Days since the order date, for lines still open."""
    if o.final_status != "Open" or not o.order_date:
        return None
    return ((today or dt.date.today()) - o.order_date).days


def _age_level(age, cfg):
    if age is None:
        return ""
    if age > cfg.age_alert_days:
        return "alert"
    return "warn" if age > cfg.age_warn_days else ""


#: Every column of the old ExportE2EOrdersDashboard grid — the Excel export.
E2E_COLUMNS = [
    ("AllOrders UniqueNo", "all_orders_unique_no"), ("Billing UniqueNo", "billing_unique_no"),
    ("Order Number", "order_number"), ("Order Date", "order_date"), ("Sold To Name", "sold_to_name"),
    ("Region", "region"), ("Country", "country"), ("Sub / Non Sub", "sub_or_non_sub"), ("LOB", "lob"),
    ("SAP Code", "sap_code"), ("Description", "description"), ("Currency", "currency"), ("Batches", "batches"),
    ("Allocated From", "allocated_from"),
    ("Order Qty", "order_qty"), ("Order Value", "order_value"),
    ("Delivered Qty", "delivered_qty"), ("Delivered Value", "delivered_value"),
    ("Pending Qty", "pending_qty"), ("Pending Value", "pending_value"),
    ("Allocated Qty", "allocated_qty"), ("Allocated Value", "allocated_value"),
    ("WIP Qty", "wip_qty"), ("WIP Value", "wip_value"),
    ("Total Month End Available Qty", "month_end_available_qty"),
    ("Total Month End Available Value", "month_end_available_value"),
    ("TBM Qty", "tbm_qty"), ("TBM Value", "tbm_value"), ("ATP for TBM", "atp_for_tbm"),
    ("PFI Number", "pfi_number"), ("PFI Date", "pfi_date"), ("PFI Qty", "pfi_qty"), ("PFI Value", "pfi_value"),
    ("Invoice No", "invoice_no"), ("Invoice Date", "invoice_date"), ("Billed Qty", "billed_qty"),
    ("Invoice Value", "invoice_value"),
    ("WH Dispatch Date", "wh_dispatch_date"), ("AWB Number", "awb_number"), ("AWB Date", "awb_date"),
    ("Shipment Status", "shipment_status"), ("Delivered Date", "delivered_date"),
    ("Invoice → WH Dispatch TAT", "invoice_to_wh_dispatch_tat"),
    ("Invoice → AWB TAT", "invoice_to_awb_tat"),
    ("Dispatch → Connection TAT", "dispatch_to_connection_tat"),
    ("Connection → Delivery TAT", "connection_to_delivery_tat"),
    ("Invoice → Delivery TAT", "invoice_to_delivery_tat"),
    ("Step", "step"), ("Status", "status"), ("Reason", "reason"), ("Owner", "owner"),
    ("Final Status", "final_status"), ("Age (days)", _age), ("Month", "month"),
]
E2E_SEARCH = ("order_number", "sold_to_name", "country", "region", "sap_code", "description", "invoice_no",
              "pfi_number", "awb_number", "shipment_status", "owner")
E2E_SUMS = ("order_value", "delivered_value", "pending_value", "allocated_value", "wip_value", "tbm_value")
E2E_FILTERS = (("month", "month"), ("region", "region"), ("country", "country"), ("team", "owner"),
               ("status", "status"), ("final", "final_status"), ("lob", "lob"), ("sub", "sub_or_non_sub"))

LINE_STAGES = e2e.LINE_STAGES
_STAGE_STEPS = {key: steps for key, _, steps in LINE_STAGES}
_LINE_STAGE_LABEL = {key: label for key, label, _ in LINE_STAGES}
_SHIPMENT_STAGE_LABEL = dict(e2e.SHIPMENT_STAGES)
STAGE_ICONS = {
    "planning": "fa-industry", "manufacturing": "fa-industry", "allocated": "fa-boxes-stacked", "pfi": "fa-file-signature",
    "awb": "fa-dolly", "transit": "fa-plane", "delivered": "fa-circle-check", "other": "fa-circle-question",
    "not_dispatched": "fa-warehouse", "cancelled": "fa-ban",
}

ORDER_FILTER_LABELS = (("q", "Search"), ("stage", "Stage"), ("status", "Status"), ("team", "Owner"),
                       ("region", "Region"), ("country", "Country"), ("month", "Month"), ("final", "Open / closed"),
                       ("lob", "LOB"), ("sub", "Sub / Non-Sub"), ("mine", "My pending items"))
SHIPMENT_FILTER_LABELS = (("q", "Search"), ("stage", "Where it is"), ("status", "Merigate status"),
                          ("vertical", "Vertical"), ("country", "Country"), ("linked", "Order lines"),
                          ("overdue", "ETA passed"))
_CHIP_VALUES = {
    ("orders", "stage"): _LINE_STAGE_LABEL, ("shipments", "stage"): _SHIPMENT_STAGE_LABEL,
    ("orders", "mine"): {"1": "yes"}, ("shipments", "overdue"): {"1": "yes"},
    ("shipments", "linked"): {"yes": "tied to an order line", "no": "not in this order dump"},
    ("live", "stage"): _SHIPMENT_STAGE_LABEL, ("live", "overdue"): {"1": "yes"},
    ("live", "deleted"): {"all": "included", "only": "only deleted"},
}


def _chips(request, tab, labels):
    """The active filters as removable chips: [{label, value, url}]."""
    out = []
    for param, label in labels:
        value = request.GET.get(param)
        if not value:
            continue
        q = request.GET.copy()
        q.pop(param, None)
        q.pop("page", None)
        q["tab"] = tab
        out.append({"label": label, "value": _CHIP_VALUES.get((tab, param), {}).get(value, value),
                    "url": f"?{q.urlencode()}"})
    return out


def _qty(value):
    """12.00 → "12", 2.50 → "2.5"."""
    d = Decimal(value).normalize()
    return f"{d:,f}" if d != d.to_integral_value() else f"{int(d):,}"


def _stock_split(o):
    """How an open line's quantity is covered: stock / WIP / TBM (non-zero parts only)."""
    parts = [(o.allocated_qty, "stock"), (o.wip_qty, "WIP"), (o.tbm_qty, "TBM")]
    return [f"{_qty(v)} {label}" for v, label in parts if v]


def _latest_event(o):
    """The furthest milestone an order line has reached, for one compact column."""
    if o.step == 1 and o.delivered_date:
        return "Delivered", o.delivered_date
    if o.awb_number:
        return "AWB issued", o.awb_date
    if o.wh_dispatch_date:
        return "Dispatched", o.wh_dispatch_date
    if o.invoice_no:
        return "Invoiced", o.invoice_date
    if o.pfi_number:
        return "PFI issued", o.pfi_date
    if o.allocated_qty:
        return "Stock allocated", None
    if o.wip_qty:
        return "In WIP", None
    if o.tbm_qty:
        return "To manufacture", None
    return "Ordered", o.order_date


def _e2e_filtered(request, qs, with_stage=True):
    g = request.GET
    q = (g.get("q") or "").strip()
    if q:
        cond = Q()
        for f in E2E_SEARCH:
            cond |= Q(**{f"{f}__icontains": q})
        qs = qs.filter(cond)
    for param, fld in E2E_FILTERS:
        if g.get(param):
            qs = qs.filter(**{fld: g[param]})
    if with_stage and g.get("stage") in _STAGE_STEPS:
        qs = qs.filter(step__in=_STAGE_STEPS[g["stage"]])
    if g.get("mine") == "1":
        # "My pending items": the open lines of every owner team the user is in.
        qs = qs.filter(final_status="Open", owner__in=workflow.owner_labels_for(request.user))
    return qs


def _month_key(label):
    """"Aug-25" → (2025, 8) so the month filter lists months chronologically."""
    try:
        d = dt.datetime.strptime(label, "%b-%y")
        return d.year, d.month
    except ValueError:
        return 0, 0


def _orders_context(request, run):
    lines = run.lines.all()
    base = _e2e_filtered(request, lines, with_stage=False)
    qs = _e2e_filtered(request, lines).order_by("step", "-order_number", "pk")
    today = dt.date.today()
    cfg = E2EConfig.get()
    page = Paginator(qs, 100).get_page(request.GET.get("page") or 1)
    for o in page:
        o.age = _age(o, today)
        o.age_level = _age_level(o.age, cfg)
        o.latest, o.latest_date = _latest_event(o)
        o.split = _stock_split(o) if o.final_status == "Open" else []

    by_step = dict(base.values_list("step").annotate(n=Count("pk")).order_by())
    stages = [{"key": key, "label": label, "icon": STAGE_ICONS[key], "n": sum(by_step.get(s, 0) for s in steps)}
              for key, label, steps in LINE_STAGES]
    open_qs = qs.filter(final_status="Open")
    warn_from = today - dt.timedelta(days=cfg.age_warn_days)
    alert_from = today - dt.timedelta(days=cfg.age_alert_days)
    return {
        "page": page,
        "total": page.paginator.count,
        "all_count": sum(s["n"] for s in stages),
        "stages": stages,
        "stage": request.GET.get("stage") or "",
        "chips": _chips(request, "orders", ORDER_FILTER_LABELS),
        "more_open": any(request.GET.get(p) for p in ("region", "month", "final")),
        "ageing": {
            "warn": open_qs.filter(order_date__lt=warn_from, order_date__gte=alert_from).count(),
            "alert": open_qs.filter(order_date__lt=alert_from).count(),
            "warn_days": cfg.age_warn_days, "alert_days": cfg.age_alert_days,
        },
        "options": {
            "months": sorted(set(lines.values_list("month", flat=True)) - {""}, key=_month_key),
            "regions": sorted(set(lines.exclude(region__isnull=True).values_list("region", flat=True))),
            "countries": sorted(set(lines.exclude(country__isnull=True).values_list("country", flat=True))),
            "teams": sorted(set(lines.values_list("owner", flat=True))),
            "statuses": sorted(set(lines.values_list("status", flat=True))),
        },
    }


# ── SHIPMENTS ────────────────────────────────────────────────────────────────
SHIPMENT_SEARCH = ("invoice_no", "awb_no", "so_number", "consignee_name", "country", "forwarder", "vertical")


def _shipment_rows(run, today=None):
    """Every shipment of the session's Merigate file, with where it is."""
    today = today or dt.date.today()
    out = []
    qs = ShipmentDelivery.objects.filter(upload=run.shipment_upload_id).order_by("-invoice_date", "invoice_no", "pk")
    for s in qs:
        s.stage = e2e.shipment_stage(s)
        s.stage_label = _SHIPMENT_STAGE_LABEL[s.stage]
        s.status_label = e2e.tidy_status(s.status)
        s.eta_now = s.revised_eta or s.eta
        s.overdue = s.stage in ("transit", "awb", "not_dispatched") and s.eta_now is not None and s.eta_now < today
        s.link = run.shipment_links.get(e2e.invoice_key(s.invoice_no))
        if s.stage == "delivered" and s.dispatch_date and s.actual_arrival:
            s.days, s.days_label = (s.actual_arrival - s.dispatch_date).days, "dispatch → arrival"
        elif s.stage != "delivered" and s.dispatch_date:
            s.days, s.days_label = (today - s.dispatch_date).days, "since dispatch"
        else:
            s.days, s.days_label = None, ""
        out.append(s)
    return out


def _shipments_filtered(request, rows):
    g = request.GET
    q = (g.get("q") or "").strip().casefold()
    if q:
        rows = [s for s in rows if any(q in str(getattr(s, f) or "").casefold() for f in SHIPMENT_SEARCH)]
    if g.get("status"):
        rows = [s for s in rows if s.status_label == g["status"]]
    for param in ("vertical", "country"):
        if g.get(param):
            rows = [s for s in rows if (getattr(s, param) or "") == g[param]]
    if g.get("linked") == "yes":
        rows = [s for s in rows if s.link]
    elif g.get("linked") == "no":
        rows = [s for s in rows if not s.link]
    if g.get("overdue") == "1":
        rows = [s for s in rows if s.overdue]
    return rows


def _shipments_context(request, run):
    everything = _shipment_rows(run)
    base = _shipments_filtered(request, everything)
    stage = request.GET.get("stage") or ""
    rows = [s for s in base if s.stage == stage] if stage else base
    page = Paginator(rows, 100).get_page(request.GET.get("page") or 1)
    counts = {}
    for s in base:
        counts[s.stage] = counts.get(s.stage, 0) + 1
    return {
        "page": page,
        "total": len(rows),
        "all_count": len(base),
        "stages": [{"key": k, "label": label, "icon": STAGE_ICONS[k], "n": counts.get(k, 0)}
                   for k, label in e2e.SHIPMENT_STAGES],
        "stage": stage,
        "chips": _chips(request, "shipments", SHIPMENT_FILTER_LABELS),
        "overdue_count": sum(1 for s in base if s.overdue),
        "unlinked_count": sum(1 for s in base if not s.link),
        "options": {
            "statuses": sorted({s.status_label for s in everything if s.status_label}),
            "verticals": sorted({s.vertical for s in everything if s.vertical}),
            "countries": sorted({s.country for s in everything if s.country}),
        },
    }


# ── OVERVIEW ─────────────────────────────────────────────────────────────────
def _overview_context(run):
    lines = run.lines.all()
    total = lines.count()
    by_step = dict(lines.values_list("step").annotate(n=Count("pk")).order_by())
    stages = []
    for key, label, steps in LINE_STAGES:
        n = sum(by_step.get(s, 0) for s in steps)
        stages.append({"key": key, "label": label, "icon": STAGE_ICONS[key], "n": n,
                       "pct": round(100 * n / total) if total else 0})

    shipments = _shipment_rows(run)
    ship_counts, by_merigate = {}, {}
    for s in shipments:
        ship_counts[s.stage] = ship_counts.get(s.stage, 0) + 1
        label = s.status_label or "(blank)"
        by_merigate[label] = by_merigate.get(label, 0) + 1
    ship_stages = [{"key": k, "label": label, "icon": STAGE_ICONS[k], "n": ship_counts.get(k, 0),
                    "pct": round(100 * ship_counts.get(k, 0) / len(shipments)) if shipments else 0}
                   for k, label in e2e.SHIPMENT_STAGES]

    open_qs = lines.filter(final_status="Open")
    by_status = list(lines.values("step", "status").annotate(n=Count("pk")).order_by("step"))
    by_owner = list(open_qs.values("owner").annotate(n=Count("pk")).order_by("-n"))
    countries = list(lines.values("country").annotate(n=Count("pk"), open=Count("pk", filter=Q(final_status="Open")),
                                                       delivered=Count("pk", filter=Q(step=1)))
                     .order_by("-n", "country")[:8])
    for c in countries:
        c["pct"] = round(100 * c["delivered"] / c["n"]) if c["n"] else 0
    pivot = list(lines.values("country").annotate(orders=Count("pk"), **{f: Sum(f) for f in E2E_SUMS})
                 .order_by("country"))
    delivered = by_step.get(1, 0)
    return {
        "stats": {
            "lines": total, "open": open_qs.count(), "delivered": delivered,
            "delivered_pct": round(100 * delivered / total) if total else 0,
            "shipments": len(shipments), "in_transit": ship_counts.get("transit", 0),
            "overdue": sum(1 for s in shipments if s.overdue),
            "unlinked": sum(1 for s in shipments if not s.link),
        },
        "stages": stages,
        "ship_stages": ship_stages,
        "countries": countries,
        "pivot": pivot,
        "pivot_total": lines.aggregate(orders=Count("pk"), **{f: Sum(f) for f in E2E_SUMS}),
        "chart": {
            "status": [{"name": s["status"], "y": s["n"], "stage": e2e.STAGE_OF_STEP.get(s["step"], "other")}
                       for s in by_status],
            "owner": [{"owner": o["owner"], "n": o["n"]} for o in by_owner],
            "shipments": [{"name": k, "y": v} for k, v in sorted(by_merigate.items(), key=lambda kv: -kv[1])],
        },
    }


# ── PENDING (the drill-down tree) ────────────────────────────────────────────
#: Owner → status → customer → order → line; each click opens one level.
DRILL_LEVELS = ("owner", "step", "customer", "order")


def _group_counts(g, today, cfg):
    age = (today - g["oldest"]).days if g.get("oldest") else None
    return {"orders": g["orders"], "lines": g["lines"], "qty": g["qty"], "age": age,
            "age_level": _age_level(age, cfg)}


def _drill(run, params, today=None):
    """One level of the Pending tree: the open lines under the levels already
    chosen in ``params``, grouped by the next level (or listed, at the end)."""
    today = today or dt.date.today()
    cfg = E2EConfig.get()
    qs = run.lines.filter(final_status="Open")
    chosen = {}
    for key in DRILL_LEVELS:
        if key not in params:
            break
        value = params[key]
        chosen[key] = value
        if key == "owner":
            qs = qs.filter(owner=value)
        elif key == "step":
            qs = qs.filter(step=int(value)) if str(value).isdigit() else qs.none()
        elif key == "customer":
            qs = qs.filter(sold_to_name=value) if value else qs.filter(Q(sold_to_name="") | Q(sold_to_name__isnull=True))
        else:
            qs = qs.filter(order_number=value)
    depth = len(chosen)
    base = reverse("e2c:run_drill", args=[run.pk])

    def child(key, value):
        return f"{base}?{urlencode({**chosen, key: value})}"

    agg = {"orders": Count("order_number", distinct=True), "lines": Count("pk"), "qty": Sum("pending_qty"),
           "oldest": Min("order_date")}
    rows = []
    if depth == 0:
        for g in qs.values("owner").annotate(**agg).order_by("-lines", "owner"):
            rows.append({"key": g["owner"], "label": g["owner"], "url": child("owner", g["owner"]),
                         **_group_counts(g, today, cfg)})
    elif depth == 1:
        for g in qs.values("step", "status", "reason").annotate(**agg).order_by("-lines", "step"):
            rows.append({"key": str(g["step"]), "label": g["status"], "sub": g["reason"],
                         "tone": e2e.STAGE_OF_STEP.get(g["step"], "other"), "url": child("step", g["step"]),
                         **_group_counts(g, today, cfg)})
    elif depth == 2:
        for g in qs.values("sold_to_name").annotate(country=Max("country"), **agg).order_by("-lines", "sold_to_name"):
            name = g["sold_to_name"] or ""
            rows.append({"key": name, "label": name or "—", "sub": g["country"], "url": child("customer", name),
                         **_group_counts(g, today, cfg)})
    elif depth == 3:
        for g in qs.values("order_number").annotate(**agg).order_by("oldest", "order_number"):
            rows.append({"key": g["order_number"], "label": g["order_number"],
                         "sub": f"ordered {g['oldest']:%d %b %Y}" if g["oldest"] else "",
                         "url": child("order", g["order_number"]), **_group_counts(g, today, cfg)})
    else:
        for o in qs.order_by("sap_code", "pk"):
            latest, when = _latest_event(o)
            age = _age(o, today)
            meta = " · ".join([f"{latest} {when:%d %b}" if when else latest, *_stock_split(o)])
            rows.append({"key": str(o.pk), "label": o.sap_code, "sub": o.description, "meta": meta, "kind": "line",
                         "url": reverse("e2c:run_line", args=[run.pk, o.pk]), "orders": None, "lines": None,
                         "qty": o.pending_qty, "age": age, "age_level": _age_level(age, cfg)})
    return {"depth": depth, "rows": rows}


def _pending_context(run):
    open_qs = run.lines.filter(final_status="Open")
    totals = open_qs.aggregate(orders=Count("order_number", distinct=True), qty=Sum("pending_qty"))
    return {
        "drill": _drill(run, {}),
        "pending": {"lines": run.open_lines, "orders": totals["orders"], "qty": totals["qty"],
                    "delivered": run.delivered_lines,
                    "overdue": sum(1 for s in _shipment_rows(run) if s.overdue)},
    }


@e2c_required
def run_drill(request, pk):
    run = get_object_or_404(E2ERun, pk=pk)
    params = {k: request.GET[k] for k in DRILL_LEVELS if k in request.GET}
    return render(request, "export_e2c/_drill_rows.html", _drill(run, params))


# ── DASHBOARD (status summary) ───────────────────────────────────────────────
#: The summary's rows, in the business's order, as E2E steps. Steps 9 and 10
#: share the "Action Pending" status, so they are one row.
SUMMARY_ROWS = ((7,), (5,), (9, 10), (6,), (4,), (8,), (3,), (2,), (1,))
#: A short name per summary row, so the table fits one screen; the full
#: status (editable in Settings) is the tooltip and is what the export shows.
SUMMARY_SHORT = {7: "Allocation shared", 5: "TBM · RM N/A", 9: "Action pending", 10: "Action pending",
                 6: "WIP · In mfg", 4: "PFI issued", 8: "Dispatch conf. · Sub", 3: "AWB pending", 2: "In transit",
                 1: "Delivered"}
_SUMMARY_STEP_ORDER = [s for steps in SUMMARY_ROWS for s in steps]
#: Lines an order shows in the side panel before "Show all".
SUMMARY_PANEL_LINES = 8
#: (field, header) of each value column, shown in lakh.
SUMMARY_VALUES = (("order_value", "Order Value"), ("pending_value", "Pending Value"),
                  ("allocated_value", "Allocated Value"), ("wip_value", "WIP Value"), ("tbm_value", "TBM Value"),
                  ("pfi_value", "PFI Value"), ("invoice_value", "Invoice Value"))
#: The same columns under View type "Quantity", in units.
SUMMARY_QTYS = (("order_qty", "Order Qty"), ("pending_qty", "Pending Qty"),
                ("allocated_qty", "Allocated Qty"), ("wip_qty", "WIP Qty"), ("tbm_qty", "TBM Qty"),
                ("pfi_qty", "PFI Qty"), ("billed_qty", "Billed Qty"))
#: View type: value (lakh) or quantity. "" is value.
SUMMARY_MEASURES = (("", "Value"), ("qty", "Quantity"))
#: Group by: what the summary's rows are. "" is the status summary.
SUMMARY_VIEWS = (("", "Status-wise", None), ("owner", "Owner-wise", "owner"), ("lob", "LOB-wise", "lob"),
                 ("region", "Region-wise", "region"), ("country", "Country-wise", "country"),
                 ("customer", "Customer-wise", "sold_to_name"))
#: Countries the Dashboard tab leaves out entirely (agreed 30 Oct 2026); the
#: other tabs still show them.
SUMMARY_EXCLUDED_COUNTRIES = ("Nepal", "Bangladesh", "Bhutan", "Maldives", "Sri Lanka")
#: Filters on stored fields: (param, field).
SUMMARY_FIELD_FILTERS = (("lob", "lob"), ("sub", "sub_or_non_sub"), ("region", "region"), ("country", "country"),
                         ("customer", "sold_to_name"), ("final", "final_status"))
SUMMARY_AGEING = (("", "All"), ("lt3m", "< 3 months"), ("gt3m", "> 3 months"))
AGE_3M_DAYS = 90
LAKH = Decimal(100000)
CENT = Decimal("0.01")


def _status_age(o, today):
    """Days a line has been at its status, measured as the business set out
    for each status: allocation steps count the current month's days; PFI,
    AWB-pending and in-transit lines count from their PFI, invoice and AWB
    dates; delivered lines from order to delivery; the rest from the order."""
    if o.step in (7, 8):
        return today.day
    if o.step == 1:
        start, end = o.order_date, o.delivered_date
    else:
        start = ({4: o.pfi_date, 10: o.pfi_date, 3: o.invoice_date, 2: o.awb_date or o.invoice_date}.get(o.step)
                 or o.order_date)
        end = today
    return (end - start).days if start and end else None


def _order_types(run):
    """Sales Document → its SAP order type (Sales Doc. Type), from the
    session's All Order Dump."""
    out = {}
    rows = AllOrder.all_objects.filter(upload=run.orders_upload_id).values_list("sales_document", "sales_doc_type")
    for so, kind in rows.iterator(chunk_size=5000):
        if kind and kind.strip():
            out.setdefault((so or "").strip(), kind.strip())
    return out


def _summary_base(run):
    """The session's order lines the Dashboard tab counts at all."""
    return run.lines.exclude(country__in=SUMMARY_EXCLUDED_COUNTRIES)


def _summary_lines(request, run, today):
    """The session's order lines under the dashboard's filters, each with its
    status ageing (``status_age``) and order type."""
    g = request.GET
    qs = _summary_base(run)
    for param, fld in SUMMARY_FIELD_FILTERS:
        if g.get(param):
            # Customer is a type-ahead box, so part of a name is enough.
            qs = qs.filter(**{f"{fld}__icontains" if param == "customer" else fld: g[param].strip()})
    types = _order_types(run)
    out = []
    for o in qs.order_by("step", "-order_number", "pk"):
        o.order_type = types.get((o.order_number or "").strip(), "")
        if g.get("otype") and o.order_type != g["otype"]:
            continue
        o.status_age = _status_age(o, today)
        if g.get("ageing") == "gt3m" and not (o.status_age is not None and o.status_age > AGE_3M_DAYS):
            continue
        if g.get("ageing") == "lt3m" and not (o.status_age is not None and o.status_age <= AGE_3M_DAYS):
            continue
        out.append(o)
    return out, types


def _lakh(value):
    return (value / LAKH).quantize(CENT)


def _short_owner(owner):
    """"BES/Sales Team" → "BES/Sales"."""
    owner = owner or ""
    return owner[:-5] if owner.endswith(" Team") else owner


def _measure(request):
    """View type: "qty" (units) or "" (value, in lakh)."""
    return "qty" if request.GET.get("measure") == "qty" else ""


def _shown(value, measure):
    """A summed amount as the summary shows it: lakh, or units."""
    return value.quantize(CENT) if measure else _lakh(value)


def _sum(lines, field):
    return sum((getattr(o, field) or 0 for o in lines), Decimal(0))


def _summary_row(label, lines, total_pending, cfg, measure="", owner="", tone=None, short=None, key=""):
    columns = SUMMARY_QTYS if measure else SUMMARY_VALUES
    sums = {f: _sum(lines, f) for f, _ in columns}
    pending = sums[columns[1][0]]
    oldest = max((o.status_age for o in lines if o.status_age is not None), default=None)
    return {
        "label": label, "short": short or label, "key": key, "owner": owner, "owner_short": _short_owner(owner),
        "tone": tone, "lines": len(lines),
        "orders": len({o.order_number for o in lines}),
        "values": [_shown(sums[f], measure) for f, _ in columns],
        "pending": pending,
        "oldest": oldest, "age_level": _age_level(oldest, cfg),
        "pct": round(100 * pending / total_pending, 1) if total_pending else 0,
    }


def _summary(request, run):
    """The status summary under the dashboard's filters: rows, total, KPIs —
    in value (lakh) or, with View type "Quantity", in units."""
    today = dt.date.today()
    cfg = E2EConfig.get()
    lines, types = _summary_lines(request, run, today)
    measure = _measure(request)
    columns = SUMMARY_QTYS if measure else SUMMARY_VALUES
    pending_field = columns[1][0]
    total_pending = _sum(lines, pending_field)
    view = request.GET.get("view") or ""
    view_field = dict((v, f) for v, _, f in SUMMARY_VIEWS).get(view)
    if view_field is None:
        view = ""
        rules = e2e.load_rules()
        by_step = {}
        for o in lines:
            by_step.setdefault(o.step, []).append(o)
        rows = [_summary_row(rules[steps[0]][0], [o for s in steps for o in by_step.get(s, [])], total_pending, cfg,
                             measure, owner=rules[steps[0]][2], tone=e2e.STAGE_OF_STEP.get(steps[0], "other"),
                             short=SUMMARY_SHORT.get(steps[0]), key=",".join(map(str, steps)))
                for steps in SUMMARY_ROWS]
    else:
        groups = {}
        for o in lines:
            groups.setdefault(getattr(o, view_field) or "—", []).append(o)
        rows = sorted((_summary_row(k, v, total_pending, cfg, measure, key=k) for k, v in groups.items()),
                      key=lambda r: (-r["pending"], r["label"]))
    total = _summary_row("Total (Qty)" if measure else "Total (Value in lakh)", lines, total_pending, cfg, measure)
    open_lines = [o for o in lines if o.final_status == "Open"]
    oldest_open = max((o.status_age for o in open_lines if o.status_age is not None), default=None)
    ordered = total["values"][0]
    by_owner = {}
    for o in open_lines:
        by_owner[o.owner] = by_owner.get(o.owner, Decimal(0)) + (getattr(o, pending_field) or 0)
    return {
        "lines": lines, "rows": rows, "total": total, "view": view, "measure": measure,
        "headers": [h for _, h in columns],
        "view_label": next(label for v, label, _ in SUMMARY_VIEWS if v == view),
        "kpi": {
            "orders": total["orders"], "lines": total["lines"], "open": len(open_lines),
            # Ordered, pending, invoiced / billed and PFI: value or qty, as the View type.
            "ordered": ordered, "pending": total["values"][1], "billed": total["values"][6],
            "pfi": total["values"][5],
            "pending_pct": round(100 * total["values"][1] / ordered) if ordered else 0,
            "oldest": oldest_open, "oldest_level": _age_level(oldest_open, cfg),
        },
        "chart": {
            "unit": "qty" if measure else "lakh",
            "rows": [{"name": r["short"], "y": float(r["values"][1]), "stage": r["tone"]} for r in rows if r["pending"]],
            "owner": [{"owner": k, "n": float(_shown(v, measure))}
                      for k, v in sorted(by_owner.items(), key=lambda kv: -kv[1]) if v],
        },
        "types": types,
    }


def _summary_filters(request, run, types):
    """The filter bar: one select per filter, in the order of the agreed layout,
    each with its accent colour from that layout."""
    lines = _summary_base(run)

    def values(field):
        return sorted(set(lines.exclude(**{f"{field}__isnull": True}).exclude(**{field: ""})
                          .values_list(field, flat=True)))

    def choices(field):
        return [("", "All")] + [(v, v) for v in values(field)]

    # LOB: every LOB the master gives, then Others — plus any value still on a
    # line of an older dashboard, so no line is left unreachable.
    lobs = lob.options()
    lob_choices = lobs[:-1] + [v for v in values("lob") if v not in lobs] + lobs[-1:]

    # kind: "seg" = a row of buttons (few choices), "select" = a dropdown,
    # "search" = a type-ahead box (long lists).
    spec = [
        ("measure", "View type", "#7c3aed", "seg", list(SUMMARY_MEASURES)),
        ("ageing", "Ageing", "#65c94a", "seg", [("", "All"), ("lt3m", "< 3M"), ("gt3m", "> 3M")]),
        ("lob", "LOB", "#94a3b8", "select", [("", "All")] + [(v, v) for v in lob_choices]),
        ("sub", "Sub / Non-Sub", "#eab308", "select", [("", "All"), ("Subsidiary", "Subsidiary"),
                                                       ("Non Subsidiary", "Non-Subsidiary")]),
        ("region", "Region", "#00b050", "select", choices("region")),
        ("country", "Country", "#00b0f0", "select", choices("country")),
        ("otype", "Order Type", "#f59e0b", "select", [("", "All")] + [(t, t) for t in sorted(set(types.values()))]),
        ("customer", "Customer", "#7aa7e0", "search", choices("sold_to_name")),
        ("view", "Group by", "#ec4899", "select", [(v, label) for v, label, _ in SUMMARY_VIEWS]),
        ("final", "Open / Closed", "#1f5596", "seg", [("", "All"), ("Open", "Open"), ("Closed", "Closed")]),
    ]
    return [{"name": name, "label": label, "color": color, "kind": kind, "options": options,
             "value": request.GET.get(name) or ""} for name, label, color, kind, options in spec]


def _summary_chips(request, filters):
    """Active filters as removable chips: [{label, value, url}]."""
    out = []
    for f in filters:
        if not f["value"]:
            continue
        q = request.GET.copy()
        q.pop(f["name"], None)
        q["tab"] = "dashboard"
        out.append({"label": f["label"], "value": dict(f["options"]).get(f["value"], f["value"]),
                    "color": f["color"], "url": f"?{q.urlencode()}"})
    return out


def _dashboard_context(request, run):
    summary = _summary(request, run)
    filters = _summary_filters(request, run, summary.pop("types"))
    summary.pop("lines")
    q = request.GET.copy()
    q["tab"] = "dashboard"
    # The drawer reads the same filters, plus the clicked row.
    drawer_q = request.GET.copy()
    drawer_q.pop("tab", None)
    return {
        "summary": summary,
        "chart": summary.pop("chart"),
        "summary_filters": filters,
        "summary_buttons": [f for f in filters if f["kind"] == "seg"],
        "summary_selects": [f for f in filters if f["kind"] != "seg"],
        "summary_chips": _summary_chips(request, filters),
        "summary_active": sum(1 for f in filters if f["value"]),
        "summary_value_headers": [h.rsplit(" ", 1)[0] for h in summary["headers"]],
        "excluded_countries": SUMMARY_EXCLUDED_COUNTRIES,
        "export_query": q.urlencode(),
        "drawer_url": reverse("e2c:run_summary_orders", args=[run.pk]),
        "drawer_query": drawer_q.urlencode(),
    }


def _summary_pick(request, lines):
    """The lines of the clicked summary row: ``row`` is a status row's steps
    ("5,9") in the status view, else the group's value."""
    row = request.GET.get("row")
    if row is None:
        return lines
    field = dict((v, f) for v, _, f in SUMMARY_VIEWS).get(request.GET.get("view") or "")
    if field is None:
        steps = {int(s) for s in row.split(",") if s.strip().isdigit()}
        return [o for o in lines if o.step in steps]
    return [o for o in lines if (getattr(o, field) or "—") == row]


def _orders_link(request, lines):
    """The Order lines tab with what it can filter on: the row's status (or
    group) plus the dashboard's LOB / sub / region / country / open-closed."""
    g = request.GET
    q = {"tab": "orders"}
    for param in ("lob", "sub", "region", "country", "final"):
        if g.get(param):
            q[param] = g[param]
    view = g.get("view") or ""
    statuses = {o.status for o in lines}
    if not view and len(statuses) == 1:
        q["status"] = statuses.pop()
    elif view in ("owner", "lob", "region", "country") and g.get("row"):
        q["team" if view == "owner" else view] = g["row"]
    return f"?{urlencode(q)}"


@e2c_required
def run_summary_orders(request, pk):
    """The side panel of the Dashboard tab: the orders behind one summary row
    (with the dashboard's filters), or — with ``order`` — that order's lines."""
    run = get_object_or_404(E2ERun, pk=pk)
    today = dt.date.today()
    cfg = E2EConfig.get()
    lines, _ = _summary_lines(request, run, today)
    lines = _summary_pick(request, lines)
    # A status row's panel is one status: its pill is in the header, not on
    # every order and line. Owner / LOB / … rows mix statuses, so they show it.
    one_status = not request.GET.get("view")
    order = request.GET.get("order")
    if order is not None:
        rows = [o for o in lines if o.order_number == order]
        for o in rows:
            o.short = SUMMARY_SHORT.get(o.step, o.status)
            o.tone = e2e.STAGE_OF_STEP.get(o.step, "other")
            o.latest, o.latest_date = _latest_event(o)
            o.split = _stock_split(o) if o.final_status == "Open" else []
            o.age_level = _age_level(o.status_age, cfg)
        return render(request, "export_e2c/_summary_lines.html", {
            "run": run, "lines": rows, "show_status": not one_status, "first": SUMMARY_PANEL_LINES,
            # Ages that are all the same (e.g. the current month's days) say nothing per line.
            "show_age": len({o.status_age for o in rows}) > 1,
        })

    measure = _measure(request)
    pending_f, ordered_f = ("pending_qty", "order_qty") if measure else ("pending_value", "order_value")
    groups = {}
    for o in lines:
        groups.setdefault(o.order_number, []).append(o)
    orders = []
    for number, ols in groups.items():
        first = ols[0]
        oldest = max((o.status_age for o in ols if o.status_age is not None), default=None)
        statuses = {}
        for s in sorted({o.step for o in ols}, key=_SUMMARY_STEP_ORDER.index):
            statuses.setdefault(SUMMARY_SHORT[s], e2e.STAGE_OF_STEP.get(s, "other"))
        q = request.GET.copy()
        q["order"] = number
        # What the panel's search box matches: the order, its customer and
        # country, and every material code and description on it.
        search = " ".join([number, first.sold_to_name or "", first.country or "", first.order_type,
                           *{f"{o.sap_code or ''} {o.description or ''}" for o in ols}]).casefold()
        orders.append({
            "number": number, "date": first.order_date, "customer": first.sold_to_name, "country": first.country,
            "type": first.order_type, "lines": len(ols),
            "pending": _shown(_sum(ols, pending_f), measure),
            "value": _shown(_sum(ols, ordered_f), measure),
            "oldest": oldest, "age_level": _age_level(oldest, cfg),
            "statuses": [{"short": short, "tone": tone} for short, tone in statuses.items()],
            "tone": e2e.STAGE_OF_STEP.get(first.step, "other"),
            "search": search,
            "url": f"{request.path}?{q.urlencode()}",
        })
    orders.sort(key=lambda r: (-(r["oldest"] if r["oldest"] is not None else -1), r["number"]))
    ages = {o["oldest"] for o in orders}
    ctx = {
        "orders": orders,
        "lines": len(lines),
        "pending": _shown(_sum(lines, pending_f), measure),
        "measure": measure,
        "unit": "qty" if measure else "lakh",
        "show_status": not one_status,
        "show_age": len(ages) > 1,
        "same_age": ages.pop() if len(ages) == 1 else None,
        "orders_link": reverse("e2c:run_dashboard", args=[run.pk]) + _orders_link(request, lines),
    }
    return render(request, "export_e2c/_summary_orders.html", ctx)


def _summary_export(request, run, stamp):
    """Two sheets: the summary as shown, then the order lines behind it."""
    summary = _summary(request, run)
    today = dt.date.today()
    is_status = not summary["view"]

    def line(r):
        return ([r["label"], r["orders"], *r["values"]] + ([r["owner"]] if is_status else [])
                + [r["oldest"], r["pct"]])

    headers = ([summary["view_label"].replace("-wise", ""), "Unique Count of Order", *summary["headers"]]
               + (["Owner"] if is_status else []) + ["Oldest (Days) Pending", "% of pending"])
    rows = [line(r) for r in summary["rows"]] + [line(summary["total"]), [], ["Filters applied"]]
    rows += [[f["label"], dict(f["options"]).get(f["value"], f["value"]) or "All"]
             for f in _summary_filters(request, run, summary["types"])]
    rows.append(["Quantities in units, as in the source files" if summary["measure"]
                 else "Values in lakh (÷ 1,00,000), as in the source files"])
    rows.append([f"Not counted: {', '.join(SUMMARY_EXCLUDED_COUNTRIES)}"])

    columns = ([(h, (lambda o, a=acc: a(o, today)) if callable(acc) else acc) for h, acc in E2E_COLUMNS]
               + [("Order Type", "order_type"), ("Status Ageing (days)", "status_age")])
    widths = [42, 14] + [14] * len(summary["headers"]) + ([16] if is_status else []) + [14, 12]
    return _xlsx(exports.write_sheets([("Summary", headers, rows, widths),
                                       exports.model_sheet("Order lines", columns, summary["lines"])]),
                 f"E2E_Dashboard_{stamp}")


# ── SESSION DASHBOARD ────────────────────────────────────────────────────────
TABS = ("dashboard", "pending", "orders", "shipments", "insights")
_ORDER_PARAMS = tuple(p for p, _ in ORDER_FILTER_LABELS)


@e2c_required
def run_dashboard(request, pk):
    run = get_object_or_404(_runs(), pk=pk)
    tab = request.GET.get("tab")
    if tab == "overview":                 # the tab's earlier name, in old links
        tab = "insights"
    if tab not in TABS:
        # A link with order filters (My pending items, a search) means the list.
        tab = "orders" if any(request.GET.get(p) for p in _ORDER_PARAMS) else "dashboard"
    my_teams = sorted(workflow.owner_labels_for(request.user))
    ctx = {
        "run": run,
        "history": _runs()[:30],
        "files": [(DATASETS[k], up) for k, up in run.uploads],
        "tab": tab,
        "can_delete": _can_delete(request.user, run),
        "my_teams": my_teams,
        "mine": request.GET.get("mine") == "1",
        "params": request.GET,
        "q": request.GET.get("q") or "",
        "page_query": _page_query(request),
        "nav_query": _page_query(request, "stage", "tab"),
        "is_admin": is_e2c_admin(request.user),
    }
    if tab == "dashboard":
        ctx.update(_dashboard_context(request, run))
    elif tab == "pending":
        ctx.update(_pending_context(run))
    elif tab == "insights":
        ctx.update(_overview_context(run))
    elif tab == "orders":
        ctx.update(_orders_context(request, run))
    else:
        ctx.update(_shipments_context(request, run))
    return render(request, "export_e2c/dashboard.html", ctx)


def _line_milestones(o):
    """The order line's journey, for the detail dialog."""
    stock = []
    if o.allocated_qty:
        stock.append(f"{o.allocated_qty.normalize():f} allocated")
    if o.wip_qty:
        stock.append(f"{o.wip_qty.normalize():f} in WIP")
    if o.tbm_qty:
        stock.append(f"{o.tbm_qty.normalize():f} to be manufactured")
    return [
        {"label": "Order", "done": True, "date": o.order_date, "text": f"{o.order_number} · {o.sap_code}"},
        {"label": "Stock", "done": bool(o.allocated_qty or o.wip_qty or o.tbm_qty), "date": None,
         "text": ", ".join(stock) + (f" · from {o.allocated_from}" if o.allocated_from else "")},
        {"label": "PFI", "done": bool(o.pfi_number), "date": o.pfi_date, "text": o.pfi_number or ""},
        {"label": "Invoice", "done": bool(o.invoice_no), "date": o.invoice_date, "text": o.invoice_no or ""},
        {"label": "Dispatched", "done": bool(o.wh_dispatch_date), "date": o.wh_dispatch_date,
         "text": f"{o.invoice_to_wh_dispatch_tat} d after invoice" if o.invoice_to_wh_dispatch_tat is not None else ""},
        {"label": "AWB", "done": bool(o.awb_number), "date": o.awb_date, "text": o.awb_number or ""},
        {"label": "Delivered", "done": o.step == 1, "date": o.delivered_date if o.step == 1 else None,
         "text": o.shipment_status or ""},
    ]


@e2c_required
def run_line(request, pk, line_pk):
    o = get_object_or_404(E2EOrder, pk=line_pk, run_id=pk)
    today = dt.date.today()
    o.age = _age(o, today)
    o.split = _stock_split(o)
    fields = [(label, acc(o, today) if callable(acc) else getattr(o, acc)) for label, acc in E2E_COLUMNS]
    return render(request, "export_e2c/_line_detail.html",
                  {"o": o, "milestones": _line_milestones(o), "fields": fields})


SHIPMENT_COLUMNS = [
    ("Invoice No", "invoice_no"), ("Invoice Date", "invoice_date"), ("Vertical", "vertical"),
    ("Country", "country"), ("Consignee", "consignee_name"), ("SO No", "so_number"),
    ("Invoice Qty", "invoice_qty"), ("Invoice Value", "invoice_value"), ("Currency", "currency_type"),
    ("Incoterms", "incoterms"), ("Forwarder", "forwarder"), ("Dispatch Date", "dispatch_date"),
    ("AWB No", "awb_no"), ("AWB Date", "awb_date"), ("Airline", "airline"), ("ETD", "etd"), ("ETA", "eta"),
    ("Revised ETD", "revised_etd"), ("Revised ETA", "revised_eta"), ("Actual Arrival", "actual_arrival"),
    ("Merigate Status", "status_label"), ("Remarks", "remark"),
    ("Where it is", lambda s: dict(e2e.SHIPMENT_STAGES).get(s.stage)),
    ("ETA passed", lambda s: "Yes" if s.overdue else ""),
    ("Days", "days"), ("Days measured", "days_label"),
    ("Order lines in this session", lambda s: s.link["lines"] if s.link else 0),
    ("Orders", lambda s: ", ".join(s.link["orders"]) if s.link else ""),
]


@e2c_required
def run_export(request, pk):
    run = get_object_or_404(_runs(), pk=pk)
    stamp = f"{timezone.localtime(run.created_at):%Y%m%d_%H%M}"
    if request.GET.get("tab") == "dashboard":
        return _summary_export(request, run, stamp)
    if request.GET.get("tab") == "shipments":
        rows = _shipments_filtered(request, _shipment_rows(run))
        if request.GET.get("stage"):
            rows = [s for s in rows if s.stage == request.GET["stage"]]
        return _xlsx(exports.model_workbook("Shipments", SHIPMENT_COLUMNS, rows), f"E2E_Shipments_{stamp}")
    qs = _e2e_filtered(request, run.lines.all()).order_by("step", "-order_number", "pk")
    today = dt.date.today()
    columns = [(h, (lambda o, a=acc: a(o, today)) if callable(acc) else acc) for h, acc in E2E_COLUMNS]
    return _xlsx(exports.model_workbook("E2E Orders", columns, qs.iterator(chunk_size=2000)),
                 f"E2E_Orders_{stamp}")


# ── EXPORT SHIPMENT (live) ───────────────────────────────────────────────────
LIVE_SEARCH = ("invoice_no", "so_no", "awb_no", "consignee_name", "remarks", "forwarder", "country")
#: Dropdown filters: (param, label, row attribute).
LIVE_SELECTS = (
    ("status", "Merigate status", "status_label"), ("vertical", "Vertical", "vertical"),
    ("country", "Country", "country"), ("forwarder", "Forwarder", "forwarder"), ("airline", "Airline", "airline"),
    ("incoterms", "Incoterms", "incoterms"), ("currency", "Currency", "currency"), ("mode", "Mode", "mode_label"),
)
LIVE_DATE_FIELDS = (("invoice_date", "Invoice date"), ("dispatch_date", "Dispatch date"),
                    ("awb_date", "AWB date"), ("eta_now", "ETA"), ("actual_arrival", "Arrival"))
LIVE_SORTS = (
    ("newest", "Newest invoice first"), ("oldest", "Oldest invoice first"), ("eta", "ETA, soonest first"),
    ("value", "Invoice value, highest first"), ("recent", "Recently added"),
)
LIVE_FILTER_LABELS = (("q", "Search"), ("stage", "Where it is"),
                      *((p, label) for p, label, _ in LIVE_SELECTS),
                      ("date_from", "From"), ("date_to", "To"), ("overdue", "ETA passed"), ("deleted", "Deleted rows"))
LIVE_PAGE_SIZE = 50


def _iso_date(value):
    try:
        return dt.date.fromisoformat(value or "")
    except ValueError:
        return None


def _live_filtered(request, rows):
    """The register under every filter but the stage (the stage chips count it)."""
    g = request.GET
    deleted = g.get("deleted")
    if deleted == "only":
        rows = [s for s in rows if s.deleted]
    elif deleted != "all":
        rows = [s for s in rows if not s.deleted]
    q = (g.get("q") or "").strip().casefold()
    if q:
        rows = [s for s in rows if q == str(s.eid) or any(q in (getattr(s, f) or "").casefold() for f in LIVE_SEARCH)]
    for param, _label, attr in LIVE_SELECTS:
        if g.get(param):
            rows = [s for s in rows if getattr(s, attr) == g[param]]
    field = g.get("on") if g.get("on") in dict(LIVE_DATE_FIELDS) else "invoice_date"
    start, end = _iso_date(g.get("date_from")), _iso_date(g.get("date_to"))
    if start:
        rows = [s for s in rows if getattr(s, field) and getattr(s, field) >= start]
    if end:
        rows = [s for s in rows if getattr(s, field) and getattr(s, field) <= end]
    if g.get("overdue") == "1":
        rows = [s for s in rows if s.overdue]
    return rows


def _live_rows(request, rows):
    """Filtered, stage applied, sorted: what the table and the Excel show."""
    rows = _live_filtered(request, rows)
    if request.GET.get("stage"):
        rows = [s for s in rows if s.stage == request.GET["stage"]]
    sort = request.GET.get("sort")
    if sort == "oldest":
        rows.sort(key=lambda s: (s.invoice_date or dt.date.max, s.eid or 0))
    elif sort == "eta":
        rows.sort(key=lambda s: (s.eta_now is None, s.eta_now or dt.date.max))
    elif sort == "value":
        rows.sort(key=lambda s: s.invoice_value or 0, reverse=True)
    elif sort == "recent":
        rows.sort(key=lambda s: s.eid or 0, reverse=True)
    else:
        rows.sort(key=lambda s: (s.invoice_date or dt.date.min, s.eid or 0), reverse=True)
    return rows


def _live_context(request, data):
    everything = [s for s in data["rows"] if not s.deleted]
    base = _live_filtered(request, data["rows"])
    rows = _live_rows(request, data["rows"])
    counts, values = {}, {}
    for s in base:
        counts[s.stage] = counts.get(s.stage, 0) + 1
    for s in rows:
        if s.invoice_value:
            values[s.currency or "—"] = values.get(s.currency or "—", 0) + s.invoice_value
    return {
        "page": Paginator(rows, LIVE_PAGE_SIZE).get_page(request.GET.get("page") or 1),
        "total": len(rows),
        "all_count": len(base),
        "stage": request.GET.get("stage") or "",
        "stages": [{"key": k, "label": label, "n": counts.get(k, 0)} for k, label in e2e.SHIPMENT_STAGES],
        "chips": _chips(request, "live", LIVE_FILTER_LABELS),
        "stats": {
            "transit": sum(1 for s in rows if s.stage == "transit"),
            "delivered": sum(1 for s in rows if s.stage == "delivered"),
            "overdue": sum(1 for s in rows if s.overdue),
            "countries": len({s.country for s in rows if s.country}),
            "values": sorted(values.items(), key=lambda kv: -kv[1])[:3],
        },
        "selects": [{"param": p, "label": label, "value": request.GET.get(p) or "",
                     "options": sorted({getattr(s, attr) for s in everything if getattr(s, attr)})}
                    for p, label, attr in LIVE_SELECTS],
        "date_fields": LIVE_DATE_FIELDS,
        "sorts": LIVE_SORTS,
        "more_set": any(request.GET.get(p) for p in ("forwarder", "airline", "incoterms", "currency", "mode",
                                                      "date_from", "date_to", "deleted")),
    }


def _live_session(request):
    """The session the tab bar leads back to: ?session=, else the newest."""
    pk = request.GET.get("session") or ""
    run = _runs().filter(pk=pk).first() if pk.isdigit() else None
    return run or _runs().first()


@e2c_required
def live_shipments(request):
    if request.GET.get("refresh") == "1":
        shipment_source.refresh(force=True)
        return redirect(f"{reverse('e2c:live_shipments')}?{_page_query(request, 'refresh')}")
    shipment_source.refresh()            # a no-op while the rows are current
    data = shipment_source.snapshot()
    ctx = {
        "run": _live_session(request),
        "params": request.GET,
        "q": request.GET.get("q") or "",
        "page_query": _page_query(request),
        "nav_query": _page_query(request, "stage"),
        "data": data,
        "fetch": shipment_source.status(),
    }
    if data:
        ctx.update(_live_context(request, data))
    return render(request, "export_e2c/live_shipments.html", ctx)


@e2c_required
def live_shipments_status(request):
    return JsonResponse(shipment_source.status())


def _live_milestones(s):
    """The shipment's journey, for the detail dialog."""
    return [
        {"label": "Invoice", "done": bool(s.invoice_no or s.invoice_date), "date": s.invoice_date,
         "text": s.invoice_no},
        {"label": "Dispatched", "done": bool(s.dispatch_date), "date": s.dispatch_date or s.exp_dispatch_date,
         "text": "" if s.dispatch_date or not s.exp_dispatch_date else "expected"},
        {"label": "AWB", "done": bool(s.awb_no), "date": s.awb_date,
         "text": " · ".join(x for x in (s.awb_no, s.airline) if x)},
        {"label": "Departure", "done": bool(s.revised_etd or s.etd), "date": s.revised_etd or s.etd,
         "text": "revised ETD" if s.revised_etd else ("ETD" if s.etd else "")},
        {"label": "Arrival", "done": s.stage == "delivered", "date": s.actual_arrival or s.eta_now,
         "text": "arrived" if s.actual_arrival else ("ETA" if s.eta_now else "")},
    ]


@e2c_required
def live_shipment_detail(request, eid):
    data = shipment_source.snapshot()
    s = next((r for r in (data or {}).get("rows", ()) if r.eid == eid), None)
    if s is None:
        raise Http404("This shipment is not in the register just read.")
    columns = shipment_source.EXPORT_COLUMNS + shipment_source.EXTRA_COLUMNS
    return render(request, "export_e2c/_live_detail.html",
                  {"s": s, "stage_label": _SHIPMENT_STAGE_LABEL[s.stage], "milestones": _live_milestones(s),
                   "fields": [(h, getattr(s, attr)) for h, _key, attr, _kind in columns]})


@e2c_required
def live_shipments_export(request):
    data = shipment_source.snapshot()
    if not data:
        messages.info(request, "The Export Shipment register is still being read — export once it has loaded.")
        return redirect("e2c:live_shipments")
    rows = _live_rows(request, data["rows"])
    headers = [h for h, *_ in shipment_source.EXPORT_COLUMNS]
    buf = exports.write_workbook("Export Shipment Master", headers,
                                 (shipment_source.export_row(s) for s in rows), [14] * len(headers))
    resp = HttpResponse(buf.getvalue(), content_type=exports.XLSX)
    # Named as Merigate names its own download, so it reads as the master file.
    resp["Content-Disposition"] = (f'attachment; filename="Export_Shipment_Master'
                                   f'{timezone.localtime():%d%m%Y_%H%M%S}.xlsx"')
    return resp


# ── FILES ────────────────────────────────────────────────────────────────────
@e2c_required
def upload_detail(request, pk):
    up = get_object_or_404(E2CUpload, pk=pk)
    ds = DATASETS.get(up.kind)
    if ds is None:
        raise Http404("Unknown file type.")
    field_by_header = {src: f for f, src in (up.column_map or {}).items()}
    column_map = [(ds.spec.by_field[field_by_header[h]].header, h) for h in up.headers or []
                  if h in field_by_header and field_by_header[h] in ds.spec.by_field]
    sample = ds.model.all_objects.filter(upload=up).order_by("pk")[:5]
    ctx = {
        "up": up,
        "ds": ds,
        "column_map": column_map,
        "issues": (up.row_issues or [])[:500],
        "samples": [json.dumps(exports.ordered_raw(r.raw, up.headers or []), indent=2,
                               ensure_ascii=False, default=str) for r in sample],
        "sessions": E2ERun.objects.filter(Q(orders_upload=up) | Q(allocation_upload=up) | Q(billing_upload=up)
                                          | Q(shipment_upload=up))[:10],
    }
    return render(request, "export_e2c/upload_detail.html", ctx)


@e2c_required
def upload_issues_export(request, pk):
    up = get_object_or_404(E2CUpload, pk=pk)
    columns = [("Excel row", "row"), ("Column", "column"), ("Value", "value"), ("Problem", "problem")]
    rows = [{**i, "value": "" if i.get("value") is None else str(i["value"])} for i in (up.row_issues or [])]
    return _xlsx(exports.model_workbook("Row issues", columns, rows), f"row_issues_{up.pk}")


@e2c_required
def upload_file(request, pk):
    up = get_object_or_404(E2CUpload, pk=pk)
    try:
        return FileResponse(up.file.open("rb"), as_attachment=True, filename=up.original_name)
    except (FileNotFoundError, ValueError):
        raise Http404("The original file is no longer available.")


# ── BASELINE CHECK ───────────────────────────────────────────────────────────
def _session_from(request, source):
    pk = source.get("session") or ""
    run = _runs().filter(pk=pk).first() if str(pk).isdigit() else None
    return run or _runs().first()


@e2c_required
def baseline_list(request):
    run = _session_from(request, request.GET)
    ctx = {"checks": BaselineCheck.objects.select_related("run")[:20], "run": run, "history": _runs()[:30]}
    return render(request, "export_e2c/baseline_list.html", ctx)


@e2c_required
@require_POST
def baseline_run(request):
    run = _session_from(request, request.POST)
    back = redirect(f"{reverse('e2c:baseline_list')}?session={run.pk}" if run else reverse("e2c:baseline_list"))
    f = request.FILES.get("file")
    if not f or not f.name.lower().endswith(runs.ALLOWED_EXT):
        messages.error(request, "Please choose the manual tracker as an Excel file (.xlsx, .xlsm or .xls).")
        return back
    if run is None:
        messages.error(request, "There is no dashboard to compare with — generate one first.")
        return back
    check = BaselineCheck.objects.create(file=f, original_name=f.name, run=run)
    try:
        baseline.run(check, run)
    except Exception as exc:  # noqa: BLE001 — a bad file must never 500 the page
        check.message = f"Could not compare the file: {exc}"
        check.save(update_fields=["message", "updated_at"])
    return redirect("e2c:baseline_detail", pk=check.pk)


BASELINE_KINDS = [("different", "Differences"), ("missing_in_system", "Only in tracker"),
                  ("missing_in_file", "Only in report")]


@e2c_required
def baseline_detail(request, pk):
    check = get_object_or_404(BaselineCheck.objects.select_related("run"), pk=pk)
    kind = request.GET.get("kind") or "different"
    q = (request.GET.get("q") or "").strip().casefold()
    results = [r for r in check.results or [] if r.get("kind") == kind]
    if q:
        results = [r for r in results
                   if q in str(r.get("order_number", "")).casefold() or q in str(r.get("sap_code", "")).casefold()
                   or any(q in d.casefold() for d in r.get("differences", []))]
    page = Paginator(results, 200).get_page(request.GET.get("page") or 1)
    ctx = {
        "check": check,
        "kind": kind,
        "kinds": [(k, label, {"different": check.mismatched, "missing_in_system": check.missing_in_system,
                              "missing_in_file": check.missing_in_file}[k]) for k, label in BASELINE_KINDS],
        "page": page,
        "q": request.GET.get("q") or "",
        "page_query": _page_query(request),
    }
    return render(request, "export_e2c/baseline_detail.html", ctx)


@e2c_required
def baseline_export(request, pk):
    check = get_object_or_404(BaselineCheck, pk=pk)
    labels = dict(BASELINE_KINDS)

    def support(field):
        return lambda r: (r.get("support") or {}).get(field)

    columns = [("Result", lambda r: labels.get(r.get("kind"), r.get("kind"))),
               ("Order Number", lambda r: r.get("order_number")), ("SAP Code", lambda r: r.get("sap_code")),
               ("Differences", lambda r: " | ".join(r.get("differences", []))),
               ("Tracker Status", lambda r: r.get("tracker_status")),
               ("System Status", lambda r: r.get("system_status")), ("System Owner", lambda r: r.get("system_owner")),
               ("Step", support("step")), ("Reason", support("reason")), ("Sub / Non Sub", support("sub_or_non_sub")),
               ("Allocated Qty", support("allocated_qty")), ("WIP Qty", support("wip_qty")),
               ("TBM Qty", support("tbm_qty")), ("Pending Qty", support("pending_qty")),
               ("PFI Number", support("pfi_number")), ("Invoice No", support("invoice_no")),
               ("WH Dispatch", support("wh_dispatch_date")), ("AWB Number", support("awb_number")),
               ("Shipment Status", support("shipment_status")), ("Delivered Date", support("delivered_date")),
               ("Allocated From", support("allocated_from")),
               ("Tracker rows", lambda r: ", ".join(str(x) for x in r.get("rows", [])))]
    return _xlsx(exports.model_workbook("Baseline check", columns, check.results or []), f"baseline_{check.pk}")


# ── SETTINGS ─────────────────────────────────────────────────────────────────
def _masters():
    return [{"ds": DATASETS[k], "rows": DATASETS[k].model.objects.count(),
             "last": E2CUpload.objects.filter(kind=k).order_by("-created_at", "-pk").first()} for k in MASTER_KINDS]


@e2c_admin_required
def settings_page(request):
    rules_qs = E2EStatusRule.objects.order_by("step")
    teams_qs = OwnerTeam.objects.order_by("name")
    cfg = E2EConfig.get()
    if request.method == "POST":
        rules = StatusRuleFormSet(request.POST, queryset=rules_qs, prefix="rule")
        teams = OwnerTeamFormSet(request.POST, queryset=teams_qs, prefix="team")
        config = ConfigForm(request.POST, instance=cfg, prefix="cfg")
        if rules.is_valid() and teams.is_valid() and config.is_valid():
            me = request.user.username
            types_changed = bool({"pfi_billing_types", "invoice_billing_types"} & set(config.changed_data))
            with transaction.atomic():
                rules.save()
                for team in teams.save(commit=False):
                    team.save()
                for team in teams.deleted_objects:
                    team.soft_delete(me)
                teams.save_m2m()
                saved = config.save(commit=False)
                saved.updated_by = me
                saved.save()
                changed = workflow.apply_rule_texts(me)
            msg = "Settings saved." + (f" {changed} stored line(s) now show the new texts." if changed else "")
            if types_changed:
                msg += " Billing types apply to dashboards generated from now on."
            messages.success(request, msg)
            return redirect("e2c:settings")
        messages.error(request, "Some fields need attention — see the highlighted rows.")
    else:
        rules = StatusRuleFormSet(queryset=rules_qs, prefix="rule")
        teams = OwnerTeamFormSet(queryset=teams_qs, prefix="team")
        config = ConfigForm(instance=cfg, prefix="cfg")
    owners_in_rules = sorted(set(rules_qs.values_list("owner", flat=True)))
    team_names = set(teams_qs.values_list("name", flat=True))
    ctx = {
        "rules": rules, "teams": teams, "config": config, "masters": _masters(),
        "unmapped_owners": [o for o in owners_in_rules if o not in team_names and o != "NA"],
        "teams_linked": teams_qs.filter(groups__isnull=False).distinct().count(),
        "teams_total": teams_qs.count(),
        "teams_open": bool(teams.total_error_count()) if request.method == "POST" else False,
    }
    return render(request, "export_e2c/settings.html", ctx)


def _master(kind):
    if kind not in MASTER_KINDS:
        raise Http404("Unknown reference list.")
    return DATASETS[kind]


@e2c_admin_required
@require_POST
def master_upload(request, kind):
    ds = _master(kind)
    back = redirect(f"{reverse('e2c:settings')}#lists")
    f = request.FILES.get("file")
    if not f or not f.name.lower().endswith(runs.ALLOWED_EXT):
        messages.error(request, f"Please choose the {ds.title} as an Excel file (.xlsx, .xlsm or .xls).")
        return back
    up = E2CUpload.objects.create(kind=kind, file=f, original_name=f.name)
    try:
        process_upload(up, ds, request.user.username)
    except Exception as exc:  # noqa: BLE001 — a bad file must never 500 the page
        up.status, up.message = E2CUpload.Status.FAILED, f"Processing error: {exc}"
        up.save(update_fields=["status", "message", "updated_at"])
    if up.status == E2CUpload.Status.COMPLETED and kind == K.LOB_MASTER:
        changed = lob.refresh()
        messages.success(request, f"{ds.title}: {up.message.splitlines()[0]} LOB updated on {changed} line(s) "
                                  "of the saved dashboards.")
    elif up.status == E2CUpload.Status.COMPLETED:
        messages.success(request, f"{ds.title}: {up.message.splitlines()[0]} Dashboards generated from now on "
                                  "use the updated list.")
    else:
        messages.error(request, f"{ds.title}: {up.message or 'upload failed.'}")
    return back


@e2c_admin_required
def master_export(request, kind):
    ds = _master(kind)
    qs = ds.model.objects.order_by(*ds.key, "pk")
    return _xlsx(exports.dataset_workbook(ds, qs), kind)
