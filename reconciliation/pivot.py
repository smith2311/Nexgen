"""
reconciliation/pivot.py — the filing-summary pivot.
=============================================================================
Reproduces the structure of the "Dashboard" pivot in the source workbook,
computed live from whatever is in the database:

    EntityGstin → Segment → GSTR1 → Reason Remarks → DocumentType
    values: count of documents, and the GST / E-Invoice / E-Way Bill totals
    with a subtotal band at the GSTR1, Segment and Entity levels, then a
    Grand Total.

The reference sheet itself turned out to be a stale, disconnected pivot cache —
sourced from a deleted tab with a different GSTIN and a different row count —
so only its *shape* is reused here. Every number below is computed from live
records.

SQL Server got this shape from ``GROUP BY ROLLUP``. Postgres has ROLLUP too,
but going through raw SQL would put the dashboard's filters on a second,
hand-written code path beside the one the records grid uses, and those two
drift. Instead one ordinary grouped query returns the detail rows and the
subtotal bands are folded in as the rows are walked — the same output, built
from the same queryset the rest of the module filters.

``build_pivot`` returns structured rows, not markup. The screen renders them
as HTML and the export writes them into a real .xlsx; sharing the computation
means the two can differ in styling but never in numbers.
"""
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Count, F, Max, Min, Q, Sum

from .classify import AMOUNT_TOLERANCE

ZERO = Decimal("0")

# Row kinds, in increasing order of how much they aggregate.
DETAIL = "detail"
GSTR1_TOTAL = "gstr1_total"
SEGMENT_TOTAL = "segment_total"
ENTITY_TOTAL = "entity_total"
GRAND_TOTAL = "grand_total"

# Which kinds a merged cell at each level is allowed to span. A GSTR1 label
# covers only its own detail rows; a Segment label carries on through the GSTR1
# subtotal bands beneath it; an Entity label carries on through those and the
# Segment bands too. Getting this wrong makes the vendor's name stop after its
# first subtotal instead of spanning its whole block.
_GSTR1_SPANS = (DETAIL,)
_SEGMENT_SPANS = (DETAIL, GSTR1_TOTAL)
_ENTITY_SPANS = (DETAIL, GSTR1_TOTAL, SEGMENT_TOTAL)
_SPAN_LEVELS = (
    ("gstr1_span", _GSTR1_SPANS, ("entity", "segment", "gstr1")),
    ("segment_span", _SEGMENT_SPANS, ("entity", "segment")),
    ("entity_span", _ENTITY_SPANS, ("entity",)),
)


@dataclass
class PivotRow:
    kind: str
    entity: str = ""
    segment: str = ""
    gstr1: str = ""
    reason: str = ""
    doc_type: str = ""
    doc_count: int = 0
    gst: Decimal = ZERO
    einv: Decimal = ZERO
    ewb: Decimal = ZERO
    missing_gst: bool = False
    missing_einv: bool = False
    missing_ewb: bool = False
    # 0 means "this row is covered by a merge that started above it".
    entity_span: int = 0
    segment_span: int = 0
    gstr1_span: int = 0

    @property
    def label(self):
        """The text a subtotal band shows in its merged left-hand cell."""
        if self.kind == GSTR1_TOTAL:
            return f"{self.gstr1 or '—'} Total"
        if self.kind == SEGMENT_TOTAL:
            return f"{self.segment or '—'} Total"
        if self.kind == ENTITY_TOTAL:
            return f"{self.entity or '—'} Total"
        if self.kind == GRAND_TOTAL:
            return "Grand Total"
        return ""

    @property
    def drill_level(self):
        """How many of ``GROUP_FIELDS`` identify this row, outermost first.

        The cell drill-down sends exactly this many levels: a detail row is
        pinned by all five, a section band by three, the grand total by none
        (it is the whole filtered scope). Kept here so the template does not
        have to map row kinds to depths itself.
        """
        return {
            DETAIL: 5,
            GSTR1_TOTAL: 3,
            SEGMENT_TOTAL: 2,
            ENTITY_TOTAL: 1,
            GRAND_TOTAL: 0,
        }.get(self.kind, 0)

    @property
    def label_colspan(self):
        """How many of the five label columns the band's merged cell covers."""
        return {
            GSTR1_TOTAL: 3,
            SEGMENT_TOTAL: 4,
            ENTITY_TOTAL: 5,
            GRAND_TOTAL: 5,
        }.get(self.kind, 0)

    @property
    def label_start_column(self):
        """Which of the five label columns the band's merged cell actually
        begins in, 1-based.

        HTML works this out for itself: a row sitting under a ``rowspan`` has
        those columns already occupied, so a ``colspan`` cell in it simply
        starts at the first free one. A spreadsheet does not — writing into a
        cell another merge already owns is an error — so the same arithmetic is
        stated here, and the export reads it off.

        It is always the mirror of ``label_colspan``, because every band ends at
        column 5: a GSTR1 band sits under both the vendor and segment merges and
        starts at 3, a Segment band sits under the vendor merge and starts at 2,
        and the Entity and Grand bands start at 1 with nothing above them.
        """
        return {
            GSTR1_TOTAL: 3,
            SEGMENT_TOTAL: 2,
            ENTITY_TOTAL: 1,
            GRAND_TOTAL: 1,
        }.get(self.kind, 0)


