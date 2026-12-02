import re

# Headers that several of the lists below repeat. One spelling, so a filter
# label can never drift from the column it filters.
CATEGORY_HEAD = "Category Head"
TOTAL_ORDER_VALUE = "Total Order Value"
SAVING_PERCENT = "Saving in %"
PRODUCT_NAME = "Product Name"

# ── User Master (3 columns) ─────────────────────────────────────────────────

USER_MASTER_COLUMNS = [
    {"header": "Name",              "field": "name",              "type": "text", "width": 28},
    {"header": "Collective Number", "field": "collective_number", "type": "text", "width": 20},
    {"header": "E-mail ID",         "field": "email_id",          "type": "text", "width": 34},
]

# ── Category Head and Vendor masters ────────────────────────────────────────
#
# What the master screens' forms and tables are built from. ``required`` marks
# what the Add form will not save without.

CATEGORY_MASTER_COLUMNS = [
    {"header": CATEGORY_HEAD, "field": "name",        "type": "text", "width": 30, "required": True},
    {"header": "Description",   "field": "description", "type": "text", "width": 40},
]

VENDOR_MASTER_COLUMNS = [
    {"header": "Vendor Name",    "field": "name",           "type": "text",     "width": 34, "required": True},
    {"header": "Vendor Code",    "field": "vendor_code",    "type": "text",     "width": 14},
    {"header": "GSTIN",          "field": "gstin",          "type": "text",     "width": 18},
    {"header": "Contact Person", "field": "contact_person", "type": "text",     "width": 22},
    {"header": "E-mail",         "field": "email",          "type": "text",     "width": 28},
    {"header": "Phone",          "field": "phone",          "type": "text",     "width": 16},
    {"header": "City",           "field": "city",           "type": "text",     "width": 16},
    {"header": "Country",        "field": "country",        "type": "text",     "width": 16},
    {"header": "Address",        "field": "address",        "type": "longtext", "width": 40},
]

# ── Notes shared by the two purchase registers ──────────────────────────────
#
# Both sheets carry the same pricing block, and in both it is worked out from
# the rates rather than typed — services/subsidiaries_pricing.py holds the
# arithmetic. ``computed`` columns are never written by a person: the
# template leaves them out, the Add/Edit card shows them read-only, and the
# upload replaces whatever the sheet says.

_AUTO = "Auto-calculated — any value in the sheet is replaced"
_AUTO_ORDER_VALUE = ("Auto-calculated (Order Qty × Negotiate Rate) — the "
                     "sheet's figure is kept only when either is blank")
_MONTH_NOTE = "Filled in from the PO Date (e.g. May-26) when left blank"

# ── Domestic Purchase (35 columns, in specification order) ──────────────────

