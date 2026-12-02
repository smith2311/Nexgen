import logging
import re
from calendar import month_name
from decimal import Decimal
from functools import wraps

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.db.models.fields.json import KeyTextTransform
from django.db.models.lookups import IContains
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_POST

from main.utils import is_platform_admin
from vendorlink.utils import continent_choices, continent_name, continent_of

from .access import PAYMENT_TRACKER_ADMIN, PAYMENT_TRACKER_USER
from .export import build_upload_template, build_workbook
from .forms import CountryCurrencyForm, VendorForm
from .models import CountryCurrency, PaymentRecord, PaymentUpload, Vendor
from .services import process_payment_upload

logger = logging.getLogger(__name__)

VIEW_GROUPS = {PAYMENT_TRACKER_ADMIN, PAYMENT_TRACKER_USER}
UPLOAD_GROUPS = {PAYMENT_TRACKER_ADMIN}
#: Editing master data is the same responsibility as loading a workbook.
MASTER_GROUPS = UPLOAD_GROUPS
ALLOWED_EXTENSIONS = {".xlsx", ".xlsm", ".csv"}
HOME_ROUTE_NAME = "payment_tracker:home"
PAGE_SIZE = 250


def _month_order(value):
    match = re.fullmatch(r"(20\d{2})-(\d{2})", value)
    if match:
        return int(match.group(1)), int(match.group(2))
    try:
        month = next(index for index, name in enumerate(month_name) if index and name.casefold() == value.casefold())
    except StopIteration:
        month = next(
            (index for index, name in enumerate(
                ("", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
            ) if index and name.casefold() == value.casefold()),
            13,
        )
    return 1900, month


def _month_label(value):
    match = re.fullmatch(r"(20\d{2})-(\d{2})", value)
    if match:
        return f"{month_name[int(match.group(2))]} {match.group(1)}"
    year, month = _month_order(value)
    return month_name[month] if year == 1900 and 1 <= month <= 12 else value


def _has_groups(user, groups):
    return user.is_superuser or user.groups.filter(name__in=groups).exists()


def is_payment_tracker_admin(user):
    """Superuser, or holds the ``Payment Tracker Admin`` group — the write-everything role."""
    return bool(user and user.is_authenticated and (
        user.is_superuser or user.groups.filter(name=PAYMENT_TRACKER_ADMIN).exists()))


def payment_access_required(view):
    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not _has_groups(request.user, VIEW_GROUPS):
            raise PermissionDenied("You don't have access to the Payment Tracker.")
        return view(request, *args, **kwargs)

    return wrapped


def payment_tracker_admin_required(view):
    """Only a Payment Tracker Admin (or a Django superuser) may manage module users."""
    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not is_payment_tracker_admin(request.user):
            raise PermissionDenied(
                "You don't have permission to manage Payment Tracker users.")
        return view(request, *args, **kwargs)

    return wrapped


def _selected_upload(request):
    requested = request.GET.get("upload")
    uploads = PaymentUpload.objects.filter(status=PaymentUpload.Status.COMPLETED)
    if requested and requested.isdigit():
        return uploads.filter(pk=requested).first() or uploads.first()
    return uploads.first()


def _month_short(value):
    """``2026-04`` -> ``Apr 2026``; a bare month name stays a bare month name."""
    match = re.fullmatch(r"(\d{4})-(\d{2})", value or "")
    if match:
        return f"{month_name[int(match.group(2))][:3]} {match.group(1)}"
    return _month_label(value) if value else "Undated"


def _month_key(value, as_of):
    """Normalize a year-month or legacy bare month to YYYY-MM."""
    match = re.fullmatch(r"(\d{4})-(\d{2})", value or "")
    if match:
        return value
    _, month = _month_order(value or "")
    if not 1 <= month <= 12:
        return ""
    return f"{as_of.year}-{month:02d}"


def _financial_quarter(month_key):
    year, month = (int(part) for part in month_key.split("-"))
    fy_start = year if month >= 4 else year - 1
    quarter = ((month - 4) % 12) // 3 + 1
    return fy_start, quarter


def _quarter_label(fy_start, quarter):
    return f"Q{quarter} FY {fy_start}-{str(fy_start + 1)[-2:]}"


def _period_axis(bills, period_from="", period_to="", as_of=None, include_current=True):
    """Current financial quarter by month; every other quarter as one period."""
    as_of = as_of or timezone.localdate()
    current_start, current_quarter = _financial_quarter(as_of.strftime("%Y-%m"))
    period_from = _month_key(period_from, as_of) if period_from else ""
    period_to = _month_key(period_to, as_of) if period_to else ""
    grouped = {}
    for bill in bills:
        month_key = _month_key(bill["bill_month"], as_of)
        if not month_key:
            continue
        quarter = _financial_quarter(month_key)
        grouped.setdefault(quarter, set()).add(month_key)

    axis = []
    if include_current:
        first_month = (current_quarter - 1) * 3 + 4
        for offset in range(3):
            month = first_month + offset
            year = current_start + (month - 1) // 12
            month_number = (month - 1) % 12 + 1
            key = f"{year}-{month_number:02d}"
            if (not period_from or key >= period_from) and (not period_to or key <= period_to):
                axis.append({"key": key, "label": _month_short(key), "months": {key}, "kind": "month"})

    historical = []
    for (fy_start, quarter), months in grouped.items():
        if fy_start == current_start and quarter == current_quarter:
            continue
        months = {
            month for month in months
            if (not period_from or month >= period_from) and (not period_to or month <= period_to)
        }
        if not months:
            continue
        historical.append({
            "key": f"q:{fy_start}:{quarter}",
            "label": _quarter_label(fy_start, quarter),
            "months": months,
            "kind": "quarter",
            "sort": fy_start * 12 + (quarter - 1) * 3,
        })
    axis.extend(sorted(historical, key=lambda period: period["sort"], reverse=True))
    return axis


def _period_key(bill, as_of):
    month_key = _month_key(bill["bill_month"], as_of)
    if not month_key:
        return None
    fy_start, quarter = _financial_quarter(month_key)
    current_start, current_quarter = _financial_quarter(as_of.strftime("%Y-%m"))
    if fy_start == current_start and quarter == current_quarter:
        return month_key
    return f"q:{fy_start}:{quarter}"


def _period_values(bills, periods, as_of=None):
    """Aggregate payment and pending values on the reporting period axis."""
    as_of = as_of or timezone.localdate()
    by_period = {period["key"]: [] for period in periods}
    for bill in bills:
        key = _period_key(bill, as_of)
        if key in by_period:
            by_period[key].append(bill)

    rows = []
    for period in periods:
        in_period = by_period[period["key"]]
        paid_bills = sum(
            bill["payment_status"] == PaymentRecord.PaymentStatus.PAID for bill in in_period
        )
        total, paid, pending = _Money(), _Money(), _Money()
        for bill in in_period:
            total.add(bill["amount"])
            paid.add(bill["paid_amount"])
            pending.add(bill["pending_amount"])
        rows.append({
            "label": period["label"],
            "total": total,
            "paid": paid,
            "pending": pending,
            "paid_bills": paid_bills,
            "pending_bills": len(in_period) - paid_bills,
            "percent": round(paid_bills * 100 / len(in_period), 1) if in_period else 0,
        })
    return rows


# ── Calendar-month axis retained for the pending-by-service matrix ─────────────
#: This breakdown uses a fixed Jan→Dec axis; country and payment-value reports
#: use the financial-quarter axis above.
CALENDAR_MONTH_KEYS = list(range(1, 13))
CALENDAR_MONTH_LABELS = [month_name[m][:3] for m in CALENDAR_MONTH_KEYS]

#: Financial-year quarters (April–March) as the calendar months they cover.
#: The quarter is a *filter* over that Jan→Dec axis, not an axis of its own:
#: picking Q3 narrows every section to October, November and December.
QUARTER_MONTHS = {
    "Q1": (4, 5, 6),
    "Q2": (7, 8, 9),
    "Q3": (10, 11, 12),
    "Q4": (1, 2, 3),
}
QUARTER_OPTIONS = [
    {"key": "Q1", "label": "Q1 — Apr, May, Jun"},
    {"key": "Q2", "label": "Q2 — Jul, Aug, Sep"},
    {"key": "Q3", "label": "Q3 — Oct, Nov, Dec"},
    {"key": "Q4", "label": "Q4 — Jan, Feb, Mar"},
]


def _continent_lookup():
    """``country name (casefolded) -> continent code``, the master winning.

    The geonames helper recognises most spellings but not all — "Netherlands"
    is one it misses — so an explicit continent on the country master takes
    precedence, and geonames fills in everything nobody has configured.
    """
    return {
        " ".join(name.split()).casefold(): code
        for name, code in CountryCurrency.objects.exclude(continent="")
        .values_list("country_name", "continent")
    }


def continent_of_country(name, master=None):
    """The continent code for one country name, or "" if nothing knows it."""
    master = _continent_lookup() if master is None else master
    tidy = " ".join((name or "").split())
    return master.get(tidy.casefold()) or continent_of(tidy)


def _countries_in_continent(code, upload=None):
    """Every country name in ``code``, across the master and the bills."""
    master = _continent_lookup()
    names = set(CountryCurrency.objects.values_list("country_name", flat=True))
    billed = PaymentRecord.objects.filter(upload=upload) if upload else PaymentRecord.objects
    names |= set(billed.exclude(country="").values_list("country", flat=True).distinct())
    return {name for name in names if name and continent_of_country(name, master) == code.upper()}


def _quarter_filter(quarter):
    """A ``Q`` matching bills whose month falls in ``quarter``, else ``None``.

    ``bill_month`` is ``YYYY-MM``, so the month is its last two characters.
    Rows imported before year-months were stored keep a bare month name, so
    those spellings are matched too rather than silently dropped.
    """
    months = QUARTER_MONTHS.get((quarter or "").upper())
    if not months:
        return None
    matches = Q()
    for month in months:
        matches |= Q(bill_month__endswith=f"-{month:02d}")
        matches |= Q(bill_month__iexact=month_name[month])
        matches |= Q(bill_month__iexact=month_name[month][:3])
    return matches


def _calendar_month(bill_month):
    """Month-of-year (1..12) for a ``bill_month`` like ``'2026-06'`` or ``'Jun'``; else None."""
    if not bill_month:
        return None
    match = re.fullmatch(r"(20\d{2})-(\d{2})", bill_month)
    if match:
        return int(match.group(2))
    name = bill_month.strip().casefold()[:3]
    return next((m for m in CALENDAR_MONTH_KEYS if month_name[m][:3].casefold() == name), None)


def _month_of(bill):
    return _calendar_month(bill["bill_month"])


class _Money:
    """A running INR total that remembers how many bills it could not include.

    A bill whose amount is unknown — no rate for its currency on its date — is
    counted, never silently added as zero. The dashboard shows the total of the
    known amounts *and* says how many were left out, so a short figure cannot
    pass for a complete one.
    """

    __slots__ = ("total", "unknown")

    def __init__(self):
        self.total = Decimal("0")
        self.unknown = 0

    def add(self, amount):
        if amount is None:
            self.unknown += 1
        else:
            self.total += amount
        return self


def _rows_in_scope(selected_upload, period_from, period_to, country, quarter="", continent=""):
    rows = PaymentRecord.objects.filter(upload=selected_upload) if selected_upload else PaymentRecord.objects.none()
    if continent:
        rows = rows.filter(country__in=_countries_in_continent(continent, selected_upload))
    if country:
        rows = rows.filter(country__iexact=country)
    quarter_months = _quarter_filter(quarter)
    if quarter_months is not None:
        rows = rows.filter(quarter_months)
    if period_from:
        rows = rows.filter(bill_month__gte=period_from)
    if period_to:
        rows = rows.filter(bill_month__lte=period_to)
    return rows


def _pivot(bills, key, month_keys, month_of, period_of=None):
    """Every entity with pending bills counted on a supplied reporting axis.

    Every entity in the dataset gets a row even when it has no pending bills,
    and every axis column is present so an empty cell reads as 0.
    """
    groups = {}
    # Seed one group per entity so zero-pending countries/services still appear.
    for bill in bills:
        name = bill[key] or "Not specified"
        groups.setdefault(name, {"name": name, "by_month": {}, "count": 0, "amount": _Money()})
    for bill in bills:
        if bill["payment_status"] != PaymentRecord.PaymentStatus.PENDING:
            continue
        name = bill[key] or "Not specified"
        group = groups[name]
        month_key = period_of(bill) if period_of else month_of(bill)
        if month_key is not None:
            group["by_month"][month_key] = group["by_month"].get(month_key, 0) + 1
        group["count"] += 1
        group["amount"].add(bill["pending_amount"])
    rows = sorted(groups.values(), key=lambda group: (-group["count"], group["name"].casefold()))
    for group in rows:
        group["counts"] = [group["by_month"].get(month, 0) for month in month_keys]
    totals = {
        "counts": [sum(group["by_month"].get(month, 0) for group in rows) for month in month_keys],
        "count": sum(group["count"] for group in rows),
        "amount": _Money(),
    }
    for group in rows:
        totals["amount"].total += group["amount"].total
        totals["amount"].unknown += group["amount"].unknown
    return rows, totals


def _rates_used(bills):
    """Per currency: which countries, how many bills, and the range of rates used.

    Stands in for the workbook's "FX assumptions" panel — except that there is
    no single assumed rate here: each bill used the rate on its own invoice
    date, so what is worth showing is the spread.
    """
    by_currency = {}
    for bill in bills:
        currency = bill["currency"] or "—"
        entry = by_currency.setdefault(currency, {
            "currency": currency, "countries": set(), "bills": 0, "rates": [], "missing": 0,
        })
        entry["countries"].add(bill["country"] or "Not specified")
        entry["bills"] += 1
        if bill["fx_rate_to_inr"] is None:
            entry["missing"] += 1
        else:
            entry["rates"].append(bill["fx_rate_to_inr"])
    rows = []
    for entry in sorted(by_currency.values(), key=lambda e: (-e["bills"], e["currency"])):
        rates = entry["rates"]
        rows.append({
            "currency": entry["currency"],
            "countries": ", ".join(sorted(entry["countries"], key=str.casefold)),
            "bills": entry["bills"],
            "low": min(rates) if rates else None,
            "high": max(rates) if rates else None,
            "missing": entry["missing"],
        })
    return rows


def _filtered_table(rows, headers, status, query, service="", country=""):
    if status in {PaymentRecord.PaymentStatus.PAID, PaymentRecord.PaymentStatus.PENDING}:
        rows = rows.filter(payment_status=status)
    if service:
        rows = rows.filter(service_provider__iexact=service)
    if country:
        rows = rows.filter(country__iexact=country)
    if query:
        # Each cell's text, not the JSON as a whole — searching the whole
        # document would also match the column names, so "Country" would
        # match every bill.
        search = Q(country__icontains=query) | Q(service_provider__icontains=query)
        for header in headers:
            search |= Q(IContains(KeyTextTransform(header, "raw_data"), query))
        rows = rows.filter(search)
    return rows.order_by("row_number")


_BILL_FIELDS = (
    "country", "service_provider", "bill_month", "payment_status", "currency",
    "fx_rate_to_inr", "amount", "paid_amount", "pending_amount",
)


def _parse_filters(request):
    """Every filter the dashboard understands, read from the query string.

    ``from``/``to``/``country``/``continent``/``quarter`` scope the whole page; ``status``/``service``/
    ``q`` refine only the bill-level table (and the bill sheet of
    an export).
    """
    get = request.GET.get
    return {
        "from": (get("from") or "").strip(),
        "to": (get("to") or "").strip(),
        "country": (get("country") or "").strip(),
        "continent": (get("continent") or "").strip().upper(),
        "quarter": (get("quarter") or "").strip().upper(),
        "status": (get("status") or "").upper(),
        "service": (get("service") or "").strip(),
        "q": (get("q") or "").strip(),
    }


def _summary(bills):
    paid_bills = sum(1 for bill in bills if bill["payment_status"] == PaymentRecord.PaymentStatus.PAID)
    summary = {
        "total_bills": len(bills),
        "paid_bills": paid_bills,
        "pending_bills": len(bills) - paid_bills,
        "total": _Money(),
        "paid": _Money(),
        "pending": _Money(),
        "percent": round(paid_bills * 100 / len(bills), 2) if bills else 0,
    }
    for bill in bills:
        summary["total"].add(bill["amount"])
        summary["paid"].add(bill["paid_amount"])
        summary["pending"].add(bill["pending_amount"])
    return summary


def _distinct_values(upload, field):
    values = upload.records.values_list(field, flat=True).distinct() if upload else []
    return sorted({value for value in values if value}, key=str.casefold)


@payment_access_required
def home(request):
    selected_upload = _selected_upload(request)
    filters = _parse_filters(request)

    scope = _rows_in_scope(
        selected_upload, filters["from"], filters["to"], filters["country"],
        filters["quarter"], filters["continent"],
    )
    bills = list(scope.values(*_BILL_FIELDS))
    summary = _summary(bills)

    current_date = timezone.localdate()
    all_period_bills = [
        {"bill_month": month}
        for month in (
            selected_upload.records.values_list("bill_month", flat=True).distinct()
            if selected_upload else []
        )
        if month
    ]
    periods = _period_axis(
        all_period_bills,
        filters["from"],
        filters["to"],
        as_of=current_date,
        include_current=bool(selected_upload),
    )
    # Calendar months, like the by-service matrix beside it. The quarter filter
    # above decides which of those months carry anything.
    by_country, country_totals = _pivot(bills, "country", CALENDAR_MONTH_KEYS, _month_of)
    by_service, service_totals = _pivot(bills, "service_provider", CALENDAR_MONTH_KEYS, _month_of)
    all_months = sorted(
        {
            month
            for month in (
                selected_upload.records.values_list("bill_month", flat=True).distinct()
                if selected_upload else []
            )
            if month
        },
        key=_month_order,
    )
    headers = [header for header in (selected_upload.headers if selected_upload else []) if header]
    table = _filtered_table(
        scope, headers, filters["status"], filters["q"], filters["service"], filters["country"]
    )
    page = Paginator(table, PAGE_SIZE).get_page(request.GET.get("page"))

    context = {
        "uploads": PaymentUpload.objects.filter(status=PaymentUpload.Status.COMPLETED)[:20],
        "selected_upload": selected_upload,
        "summary": summary,
        "month_labels": CALENDAR_MONTH_LABELS,
        "by_country": by_country,
        "country_totals": country_totals,
        "by_service": by_service,
        "service_totals": service_totals,
        "monthly": _period_values(bills, periods, current_date),
        "periods": periods,
        "quarter_options": QUARTER_OPTIONS,
        "continent_options": [
            {"key": code, "label": label} for code, label in continent_choices("")[1:]
        ],
        "rates_used": _rates_used(bills),
        "period_options": [{"key": m, "label": _month_short(m)} for m in all_months],
        "country_options": sorted(
            set(_distinct_values(selected_upload, "country"))
            | set(CountryCurrency.objects.filter(is_active=True).values_list("country_name", flat=True)),
            key=str.casefold,
        ),
        "service_options": _distinct_values(selected_upload, "service_provider"),
        "filters": filters,
        "has_table_filters": any(filters[key] for key in ("status", "service", "q")),
        "has_scope_filters": any(
            filters[key] for key in ("from", "to", "country", "continent", "quarter")),
        "headers": headers,
        "computed_headers": {"Currency", "FX Rate to INR", "Amount (INR)"},
        "page": page,
        "querystring": _without_page(request.GET),
        "kpi_links": _kpi_links(request.GET),
        "can_upload": _has_groups(request.user, UPLOAD_GROUPS),
        "can_manage_masters": _has_groups(request.user, MASTER_GROUPS),
        "is_payment_tracker_admin": is_payment_tracker_admin(request.user),
    }
    return render(request, "payment_tracker/dashboard.html", context)


def _without_page(params):
    """The current filters as a query string, for the pager links to keep."""
    kept = params.copy()
    kept.pop("page", None)
    kept.pop("currency", None)
    return kept.urlencode()


def _kpi_links(params):
    links = {}
    for key, status in (("total", ""), ("paid", "PAID"), ("pending", "PENDING")):
        query = params.copy()
        query.pop("page", None)
        query.pop("currency", None)
        if status:
            query["status"] = status
        else:
            query.pop("status", None)
        links[key] = query.urlencode()
    return links


@payment_access_required
@require_POST
def upload(request):
    if not _has_groups(request.user, UPLOAD_GROUPS):
        raise PermissionDenied("Uploading requires the Payment Tracker Admin role.")

    file_obj = request.FILES.get("payment_file")
    if not file_obj:
        messages.error(request, "Choose an Excel or CSV file to upload.")
        return redirect(HOME_ROUTE_NAME)

    extension = file_obj.name.rsplit(".", 1)[-1].lower() if "." in file_obj.name else ""
    if f".{extension}" not in ALLOWED_EXTENSIONS:
        messages.error(request, "Unsupported file type. Upload an .xlsx, .xlsm, or .csv file.")
        return redirect(HOME_ROUTE_NAME)

    upload_obj = PaymentUpload.objects.create(
        original_name=file_obj.name[:255],
        uploaded_by=request.user.get_username(),
        status=PaymentUpload.Status.FAILED,
    )
    try:
        process_payment_upload(upload_obj, file_obj)
    except (ValueError, OSError) as exc:
        logger.warning("Payment tracker upload %s was rejected: %s", upload_obj.pk, exc)
        upload_obj.message = str(exc)
        upload_obj.save(update_fields=["message"])
    except Exception:
        logger.exception("Unexpected error processing payment tracker upload %s", upload_obj.pk)
        upload_obj.message = "The file could not be processed due to an unexpected error."
        upload_obj.save(update_fields=["message"])

    if upload_obj.status == PaymentUpload.Status.COMPLETED:
        messages.success(request, f"{upload_obj.original_name}: {upload_obj.total_rows} bill rows loaded.")
        if upload_obj.message:
            messages.warning(request, upload_obj.message)
    else:
        messages.error(request, upload_obj.message or "The file could not be processed.")
    return redirect(HOME_ROUTE_NAME)


_EXCEL_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
#: Appended to every exported bill sheet, beside the file's own columns.
_EXPORT_EXTRA_COLUMNS = ("Paid (INR)", "Pending (INR)")


@payment_access_required
def upload_template(request):
    if not _has_groups(request.user, UPLOAD_GROUPS):
        raise PermissionDenied("Downloading the upload template requires the Payment Tracker Admin role.")

    response = HttpResponse(build_upload_template(), content_type=_EXCEL_CONTENT_TYPE)
    response["Content-Disposition"] = 'attachment; filename="payment_tracker_upload_template.xlsx"'
    return response


def _money(money):
    """A ``_Money`` as a plain ``(total, unconverted-count)`` pair for the export."""
    return {"total": money.total, "unconverted": money.unknown}


def _breakdown_export(groups):
    """A pivot's rows as plain dicts (per-month counts + total + INR) for the export."""
    return [
        {"name": g["name"], "counts": g["counts"], "count": g["count"], "amount": g["amount"].total}
        for g in groups
    ]


def _breakdown_totals(totals):
    return {"counts": totals["counts"], "count": totals["count"], "amount": totals["amount"].total}


def _bill_rows(records, headers):
    """Each record as a flat list in ``headers`` order, plus the paid/pending INR."""
    rows = []
    for record in records:
        row = [record.raw_data.get(header, "") for header in headers]
        row.append(record.paid_amount)
        row.append(record.pending_amount)
        rows.append(row)
    return rows


@payment_access_required
def export(request):
    """Download the current view — summaries and the filtered bill table — as .xlsx."""
    selected_upload = _selected_upload(request)
    if selected_upload is None:
        messages.error(request, "Upload a payment workbook before exporting.")
        return redirect(HOME_ROUTE_NAME)

    filters = _parse_filters(request)
    scope = _rows_in_scope(
        selected_upload, filters["from"], filters["to"], filters["country"],
        filters["quarter"], filters["continent"],
    )
    filters["continent_label"] = continent_name(filters["continent"])
    bills = list(scope.values(*_BILL_FIELDS))
    summary = _summary(bills)
    current_date = timezone.localdate()
    all_period_bills = [
        {"bill_month": month}
        for month in selected_upload.records.values_list("bill_month", flat=True).distinct()
        if month
    ]
    periods = _period_axis(all_period_bills, filters["from"], filters["to"], as_of=current_date)
    # Calendar months, like the by-service matrix beside it. The quarter filter
    # above decides which of those months carry anything.
    by_country, country_totals = _pivot(bills, "country", CALENDAR_MONTH_KEYS, _month_of)
    by_service, service_totals = _pivot(bills, "service_provider", CALENDAR_MONTH_KEYS, _month_of)
    monthly = _period_values(bills, periods, current_date)
    rates = _rates_used(bills)

    headers = [header for header in (selected_upload.headers or []) if header]
    records = _filtered_table(
        scope, headers, filters["status"], filters["q"], filters["service"], filters["country"]
    )
    bill_headers = list(headers) + [c for c in _EXPORT_EXTRA_COLUMNS if c not in headers]

    content = build_workbook(
        upload_name=selected_upload.original_name,
        filters=filters,
        summary={
            "total_bills": summary["total_bills"],
            "paid_bills": summary["paid_bills"],
            "pending_bills": summary["pending_bills"],
            "percent": summary["percent"],
            "total": _money(summary["total"]),
            "paid": _money(summary["paid"]),
            "pending": _money(summary["pending"]),
        },
        month_labels=CALENDAR_MONTH_LABELS,
        by_country=_breakdown_export(by_country),
        country_totals=_breakdown_totals(country_totals),
        by_service=_breakdown_export(by_service),
        service_totals=_breakdown_totals(service_totals),
        periods=[
            {
                "label": row["label"],
                "total": row["total"].total,
                "paid": row["paid"].total,
                "pending": row["pending"].total,
                "pending_bills": row["pending_bills"],
                "paid_bills": row["paid_bills"],
                "percent": row["percent"],
                "total_unknown": row["total"].unknown,
                "paid_unknown": row["paid"].unknown,
                "pending_unknown": row["pending"].unknown,
            }
            for row in monthly
        ],
        rates=rates,
        bill_headers=bill_headers,
        bill_rows=_bill_rows(records, headers),
    )

    stamp = timezone.localtime().strftime("%Y%m%d-%H%M")
    response = HttpResponse(content, content_type=_EXCEL_CONTENT_TYPE)
    response["Content-Disposition"] = f'attachment; filename="payment_tracker_{stamp}.xlsx"'
    return response


# ── Masters ──────────────────────────────────────────────────────────────────
#
# One screen each for countries and vendors, both the same shape: a table of
# what exists, and one form above it that adds a row or edits the row named by
# ``?edit=<pk>``. Server-rendered and plain — the module carries no modal or
# form JavaScript, and a master that is typed into a few times a month does not
# justify introducing any.


def _master_screen(request, *, form_class, queryset, template, route, noun, labels, extra=None):
    """Shared add / edit / activate flow for a master screen."""
    if not _has_groups(request.user, MASTER_GROUPS):
        raise PermissionDenied(f"Editing the {noun} master requires the Payment Tracker Admin role.")

    editing = None
    requested = request.GET.get("edit")
    if requested and requested.isdigit():
        editing = queryset.filter(pk=requested).first()
        if editing is None:
            messages.error(request, f"That {noun} no longer exists.")
            return redirect(route)

    if request.method == "POST":
        pk = request.POST.get("pk") or ""
        instance = queryset.filter(pk=pk).first() if pk.isdigit() else None

        if request.POST.get("action") == "toggle" and instance is not None:
            instance.is_active = not instance.is_active
            instance.save(update_fields=["is_active"])
            state = "activated" if instance.is_active else "deactivated"
            messages.success(request, f"{instance} {state}.")
            return redirect(route)

        form = form_class(request.POST, instance=instance)
        if form.is_valid():
            saved = form.save()
            messages.success(
                request,
                f"{saved} {'updated' if instance else 'added'}."
                + ("" if instance else f" It is now available wherever {noun} are used."),
            )
            return redirect(route)
        messages.error(request, "Please correct the highlighted fields.")
    else:
        form = form_class(instance=editing)

    context = {
        "form": form,
        "editing": editing,
        "rows": list(queryset),
        "can_manage_masters": True,
        "is_payment_tracker_admin": is_payment_tracker_admin(request.user),
        "master_route": reverse(route),
        **labels,
        **(extra or {}),
    }
    return render(request, template, context)


@payment_access_required
def country_master(request):
    """Country and currency configuration — the source for currency per country."""
    return _master_screen(
        request,
        form_class=CountryCurrencyForm,
        queryset=CountryCurrency.objects.all(),
        template="payment_tracker/country_master.html",
        route="payment_tracker:country_master",
        noun="country",
        labels={
            "master_title": "Country master",
            "master_subtitle": "The currency each country bills in. Used when an uploaded "
                               "workbook does not name a currency itself.",
            "master_noun": "country",
            "master_noun_plural": "countries",
            "master_form_hint": "Add a country and the currency its bills are raised in.",
            "master_list_title": "CONFIGURED COUNTRIES",
            "master_list_hint": "Country name and the currency code it bills in.",
            "master_empty": "No countries configured yet. Add the first one above.",
        },
    )


@payment_access_required
def vendor_master(request):
    """Supplier master: who a bill is raised by, with its contact and address."""
    return _master_screen(
        request,
        form_class=VendorForm,
        queryset=Vendor.objects.all(),
        template="payment_tracker/vendor_master.html",
        route="payment_tracker:vendor_master",
        noun="vendor",
        labels={
            "master_title": "Vendor master",
            "master_subtitle": "Suppliers, with the contact and address a bill is raised against.",
            "master_noun": "vendor",
            "master_noun_plural": "vendors",
            "master_form_hint": "Every field can be changed later from this screen.",
            "master_list_title": "REGISTERED VENDORS",
            "master_list_hint": "Each vendor with its company type, primary contact and address.",
            "master_empty": "No vendors yet. Add the first one above.",
        },
        extra={"country_count": CountryCurrency.objects.filter(is_active=True).count()},
    )


# ── module user administration ───────────────────────────────────────────────
#
# A module-level users screen that lets a Payment Tracker Admin pre-provision a Zoho
# SSO user by email and set their Payment Tracker role. The Zoho pipeline links
# the first login to the pre-created account by matching email (see
# main/pipeline.associate_by_email), so an admin only needs the person's email
# to grant access.
#
# One record of who has access: write Payment Tracker group membership, let the
# ``_has_groups`` / ``is_payment_tracker_admin`` helpers above read it back. Admin and
# member roles live as Django groups already, so this screen never invents a
# new source of truth.

#: The two Payment Tracker roles this screen manages. No legacy groups any more;
#: Billing-* groups belong to billing_dashboard.
#: legacy name kept for VIEW_GROUPS compatibility and is not offered here.
USER_ADMIN_ROLES = (PAYMENT_TRACKER_ADMIN, PAYMENT_TRACKER_USER)
ROLE_LABELS = {PAYMENT_TRACKER_ADMIN: "Admin", PAYMENT_TRACKER_USER: "User"}


def _billing_group(name):
    """The Payment Tracker group row, created on demand so a fresh test DB works too."""
    group, _ = Group.objects.get_or_create(name=name)
    return group


def _members_queryset():
    """Users holding one of the two payment-tracker roles — the member list."""
    User = get_user_model()
    return (User.objects
            .filter(groups__name__in=USER_ADMIN_ROLES)
            .distinct()
            .order_by("email", "username"))


def _apply_role(user, role):
    """Make ``role`` the only payment-tracker role this user holds (or none).

    ``role=None`` strips both groups — a revoke. The user keeps their account
    and any roles held in other modules.
    """
    for name in USER_ADMIN_ROLES:
        group = _billing_group(name)
        if name == role:
            user.groups.add(group)
        else:
            user.groups.remove(group)


def _unique_username(email):
    """A free username derived from the email prefix, mimicking social-auth.

    Keeping the same rule means a pre-provisioned account and one Zoho would
    create itself on first login converge on the same spelling, so
    associate_by_email never has two candidates to pick between.
    """
    User = get_user_model()
    prefix = (email.split("@", 1)[0] or email)[:150]
    if prefix and not User.objects.filter(username__iexact=prefix).exists():
        return prefix
    base = prefix[:140] or "user"
    for suffix in range(2, 10_000):
        candidate = f"{base}{suffix}"
        if not User.objects.filter(username__iexact=candidate).exists():
            return candidate
    # Ten thousand collisions on one prefix is pathological; fall back to the
    # email itself, which is unique by construction.
    return email[:150]


def _member_or_404(user_id):
    """A user this screen may act on: someone it lists, i.e. who holds a Payment Tracker role.

    The role, revoke and deactivate actions take a user id from the form, so
    without this a Payment Tracker Admin could post any id and act on any
    account on the platform, not just the module's members.
    """
    return get_object_or_404(_members_queryset(), pk=user_id)


def _refuse_platform_admin(user):
    """Platform administrators are managed in Django admin, never from a module screen.

    Deactivating one from here would let a module admin lock out the people
    who run the platform.
    """
    if is_platform_admin(user):
        raise PermissionDenied("Platform administrators are managed in Django admin, not here.")


def _has_other_access(user):
    """Whether this account reaches anything besides Payment Tracker.

    Deactivating is platform-wide, so this screen may only do it to an account
    that exists for this module alone: no other group, not staff. The Billing-*
    groups count as other access; they belong to billing_dashboard.
    """
    return user.is_staff or any(g.name not in USER_ADMIN_ROLES for g in user.groups.all())


def _users_redirect(request, msg="", tone="ok"):
    """Back to the users page with a transient banner in ``?msg=&tone=``."""
    url = reverse("payment_tracker:users")
    if msg:
        url = f"{url}?{urlencode({'msg': msg, 'tone': tone})}"
    return redirect(url)


@payment_tracker_admin_required
def payment_users(request):
    """List the Payment Tracker Admin / Payment Tracker User users, offer the add form."""
    members = _members_queryset().prefetch_related("groups")

    rows = []
    for user in members:
        held = {g.name for g in user.groups.all()}
        role = PAYMENT_TRACKER_ADMIN if PAYMENT_TRACKER_ADMIN in held else (
            PAYMENT_TRACKER_USER if PAYMENT_TRACKER_USER in held else "")
        rows.append({
            "pk": user.pk,
            "email": user.email or user.username,
            "name": (user.get_full_name() or "").strip(),
            "role": role,
            "role_label": ROLE_LABELS.get(role, ""),
            "is_active": user.is_active,
            "last_login": user.last_login,
            "is_self": user.pk == request.user.pk,
            "is_platform_admin": is_platform_admin(user),
            "can_deactivate": not _has_other_access(user),
        })

    context = {
        "members": rows,
        "current_user": request.user,
        "role_choices": [(PAYMENT_TRACKER_ADMIN, ROLE_LABELS[PAYMENT_TRACKER_ADMIN]),
                         (PAYMENT_TRACKER_USER, ROLE_LABELS[PAYMENT_TRACKER_USER])],
        "banner": {
            "msg": (request.GET.get("msg") or "").strip(),
            "tone": (request.GET.get("tone") or "ok").strip(),
        },
    }
    return render(request, "payment_tracker/users.html", context)


@payment_tracker_admin_required
@require_POST
def payment_users_add(request):
    """Add a user by email: pre-provision for Zoho SSO, grant the chosen role.

    get_or_create by email (case-insensitive) so an existing account is reused
    rather than duplicated. New accounts are left unusable-password because
    Zoho SSO is the only login path; is_active=True so the first login works.
    """
    User = get_user_model()

    email = (request.POST.get("email") or "").strip()
    role = (request.POST.get("role") or "").strip()
    if not email or "@" not in email:
        return _users_redirect(request, "Enter a valid email address.", tone="bad")
    if role not in USER_ADMIN_ROLES:
        return _users_redirect(request, "Pick a role.", tone="bad")

    existing = User.objects.filter(email__iexact=email).first()
    if existing:
        user = existing
        created = False
    else:
        user = User(
            username=_unique_username(email),
            email=email,
            is_active=True,
        )
        user.set_unusable_password()
        user.save()
        created = True

    held = set(user.groups.filter(name__in=USER_ADMIN_ROLES)
               .values_list("name", flat=True))
    if not created and held == {role}:
        return _users_redirect(
            request,
            f"{email} already has the {ROLE_LABELS[role]} role.",
            tone="warn")

    _apply_role(user, role)
    verb = "created and granted" if created else "granted"
    return _users_redirect(
        request,
        f"{email} {verb} the {ROLE_LABELS[role]} role.", tone="ok")


@payment_tracker_admin_required
@require_POST
def payment_users_set_role(request, user_id):
    """Switch an existing member between Admin and User roles.

    Self-safety: an admin cannot drop their own admin role here — otherwise one
    admin could lock everyone (including themselves) out of this screen.
    """
    user = _member_or_404(user_id)
    _refuse_platform_admin(user)

    role = (request.POST.get("role") or "").strip()
    if role not in USER_ADMIN_ROLES:
        return _users_redirect(request, "Pick a role.", tone="bad")

    if user.pk == request.user.pk and role != PAYMENT_TRACKER_ADMIN:
        return _users_redirect(
            request,
            "You can't drop your own Admin role — ask another admin.",
            tone="bad")

    _apply_role(user, role)
    label = user.email or user.username
    return _users_redirect(
        request, f"{label} is now {ROLE_LABELS[role]}.", tone="ok")


@payment_tracker_admin_required
@require_POST
def payment_users_revoke(request, user_id):
    """Remove both Payment Tracker groups from this user. The Django account is kept
    — they may hold roles in other modules — so a module revoke never deletes
    an account."""
    user = _member_or_404(user_id)
    _refuse_platform_admin(user)

    if user.pk == request.user.pk:
        return _users_redirect(
            request,
            "You can't revoke your own access — ask another admin.", tone="bad")

    _apply_role(user, None)
    label = user.email or user.username
    return _users_redirect(
        request, f"{label} no longer has Payment Tracker access.", tone="ok")


@payment_tracker_admin_required
@require_POST
def payment_users_deactivate(request, user_id):
    """Set ``is_active=False`` on the Django user. Platform-wide — they can no
    longer sign in anywhere, not just this module — so it is only offered for
    an account that has nothing else, and the template asks the browser to
    confirm first."""
    user = _member_or_404(user_id)
    _refuse_platform_admin(user)

    if user.pk == request.user.pk:
        return _users_redirect(
            request, "You can't deactivate your own account.", tone="bad")

    label = user.email or user.username
    if _has_other_access(user):
        return _users_redirect(
            request,
            f"{label} also has access outside Payment Tracker, and deactivating would lock "
            "them out of that too. Revoke their Payment Tracker access instead.", tone="bad")

    user.is_active = False
    user.save(update_fields=["is_active"])
    return _users_redirect(
        request,
        f"{label} is deactivated — they can no longer sign in.", tone="warn")