@dataclass
class _Bucket:
    doc_count: int = 0
    gst: Decimal = field(default_factory=lambda: ZERO)
    einv: Decimal = field(default_factory=lambda: ZERO)
    ewb: Decimal = field(default_factory=lambda: ZERO)

    def add(self, doc_count, gst, einv, ewb):
        self.doc_count += doc_count
        self.gst += gst
        self.einv += einv
        self.ewb += ewb

    def reset(self):
        self.doc_count = 0
        self.gst = self.einv = self.ewb = ZERO


GROUP_FIELDS = ("EntityGstin", "Segment", "Gstr1Section", "ReasonRemark", "DocumentType")


# ── exception labels ─────────────────────────────────────────────────────────
# Exception records remain in the filing summary under their classified
# Segment and GSTR-1 section. The selector below is retained for callers that
# need to identify those records; it does not split the workbook.

_EXCEPTION_SECTIONS = ("EXCEPTION", "UNMAPPED", "WOPAY-INVOICE CANCELLED",
                       "EWB ONLY", "EWB CANCELLED")
_EXCEPTION_SEGMENTS = ("REVIEW", "GST_Hold")


def cancelled_ewb_q():
    """Rows whose e-way bill was cancelled on the portal.

    Mirrors ``classify.ewb_cancelled`` but as a ``Q`` so a Postgres aggregate
    can use it inside ``Sum(..., filter=...)`` without a full-table scan in
    Python.

    The EWB column does **not** use this — it sums the taxable figure outright,
    the way the manual report being filed does. This marks the rows the
    drill-down flags as unverified, and still gates EWB *evidence* for the GST
    and EINV reportable filters via ``source_presence_q``.
    """
    return (
        (Q(EWBCancelledReason__isnull=False) & ~Q(EWBCancelledReason=""))
        | Q(EWBPushStatus__iexact="Cancelled")
    )


def _not_pending_status(field_name):
    """Q for a source status that is either blank or not portal-pending."""
    return Q(**{f"{field_name}__isnull": True}) | ~Q(
        **{f"{field_name}__iexact": "YetNotGenerated"}
    )


def source_presence_q(source):
    """Database equivalent of classify.source_present().

    Aggregates must apply the same evidence rules as row classification; a
    copied taxable value is not evidence that an EWB/E-Invoice exists.
    """
    if source == "GST":
        return Q(GstDocumentDate__isnull=False)
    if source == "EINV":
        return (Q(EINVDocumentDate__isnull=False)
                & _not_pending_status("EINVDocumentStatus"))
    if source == "EWB":
        return (Q(EWBDocumentDate__isnull=False)
                & Q(EwbNumber__isnull=False)
                & ~Q(EwbNumber="")
                & _not_pending_status("EWBDocumentStatus")
                & ~cancelled_ewb_q())
    return Q(pk__in=[])


