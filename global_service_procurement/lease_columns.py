"""
Global Service Procurement — Lease Management column specifications
─────────────────────────────────────────────────────────────────────────────
The two lease registers, ORIX and MIZZO (Mizuho), in the same vocabulary as
columns.py — a list of ``{header, field, type, width}`` that the model, the
grid, the upload validator, the blank template and the export all read.

EVERY HEADER IS THE SOURCE WORKBOOK'S OWN SPELLING
Typos ("Intial", "Leas"), trailing spaces ("PR ", "Asset "), the double space
in MIZZO's "4  Qtr in a year", "GST@18%" and camelCase "vendorAddress" are all
kept exactly: the point of the template is that a user can upload the sheet
they already have without retyping a header. The upload's header comparison
(columns.normalise_header) forgives whitespace and case only, so "PR" and
"PR " both match, and nothing else is loosened.

THE MIZZO SHEET HAS FOUR COLUMNS WITHOUT A NAME OF THEIR OWN
Columns 24 and 25 carry data under an empty header, and columns 26 and 27
repeat col 21's "Final Rate (Each Qty)". The defaults the specification asks
for are applied here and in services/lease_import.py:

  * the two blank headers are read positionally — the first and second blank
    header straight after "Saving" — and are named "Saving In %" and
    "Total Saving (Actual)" in the template;
  * the repeated "Final Rate (Each Qty)" keeps its original header on screen
    and in the template, and is told apart by occurrence: the second one in
    the row is final_rate_each_qty_2, the third final_rate_each_qty_3.
    ``match`` is the key the reader resolves an occurrence to.

The business owner (Meril procurement) still has to confirm the meaning of
those four columns before go-live; ``note`` carries that on the upload screen
and into the template, so it is not a decision taken silently.

``datelike`` marks a text column that usually holds a date. MIZZO's Invoice,
Delivery and Payment Date mix real dates with "Pending" and
"10.05.2026, 15.05.2026", so they are stored as text — a DATE column would
reject those rows outright. A real Excel date in such a column is written as
DD.MM.YYYY, the spelling the rest of the column already uses.
"""
from .columns import PANEL_METRICS

# ── ORIX Lease (44 columns, in source order) ────────────────────────────────

