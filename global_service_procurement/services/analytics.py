"""
Global Service Procurement — dashboard aggregation
─────────────────────────────────────────────────────────────────────────────
One module for both dashboards, because both answer the same three questions
from differently-shaped sheets: what did we order, what did we save, and how
does that break down.

THE THREE CARDS
    Total Order Value = SUM("Total Order Value (INR)")
    Total Saving      = SUM("Total Saving (INR)")
    Saving in %       = Total Saving / Total Order Value x 100, two decimals

The percentage is recomputed from the two sums rather than averaged out of the
stored "Saving in %" column. Averaging a percentage over rows of unequal size
gives the wrong number — a 40% saving on a ₹2,000 order and a 1% saving on a
₹2,00,000 order is not a 20.5% saving — and the specification's formula says
so explicitly. The stored per-row column is still uploaded, displayed and
exported untouched; it is simply not what the card is built from.

MONTH ORDERING
"Month" is free text on both sheets ("Apr-25", "April", "04/2025"). Sorting it
alphabetically puts August first. Each month group is therefore ordered by the
earliest PO Date within it, which is the real chronology, with any group whose
rows carry no PO Date falling to the end in name order.

MEASURES
The purchase registers sum "Total Order Value (INR)" and "Total Saving
(INR)"; the lease registers sum columns with other names (ORIX "Total" and
"Total Saving", MIZZO "Final Rate Total" and "Saving"). Every function here
therefore takes an optional ``measures`` dict — ``value``, ``saving``,
``date`` (what orders Month chronologically) and ``extra`` (further sums a
panel may draw, ``{key: field}``) — and defaults to the purchase registers'
columns, so their callers pass nothing.

Aggregates are annotated under ``agg_*`` names, never under a bare "saving":
MIZZO has a column called ``saving``, and Django refuses an annotation that
shadows a field.
"""
import datetime as dt
from decimal import Decimal

from django.db.models import Count, Min, Sum

from ..columns import ORDER_VALUE_FIELD, SAVING_FIELD
from .excel import parse_date

TOP_N = 10

ZERO = Decimal("0")

DEFAULT_MEASURES = {
    "value": ORDER_VALUE_FIELD,
    "saving": SAVING_FIELD,
    "date": "po_date",
    "extra": {},
}


def _measures(measures):
    out = dict(DEFAULT_MEASURES)
    out.update(measures or {})
    return out


def _num(value):
    return value if value is not None else ZERO


def saving_percent(order_value, saving):
    """
    (saving / order value) x 100, rounded to two decimals.

    Returns None when there is nothing to divide by, so the caller can print a
    dash instead of a misleading 0.00%.
    """
    order_value = _num(order_value)
    if not order_value:
        return None
    return round(float(_num(saving)) / float(order_value) * 100, 2)


def cards(queryset, measures=None, sums=None):
    """
    The three header cards, for whatever the filters have left in scope.

    ``sums`` is a list of further columns to total — the lease registers'
    extra cards — returned as ``extra: {column: "total"}`` in the same one
    aggregate query.
    """
    m = _measures(measures)
    aggregates = {
        "agg_value": Sum(m["value"]),
        "agg_saving": Sum(m["saving"]),
        "agg_rows": Count("id"),
    }
    for field in sums or ():
        aggregates["agg_x_" + field] = Sum(field)
    totals = queryset.aggregate(**aggregates)

    order_value = _num(totals["agg_value"])
    saving = _num(totals["agg_saving"])
    out = {
        "total_order_value": str(order_value),
        "total_saving": str(saving),
        "saving_in_percent": saving_percent(order_value, saving),
        "row_count": totals["agg_rows"],
    }
    if sums:
        out["extra"] = {field: str(_num(totals["agg_x_" + field]))
                        for field in sums}
    return out


# ── Financial-year quarters ─────────────────────────────────────────────────

_MONTH_FORMATS = ("%b-%Y", "%b-%y", "%B-%Y", "%B-%y", "%b %Y", "%B %Y",
                  "%b'%y", "%m/%Y", "%m-%Y", "%Y-%m")

_QUARTER_MONTHS = ("Apr–Jun", "Jul–Sep", "Oct–Dec", "Jan–Mar")


def month_date(text):
    """ "Sep-2025" / "September 2025" / "09/2025" -> 1 Sep 2025, else None."""
    raw = str(text or "").strip()
    for fmt in _MONTH_FORMATS:
        try:
            return dt.datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def fy_quarter(when):
    """
    A date -> ``((fy_start, q), "Q2 FY25-26 (Jul–Sep)")`` for an April–March
    financial year, or ``(None, "Undated")``.
    """
    if when is None:
        return None, "Undated"
    start = when.year if when.month >= 4 else when.year - 1
    quarter = (when.month - 4) % 12 // 3 + 1
    return (start, quarter), "Q{} FY{:02d}-{:02d} ({})".format(
        quarter, start % 100, (start + 1) % 100, _QUARTER_MONTHS[quarter - 1])


