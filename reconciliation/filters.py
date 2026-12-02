"""
reconciliation/filters.py — one definition of "what the user is looking at".
=============================================================================
The records grid, the count beside it, the Excel export, the dashboard pivot
and "Remove filtered" all have to agree on which records the current filters
select. That agreement is the whole safety story behind "Remove filtered": the
button soft-deletes exactly what the grid is showing, and it can only be
trusted to do that if there is one filter implementation rather than five.

So there is one. Every screen calls ``filtered_records`` with the request, and
``describe`` turns the same parameters back into English for the confirmation
prompt — the user is told what is about to be removed in the same words the
filter was expressed in.
"""
import calendar
import re
from datetime import date

from django.db.models import Q, Value
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Coalesce, NullIf, Substr

from .models import ReconRecord
from .parsing import parse_date

# Columns the grid may sort on. An allow-list, not the user's string: an
# unchecked sort field is an ORM injection point and, more mundanely, a way to
# make the page 500 by typing a column name that does not exist.
SORTABLE = {
    "DocumentNumber", "DocumentType", "EntityGstin", "GstDocumentDate",
    # Taxable is what the grid shows and what reconciliation compares; the
    # document values stay sortable for anyone who exports and comes back.
    "GSTDocumentTaxableValue", "EINVDocumentTaxableValue", "EWBDocumentTaxableValue",
    "GSTDocumentValue", "EINVDocumentValue", "EWBDocumentValue",
    "MaxGap", "ReasonRemark", "Health", "Presence", "UpdatedAt",
}
DEFAULT_SORT = "DocumentNumber"


def export_scope(queryset, data):
    """Narrow the already authorized, filtered selection for either format."""
    vertical = (data.get("export_vertical") or "").strip().upper()
    location = (data.get("export_location") or "").strip()
    if vertical:
        queryset = queryset.filter(Q(EntityName__iexact=vertical) |
                                   Q(EntityName__istartswith=vertical + "_"))
    if location:
        queryset = queryset.filter(EntityName=location)
    return queryset

# Everything the search box looks in. Deliberately the identifiers a filing
# team actually has to hand — a document number off a query, a GSTIN off an
# email, an IRN or e-way bill number off the portal.
SEARCH_COLUMNS = (
    "DocumentNumber", "EntityGstin", "EntityName",
    "GSTBillToTradeName", "EINVBillToTradeName", "EWBBillToTradeName",
    "GSTBillToLegalName", "GSTBillToGstin",
    "EINVIrn", "EwbNumber", "GSTHsnOrSacCode",
)

STATUS_ACTIVE = ""
STATUS_DELETED = "deleted"
STATUS_ALL = "all"