DOMESTIC_COLUMNS = [
    {"header": "Client",                  "field": "client",                "type": "text",     "width": 18},
    {"header": "PR No.",                  "field": "pr_no",                 "type": "text",     "width": 16},
    {"header": "PR Date",                 "field": "pr_date",               "type": "date",     "width": 14},
    {"header": "Received On",             "field": "received_on",           "type": "date",     "width": 14},
    {"header": "Released On",             "field": "released_on",           "type": "date",     "width": 14},
    # "Buyer" was "Coll. No." — the old header is still read on upload, so a
    # sheet from before the rename imports unchanged.
    {"header": "Buyer",                   "field": "coll_no",               "type": "text",     "width": 12,
     "aliases": ["Coll. No."]},
    {"header": "Head",                    "field": "head",                  "type": "text",     "width": 20},
    # "Category Head" was "Amended Head", and is checked against the
    # Category Head master on upload — see services/category_master.py.
    {"header": CATEGORY_HEAD,           "field": "amended_head",          "type": "text",     "width": 20,
     "aliases": ["Amended Head"]},
    {"header": "Product/Service",         "field": "product_service",       "type": "text",     "width": 26},
    {"header": "PO No.",                  "field": "po_no",                 "type": "text",     "width": 16},
    {"header": "PO Date",                 "field": "po_date",               "type": "date",     "width": 14},
    {"header": "Month",                   "field": "month",                 "type": "text",     "width": 12,
     "note": _MONTH_NOTE},
    {"header": "Vendor",                  "field": "vendor",                "type": "text",     "width": 32},
    {"header": "Short Text",              "field": "short_text",            "type": "longtext", "width": 40},
    {"header": "Order Qty",               "field": "order_qty",             "type": "decimal",  "width": 12},
    {"header": "UoM",                     "field": "uom",                   "type": "text",     "width": 10},
    {"header": "Currency",                "field": "currency",              "type": "text",     "width": 10},
    {"header": "Exch. Rate",              "field": "exch_rate",             "type": "decimal",  "width": 12,
     "note": "Taken as 1 when the Currency is INR and this is blank"},
    {"header": "Initial Rate",            "field": "initial_rate",          "type": "decimal",  "width": 14},
    {"header": "Initial Rate (INR)",      "field": "initial_rate_inr",      "type": "decimal",  "width": 18,
     "computed": True, "note": _AUTO + " (Initial Rate × Exch. Rate)"},
    {"header": "Negotiate Rate",          "field": "negotiate_rate",        "type": "decimal",  "width": 16},
    {"header": "Negotiate Rate in INR",   "field": "negotiate_rate_in_inr", "type": "decimal",  "width": 22,
     "computed": True, "note": _AUTO + " (Negotiate Rate × Exch. Rate)"},
    {"header": TOTAL_ORDER_VALUE,       "field": "total_order_value",     "type": "decimal",  "width": 18,
     "computed": True, "note": _AUTO_ORDER_VALUE},
    {"header": "Total Order Value (INR)", "field": "total_order_value_inr", "type": "decimal",  "width": 22,
     "computed": True, "note": _AUTO + " (Total Order Value × Exch. Rate)"},
    {"header": "Saving/Unit (INR)",       "field": "saving_per_unit_inr",   "type": "decimal",  "width": 18,
     "computed": True, "note": _AUTO + " (Initial Rate (INR) − Negotiate Rate in INR)"},
    {"header": "Total Saving (INR)",      "field": "total_saving_inr",      "type": "decimal",  "width": 18,
     "computed": True, "note": _AUTO + " (Saving/Unit (INR) × Order Qty)"},
    {"header": SAVING_PERCENT,             "field": "saving_in_percent",     "type": "decimal",  "width": 12,
     "computed": True, "note": _AUTO + " (Total Saving (INR) ÷ Total Order Value (INR) × 100)"},
    {"header": "Nego by Purchase",        "field": "nego_by_purchase",      "type": "text",     "width": 18},
    {"header": "Potential for Future",    "field": "potential_for_future",  "type": "text",     "width": 20},
    {"header": "Exact Comodity",          "field": "exact_comodity",        "type": "text",     "width": 22},
    {"header": "Regularization",          "field": "regularization",        "type": "text",     "width": 16},
    {"header": "Remark 1",                "field": "remark_1",              "type": "longtext", "width": 32},
    {"header": "Addl. Remark",            "field": "addl_remark",           "type": "longtext", "width": 32},
    {"header": "Nego. By",                "field": "nego_by",               "type": "text",     "width": 20},
    {"header": "Apprv. Remark",           "field": "apprv_remark",          "type": "longtext", "width": 32},
]

# The columns a person fills in — the template, and what the Add/Edit card
# (and a Buyer) may write.
DOMESTIC_INPUT_COLUMNS = [c for c in DOMESTIC_COLUMNS if not c.get("computed")]
DOMESTIC_COMPUTED_FIELDS = [c["field"] for c in DOMESTIC_COLUMNS if c.get("computed")]