def _quarter_rollup(queryset, field, m, order, limit, extra_keys):
    """
    Group by Month, then fold the months into financial-year quarters.

    Grouped on (Month, date) rather than Month alone so a row with a blank
    Month still lands in the quarter its own date says, rather than in a
    lump with every other blank-Month row. The result is a few dozen groups
    at most, so the fold and the sort are done here rather than in SQL.
    """
    annotations = {"agg_value": Sum(m["value"]), "agg_saving": Sum(m["saving"]),
                   "agg_rows": Count("id")}
    for key, column in extra_keys.items():
        annotations["agg_x_" + key] = Sum(column)

    buckets = {}
    for row in queryset.values(field, m["date"]).annotate(**annotations):
        when = month_date(row[field]) or row[m["date"]]
        sort_key, label = fy_quarter(when)
        bucket = buckets.setdefault(label, {
            "sort": sort_key, "name": label, "agg_value": ZERO,
            "agg_saving": ZERO, "agg_rows": 0,
            **{"agg_x_" + k: ZERO for k in extra_keys}})
        bucket["agg_value"] += _num(row["agg_value"])
        bucket["agg_saving"] += _num(row["agg_saving"])
        bucket["agg_rows"] += row["agg_rows"]
        for key in extra_keys:
            bucket["agg_x_" + key] += _num(row["agg_x_" + key])

    rows = list(buckets.values())
    if order == "chrono":
        rows.sort(key=lambda r: (r["sort"] is None, r["sort"] or (0, 0)))
    elif order == "name":
        rows.sort(key=lambda r: r["name"])
    else:
        metric = {"saving": "agg_saving", "rows": "agg_rows"}.get(order, "agg_value")
        rows.sort(key=lambda r: r[metric], reverse=True)
    return rows[:limit] if limit else rows


def _grouped(queryset, field, limit=None, order="value", labels=None,
             measures=None, blank_label=None, rollup=None):
    """
    Order value and saving grouped by one text column.

    Blank groups are dropped rather than shown as an empty bar — a missing
    Vendor is a data-quality problem for the grid to surface, not a vendor.

    ``order`` is one of:

        value   biggest order value first — what a "top N" panel means
        saving  biggest saving first
        rows    most records first
        name    alphabetical
        chrono  Month only: by the earliest PO Date in each group, because
                the column is free text and sorting it alphabetically puts
                August first

    Every ordering but "chrono" is done in SQL with the limit applied there,
    so a Vendor column with ten thousand distinct spellings still costs one
    indexed aggregate. "chrono" needs a second aggregate (the minimum PO Date
    per group) and is sorted in Python — safe because it is only ever used on
    Month, which has a few dozen groups at most, and because a NULL date has
    to fall to the end rather than to the beginning as SQL would put it.

    ``labels`` is an optional ``{UPPERCASED value: human name}`` map — the
    Coll. No. master, in the one place that uses it. Each row then carries a
    ``label`` beside its ``name``, so the Coll. No. summary can print
    "HKP" and "Hetal Keyur Patel" in separate columns rather than the browser
    having to join them and the chart tooltip having to split them apart
    again. It is "" when nothing is mapped to that value, which is also what
    every other breakdown sends.

    ``blank_label`` keeps the blank group instead of dropping it, under that
    name — ORIX's "Payment released" is blank exactly on the leases not yet
    paid, and a payment tracker that hid them would hide its own answer.

    ``rollup="quarter"`` folds Month groups into financial-year quarters; see
    _quarter_rollup.

    Every row also carries the ``measures["extra"]`` sums, by key.
    """
    m = _measures(measures)
    extra_keys = dict(m.get("extra") or {})

    if rollup == "quarter":
        rows = _quarter_rollup(queryset, field, m, order, limit, extra_keys)
    else:
        base = queryset
        if not blank_label:
            base = (base.exclude(**{field: ""})
                    .exclude(**{"{}__isnull".format(field): True}))
        annotations = {"agg_value": Sum(m["value"]),
                       "agg_saving": Sum(m["saving"]),
                       "agg_rows": Count("id")}
        for key, column in extra_keys.items():
            annotations["agg_x_" + key] = Sum(column)
        base = base.values(field).annotate(**annotations)

        if order == "chrono":
            rows = list(base.annotate(first_date=Min(m["date"])))
            # The two-part key keeps a date from ever being compared with a
            # string: groups with no PO Date at all test True first and are
            # then ordered among themselves by name.
            rows.sort(key=lambda r: (r["first_date"] is None,
                                     r["first_date"] or "",
                                     str(r[field] or "")))
            if limit:
                rows = rows[:limit]
        else:
            sort = {"value": "-agg_value", "saving": "-agg_saving",
                    "rows": "-agg_rows", "name": field}.get(order, "-agg_value")
            rows = base.order_by(sort, field)
            rows = list(rows[:limit] if limit else rows)
        for row in rows:
            row["name"] = row[field]
            if blank_label and row["name"] in ("", None):
                row["name"] = blank_label

    labels = labels or {}
    out = []
    for row in rows:
        item = {
            "name": row["name"],
            "label": labels.get(str(row["name"] or "").strip().upper(), ""),
            "value": str(_num(row["agg_value"])),
            "saving": str(_num(row["agg_saving"])),
            "saving_in_percent": saving_percent(row["agg_value"],
                                                row["agg_saving"]),
            "rows": row["agg_rows"],
        }
        for key in extra_keys:
            item[key] = str(_num(row["agg_x_" + key]))
        out.append(item)
    return out


