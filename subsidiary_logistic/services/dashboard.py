"""Aggregates for the Subsidiary Logistics Cost dashboard.

Every figure here is derived to match SubsidiaryLogCost.aspx.cs, so this
dashboard and the legacy ASP.NET report can be read side by side and agree:

    Log Cost %  =  OB Logistics / Sales
    Overall  %  = (Import CHA + OB Logistics + Warehouse) / Sales

Log Cost % deliberately excludes CHA and warehouse despite its name. That is
what the legacy report has always published; changing it here would make the
two disagree, which is worse than an imperfect label.

Nothing is stored. A percentage written to a column goes stale the moment any
underlying figure is corrected.
"""
import heapq
from datetime import date

from django.db.models import Count, DecimalField, Max, Q, Sum, Value
from django.db.models.functions import Coalesce, TruncMonth

from ..models import SubLogisticEntry

# Financial year runs 1 April -> 31 March, and a year is named by the calendar
# year it ENDS in: 2026 means FY 2025-26, i.e. Apr 2025 to Mar 2026. This is the
# convention the legacy report's Year dropdown uses.
FY_START_MONTH = 4

PERIOD_YTD = "YTD"
PERIOD_MONTH = "Month"
PERIOD_QTR = "QTR"

# (quarter, first month offset from April, number of months)
QUARTERS = {"1": (4, 3), "2": (7, 3), "3": (10, 3), "4": (1, 3)}

MONTH_LABELS = [
    (4, "April"), (5, "May"), (6, "June"), (7, "July"), (8, "August"),
    (9, "September"), (10, "October"), (11, "November"), (12, "December"),
    (1, "January"), (2, "February"), (3, "March"),
]

# Colour thresholds for the percentage pills, copied from PctPill().
PCT_LOW = 5
PCT_MID = 10

TOP_N = 10

_MONEY = DecimalField(max_digits=18, decimal_places=2)


def _zero():
    return Value(0, output_field=_MONEY)


def _f(value):
    return float(value or 0)


def _pct(numerator, denominator):
    """Percentage, or None when there is no sales figure to divide by.

    None rather than 0: a subsidiary with no recorded sales has an unknown cost
    ratio, and printing 0.00% would read as excellent performance.
    """
    if not denominator:
        return None
    return round(float(numerator) / float(denominator) * 100, 2)


def pct_band(pct):
    """low / mid / high, matching the legacy report's pill colours."""
    if pct is None:
        return "none"
    if pct < PCT_LOW:
        return "low"
    if pct < PCT_MID:
        return "mid"
    return "high"


# ─────────────────────────────────────────────
# WINDOW
# ─────────────────────────────────────────────
def fy_bounds(year):
    """[start, end) for the financial year ending in `year`."""
    return date(year - 1, FY_START_MONTH, 1), date(year, FY_START_MONTH, 1)


def _month_year(month, year):
    """Calendar year that `month` falls in, within the FY ending in `year`.

    April-December belong to the earlier calendar year, January-March to the
    later one — the same mapping the legacy report applies.
    """
    return year - 1 if month >= FY_START_MONTH else year


def window(year, period, month=None, quarter=None):
    """[start, end) dates for the chosen filter, plus a human label."""
    fy_start, fy_end = fy_bounds(year)
    fy_label = "FY {}-{}".format(year - 1, str(year)[-2:])

    if period == PERIOD_MONTH and month:
        m = int(month)
        cal_year = _month_year(m, year)
        start = date(cal_year, m, 1)
        end = (date(cal_year + 1, 1, 1) if m == 12
               else date(cal_year, m + 1, 1))
        label = "{} {}".format(dict(MONTH_LABELS)[m], cal_year)
        return start, end, label

    if period == PERIOD_QTR and quarter and str(quarter) in QUARTERS:
        first_month, span = QUARTERS[str(quarter)]
        cal_year = _month_year(first_month, year)
        start = date(cal_year, first_month, 1)
        end_month = first_month + span
        end = (date(cal_year + 1, end_month - 12, 1) if end_month > 12
               else date(cal_year, end_month, 1))
        label = "Q{} {}".format(quarter, fy_label)
        return start, end, label

    return fy_start, fy_end, "{} (YTD)".format(fy_label)