# ── Subsidiaries Purchase (21 columns, in specification order) ──────────────
#
# Note the header that differs from its Domestic namesake — "Negotiate Rate
# (INR)" here against "Negotiate Rate in INR" there. That is what the source
# workbook says, so that is what this module says.

# What the sheet supplies, and what is worked out from it.
#
# ``computed`` columns are never typed: they are derived from the inputs by
# services/subsidiaries_pricing.py every time a row is saved, so the INR
# figures and the saving can never disagree with the rates they came from.
# The upload accepts a sheet with or without them and recalculates either
# way; the template leaves them out, and the Add/Edit card shows them
# read-only.
#
# ``optional`` columns may be missing from an uploaded sheet. Exch. Rate is
# looked up for the row's Currency on its PO Date (services/exchange_rates.py);
# a figure in the sheet is used only when that lookup has nothing to offer.

SUBSIDIARIES_COLUMNS = [
    {"header": "Sr No.",                  "field": "sr_no",                 "type": "int",      "width": 10},
    {"header": "Country",                 "field": "country",               "type": "text",     "width": 18},
    {"header": PRODUCT_NAME,            "field": "product_name",          "type": "text",     "width": 26},
    {"header": "PO No.",                  "field": "po_no",                 "type": "text",     "width": 16},
    {"header": "PO Date",                 "field": "po_date",               "type": "date",     "width": 14},
    {"header": "Month",                   "field": "month",                 "type": "text",     "width": 12,
     "note": _MONTH_NOTE},
    {"header": "Vendor",                  "field": "vendor",                "type": "text",     "width": 32},
    {"header": "Short Text",              "field": "short_text",            "type": "longtext", "width": 40},
    {"header": "Order Qty",               "field": "order_qty",             "type": "decimal",  "width": 12},
    {"header": "UoM",                     "field": "uom",                   "type": "text",     "width": 10},
    {"header": "Currency",                "field": "currency",              "type": "text",     "width": 10,
     "note": "A Code from the Currency Master, e.g. USD, EUR, INR"},
    {"header": "Exch. Rate",              "field": "exch_rate",             "type": "decimal",  "width": 12,
     "optional": True,
     "note": "Fetched automatically for the Currency on the PO Date — "
             "a value here is used only if no rate can be fetched"},
    {"header": "Initial Rate",            "field": "initial_rate",          "type": "decimal",  "width": 14},
    {"header": "Initial Rate (INR)",      "field": "initial_rate_inr",      "type": "decimal",  "width": 18,
     "computed": True, "note": _AUTO + " (Initial Rate × Exch. Rate)"},
    {"header": "Negotiate Rate",          "field": "negotiate_rate",        "type": "decimal",  "width": 16},
    {"header": "Negotiate Rate (INR)",    "field": "negotiate_rate_inr",    "type": "decimal",  "width": 20,
     "computed": True, "note": _AUTO + " (Negotiate Rate × Exch. Rate)"},
    {"header": TOTAL_ORDER_VALUE,       "field": "total_order_value",     "type": "decimal",  "width": 18,
     "computed": True, "note": _AUTO_ORDER_VALUE},
    {"header": "Total Order Value (INR)", "field": "total_order_value_inr", "type": "decimal",  "width": 22,
     "computed": True, "note": _AUTO + " (Total Order Value × Exch. Rate)"},
    {"header": "Saving/Unit (INR)",       "field": "saving_per_unit_inr",   "type": "decimal",  "width": 18,
     "computed": True, "note": _AUTO + " (Initial Rate (INR) − Negotiate Rate (INR))"},
    {"header": "Total Saving (INR)",      "field": "total_saving_inr",      "type": "decimal",  "width": 18,
     "computed": True, "note": _AUTO + " (Saving/Unit (INR) × Order Qty)"},
    {"header": SAVING_PERCENT,             "field": "saving_in_percent",     "type": "decimal",  "width": 12,
     "computed": True, "note": _AUTO + " (Total Saving (INR) ÷ Total Order Value (INR) × 100)"},
]