ORIX_COLUMNS = [
    {"header": "SR.NO",                        "field": "sr_no",                          "type": "int",      "width": 8},
    {"header": "MLA No.",                      "field": "mla_no",                         "type": "text",     "width": 18},
    {"header": "MLA Date",                     "field": "mla_date",                       "type": "date",     "width": 13},
    {"header": "Order No",                     "field": "order_no",                       "type": "text",     "width": 14},
    {"header": "PI no.",                       "field": "pi_no",                          "type": "text",     "width": 18},
    {"header": "Vendor Name",                  "field": "vendor_name",                    "type": "text",     "width": 30},
    {"header": "Invoice No.",                  "field": "invoice_no",                     "type": "text",     "width": 18},
    {"header": "Invoice Date",                 "field": "invoice_date",                   "type": "date",     "width": 13},
    {"header": "MONTH",                        "field": "month",                          "type": "text",     "width": 11},
    {"header": "Year",                         "field": "year",                           "type": "text",     "width": 11},
    {"header": "Lessee Name",                  "field": "lessee_name",                    "type": "text",     "width": 34},
    {"header": "PR ",                          "field": "pr",                             "type": "text",     "width": 12},
    {"header": "PO",                           "field": "po",                             "type": "text",     "width": 13},
    {"header": "MAKE",                         "field": "make",                           "type": "text",     "width": 28},
    {"header": "Type",                         "field": "type",                           "type": "text",     "width": 13},
    {"header": "QTY-1",                        "field": "qty_1",                          "type": "decimal",  "width": 8},
    {"header": "Intial Rate",                  "field": "intial_rate",                    "type": "decimal",  "width": 13},
    {"header": "Total rate",                   "field": "total_rate",                     "type": "decimal",  "width": 14},
    {"header": "Final Rate (Each Qty)",        "field": "final_rate_each_qty",            "type": "decimal",  "width": 14},
    {"header": "Total",                        "field": "total",                          "type": "decimal",  "width": 14},
    {"header": "Total Saving/unit",            "field": "total_saving_per_unit",          "type": "decimal",  "width": 13},
    {"header": "Total Saving",                 "field": "total_saving",                   "type": "decimal",  "width": 13},
    {"header": "Saving In %",                  "field": "saving_in_percent",              "type": "decimal",  "width": 10},
    {"header": "Lease for One Year",           "field": "lease_for_one_year",             "type": "decimal",  "width": 14},
    {"header": "Total Saving (Actual +Lease)", "field": "total_saving_actual_plus_lease", "type": "decimal",  "width": 16},
    {"header": "Leas SAVING (3 Years)",        "field": "leas_saving_3_years",            "type": "decimal",  "width": 14},
    {"header": "Base Cost",                    "field": "base_cost",                      "type": "decimal",  "width": 14},
    {"header": "GST",                          "field": "gst",                            "type": "decimal",  "width": 13},
    {"header": "Gross Cost",                   "field": "gross_cost",                     "type": "decimal",  "width": 14},
    {"header": "SD",                           "field": "sd",                             "type": "decimal",  "width": 12},
    {"header": "rental",                       "field": "rental",                         "type": "decimal",  "width": 12},
    {"header": "GST On rental",                "field": "gst_on_rental",                  "type": "decimal",  "width": 12},
    {"header": "rental inclu of Taxes (QTR)",  "field": "rental_inclu_of_taxes_qtr",      "type": "decimal",  "width": 15},
    {"header": "4 Qtr in a year",              "field": "four_qtr_in_a_year",             "type": "decimal",  "width": 14},
    {"header": "12 Qtr in a year",             "field": "twelve_qtr_in_a_year",           "type": "decimal",  "width": 14},
    {"header": "Stamping Amount",              "field": "stamping_amount",                "type": "decimal",  "width": 12},
    {"header": "Po date",                      "field": "po_date",                        "type": "date",     "width": 13},
    {"header": "DM No",                        "field": "dm_no",                          "type": "text",     "width": 18},
    {"header": "Delivery date",                "field": "delivery_date",                  "type": "date",     "width": 13},
    {"header": "Payment released",             "field": "payment_released",               "type": "text",     "width": 17},
    {"header": "Release Date",                 "field": "release_date",                   "type": "date",     "width": 13},
    {"header": "Stamp legal clarity",          "field": "stamp_legal_clarity",            "type": "longtext", "width": 40},
    {"header": "Remarks",                      "field": "remarks",                        "type": "longtext", "width": 20},
    {"header": "Delivery Address",             "field": "delivery_address",               "type": "longtext", "width": 40},
]

# ── MIZZO Lease (41 columns, in source order) ───────────────────────────────

_MIZZO_CONFIRM = ("Pending confirmation from Meril procurement before "
                  "go-live.")