class FilterSpec:
    """The parsed filters, plus the English description of them."""

    def __init__(self, data):
        #: Plain-English notes about anything we could not use, shown above the
        #: results. Each is {"tone": "warn"|"info", "text": str}.
        #:
        #: Every branch below that discards a filter has to add one. A filter
        #: dropped in silence looks exactly like a broken page: the person set
        #: it, the page came back unchanged, and nothing said why.
        self.notices = []
        self.q = (data.get("q") or "").strip()
        self.vendor = (data.get("vendor") or "").strip()
        self.date_from = parse_date(data.get("gst_date_from") or data.get("date_from"))
        self.date_to = parse_date(data.get("gst_date_to") or data.get("date_to"))
        self.financial_year = (data.get("financial_year") or "").strip()
        match = re.fullmatch(r"(20\d{2})-(\d{2})", self.financial_year)
        self.fy_start = int(match.group(1)) if match and int(match.group(2)) == (
            int(match.group(1)) + 1) % 100 else None
        if self.fy_start is None:
            if self.financial_year:
                self.notices.append({
                    "tone": "warn",
                    "text": "We could not read the financial year '%s', so it "
                            "was not applied. Please pick one from the "
                            "Financial year list." % self.financial_year})
            self.financial_year = ""
        raw_month = str(data.get("month") or "").strip()
        try:
            self.month = int(raw_month or 0)
        except (TypeError, ValueError):
            self.month = 0
        if self.month not in range(1, 13):
            if raw_month:
                self.notices.append({
                    "tone": "warn",
                    "text": "The GST month you chose is not a valid month, so "
                            "it was not applied. Please pick a month from the "
                            "list."})
            self.month = 0
        # Upload year and upload month are two filters, not one. A year on its
        # own means the whole of that year. They used to be validated as a pair,
        # so whenever one was missing BOTH were discarded without a word: a year
        # chosen on its own quietly did nothing and the page came back showing
        # everything, which reads as a broken filter.
        raw_upload_year = str(data.get("upload_year") or "").strip()
        raw_upload_month = str(data.get("upload_month") or "").strip()
        try:
            self.upload_year = int(raw_upload_year or 0)
        except (TypeError, ValueError):
            self.upload_year = 0
        try:
            self.upload_month = int(raw_upload_month or 0)
        except (TypeError, ValueError):
            self.upload_month = 0
        if self.upload_year not in range(2000, 2101):
            if raw_upload_year:
                self.notices.append({
                    "tone": "warn",
                    "text": "'%s' is not a year we can use, so the upload year "
                            "was not applied. Please pick a year from the "
                            "list." % raw_upload_year})
            self.upload_year = 0
        if self.upload_month not in range(1, 13):
            if raw_upload_month:
                self.notices.append({
                    "tone": "warn",
                    "text": "The upload month you chose is not a valid month, "
                            "so it was not applied. Please pick a month from "
                            "the list."})
            self.upload_month = 0
        # Year and month narrow independently. An upload month on its own used
        # to be thrown away with a warning telling the person to pick a year —
        # but "uploaded in September", across whatever years the data covers,
        # is a question the filter can answer perfectly well, and a control
        # that refuses to do anything is worse than one that answers plainly.
        if self.upload_month and not self.upload_year:
            self.notices.append({
                "tone": "info",
                "text": "Showing uploads made in %s of any year. To narrow "
                        "this to one year, also choose an upload year."
                        % calendar.month_name[self.upload_month]})
        elif self.upload_year and not self.upload_month:
            self.notices.append({
                "tone": "info",
                "text": "Showing uploads from the whole of %d. To narrow this "
                        "down, also choose an upload month."
                        % self.upload_year})
        # Separate from GST date (date_from/date_to) on purpose: the business
        # team reconciles per *upload batch*, not per invoice period — one
        # file goes in per month and the invoice dates on it spill across
        # months, so filtering by GST date mixes batches. Both filters can be
        # applied at once; they narrow independently.
        self.upload_from = parse_date(data.get("upload_from"))
        self.upload_to = parse_date(data.get("upload_to"))
        # A date box that could not be read, and a range that runs backwards,
        # both end in an empty table. Say which, rather than leaving the person
        # to wonder whether there is genuinely no data.
        for raw, parsed, label in (
                (data.get("gst_date_from") or data.get("date_from"),
                 self.date_from, "GST date from"),
                (data.get("gst_date_to") or data.get("date_to"),
                 self.date_to, "GST date to"),
                (data.get("upload_from"), self.upload_from, "Uploaded from"),
                (data.get("upload_to"), self.upload_to, "Uploaded to")):
            if str(raw or "").strip() and parsed is None:
                self.notices.append({
                    "tone": "warn",
                    "text": "We could not read the date in '%s', so it was not "
                            "applied. Please use the date picker, or type the "
                            "date as dd-mm-yyyy." % label})
        for start, end, first, second in (
                (self.date_from, self.date_to, "GST date from", "GST date to"),
                (self.upload_from, self.upload_to, "Uploaded from", "Uploaded to")):
            if start and end and start > end:
                self.notices.append({
                    "tone": "warn",
                    "text": "'%s' (%s) is later than '%s' (%s), so no records "
                            "can match. Please swap the two dates."
                            % (first, start.strftime("%d-%m-%Y"),
                               second, end.strftime("%d-%m-%Y"))})
        self.reason = (data.get("reason") or "").strip()
        self.presence = (data.get("presence") or "").strip()
        self.health = (data.get("health") or "").strip()
        self.segment = (data.get("segment") or "").strip()
        self.section = (data.get("section") or "").strip()
        self.status = (data.get("status") or STATUS_ACTIVE).strip()
        if self.status not in (STATUS_ACTIVE, STATUS_DELETED, STATUS_ALL):
            self.notices.append({
                "tone": "warn",
                "text": "That record status is not one we recognise, so the "
                        "usual Active records are being shown."})
            self.status = STATUS_ACTIVE
        # "cancelled=1" narrows to invoices the GST or e-invoice portal marked
        # Cancelled. The GST team reconciles these as a group — a cancellation
        # on either side has to be reflected on the other — so a one-click
        # filter is quicker than hunting through two reason remarks by name.
        self.cancelled = bool(data.get("cancelled")) and str(
            data.get("cancelled")).lower() not in ("0", "false", "")

    @property
    def is_narrowed(self):
        """True when at least one filter actually restricts the set.

        Record status alone does not count: "everything, including deleted" is
        not a narrowing, and "Remove filtered" must never run on it.
        """
        return any((self.q, self.vendor, self.date_from, self.date_to,
                    self.financial_year, self.month, self.upload_year,
                    self.upload_from, self.upload_to,
                    self.reason, self.presence, self.health,
                    self.segment, self.section, self.cancelled))

    def describe(self):
        """The active filters as short phrases, for a confirmation prompt."""
        parts = []
        if self.q:
            parts.append(f'matching "{self.q}"')
        if self.vendor:
            parts.append(f"vertical {self.vendor}")
        if self.financial_year:
            parts.append(f"FY {self.financial_year}")
        if self.month:
            parts.append(f"GST month {self.month:02d}")
        if self.upload_year and self.upload_month:
            parts.append(f"uploaded in {self.upload_year}-{self.upload_month:02d}")
        elif self.upload_year:
            parts.append(f"uploaded in {self.upload_year}")
        elif self.upload_month:
            parts.append(f"uploaded in {calendar.month_name[self.upload_month]}")
        if self.date_from and self.date_to:
            parts.append(f"dated {self.date_from:%d-%m-%Y} to {self.date_to:%d-%m-%Y}")
        elif self.date_from:
            parts.append(f"dated from {self.date_from:%d-%m-%Y}")
        elif self.date_to:
            parts.append(f"dated up to {self.date_to:%d-%m-%Y}")
        if self.upload_from and self.upload_to:
            parts.append(f"uploaded {self.upload_from:%d-%m-%Y} to {self.upload_to:%d-%m-%Y}")
        elif self.upload_from:
            parts.append(f"uploaded from {self.upload_from:%d-%m-%Y}")
        elif self.upload_to:
            parts.append(f"uploaded up to {self.upload_to:%d-%m-%Y}")
        if self.reason:
            parts.append(f'remark "{self.reason}"')
        if self.presence:
            parts.append(f"present in {self.presence}")
        if self.health:
            parts.append(f"health {self.health}")
        if self.segment:
            parts.append(f"segment {self.segment}")
        if self.section:
            parts.append(f"section {self.section}")
        if self.cancelled:
            parts.append("cancelled only")
        if self.status == STATUS_DELETED:
            parts.append("already removed")
        elif self.status == STATUS_ALL:
            parts.append("removed or not")
        return parts

    def as_dict(self):
        return {
            "q": self.q, "vendor": self.vendor,
            "date_from": self.date_from.isoformat() if self.date_from else "",
            "date_to": self.date_to.isoformat() if self.date_to else "",
            "financial_year": self.financial_year,
            "month": self.month or "",
            "upload_year": self.upload_year or "",
            "upload_month": self.upload_month or "",
            "upload_from": self.upload_from.isoformat() if self.upload_from else "",
            "upload_to": self.upload_to.isoformat() if self.upload_to else "",
            "reason": self.reason, "presence": self.presence,
            "health": self.health, "segment": self.segment,
            "section": self.section, "status": self.status,
            "cancelled": "1" if self.cancelled else "",
        }