def panel(queryset, dimension, order=None, limit=None, labels=None,
          measures=None):
    """
    One configured dashboard panel's data.

    A panel is "group by this dimension, ordered this way, capped here" — and
    every metric is returned on every group, whichever one the panel happens
    to be drawing. That is deliberate: switching a panel from Total Order
    Value to Total Saving, or from a pie to a table with both columns, is then
    a redraw in the browser rather than another round trip, which is what
    makes a page of independently-configured panels usable.

    ``dimension`` is a spec from columns.DOMESTIC_DIMENSIONS /
    SUBSIDIARIES_DIMENSIONS — resolved by the caller, never a raw string off
    the query string. See the note on that list.

    ``cards`` is scoped to this panel's own filters, so a panel that has been
    given its own filter can show what *it* is looking at rather than
    borrowing the page's headline figures.
    """
    order = order or dimension.get("order") or "value"
    options = {"labels": labels, "measures": measures,
               "blank_label": dimension.get("blank_label"),
               "rollup": dimension.get("rollup")}
    rows = _grouped(queryset, dimension["field"], limit=limit, order=order,
                    **options)

    # How many groups exist before the cap, so a panel showing the top 10
    # of 240 vendors can say so instead of implying there are only 10.
    if options["rollup"] or options["blank_label"]:
        group_count = (len(rows) if not limit else
                       len(_grouped(queryset, dimension["field"], order=order,
                                    **options)))
    else:
        group_count = (queryset
                       .exclude(**{dimension["field"]: ""})
                       .exclude(**{"{}__isnull".format(dimension["field"]): True})
                       .values(dimension["field"]).distinct().count())
    return {
        "dimension": dimension["name"],
        "label": dimension["label"],
        "order": order,
        "limit": limit,
        "rows": rows,
        "cards": cards(queryset, measures),
        "group_count": group_count,
    }


def monthly(queryset):
    """
    Total Order Value and Total Saving per Month, in date order.

    A thin shim over _grouped's "chrono" ordering — kept because the payload
    key is ``label`` here rather than ``name``, which is what the monthly
    chart has always read.
    """
    return [{
        "label": row["name"],
        "value": row["value"],
        "saving": row["saving"],
    } for row in _grouped(queryset, "month", order="chrono")]


def domestic_dashboard(queryset, coll_names=None):
    """
    Everything the Domestic Purchase dashboard draws.

    Mirrors the Grocery dashboard's payload shape — one call, one object, the
    page renders it and nothing else fetches.

    ``coll_names`` is coll_master.name_map(), passed in by the view rather
    than fetched here: this module aggregates, and reaching into another
    table for a display name would make every dashboard test depend on the
    User Master. A caller that omits it gets the codes alone, which is what
    the summary showed before names existed.
    """
    return {
        "cards": cards(queryset),
        "monthly": monthly(queryset),
        "top_vendors": _grouped(queryset, "vendor", TOP_N),
        # Amended Head, not Head — see the note on DOMESTIC_FILTERS. Blank
        # amended heads are dropped by _grouped along with every other blank
        # group, which is the behaviour that makes "unclassified" visible as a
        # gap between this chart's total and the card above it.
        "head_breakdown": _grouped(queryset, "amended_head", TOP_N),
        "product_breakdown": _grouped(queryset, "product_service", TOP_N),
        "coll_no_summary": _grouped(queryset, "coll_no", labels=coll_names),
    }