def source_reportable_q(source):
    """Presence plus an explicit populated-but-missing source exception.

    GST and EINV only. The EWB column is summed outright (see
    ``pivot_groups``), so asking for an EWB filter here means a caller is about
    to reintroduce the Rs 4.34 cr shortfall this replaced — say so rather than
    hand back a filter that quietly under-counts. Use ``source_presence_q``
    directly to test for a live e-way bill.
    """
    if source == "GST":
        gap = Q(ReasonRemark__istartswith="GST data missing")
    elif source == "EINV":
        gap = Q(ReasonRemark__istartswith="E-Invoice data missing")
    else:
        raise ValueError(
            f"source_reportable_q({source!r}): only GST and EINV are filtered; "
            "the EWB column sums EWBDocumentTaxableValue outright."
        )
    # Explicit accepted case: an invoice may be classified "All Field Ok"
    # when at least one of GST/E-Invoice has document evidence and all three
    # supplied taxable values agree, even when EWB metadata is missing. Keep
    # all three amounts in the summary while the drill-down discloses the
    # missing EWB bill/date evidence.
    within_tolerance = Q(
        GSTDocumentTaxableValue__isnull=False,
        EINVDocumentTaxableValue__isnull=False,
        EWBDocumentTaxableValue__isnull=False,
    )
    tolerance = AMOUNT_TOLERANCE
    for left, right in (
            ("GSTDocumentTaxableValue", "EINVDocumentTaxableValue"),
            ("GSTDocumentTaxableValue", "EWBDocumentTaxableValue"),
            ("EINVDocumentTaxableValue", "EWBDocumentTaxableValue")):
        within_tolerance &= (
            Q(**{f"{left}__gte": F(right) - tolerance})
            & Q(**{f"{left}__lte": F(right) + tolerance})
        )
    matched_amount_without_ewb = (
        Q(ReasonRemark="All Field Ok")
        & Q(DocumentType__iexact="Invoice")
        & (source_presence_q("GST") | source_presence_q("EINV"))
        & ~source_presence_q("EWB")
        & ~cancelled_ewb_q()
        & within_tolerance
    )
    return source_presence_q(source) | gap | matched_amount_without_ewb


def exception_filter():
    """``Q`` identifying records with exception classifications."""
    return (
        Q(Gstr1Section__in=_EXCEPTION_SECTIONS)
        | Q(Segment__in=_EXCEPTION_SEGMENTS)
        | Q(ReasonRemark__istartswith="Wrong DocumentsType")
        | Q(ReasonRemark__istartswith="Missing GST")
        | Q(ReasonRemark__iexact="Amount Mismatch")
        | Q(ReasonRemark__iexact="Part-B not updated")
        | Q(ReasonRemark__istartswith="Date mismatch")
        | Q(ReasonRemark__istartswith="Mismatch - GST vs EINV")
    )


def partition_records(queryset):
    """Return all rows in the filing summary, with reasons as detail rows.

    Missing-source and mismatch records must remain auditable beside the
    matched rows.  They are identified by their ``ReasonRemark`` group rather
    than being hidden in a second workbook sheet.
    """
    return queryset, queryset.none()


def _s(value):
    return "" if value is None else str(value)


def _d(value):
    return ZERO if value is None else value