def parse_filters(params, years=None):
    try:
        year = int(params.get("year") or 0)
    except (TypeError, ValueError):
        year = 0
    if not year:
        year = default_year(years)

    period = params.get("period") or PERIOD_YTD
    if period not in (PERIOD_YTD, PERIOD_MONTH, PERIOD_QTR):
        period = PERIOD_YTD

    return {
        "year": year,
        "period": period,
        "month": (params.get("month") or "").strip(),
        "quarter": (params.get("quarter") or "").strip(),
        "country": (params.get("country") or "").strip(),
        "subsidiary": (params.get("subsidiary") or "").strip(),
    }


def fy_of(d):
    """FY end-year containing a date."""
    return d.year + 1 if d.month >= FY_START_MONTH else d.year


def data_years():
    """FY end-years that contain data.

    `.dates(..., "month")` makes the database return one row per distinct
    month, so this costs O(months) however many entries there are — reading
    every row's date into Python grew with the table.
    """
    months = (SubLogisticEntry.objects.filter(is_deleted=False)
              .dates("period_date", "month"))
    return {fy_of(m) for m in months}


def default_year(years=None):
    """The most recent financial year that has data and is not in the future.

    Taking plain MAX(period_date) opened the dashboard on FY 2044-45, because a
    single mistyped row carries a 2044 date. One bad row should not decide what
    everyone sees on load, so future-dated years are skipped; they remain
    selectable in the dropdown, and the data-quality panel reports them.
    """
    years = data_years() if years is None else years
    current_fy = fy_of(date.today())
    if not years:
        return current_fy
    past = [y for y in years if y <= current_fy]
    return max(past) if past else min(years)


def available_years(years=None):
    """FY end-years that actually contain data, newest first."""
    years = data_years() if years is None else years
    return [{"value": y, "label": "FY {}-{}".format(y - 1, str(y)[-2:])}
            for y in sorted(years, reverse=True)]


# ─────────────────────────────────────────────
# QUERY
# ─────────────────────────────────────────────
def _scoped(f):
    start, end, _label = window(f["year"], f["period"], f["month"], f["quarter"])

    qs = SubLogisticEntry.objects.filter(
        is_deleted=False, period_date__gte=start, period_date__lt=end)

    # iexact, because the dropdown offers one spelling per name (see
    # distinct_values) and must still match the rows typed in another case.
    if f["country"]:
        qs = qs.filter(country__iexact=f["country"])
    if f["subsidiary"]:
        qs = qs.filter(subsidiary_name__iexact=f["subsidiary"])
    return qs


_SUMS = {
    "cha": Coalesce(Sum("import_cha_cost"), _zero()),
    "ob": Coalesce(Sum("ob_logistics_cost"), _zero()),
    "wh": Coalesce(Sum("wh_cost"), _zero()),
    "sales": Coalesce(Sum("total_sales"), _zero()),
    "inventory": Coalesce(Sum("inventory_value"), _zero()),
}


# ─────────────────────────────────────────────
# BREAKDOWN  (the legacy grid)
# ─────────────────────────────────────────────
def _breakdown(qs):
    """One row per subsidiary + country, exactly as the ASP.NET grid groups.

    MAX(wh_type) reproduces the legacy `MAX(WHType)`. Where a subsidiary has
    both Own and 3PL rows that picks one arbitrarily, so the mix is counted and
    surfaced rather than hidden behind a single value.
    """
    # The aliases must not reuse the field name: annotating `wh_type=Max(...)`
    # makes the later Count("wh_type") resolve to the annotation, and Django
    # rejects aggregating an aggregate.
    rows = (qs.values("subsidiary_name", "country")
              .annotate(wh_type_any=Max("wh_type"),
                        wh_type_variants=Count("wh_type", distinct=True),
                        **_SUMS)
              .order_by("subsidiary_name", "country"))

    out = []
    for i, r in enumerate(rows, start=1):
        cha, ob, wh, sales = (_f(r["cha"]), _f(r["ob"]),
                              _f(r["wh"]), _f(r["sales"]))
        inventory = _f(r["inventory"])
        log_pct = _pct(ob, sales)
        ov_pct = _pct(cha + ob + wh, sales)

        out.append({
            "sr_no": i,
            "subsidiary_name": r["subsidiary_name"] or "",
            "country": r["country"] or "",
            "import_cha_cost": round(cha, 2),
            "ob_logistics_cost": round(ob, 2),
            "wh_cost": round(wh, 2),
            "wh_type": r["wh_type_any"] or "",
            # True when this grouping collapsed both Own and 3PL into one row.
            "wh_type_mixed": (r["wh_type_variants"] or 0) > 1,
            "total_sales": round(sales, 2),
            "inventory_value": round(inventory, 2),
            "log_cost_pct": log_pct,
            "log_cost_band": pct_band(log_pct),
            "overall_pct": ov_pct,
            "overall_band": pct_band(ov_pct),
        })
    return out