def subsidiaries_dashboard(queryset):
    """Everything the Subsidiaries Purchase dashboard draws."""
    return {
        "cards": cards(queryset),
        "monthly": monthly(queryset),
        "country_breakdown": _grouped(queryset, "country"),
        "top_vendors": _grouped(queryset, "vendor", TOP_N),
        "product_breakdown": _grouped(queryset, "product_name", TOP_N),
    }


def filter_options(queryset, filters, label_maps=None):
    """
    Distinct values for each filter dropdown, over the *unfiltered* scope the
    caller passes in.

    Sorted by value rather than frequency so the list is scannable, and
    capped: a vendor column with ten thousand distinct spellings would
    otherwise ship ten thousand <option> tags to the browser.

    ``label_maps`` is ``{filter name: {UPPERCASED value: human name}}`` — in
    practice the Coll. No. master, so the Coll. No. dropdown can read
    "HKP — Hetal Keyur Patel". The names travel in a separate ``labels`` key
    rather than being folded into the values, because the value is what the
    browser sends back as ``?coll_no=HKP`` and it has to stay the bare code:
    a saved link must not stop working because somebody was renamed in the
    master, and the API filters the register on the code.

    Only the values actually present in scope are labelled — the dropdown
    lists what the register holds, so offering a code with no rows behind it
    would offer a filter that can only ever return nothing.

    (``labels`` is a reserved key in the response for that reason; no filter
    in columns.py is named that, and none should be.)
    """
    out, labels = {}, {}
    for spec in filters:
        field = spec["field"]
        values = list(queryset
                      .exclude(**{field: ""})
                      .exclude(**{"{}__isnull".format(field): True})
                      .order_by(field)
                      .values_list(field, flat=True)
                      .distinct()[:1000])
        # A filter that can select the blank rows offers them under their
        # label, last — views_api._apply_filters maps the label back to "".
        blank_label = spec.get("blank_label")
        if blank_label and queryset.filter(**{field: ""}).exists():
            values.append(blank_label)
        out[spec["name"]] = values

        mapping = (label_maps or {}).get(spec["name"])
        if not mapping:
            continue
        named = {}
        for value in values:
            name = mapping.get(str(value or "").strip().upper())
            if name:
                named[value] = name
        if named:
            labels[spec["name"]] = named

    out["labels"] = labels
    return out


# ── Lease lifecycle ─────────────────────────────────────────────────────────

def _stage_date(value):
    """
    A lifecycle cell -> a date, or None when the stage has not happened.

    MIZZO keeps these as text: "29.01.2026", "Pending", and occasionally two
    dates for a split delivery ("10.05.2026, 15.05.2026"), where the later one
    is when the stage finished. Anything unreadable counts as not reached.
    """
    if value in (None, ""):
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    parts = [p.strip() for p in str(value).replace(";", ",").split(",")]
    found = []
    for part in parts:
        try:
            parsed = parse_date(part)
        except ValueError:
            parsed = None
        if parsed:
            found.append(parsed)
    return max(found) if found else None


def stage_timeline(queryset, stages):
    """
    How far each lease has got, and how long each step takes.

    ``stages`` is an ordered list of ``{field, label}`` — PO, Invoice,
    Delivery, Payment. For each stage: how many leases in scope have reached
    it, and how many are still waiting. Between consecutive stages: the
    average number of days, over the leases that carry both dates.

    Read row by row rather than aggregated in SQL because MIZZO stores the
    dates as text. A lease register is hundreds of rows, not millions.
    """
    fields = [s["field"] for s in stages]
    reached = [0] * len(stages)
    gaps = [[] for _ in stages[1:]]
    total = 0

    for values in queryset.values_list(*fields).iterator(chunk_size=2000):
        total += 1
        dates = [_stage_date(v) for v in values]
        for index, when in enumerate(dates):
            if when:
                reached[index] += 1
        for index in range(len(stages) - 1):
            start, end = dates[index], dates[index + 1]
            if start and end:
                gaps[index].append((end - start).days)

    return {
        "total": total,
        "stages": [{
            "field": stage["field"],
            "label": stage["label"],
            "reached": reached[index],
            "pending": total - reached[index],
        } for index, stage in enumerate(stages)],
        "gaps": [{
            "from": stages[index]["label"],
            "to": stages[index + 1]["label"],
            "avg_days": (round(sum(days) / len(days), 1) if days else None),
            "samples": len(days),
        } for index, days in enumerate(gaps)],
    }