# The columns a person fills in — the template, and what the Add/Edit card
# may write.
SUBSIDIARIES_INPUT_COLUMNS = [c for c in SUBSIDIARIES_COLUMNS if not c.get("computed")]
SUBSIDIARIES_COMPUTED_FIELDS = [c["field"] for c in SUBSIDIARIES_COLUMNS if c.get("computed")]

# ── Currency Master (3 columns) ─────────────────────────────────────────────
#
# The currencies a Subsidiaries Purchase row may be in. Code is the key: the
# upload upserts on it, and the Subsidiaries register and its upload accept
# only a Code that is here.

CURRENCY_MASTER_COLUMNS = [
    {"header": "Country",  "field": "country",  "type": "text", "width": 26, "required": True},
    {"header": "Currency", "field": "currency", "type": "text", "width": 26, "required": True},
    {"header": "Code",     "field": "code",     "type": "text", "width": 10, "required": True,
     "note": "Three-letter ISO 4217 code, e.g. USD — must be a recognised currency"},
]


# ── Helpers ─────────────────────────────────────────────────────────────────

_WS = re.compile(r"\s+")


def normalise_header(value):
    """
    Comparison form of a header cell.

    Only whitespace and case are forgiven: a wrapped "Initial Rate \\n (INR)"
    from the source workbook matches "Initial Rate (INR)", and a stray
    trailing space matches too. Punctuation is NOT forgiven — "Coll No" does
    not match "Coll. No.", because a file missing the dots is a file whose
    author was working from the wrong template, and saying so is more useful
    than silently accepting it.
    """
    if value is None:
        return ""
    return _WS.sub(" ", str(value)).strip().casefold()


def headers(columns):
    """The exact header names, in order."""
    return [c["header"] for c in columns]


def field_names(columns):
    return [c["field"] for c in columns]


def header_names(column):
    """The header a column is written under, then every older name it is
    still read under (``aliases``)."""
    return [column["header"]] + list(column.get("aliases") or [])


def by_header(columns):
    """normalised header (or alias) -> column spec."""
    out = {}
    for c in columns:
        for name in header_names(c):
            out.setdefault(normalise_header(name), c)
    return out


def header_for_field(columns):
    """field -> exact header, for rendering a grid or an export."""
    return {c["field"]: c["header"] for c in columns}


# ── Named columns the dashboards aggregate on ───────────────────────────────
#
# Both sheets spell these two identically, which is why one pair of names
# serves both dashboards.

ORDER_VALUE_FIELD = "total_order_value_inr"
SAVING_FIELD = "total_saving_inr"

# Filters offered above each dashboard, in the order the specification lists
# them. ``field`` is the model column; ``label`` is what the control shows.
# "Amended Head", not "Head". The sheet carries both: Head is what the
# requisition was raised under, Amended Head is what it was corrected to, and
# the business reports on the corrected one. Filtering and grouping therefore
# read amended_head — strictly, with no fallback to head, so a figure on this
# dashboard always means the same column the business means.
#
# The consequence is worth stating: a row whose Amended Head is blank is in no
# Head group and is matched by no Head filter. That is the point — it is a row
# nobody has classified yet, and hiding it inside the un-amended Head would
# make the dashboard look complete when the data is not. The grid still shows
# both columns, and the Amended Head is editable there.
DOMESTIC_FILTERS = [
    {"name": "month",        "field": "month",        "label": "Month"},
    {"name": "client",       "field": "client",       "label": "Client"},
    {"name": "amended_head", "field": "amended_head", "label": CATEGORY_HEAD},
    {"name": "vendor",       "field": "vendor",       "label": "Vendor"},
    # ``name_only``: the option reads "Hetal Keyur Patel", not "HKP — Hetal
    # Keyur Patel". The code is still what is selected and sent.
    {"name": "coll_no",      "field": "coll_no",      "label": "Buyer", "name_only": True},
]