def apply_status(queryset, status):
    """The default view is active records only.

    Without it, "all the data" would mean scrolling past everything anyone has
    ever removed. Switch Record status to find a deleted record and restore it,
    or to see everything regardless of state.
    """
    if status == STATUS_DELETED:
        return queryset.filter(IsDeleted=True)
    if status == STATUS_ALL:
        return queryset
    return queryset.filter(IsDeleted=False)


def filtered_records(data, queryset=None, user=None):
    """``(queryset, spec)`` for the filters in ``data`` (a QueryDict or dict)."""
    spec = FilterSpec(data)
    records = ReconRecord.objects.all() if queryset is None else queryset
    if user is not None:
        from .roles import scope_records
        records = scope_records(user, records)
    # GST invoice date is authoritative; portal dates provide a month only
    # when the GST side has not arrived yet.
    records = records.annotate(_recon_date=Coalesce(
        "GstDocumentDate", "EINVDocumentDate", "EWBDocumentDate"))

    if spec.q:
        matches = Q()
        for column in SEARCH_COLUMNS:
            matches |= Q(**{f"{column}__icontains": spec.q})
        records = records.filter(matches)
    if spec.vendor:
        records = records.filter(EntityName=spec.vendor)
    if spec.fy_start is not None:
        records = records.filter(_recon_date__gte=date(spec.fy_start, 4, 1),
                                 _recon_date__lt=date(spec.fy_start + 1, 4, 1))
    if spec.month:
        records = records.filter(_recon_date__month=spec.month)
        if spec.fy_start is not None:
            year = spec.fy_start if spec.month >= 4 else spec.fy_start + 1
            records = records.filter(_recon_date__year=year)
    if spec.date_from:
        records = records.filter(_recon_date__gte=spec.date_from)
    if spec.date_to:
        records = records.filter(_recon_date__lte=spec.date_to)
    if spec.upload_from:
        records = records.filter(UploadedAt__date__gte=spec.upload_from)
    if spec.upload_to:
        # __date__lte on a DateTimeField matches the whole day inclusive,
        # which is what "uploaded up to the 10th" has to mean to be useful.
        records = records.filter(UploadedAt__date__lte=spec.upload_to)
    if spec.upload_year:
        records = records.filter(UploadedAt__year=spec.upload_year)
    if spec.upload_month:
        records = records.filter(UploadedAt__month=spec.upload_month)
    if spec.reason:
        records = records.filter(ReasonRemark=spec.reason)
    if spec.presence:
        records = records.filter(Presence=spec.presence)
    if spec.health:
        records = records.filter(Health=spec.health)
    if spec.segment:
        records = records.filter(Segment=spec.segment)
    if spec.section:
        records = records.filter(Gstr1Section=spec.section)
    if spec.cancelled:
        # Either side's portal having cancelled the invoice counts — the GST
        # team watches for a cancellation on one side that was not reflected on
        # the other, which is exactly what this "or" catches.
        records = records.filter(
            Q(GSTDocumentStatus__iexact="Cancelled")
            | Q(EINVDocumentStatus__iexact="Cancelled"))

    return apply_status(records, spec.status), spec