MIZZO_COLUMNS = [
    {"header": "SR.NO",                       "field": "sr_no",                     "type": "int",      "width": 8},
    {"header": "PO Date",                     "field": "po_date",                   "type": "date",     "width": 13},
    {"header": "Month",                       "field": "month",                     "type": "text",     "width": 11},
    {"header": "Year",                        "field": "year",                      "type": "text",     "width": 11},
    {"header": "PO -Order No",                "field": "po_order_no",               "type": "text",     "width": 22},
    {"header": "PR Date",                     "field": "pr_date",                   "type": "date",     "width": 13},
    {"header": "PR No",                       "field": "pr_no",                     "type": "text",     "width": 22},
    {"header": "Lessee Name",                 "field": "lessee_name",               "type": "text",     "width": 34},
    {"header": "Meril PR",                    "field": "meril_pr",                  "type": "text",     "width": 12},
    {"header": "Meril PO",                    "field": "meril_po",                  "type": "text",     "width": 13},
    {"header": "Vendor Name",                 "field": "vendor_name",               "type": "text",     "width": 30},
    {"header": "Invoice No.",                 "field": "invoice_no",                "type": "text",     "width": 22},
    {"header": "Invoice Date",                "field": "invoice_date",              "type": "text",     "width": 13, "datelike": True},
    {"header": "Delivery Date",               "field": "delivery_date",             "type": "text",     "width": 13, "datelike": True},
    {"header": "Payment Date",                "field": "payment_date",              "type": "text",     "width": 13, "datelike": True},
    {"header": "Asset ",                      "field": "asset",                     "type": "text",     "width": 22},
    {"header": "Description",                 "field": "description",               "type": "text",     "width": 26},
    {"header": "QTY-1",                       "field": "qty_1",                     "type": "decimal",  "width": 8},
    {"header": "Intial Rate",                 "field": "intial_rate",               "type": "decimal",  "width": 13},
    {"header": "Intial Rate total",           "field": "intial_rate_total",         "type": "decimal",  "width": 14},
    {"header": "Final Rate (Each Qty)",       "field": "final_rate_each_qty",       "type": "decimal",  "width": 14},
    {"header": "Final Rate Total",            "field": "final_rate_total",          "type": "decimal",  "width": 14},
    {"header": "Saving",                      "field": "saving",                    "type": "decimal",  "width": 13},
    {"header": "Saving In %",                 "field": "saving_in_percent",         "type": "decimal",  "width": 10,
     "note": "Blank header in the source sheet (col 24) — read as the first "
             "unnamed column after Saving. " + _MIZZO_CONFIRM},
    {"header": "Total Saving (Actual)",       "field": "total_saving_actual",       "type": "decimal",  "width": 14,
     "note": "Blank header in the source sheet (col 25) — read as the second "
             "unnamed column after Saving. " + _MIZZO_CONFIRM},
    {"header": "Final Rate (Each Qty)",       "field": "final_rate_each_qty_2",     "type": "decimal",  "width": 14,
     "match": "Final Rate (Each Qty) [2]",
     "note": "Second “Final Rate (Each Qty)” in the row (col 26) — often "
             "blank or a dash. " + _MIZZO_CONFIRM},
    {"header": "Final Rate (Each Qty)",       "field": "final_rate_each_qty_3",     "type": "decimal",  "width": 14,
     "match": "Final Rate (Each Qty) [3]",
     "note": "Third “Final Rate (Each Qty)” in the row (col 27) — often "
             "blank or a dash. " + _MIZZO_CONFIRM},
    {"header": "Lease 3 Years",               "field": "lease_3_years",             "type": "decimal",  "width": 14},
    {"header": "Base Amt",                    "field": "base_amt",                  "type": "decimal",  "width": 14},
    {"header": "GST@18%",                     "field": "gst_18_percent",            "type": "decimal",  "width": 13},
    {"header": "Gross Cost",                  "field": "gross_cost",                "type": "decimal",  "width": 14},
    {"header": "RS NO",                       "field": "rs_no",                     "type": "text",     "width": 12},
    {"header": "Interim Rental",              "field": "interim_rental",            "type": "decimal",  "width": 13},
    {"header": "GST on Interim",              "field": "gst_on_interim",            "type": "decimal",  "width": 12},
    {"header": "Interim Incl of taxes",       "field": "interim_incl_of_taxes",     "type": "decimal",  "width": 14},
    {"header": "rental",                      "field": "rental",                    "type": "decimal",  "width": 12},
    {"header": "GST On rental",               "field": "gst_on_rental",             "type": "decimal",  "width": 12},
    {"header": "rental inclu of Taxes (QTR)", "field": "rental_inclu_of_taxes_qtr", "type": "decimal",  "width": 15},
    {"header": "4  Qtr in a year",            "field": "four_qtr_in_a_year",        "type": "decimal",  "width": 14},
    {"header": "Stamping Amount",             "field": "stamping_amount",           "type": "decimal",  "width": 12},
    {"header": "vendorAddress",               "field": "vendor_address",            "type": "longtext", "width": 40},
]