# Subsidiaries carries no Client or Head column, so those two are replaced by
# the dimensions that sheet actually has — Country, which the specification
# names, and Product Name.
SUBSIDIARIES_FILTERS = [
    {"name": "month",        "field": "month",        "label": "Month"},
    {"name": "country",      "field": "country",      "label": "Country"},
    {"name": "vendor",       "field": "vendor",       "label": "Vendor"},
    {"name": "product_name", "field": "product_name", "label": PRODUCT_NAME},
]


# ═══════════════════════════════════════════════════════════════════════════
# CHART PANELS — what a dashboard panel may be configured to show
# ═══════════════════════════════════════════════════════════════════════════
#
# Each panel on the dashboard is a small chart builder: group by one of these
# dimensions, order it one of these ways, draw it as one of these chart types,
# and filter it either with the page's filter or with its own.
#
# THE DIMENSION LIST IS CLOSED, AND THAT IS THE POINT
# The dimension arrives from the browser as a string and is used to build a
# ``values()`` call. An open list would let a query string name any column on
# the model — including the audit columns — so the panel endpoint resolves the
# name against this list and refuses anything absent from it. That is a
# security boundary, not tidiness.
#
# It is also an editorial list. "Short Text" is a 500-character free-text
# column: grouping by it produces one bar per row and a chart nobody can read,
# so it is not offered. What is offered is every column people actually
# classify a purchase by.
#
# ``order`` is the default sort for that dimension. "chrono" exists for Month
# alone: the column is free text ("Apr-25", "April", "04/2025"), so sorting it
# alphabetically puts August first — each month group is ordered by the
# earliest PO Date within it instead. See analytics._grouped.

DOMESTIC_DIMENSIONS = [
    {"name": "month",                "field": "month",                "label": "Month",                "order": "chrono"},
    {"name": "vendor",               "field": "vendor",               "label": "Vendor",               "order": "value"},
    {"name": "amended_head",         "field": "amended_head",         "label": CATEGORY_HEAD,        "order": "value"},
    {"name": "head",                 "field": "head",                 "label": "Head (un-amended)",    "order": "value"},
    {"name": "client",               "field": "client",               "label": "Client",               "order": "value"},
    {"name": "coll_no",              "field": "coll_no",              "label": "Buyer",                "order": "value"},
    {"name": "product_service",      "field": "product_service",      "label": "Product / Service",    "order": "value"},
    {"name": "exact_comodity",       "field": "exact_comodity",       "label": "Exact Comodity",       "order": "value"},
    {"name": "nego_by",              "field": "nego_by",              "label": "Nego. By",             "order": "value"},
    {"name": "nego_by_purchase",     "field": "nego_by_purchase",     "label": "Nego by Purchase",     "order": "value"},
    {"name": "potential_for_future", "field": "potential_for_future", "label": "Potential for Future", "order": "value"},
    {"name": "regularization",       "field": "regularization",       "label": "Regularization",       "order": "value"},
    {"name": "currency",             "field": "currency",             "label": "Currency",             "order": "value"},
    {"name": "uom",                  "field": "uom",                  "label": "UoM",                  "order": "value"},
]

SUBSIDIARIES_DIMENSIONS = [
    {"name": "month",        "field": "month",        "label": "Month",        "order": "chrono"},
    {"name": "country",      "field": "country",      "label": "Country",      "order": "value"},
    {"name": "vendor",       "field": "vendor",       "label": "Vendor",       "order": "value"},
    {"name": "product_name", "field": "product_name", "label": PRODUCT_NAME, "order": "value"},
    {"name": "currency",     "field": "currency",     "label": "Currency",     "order": "value"},
    {"name": "uom",          "field": "uom",          "label": "UoM",          "order": "value"},
]

# How a panel's groups may be sorted. "chrono" is not offered as a choice —
# it is what Month does by default and means nothing on any other dimension.
PANEL_ORDERS = [
    {"name": "value",  "label": "Highest order value"},
    {"name": "saving", "label": "Highest saving"},
    {"name": "rows",   "label": "Most records"},
    {"name": "name",   "label": "A – Z"},
]