def historical_upload_items(data, user):
    """Saved upload results, including invoices superseded by a later upload.

    Returns ``(queryset, spec)``. The queryset is lazy and already ordered:
    a paginator slices it to one page in the database, and an export walks it
    with ``.iterator()``. Nothing here materialises the history.

    Every filter runs in Postgres — the upload-run filters on their columns,
    the document filters as ``jsonb`` lookups on the snapshot. This used to
    build a Python list of every ``ReconRunItem`` in scope (each snapshot ~207
    keys) and filter it in a loop before the paginator saw it, so the page got
    heavier with every upload ever made.

    Access is by the upload run's vertical, not the record's current one, so
    the history stays visible after a later import moves or removes a record.
    """
    from .models import ReconRunItem
    from .roles import vertical_scope_q

    spec = FilterSpec(data)
    items = ReconRunItem.objects.filter(
        vertical_scope_q(user, "monthly_run__vertical_name"),
        uploaded_at__isnull=False,
    ).select_related("monthly_run", "monthly_run__upload_job")
    if spec.vendor:
        items = items.filter(monthly_run__vertical_name=spec.vendor)
    if spec.financial_year:
        items = items.filter(monthly_run__financial_year=spec.financial_year)
    if spec.month:
        items = items.filter(monthly_run__month=spec.month)
    if spec.upload_year:
        items = items.filter(uploaded_at__year=spec.upload_year)
    if spec.upload_month:
        items = items.filter(uploaded_at__month=spec.upload_month)
    if spec.upload_from:
        items = items.filter(uploaded_at__date__gte=spec.upload_from)
    if spec.upload_to:
        items = items.filter(uploaded_at__date__lte=spec.upload_to)

    if spec.date_from or spec.date_to:
        # The first non-empty of the three source dates, as the snapshot stores
        # it (ISO ``YYYY-MM-DD``). NullIf makes an empty string fall through the
        # way ``a or b or c`` did; ISO dates compare correctly as text, and a
        # row with no date at all is NULL and so matches neither bound.
        items = items.annotate(snapshot_source_date=Substr(Coalesce(
            *(NullIf(KeyTextTransform(name, "snapshot"), Value(""))
              for name in ("GstDocumentDate", "EINVDocumentDate", "EWBDocumentDate"))),
            1, 10))
        if spec.date_from:
            items = items.filter(snapshot_source_date__gte=spec.date_from.isoformat())
        if spec.date_to:
            items = items.filter(snapshot_source_date__lte=spec.date_to.isoformat())
    if spec.q:
        search = Q()
        for name in SEARCH_COLUMNS:
            search |= Q(**{f"snapshot__{name}__icontains": spec.q})
        items = items.filter(search)
    for value, column in ((spec.reason, "ReasonRemark"),
                          (spec.presence, "Presence"),
                          (spec.health, "Health"),
                          (spec.segment, "Segment"),
                          (spec.section, "Gstr1Section")):
        if value:
            items = items.filter(**{f"snapshot__{column}": value})
    if spec.cancelled:
        items = items.filter(Q(snapshot__GSTDocumentStatus__iexact="cancelled")
                             | Q(snapshot__EINVDocumentStatus__iexact="cancelled"))
    if spec.status == STATUS_DELETED:
        items = items.filter(snapshot__IsDeleted=True)
    elif spec.status == STATUS_ACTIVE:
        # Anything not explicitly deleted — including an older snapshot with
        # no IsDeleted key, which the Python filter treated as active.
        items = items.filter(~Q(snapshot__IsDeleted=True)
                             | Q(snapshot__IsDeleted__isnull=True))

    return items.order_by("-uploaded_at", "-pk"), spec


def order_records(queryset, sort, direction):
    """Apply a checked sort. ``id`` is always the tie-break, so paging is
    stable — two documents with the same number would otherwise swap places
    between page 1 and page 2."""
    column = sort if sort in SORTABLE else DEFAULT_SORT
    prefix = "-" if direction == "desc" else ""
    return queryset.order_by(f"{prefix}{column}", "id"), column, direction