def pivot_groups(queryset):
    """The detail rows: one per (vendor, segment, section, remark, type).

    The three value columns sum the **taxable** figure, not the document value.
    That is the figure the classifier compares (see ``classify.py`` module
    docstring — "Everything compares TAXABLE value"), and summing document
    values here while classifying on taxable ones is what put every matched
    "All Field Ok" row 5-18% above the manual reference: the tax component is
    not reconciled, only the base supply is.
    """
    # EWB is summed outright, over every row that carries a figure in the
    # column. The manual 3-way reco this report is filed against does exactly
    # that, and the totals only tie when we do too: filtering on e-way-bill
    # evidence put the Sep-2026 EWB column Rs 4.34 cr under the client's, from
    # 9 Gujarat gate-passes whose bill is not generated yet (Rs 4.04 cr) and 5
    # invoices whose bill was cancelled on the portal (Rs 30.09 lakh).
    #
    # A cancelled or not-yet-generated e-way bill is not hidden by this — it is
    # disclosed where it can be acted on, in the drill-down behind the cell
    # (``views.pivot_cell`` reports the unverified share beside the total, and
    # every row carries ``exports._ewb_evidence``). Netting it out of the
    # headline figure only made the sheet disagree with the one being filed.
    #
    # GST and EINV keep their reportable filters: both already tie to the
    # manual report, so there is nothing to correct there.
    rows = (
        queryset
        .values(*GROUP_FIELDS)
        .annotate(
            doc_count=Count("id"),
            gst=Sum("GSTDocumentTaxableValue", filter=source_reportable_q("GST")),
            einv=Sum("EINVDocumentTaxableValue", filter=source_reportable_q("EINV")),
            ewb=Sum("EWBDocumentTaxableValue"),
        )
    )
    # Sorted in Python so NULL and '' sort together rather than however the
    # database happens to order them — a vendor with a blank Segment should
    # not open a second block halfway down its own section.
    return sorted(
        rows,
        key=lambda row: tuple(_s(row[name]) for name in GROUP_FIELDS),
    )


def _missing_flags(reason):
    """Return source flags for a detail reason row.

    These tint the row — ``rc-source-gap`` on screen, a pink fill in the
    workbook — so a reader can see which of the three sources is short of
    evidence. They do **not** change any figure: a detail row and the subtotal
    band beneath it read the same aggregate, which is what keeps the sheet
    internally consistent.
    """
    text = _s(reason).casefold()
    return {
        "missing_gst": text.startswith("missing gst") or "gst value missing" in text,
        "missing_einv": text.startswith("e-invoice data missing"),
        "missing_ewb": (
            text.startswith("ewb data missing") or "ewb-na" in text or "ewb not generated" in text
            or "dispatched pending" in text or "missing ewb" in text
            or "ewb cancelled" in text
        ),
    }


def _pivot_key(group):
    return (
        _s(group["EntityGstin"]),
        _s(group["Segment"]),
        _s(group["Gstr1Section"]),
    )


def _close_level(current, key):
    if current is None or key == current:
        return None
    if current[0] != key[0]:
        return 2
    if current[1] != key[1]:
        return 1
    return 0


def _total_row(kind, current, bucket):
    entity, segment, gstr1 = current
    labels = {
        GSTR1_TOTAL: {"entity": entity, "segment": segment, "gstr1": gstr1},
        SEGMENT_TOTAL: {"entity": entity, "segment": segment},
        ENTITY_TOTAL: {"entity": entity},
    }[kind]
    return PivotRow(
        kind=kind,
        doc_count=bucket.doc_count,
        gst=bucket.gst,
        einv=bucket.einv,
        ewb=bucket.ewb,
        **labels,
    )


def _append_detail(rows, group, key):
    """One detail row, reading the same three aggregates its band will sum.

    There is deliberately no per-row substitution here. An earlier version
    showed an unfiltered EWB figure on rows whose remark looked like a gap
    while the band above still summed the filtered one, so Haryana's INVOICE
    CANCELLED row read Rs 1,729.18 with a subtotal of 0 directly beneath it.
    """
    entity, segment, gstr1 = key
    flags = _missing_flags(group["ReasonRemark"])
    rows.append(PivotRow(
        kind=DETAIL, entity=entity, segment=segment, gstr1=gstr1,
        reason=_s(group["ReasonRemark"]), doc_type=_s(group["DocumentType"]),
        doc_count=group["doc_count"], gst=_d(group["gst"]),
        einv=_d(group["einv"]),
        ewb=_d(group["ewb"]),
        **flags))