# Every metric the endpoint returns on every group, so a panel can switch
# between them without another request. ``series`` names the key in a returned
# row; ``format`` tells the browser how to print it.
PANEL_METRICS = [
    {"name": "value",   "series": "value",   "label": TOTAL_ORDER_VALUE, "format": "money"},
    {"name": "saving",  "series": "saving",  "label": "Total Saving",      "format": "money"},
    {"name": "both",    "series": "both",    "label": "Order Value & Saving", "format": "money"},
    {"name": "percent", "series": "saving_in_percent", "label": SAVING_PERCENT, "format": "percent"},
    {"name": "rows",    "series": "rows",    "label": "Record count",      "format": "count"},
]

# Chart types a panel may be drawn as. ``multi`` says whether the type can
# show two series at once — a pie cannot, so choosing "Order Value & Saving"
# on a pie falls back to order value alone rather than drawing a nonsense
# chart. "table" is here deliberately: the Coll. No. summary was always a
# table because those are figures people read out, and a panel should be able
# to be one.
CHART_TYPES = [
    {"name": "column",   "label": "Column",          "icon": "fa-chart-column", "multi": True},
    {"name": "bar",      "label": "Horizontal bar",  "icon": "fa-chart-bar",    "multi": True},
    {"name": "line",     "label": "Line",            "icon": "fa-chart-line",   "multi": True},
    {"name": "area",     "label": "Area",            "icon": "fa-chart-area",   "multi": True},
    {"name": "pie",      "label": "Pie",             "icon": "fa-chart-pie",    "multi": False},
    {"name": "doughnut", "label": "Doughnut",        "icon": "fa-circle-notch", "multi": False},
    {"name": "table",    "label": "Table",           "icon": "fa-table",        "multi": True},
]

# How many groups a panel draws. None means "every one".
PANEL_LIMITS = [5, 10, 15, 20, 30, 50, None]

# The dashboard people get before they configure anything — the five panels
# the module has always had, expressed in the new vocabulary so that nothing
# is lost by the rewrite and "reset layout" has something to reset to.
DOMESTIC_DEFAULT_PANELS = [
    {"title": "Monthly trend", "dimension": "month", "metric": "both",
     "chart": "line", "limit": None, "order": "chrono", "wide": True},
    {"title": "Top vendors by order value", "dimension": "vendor",
     "metric": "value", "chart": "bar", "limit": 10, "order": "value"},
    {"title": "Category Head-wise share", "dimension": "amended_head",
     "metric": "value", "chart": "doughnut", "limit": 10, "order": "value"},
    {"title": "Product / Service breakdown", "dimension": "product_service",
     "metric": "both", "chart": "column", "limit": 10, "order": "value",
     "wide": True},
    {"title": "Buyer-wise summary", "dimension": "coll_no",
     "metric": "both", "chart": "table", "limit": None, "order": "value",
     "wide": True},
]

SUBSIDIARIES_DEFAULT_PANELS = [
    {"title": "Monthly trend", "dimension": "month", "metric": "both",
     "chart": "line", "limit": None, "order": "chrono", "wide": True},
    {"title": "Country-wise share", "dimension": "country", "metric": "value",
     "chart": "doughnut", "limit": 10, "order": "value"},
    {"title": "Top vendors by order value", "dimension": "vendor",
     "metric": "value", "chart": "bar", "limit": 10, "order": "value"},
    {"title": "Product-wise breakdown", "dimension": "product_name",
     "metric": "both", "chart": "column", "limit": 10, "order": "value",
     "wide": True},
    {"title": "Country-wise order value & saving", "dimension": "country",
     "metric": "both", "chart": "table", "limit": None, "order": "value",
     "wide": True},
]


def dimension_by_name(dimensions):
    return {d["name"]: d for d in dimensions}