# The unnamed MIZZO columns, by position: the blank header cells straight
# after "Saving" are these, in this order. See services/lease_import.py.
MIZZO_BLANK_AFTER = {"Saving": ["Saving In %", "Total Saving (Actual)"]}


# ═══════════════════════════════════════════════════════════════════════════
# DASHBOARD MEASURES
# ═══════════════════════════════════════════════════════════════════════════
#
# What the three primary cards sum on each register — the lease sheets do not
# spell them "Total Order Value (INR)" and "Total Saving (INR)" the way the
# purchase registers do.
#
#   ORIX   Total Order Value = SUM(Total)            Total Saving = SUM(Total Saving)
#   MIZZO  Total Order Value = SUM(Final Rate Total) Total Saving = SUM(Saving)
#
# ``date`` is what orders a free-text Month chronologically (analytics._grouped).
# ``extra`` is the further per-group sums a panel may draw, keyed by the name
# the endpoint returns them under.

ORIX_MEASURES = {
    "value": "total",
    "saving": "total_saving",
    "date": "po_date",
    "extra": {
        "rental_qtr": "rental_inclu_of_taxes_qtr",
        "annual_rental": "four_qtr_in_a_year",
        "lease_value": "twelve_qtr_in_a_year",
        "gross_cost": "gross_cost",
    },
}

MIZZO_MEASURES = {
    "value": "final_rate_total",
    "saving": "saving",
    "date": "po_date",
    "extra": {
        "rental_qtr": "rental_inclu_of_taxes_qtr",
        "annual_rental": "four_qtr_in_a_year",
        "lease_value": "lease_3_years",
        "gross_cost": "gross_cost",
    },
}

# ── Lease-specific cards, after the primary three ───────────────────────────
#
# ``key`` is the column summed (returned under cards.extra[key]); the special
# key "row_count" is the record count the primary cards already carry.

ORIX_CARDS = [
    {"key": "twelve_qtr_in_a_year", "label": "Total Lease Value (3 Years)",
     "icon": "fas fa-file-contract", "tone": "purple", "format": "money"},
    {"key": "four_qtr_in_a_year", "label": "Annual Rental Commitment",
     "icon": "fas fa-calendar-check", "tone": "blue", "format": "money"},
    {"key": "gross_cost", "label": "Total Gross Cost",
     "icon": "fas fa-coins", "tone": "slate", "format": "money"},
    {"key": "stamping_amount", "label": "Total Stamping Amount",
     "icon": "fas fa-stamp", "tone": "amber", "format": "money"},
    {"key": "row_count", "label": "Active Leases (Count)",
     "icon": "fas fa-laptop", "tone": "teal", "format": "count"},
]

MIZZO_CARDS = [
    {"key": "lease_3_years", "label": "Total Lease Value (3 Years)",
     "icon": "fas fa-file-contract", "tone": "purple", "format": "money"},
    {"key": "four_qtr_in_a_year", "label": "Annual Rental Commitment",
     "icon": "fas fa-calendar-check", "tone": "blue", "format": "money"},
    {"key": "gross_cost", "label": "Total Gross Cost",
     "icon": "fas fa-coins", "tone": "slate", "format": "money"},
    {"key": "interim_incl_of_taxes", "label": "Total Interim Rental (incl Taxes)",
     "icon": "fas fa-hourglass-half", "tone": "navy", "format": "money"},
    {"key": "stamping_amount", "label": "Total Stamping Amount",
     "icon": "fas fa-stamp", "tone": "amber", "format": "money"},
    {"key": "row_count", "label": "Active Leases (Count)",
     "icon": "fas fa-laptop", "tone": "teal", "format": "count"},
]


def card_sum_fields(cards):
    """The columns the lease cards sum — everything but the record count."""
    return [c["key"] for c in cards if c["key"] != "row_count"]


# ── Filters (top bar, in the specification's order) ─────────────────────────
#
# Financial Year first — it is also the quick selector on the dashboard's
# filter card. ``blank_label`` lets a filter select the rows whose value is
# empty: an ORIX row with no "Payment released" entry is exactly the row a
# payment tracker exists to find, so "Not released" has to be choosable.

