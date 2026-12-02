"""
Global Service Procurement — Lease Management registers
─────────────────────────────────────────────────────────────────────────────
ORIX and MIZZO are the same screens with different data — the same records
grid, the same upload flow, the same dashboard — so each is described once
here and every view, URL and template reads the description rather than
restating it. Adding a third lessor is a third LeaseRegister, a model and a
column list.

Both registers are administrators only, like Subsidiaries Purchase: there is
no per-user ownership on a lease sheet, so there is no row scope to apply.
"""
from functools import partial

from . import lease_columns as lc
from .models import GspMizzoLease, GspOrixLease
from .serializers import GspMizzoLeaseSerializer, GspOrixLeaseSerializer
from .services.lease_import import read_lease_workbook
from .services.uploads import UploadSpec


class LeaseRegister:
    def __init__(self, *, key, title, icon, model, serializer, columns,
                 filters, dimensions, default_panels, measures, cards, stages,
                 key_fields, sheet_words, search_fields, preview_fields,
                 template_sheet, template_file, blank_after=None,
                 tone="blue"):
        self.key = key
        self.title = title
        self.icon = icon
        self.tone = tone
        self.model = model
        self.serializer = serializer
        self.columns = columns
        self.filters = filters
        self.dimensions = dimensions
        self.default_panels = default_panels
        self.measures = measures
        self.cards = cards
        self.card_sums = lc.card_sum_fields(cards)
        self.stages = stages
        self.key_fields = key_fields
        self.sheet_words = sheet_words
        self.search_fields = search_fields
        self.preview_fields = preview_fields
        self.template_sheet = template_sheet
        self.template_file = template_file
        self.upload = UploadSpec(
            model=model,
            columns=columns,
            key_fields=key_fields,
            sheet_name=template_sheet,
            label="{} rows".format(title),
            reader=partial(read_lease_workbook, sheet_words=sheet_words,
                           register=key.upper(), blank_after=blank_after),
        )

    @property
    def fields(self):
        return [c["field"] for c in self.columns]

    @property
    def key_headers(self):
        """The upsert key as the sheet spells it, for the upload notes."""
        by_field = {c["field"]: c["header"].strip() for c in self.columns}
        return [by_field[f] for f in self.key_fields]

    @property
    def sheet_hint(self):
        return " / ".join("“{}”".format(w) for w in self.sheet_words)

    def template_notes(self):
        notes = [
            "{} upload — notes".format(self.title),
            "Headers are spelled exactly as in the source workbook, typos, "
            "trailing spaces and symbols included. Do not rename them.",
            "The header row may be any of the first 5 rows (the row that "
            "starts with SR.NO); totals rows above it are ignored.",
            "Every sheet whose name contains {} is imported. A row with a "
            "blank Year takes the financial year from its sheet name "
            "(e.g. “2025-2026 …”).".format(self.sheet_hint),
            "Rows are matched on {}: uploading the workbook again updates "
            "those rows instead of adding them twice.".format(
                " + ".join(self.key_headers)),
        ]
        notes += ["{}: {}".format(c["header"].strip(), c["note"])
                  for c in self.columns if c.get("note")]
        return notes


ORIX = LeaseRegister(
    key="orix",
    title="ORIX Lease",
    icon="fas fa-laptop-file",
    tone="blue",
    model=GspOrixLease,
    serializer=GspOrixLeaseSerializer,
    columns=lc.ORIX_COLUMNS,
    filters=lc.ORIX_FILTERS,
    dimensions=lc.ORIX_DIMENSIONS,
    default_panels=lc.ORIX_DEFAULT_PANELS,
    measures=lc.ORIX_MEASURES,
    cards=lc.ORIX_CARDS,
    stages=lc.ORIX_STAGES,
    key_fields=lc.ORIX_KEY,
    sheet_words=lc.ORIX_SHEET_WORDS,
    search_fields=("order_no", "mla_no", "vendor_name", "lessee_name", "make",
                   "type", "invoice_no", "pi_no", "pr", "po", "dm_no"),
    preview_fields=["year", "sr_no", "order_no", "vendor_name", "lessee_name"],
    template_sheet="ORIX Lease",
    template_file="gsp_orix_lease_template.xlsx",
)

MIZZO = LeaseRegister(
    key="mizzo",
    title="MIZZO Lease",
    icon="fas fa-server",
    tone="teal",
    model=GspMizzoLease,
    serializer=GspMizzoLeaseSerializer,
    columns=lc.MIZZO_COLUMNS,
    filters=lc.MIZZO_FILTERS,
    dimensions=lc.MIZZO_DIMENSIONS,
    default_panels=lc.MIZZO_DEFAULT_PANELS,
    measures=lc.MIZZO_MEASURES,
    cards=lc.MIZZO_CARDS,
    stages=lc.MIZZO_STAGES,
    key_fields=lc.MIZZO_KEY,
    sheet_words=lc.MIZZO_SHEET_WORDS,
    blank_after=lc.MIZZO_BLANK_AFTER,
    search_fields=("po_order_no", "pr_no", "vendor_name", "lessee_name",
                   "asset", "description", "invoice_no", "meril_pr",
                   "meril_po", "rs_no"),
    preview_fields=["year", "sr_no", "po_order_no", "vendor_name", "description"],
    template_sheet="MIZZO Lease",
    template_file="gsp_mizzo_lease_template.xlsx",
)

REGISTERS = {r.key: r for r in (ORIX, MIZZO)}