def build_pivot(queryset):
    """``[PivotRow, ...]`` — detail rows with subtotal bands folded in."""
    groups = pivot_groups(queryset)
    if not groups:
        return []

    rows = []
    gstr1_bucket, segment_bucket = _Bucket(), _Bucket()
    entity_bucket, grand_bucket = _Bucket(), _Bucket()
    current = None  # (entity, segment, gstr1) of the block being accumulated

    def close(upto):
        """Emit the subtotal bands for levels 0..``upto``.

        0 is the GSTR1 band, 1 the Segment band, 2 the Entity band. They are
        always emitted innermost first, so a vendor's block ends
        "SECTION Total / SEGMENT Total / VENDOR Total" in that order.
        """
        if current is None:
            return
        for level, kind, bucket in (
            (0, GSTR1_TOTAL, gstr1_bucket),
            (1, SEGMENT_TOTAL, segment_bucket),
            (2, ENTITY_TOTAL, entity_bucket),
        ):
            if upto >= level:
                rows.append(_total_row(kind, current, bucket))
                bucket.reset()

    for group in groups:
        key = _pivot_key(group)

        # Close outward as far as the level that actually changed: a new
        # vendor ends its segment and section blocks too, a new segment
        # ends only its sections, a new section ends only itself.
        level = _close_level(current, key)
        if level is not None:
            close(level)
        current = key

        doc_count = group["doc_count"]
        gst, einv, ewb = _d(group["gst"]), _d(group["einv"]), _d(group["ewb"])

        _append_detail(rows, group, key)

        for bucket in (gstr1_bucket, segment_bucket, entity_bucket, grand_bucket):
            bucket.add(doc_count, gst, einv, ewb)

    close(2)  # the last vendor's block

    rows.append(PivotRow(
        kind=GRAND_TOTAL,
        doc_count=grand_bucket.doc_count, gst=grand_bucket.gst,
        einv=grand_bucket.einv, ewb=grand_bucket.ewb))

    compute_row_spans(rows)
    return rows


def _same_keys(left, right, keys):
    return all(getattr(left, key) == getattr(right, key) for key in keys)


def _covered_by_previous(previous, row, kinds, keys):
    return (
        previous is not None
        and previous.kind in kinds
        and _same_keys(previous, row, keys)
    )


def _span_matches(candidate, row, kinds, keys):
    return candidate.kind in kinds and _same_keys(candidate, row, keys)


def _span_length(rows, start, row, kinds, keys):
    span = 0
    for candidate in rows[start:]:
        if not _span_matches(candidate, row, kinds, keys):
            break
        span += 1
    return span


def _compute_spans_for_detail(rows, index, row):
    previous = rows[index - 1] if index else None
    for attribute, kinds, keys in _SPAN_LEVELS:
        if _covered_by_previous(previous, row, kinds, keys):
            continue  # an earlier row's merge already covers this one
        setattr(row, attribute, _span_length(rows, index, row, kinds, keys))


def compute_row_spans(rows):
    """Work out how far each merged label cell runs.

    Every merge starts on a detail row — a group cannot begin with its own
    subtotal — and runs until the row that closes it. The three levels stop at
    different places, which is what lets one "GST" label sit beside B2B, B2CL,
    B2CL_CDNUR and every other section under it.
    """
    for index, row in enumerate(rows):
        if row.kind == DETAIL:
            _compute_spans_for_detail(rows, index, row)


def letterheads(queryset):
    """``{gstin: {"name": ..., "period": ...}}`` for the banner above each block.

    The vendor's name is taken from whichever spelling appears on the most of
    its rows, because ``EntityName`` is free text in the export and one vendor
    can arrive spelled two ways in the same file.
    """
    names = {}
    for row in (queryset.values("EntityGstin", "EntityName")
                .annotate(n=Count("id")).order_by("EntityGstin", "-n")):
        gstin = _s(row["EntityGstin"])
        if gstin and gstin not in names and row["EntityName"]:
            names[gstin] = row["EntityName"]

    result = {}
    for row in (queryset.values("EntityGstin")
                .annotate(d_from=Min("GstDocumentDate"), d_to=Max("GstDocumentDate"))):
        gstin = _s(row["EntityGstin"])
        if not gstin:
            continue
        result[gstin] = {
            "name": names.get(gstin) or gstin,
            "period": format_period(row["d_from"], row["d_to"]),
        }
    return result


def format_period(d_from, d_to):
    """``May'26`` for one month, ``May'26 - Aug'26`` for a range."""
    if not d_from:
        return ""
    d_to = d_to or d_from
    start = d_from.strftime("%b'%y")
    end = d_to.strftime("%b'%y")
    return start if start == end else f"{start} - {end}"