NOT_RELEASED = "Not released"

ORIX_FILTERS = [
    {"name": "year",             "field": "year",             "label": "Financial Year"},
    {"name": "month",            "field": "month",            "label": "MONTH"},
    {"name": "lessee_name",      "field": "lessee_name",      "label": "Lessee Name"},
    {"name": "vendor_name",      "field": "vendor_name",      "label": "Vendor Name"},
    {"name": "type",             "field": "type",             "label": "Type"},
    {"name": "make",             "field": "make",             "label": "MAKE"},
    {"name": "payment_released", "field": "payment_released", "label": "Payment released",
     "blank_label": NOT_RELEASED},
]

MIZZO_FILTERS = [
    {"name": "year",        "field": "year",        "label": "Financial Year"},
    {"name": "month",       "field": "month",       "label": "Month"},
    {"name": "lessee_name", "field": "lessee_name", "label": "Lessee Name"},
    {"name": "vendor_name", "field": "vendor_name", "label": "Vendor Name"},
    {"name": "asset",       "field": "asset",       "label": "Asset"},
]


# ── Chart dimensions — the same closed list columns.py explains ─────────────
#
# ``rollup: "quarter"`` groups by Month and then folds the months into
# financial-year quarters (Apr–Jun is Q1), so the quarterly rental view needs
# no column the sheet does not have. ``order: "name"`` on Year puts 2025-2026
# before 2026-2027.

ORIX_DIMENSIONS = [
    {"name": "month",            "field": "month",            "label": "MONTH",             "order": "chrono"},
    {"name": "quarter",          "field": "month",            "label": "Quarter (FY)",      "order": "chrono", "rollup": "quarter"},
    {"name": "year",             "field": "year",             "label": "Financial Year",    "order": "name"},
    {"name": "vendor_name",      "field": "vendor_name",      "label": "Vendor Name",       "order": "value"},
    {"name": "lessee_name",      "field": "lessee_name",      "label": "Lessee Name",       "order": "value"},
    {"name": "type",             "field": "type",             "label": "Type",              "order": "value"},
    {"name": "make",             "field": "make",             "label": "MAKE",              "order": "value"},
    {"name": "payment_released", "field": "payment_released", "label": "Payment released",  "order": "rows",
     "blank_label": NOT_RELEASED},
    {"name": "mla_no",           "field": "mla_no",           "label": "MLA No.",           "order": "value"},
]

MIZZO_DIMENSIONS = [
    {"name": "month",       "field": "month",       "label": "Month",          "order": "chrono"},
    {"name": "quarter",     "field": "month",       "label": "Quarter (FY)",   "order": "chrono", "rollup": "quarter"},
    {"name": "year",        "field": "year",        "label": "Financial Year", "order": "name"},
    {"name": "vendor_name", "field": "vendor_name", "label": "Vendor Name",    "order": "value"},
    {"name": "lessee_name", "field": "lessee_name", "label": "Lessee Name",    "order": "value"},
    {"name": "asset",       "field": "asset",       "label": "Asset",          "order": "value"},
    {"name": "description", "field": "description", "label": "Description",    "order": "value"},
]

# The panel metrics of the purchase dashboards, plus the lease sums a panel
# may draw. ``extra`` tells the browser the series is one of analytics'
# per-register extras rather than order value or saving.
LEASE_PANEL_METRICS = PANEL_METRICS + [
    {"name": "rental_qtr", "series": "rental_qtr",
     "label": "rental inclu of Taxes (QTR)", "format": "money", "extra": True},
    {"name": "annual_rental", "series": "annual_rental",
     "label": "Annual rental (4 Qtr)", "format": "money", "extra": True},
    {"name": "lease_value", "series": "lease_value",
     "label": "Lease value (3 Years)", "format": "money", "extra": True},
    {"name": "gross_cost", "series": "gross_cost",
     "label": "Gross Cost", "format": "money", "extra": True},
]