def _totals(qs):
    agg = qs.aggregate(**_SUMS)
    cha, ob, wh, sales = (_f(agg["cha"]), _f(agg["ob"]),
                          _f(agg["wh"]), _f(agg["sales"]))
    inventory = _f(agg["inventory"])
    return {
        "import_cha_cost": round(cha, 2),
        "ob_logistics_cost": round(ob, 2),
        "wh_cost": round(wh, 2),
        "total_log_cost": round(cha + ob + wh, 2),
        "total_sales": round(sales, 2),
        # Reported, never folded into the cost percentages — those must keep
        # matching the legacy report, which has no inventory column.
        "inventory_value": round(inventory, 2),
        # Each cost as a share of sales, for the KPI cards. log_cost_pct is
        # OB / Sales and overall_pct is the whole basket, so only CHA and
        # warehouse needed adding. Derived here rather than in the browser so
        # every share divides by the same rounded sales figure and handles
        # "no sales" the same way — as None, never 0.00%.
        #
        # The three parts sum to overall_pct to within rounding; they are not
        # forced to add up exactly, because adjusting one to close a 0.01 gap
        # would make that card disagree with its own cost figure.
        "import_cha_pct": _pct(cha, sales),
        "wh_pct": _pct(wh, sales),
        "log_cost_pct": _pct(ob, sales),
        "overall_pct": _pct(cha + ob + wh, sales),
    }


# ─────────────────────────────────────────────
# CHARTS
# ─────────────────────────────────────────────
def _composition(totals):
    """Where the logistics spend goes. Zero-value slices are dropped."""
    parts = [
        {"name": "Import CHA", "value": totals["import_cha_cost"]},
        {"name": "OB Logistics", "value": totals["ob_logistics_cost"]},
        {"name": "Warehouse", "value": totals["wh_cost"]},
    ]
    return [p for p in parts if p["value"]]


def _trend(qs):
    """Sales against total logistics cost, month by month across the window."""
    rows = (qs.annotate(bucket=TruncMonth("period_date"))
              .values("bucket")
              .annotate(**_SUMS)
              .order_by("bucket"))

    out = []
    for r in rows:
        if not r["bucket"]:
            continue
        cha, ob, wh = _f(r["cha"]), _f(r["ob"]), _f(r["wh"])
        sales = _f(r["sales"])
        out.append({
            "label": r["bucket"].strftime("%b %Y"),
            "sales": round(sales, 2),
            "log_cost": round(cha + ob + wh, 2),
            "overall_pct": _pct(cha + ob + wh, sales),
        })
    return out


def _by_country(qs):
    rows = (qs.values("country").annotate(**_SUMS).order_by("-sales"))
    out = []
    for r in rows:
        cha, ob, wh, sales = (_f(r["cha"]), _f(r["ob"]),
                              _f(r["wh"]), _f(r["sales"]))
        out.append({
            "country": r["country"] or "—",
            "log_cost": round(cha + ob + wh, 2),
            "sales": round(sales, 2),
            "overall_pct": _pct(cha + ob + wh, sales),
        })
    return out


def _spend(row):
    return row["import_cha_cost"] + row["ob_logistics_cost"] + row["wh_cost"]


def _ranked(breakdown):
    """Worst cost ratios first — the list a manager acts on.

    Only rows with a real percentage qualify; a subsidiary with no sales has no
    ratio to rank and would otherwise sort to the top or bottom by accident.
    nlargest keeps only TOP_N while scanning: O(n log TOP_N), not a full sort.
    """
    scored = (r for r in breakdown if r["overall_pct"] is not None)
    worst = heapq.nlargest(TOP_N, scored, key=lambda r: r["overall_pct"])
    spend = heapq.nlargest(TOP_N, (r for r in breakdown if _spend(r)),
                           key=_spend)
    return {
        "worst_pct": worst,
        "top_spend": [{
            "name": r["subsidiary_name"] or r["country"] or "—",
            "value": round(_spend(r), 2),
        } for r in spend],
    }