ORIX_DEFAULT_PANELS = [
    {"title": "Monthly trend", "dimension": "month", "metric": "both",
     "chart": "line", "limit": None, "order": "chrono", "wide": True},
    {"title": "Financial Year comparison", "dimension": "year", "metric": "both",
     "chart": "column", "limit": None, "order": "name"},
    {"title": "Top 10 vendors by order value", "dimension": "vendor_name",
     "metric": "value", "chart": "bar", "limit": 10, "order": "value"},
    {"title": "Lessee-wise breakdown", "dimension": "lessee_name",
     "metric": "value", "chart": "pie", "limit": 10, "order": "value"},
    {"title": "Type-wise breakdown", "dimension": "type", "metric": "value",
     "chart": "doughnut", "limit": 10, "order": "value"},
    {"title": "MAKE-wise breakdown", "dimension": "make", "metric": "value",
     "chart": "bar", "limit": 10, "order": "value"},
    {"title": "Payment status tracker", "dimension": "payment_released",
     "metric": "rows", "chart": "column", "limit": None, "order": "rows"},
    {"title": "Quarterly rental commitment", "dimension": "quarter",
     "metric": "rental_qtr", "chart": "column", "limit": None,
     "order": "chrono"},
]

MIZZO_DEFAULT_PANELS = [
    {"title": "Monthly trend", "dimension": "month", "metric": "both",
     "chart": "line", "limit": None, "order": "chrono", "wide": True},
    {"title": "Financial Year comparison", "dimension": "year", "metric": "both",
     "chart": "column", "limit": None, "order": "name"},
    {"title": "Top 10 vendors by order value", "dimension": "vendor_name",
     "metric": "value", "chart": "bar", "limit": 10, "order": "value"},
    {"title": "Lessee-wise breakdown", "dimension": "lessee_name",
     "metric": "value", "chart": "pie", "limit": 10, "order": "value"},
    {"title": "Asset-wise breakdown", "dimension": "asset", "metric": "value",
     "chart": "doughnut", "limit": 10, "order": "value"},
    {"title": "Quarterly rental commitment", "dimension": "quarter",
     "metric": "rental_qtr", "chart": "column", "limit": None,
     "order": "chrono"},
    {"title": "Description-wise summary", "dimension": "description",
     "metric": "both", "chart": "table", "limit": 20, "order": "value",
     "wide": True},
]


# ── The lease lifecycle strip ───────────────────────────────────────────────
#
# PO → Invoice → Delivery → Payment, as a count of leases that reached each
# stage and the average days between stages. ORIX records payment as a
# status plus a Release Date; MIZZO as a Payment Date. See
# analytics.stage_timeline.

ORIX_STAGES = [
    {"field": "po_date",       "label": "PO raised"},
    {"field": "invoice_date",  "label": "Invoiced"},
    {"field": "delivery_date", "label": "Delivered"},
    {"field": "release_date",  "label": "Payment released"},
]

MIZZO_STAGES = [
    {"field": "po_date",       "label": "PO raised"},
    {"field": "invoice_date",  "label": "Invoiced"},
    {"field": "delivery_date", "label": "Delivered"},
    {"field": "payment_date",  "label": "Paid"},
]


# ── Upload ──────────────────────────────────────────────────────────────────
#
# Unlike the purchase registers, a lease register has a stable row identity,
# and the natural workflow is re-uploading the same running workbook each
# month — so the upload upserts rather than duplicating the totals. Both keys
# were checked against the reference workbook: ORIX's Order No is unique
# across 106 rows in both years, MIZZO's PO -Order No + Description across 80.
# (MIZZO's Meril PO would be tidier but is blank on pending rows, and a key
# that fills in later is a key that duplicates the row when it does.)

ORIX_KEY = ("order_no",)
MIZZO_KEY = ("po_order_no", "description")

# Sheet names the upload takes, case-insensitively.
ORIX_SHEET_WORDS = ("orix",)
MIZZO_SHEET_WORDS = ("mizzo", "mizuho")