# ─────────────────────────────────────────────
# DATA QUALITY
# ─────────────────────────────────────────────
def _alerts(qs):
    """(row count, data-quality alerts) from one aggregate query."""
    agg = qs.aggregate(
        total=Count("pk"),
        no_subsidiary=Count("pk", filter=Q(subsidiary_name__isnull=True)
                            | Q(subsidiary_name="")),
        no_cha=Count("pk", filter=Q(import_cha_cost__isnull=True)),
        no_wh_type=Count("pk", filter=Q(wh_type__isnull=True) | Q(wh_type="")),
        no_sales=Count("pk", filter=Q(total_sales__isnull=True)
                       | Q(total_sales=0)),
    )
    return agg["total"], [
        {"key": "no_subsidiary", "label": "Rows with no subsidiary name",
         "value": agg["no_subsidiary"], "icon": "fas fa-building-circle-question",
         "tone": "amber"},
        {"key": "no_cha", "label": "Rows with no Import CHA cost",
         "value": agg["no_cha"], "icon": "fas fa-ship", "tone": "amber"},
        {"key": "no_wh_type", "label": "Rows with no WH type",
         "value": agg["no_wh_type"], "icon": "fas fa-warehouse", "tone": "amber"},
        {"key": "no_sales", "label": "Rows with no sales figure",
         "value": agg["no_sales"], "icon": "fas fa-circle-exclamation",
         "tone": "red"},
    ]


def distinct_values(qs, field):
    """One dropdown entry per name, however many ways it was typed.

    Two things produced repeats here. The model's Meta.ordering joins the
    SELECT, so `.distinct()` was distinct over (value, period_date) and a
    country came back once per month it had data; `.order_by()` clears that.
    And uploads spell the same name differently ("Meril GmbH" / "Meril GMBH"),
    so values are folded on case and surrounding space, keeping the spelling
    used on the most rows. Filters match with iexact to fit.
    """
    counts = {}
    for row in (qs.order_by().values(field).annotate(n=Count("pk"))):
        value = (row[field] or "").strip()
        if value:
            spellings = counts.setdefault(value.casefold(), {})
            spellings[value] = spellings.get(value, 0) + row["n"]
    names = [max(s.items(), key=lambda kv: (kv[1], kv[0]))[0]
             for s in counts.values()]
    return sorted(names, key=str.casefold)


def filter_options(years=None):
    base = SubLogisticEntry.objects.filter(is_deleted=False)
    return {
        "years": available_years(years),
        "countries": distinct_values(base, "country"),
        "subsidiaries": distinct_values(base, "subsidiary_name"),
        "months": [{"value": m, "label": lbl} for m, lbl in MONTH_LABELS],
        "quarters": [
            {"value": "1", "label": "Q1 (Apr-Jun)"},
            {"value": "2", "label": "Q2 (Jul-Sep)"},
            {"value": "3", "label": "Q3 (Oct-Dec)"},
            {"value": "4", "label": "Q4 (Jan-Mar)"},
        ],
    }


# ─────────────────────────────────────────────
# ENTRY POINT
# ─────────────────────────────────────────────
def build(params):
    years = data_years()            # read once; filters and options share it
    f = parse_filters(params, years)
    start, end, label = window(f["year"], f["period"], f["month"], f["quarter"])

    qs = _scoped(f)
    totals = _totals(qs)
    breakdown = _breakdown(qs)
    record_count, alerts = _alerts(qs)

    return {
        "filters": f,
        "options": filter_options(years),
        "period": {"label": label, "start": start.isoformat(),
                   "end": end.isoformat()},
        "record_count": record_count,
        "subsidiary_count": len(breakdown),
        "totals": totals,
        "breakdown": breakdown,
        "composition": _composition(totals),
        "trend": _trend(qs),
        "by_country": _by_country(qs),
        "ranked": _ranked(breakdown),
        "alerts": alerts,
        "thresholds": {"low": PCT_LOW, "mid": PCT_MID},
    }
