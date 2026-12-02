"""
export_e2c/models.py

Data model for Export E2E — order-to-delivery (E2E) tracking, the Django port
of the ASP.NET ExportE2EOrders* pages and "SQL Query 18".

A user uploads four files — All Order Dump, Maximum SAP Allocation, Billing for
Automation and the Merigate Export Shipment Master — and presses Generate. That
creates one ``E2ERun`` (a stored session, like a billing-dashboard snapshot):
the four ``E2CUpload`` records it was built from and its computed ``E2EOrder``
lines. Every source row belongs to exactly one upload, and a run reads only the
rows of its own four uploads, so each session stays exactly as generated.

Design notes
------------
* Every uploaded row keeps the WHOLE Excel row in ``raw`` (a JSONField keyed by
  the file's own header text). Nothing is read by column position: the typed
  fields below are picked out of the row by *header name* (see
  services/sheet.py), so a column that is added, dropped or moved never breaks an
  upload and never loses data — an unknown column simply lives in ``raw`` and
  still appears in every "Download" export.
* Postgres stores JSON objects as jsonb, which does not keep key order, so each
  upload also records its header row in file order (``E2CUpload.headers``);
  displays and exports read the JSON back in that order.
* The typed fields are the ones the E2E report joins, sums or shows.
* All models inherit the platform's ``AuditSoftDeleteModel``. The old pages'
  ``CreatedBy`` / ``IsDeleted`` map onto its ``created_by`` / ``is_deleted``.
"""
import re
from decimal import Decimal

from django.db import models

from logistics_performance.models import AuditSoftDeleteModel


# ── UPLOAD AUDIT TRAIL ───────────────────────────────────────────────────────
class E2CUpload(AuditSoftDeleteModel):
    """One row per uploaded Excel file, for every dataset in the module."""

    class Kind(models.TextChoices):
        ALL_ORDERS        = "all-orders",        "Export All Orders"
        ALLOCATION        = "allocation",        "Allocation Report"
        BILLING           = "billing",           "Export Billing"
        SHIPMENT_DELIVERY = "shipment-delivery", "Shipment Delivery"
        LOB_MASTER        = "lob",               "LOB Master"
        ALTERNATE_CODE    = "alternate-code",    "Alternate FG Codes"

    class Status(models.TextChoices):
        COMPLETED = "COMPLETED", "Completed"
        FAILED    = "FAILED",    "Failed"

    kind          = models.CharField(max_length=24, choices=Kind.choices, db_index=True)
    file          = models.FileField(upload_to="export_e2c/%Y/%m/")
    original_name = models.CharField(max_length=255)
    status        = models.CharField(max_length=12, choices=Status.choices, default=Status.COMPLETED)

    total_rows = models.IntegerField(default=0)   # non-blank data rows read
    inserted   = models.IntegerField(default=0)
    updated    = models.IntegerField(default=0)   # lines that replaced older ones
    retired    = models.IntegerField(default=0)   # older active rows soft-deleted by a replace
    duplicates = models.IntegerField(default=0)   # rows already present → not inserted again
    skipped    = models.IntegerField(default=0)   # rows missing their identity column
    errors     = models.IntegerField(default=0)

    message          = models.TextField(blank=True, null=True)
    file_sha256      = models.CharField(max_length=64, blank=True, db_index=True)   # spots a re-upload of the same file
    issue_count      = models.IntegerField(default=0)                 # every row-level problem found
    row_issues       = models.JSONField(default=list, blank=True)     # [{row, column, value, problem}] (first 5000)
    headers          = models.JSONField(default=list, blank=True)   # the file's header row, in order (= raw keys)
    column_map       = models.JSONField(default=dict, blank=True)   # {model field: source header}
    unmapped_headers = models.JSONField(default=list, blank=True)   # headers kept only in row JSON
    missing_columns  = models.JSONField(default=list, blank=True)   # known headers the file lacked
    detected_columns = models.IntegerField(default=0)

    class Meta:
        db_table = "e2c_upload"
        verbose_name = "E2E Upload"
        verbose_name_plural = "E2E Uploads"
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.get_kind_display()}: {self.original_name} ({self.get_status_display()})"


class UploadedRow(AuditSoftDeleteModel):
    """Shared shape of every uploaded dataset: the batch it came from and the
    full source row as JSON."""

    upload = models.ForeignKey(
        E2CUpload, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="%(class)s_rows",
    )
    raw = models.JSONField(default=dict, blank=True)

    class Meta:
        abstract = True


def _dec(**kw):
    return models.DecimalField(max_digits=20, decimal_places=4, **kw)


def _dec0():
    return _dec(default=Decimal("0"))


def _decn():
    return _dec(blank=True, null=True)


def _char(n=120, **kw):
    return models.CharField(max_length=n, blank=True, null=True, **kw)


# ── EXPORT ALL ORDERS (ExportAllOrders) — the E2E base layer ─────────────────
class AllOrder(UploadedRow):
    """One SAP order line (the all-orders / open-orders dump)."""

    sales_org        = _char(20)
    sales_document   = models.CharField(max_length=40, db_index=True)
    document_date    = models.DateField(blank=True, null=True)
    po_number        = _char(80)
    created_on       = models.DateField(blank=True, null=True)
    sales_district   = _char(60)
    sold_to_party    = _char(40)
    sold_to_name     = _char(200)
    sales_doc_type   = _char(20)
    material_group   = _char(60)
    division         = _char(20)
    material         = _char(60, db_index=True)
    description      = _char(255)
    order_quantity   = _dec0()
    confirmed_qty    = _dec0()
    delivered_qty    = _dec0()
    pending_qty      = _dec0()
    sales_unit       = _char(20)
    net_price        = _dec0()
    net_value        = _dec0()
    status           = _char(60)
    returns          = _char(20)
    base_unit        = _char(20)
    doc_currency     = _char(10)
    plant            = _char(20)
    header_status    = _char(60)
    sold_to_address  = _char(255)
    storage_location = _char(40)
    sales_office_descr = _char(120)   # E2E "Region"
    ship_to_city       = _char(120)   # E2E "Country" (the old query used Shipto City)

    class Meta:
        db_table = "e2c_all_order"
        verbose_name = "Export Order"
        verbose_name_plural = "Export All Orders"
        ordering = ["-document_date", "sales_document"]
        indexes = [models.Index(fields=["sales_document", "material"])]

    def __str__(self):
        return f"{self.sales_document} · {self.material}"


# ── EXPORT BILLING (ExportBillingDetails) ────────────────────────────────────
class BillingLine(UploadedRow):
    """One SAP billing line. Only PFI (F5) and invoice (ZBUT) lines reach the
    E2E report. Re-uploading a Billing Doc replaces all of its lines (the
    template has no natural line key — see services/ingest.py)."""

    billing_doc  = models.CharField(max_length=40, db_index=True)
    item         = _char(20)
    material     = models.CharField(max_length=60, db_index=True)

    sales_org        = _char(20)
    billing_date     = models.DateField(blank=True, null=True, db_index=True)
    billing_type     = _char(20, db_index=True)
    so_sto           = _char(40, db_index=True)
    so_sto_item      = _char(20)
    so_sto_date      = models.DateField(blank=True, null=True)
    sold_to_party    = _char(40)
    sold_to_name     = _char(200)
    billing_category = _char(40)
    description      = _char(255)
    sales_unit       = _char(20)
    billed_qty       = _decn()
    plant            = _char(20)
    invoice_value_lc = _decn()
    distr_channel    = _char(20)
    document_cat     = _char(20)
    payer_country    = _char(40)
    batch            = _char(60)
    material_group   = _char(60)
    plant_region     = _char(80)
    exchange_rate    = _decn()
    doc_currency     = _char(10)

    class Meta:
        db_table = "e2c_billing_line"
        verbose_name = "Billing Line"
        verbose_name_plural = "Billing Lines"
        ordering = ["-billing_date", "billing_doc"]
        indexes = [models.Index(fields=["so_sto", "material"])]

    def __str__(self):
        return f"{self.billing_doc} · {self.material}"


# ── ALLOCATION REPORT (ExportAllocationDetails) ──────────────────────────────
class AllocationLine(UploadedRow):
    vertical             = _char(20)
    so_number            = models.CharField(max_length=40, db_index=True)
    so_date              = models.DateField(blank=True, null=True)
    country              = _char(80)
    region               = _char(80)
    category             = _char(60)
    name                 = _char(200)
    location_type_source = _char(40)
    sap_code             = _char(60, db_index=True)
    description          = _char(255)
    doc_currency         = _char(10)
    unit_value_currency  = _decn()
    unit_value_inr       = _decn()
    order_quantity       = _decn()
    pending_quantity     = _decn()
    pending_value        = _decn()
    allocated_quantity   = _decn()
    allocated_value      = _decn()
    wip_qty              = _decn()   # Month-End Receiving (WIP) Qty
    wip_value            = _decn()
    month_end_available_qty   = _decn()
    month_end_available_value = _decn()
    tbm_qty              = _decn()   # To be Manufactured (TBM) Qty
    tbm_value            = _decn()
    po_number            = _char(80)
    atp                  = _char(120)
    del_qty              = _decn()
    batch                = _char(60)
    manuf_date           = models.DateField(blank=True, null=True)
    expiry_date          = models.DateField(blank=True, null=True)
    # The Maximum SAP Allocation layout: stock allocated from a second
    # (alternate) storage location, and WIP due next month. The E2E report
    # adds them to Allocated and WIP (see ASSUMPTIONS.md A-16).
    alt_location         = _char(40)
    alt_location_qty     = _decn()
    alt_location_value   = _decn()
    wip_next_qty         = _decn()

    class Meta:
        db_table = "e2c_allocation_line"
        verbose_name = "Allocation Line"
        verbose_name_plural = "Allocation Report"
        ordering = ["so_number", "sap_code"]

    def __str__(self):
        return f"{self.so_number} · {self.sap_code}"


# ── SHIPMENT DELIVERY (ExportShipmentDeliveryReport) ─────────────────────────
class ShipmentDelivery(UploadedRow):
    vertical       = _char(20)
    country        = _char(80)
    consignee_name = _char(200)
    so_number      = _char(40)
    invoice_no     = models.CharField(max_length=40, db_index=True)
    invoice_date   = models.DateField(blank=True, null=True)
    invoice_qty    = _decn()
    invoice_value  = _decn()
    currency_type  = _char(10)
    incoterms      = _char(20)
    forwarder      = _char(120)
    awb_no         = _char(60)
    awb_date       = models.DateField(blank=True, null=True)
    airline        = _char(120)
    etd            = models.DateField(blank=True, null=True)
    eta            = models.DateField(blank=True, null=True)
    revised_etd    = models.DateField(blank=True, null=True)
    revised_eta    = models.DateField(blank=True, null=True)
    actual_arrival = models.DateField(blank=True, null=True)
    status         = _char(60)
    remark         = _char(255)
    dispatch_date  = models.DateField(blank=True, null=True)

    class Meta:
        db_table = "e2c_shipment_delivery"
        verbose_name = "Shipment Delivery"
        verbose_name_plural = "Shipment Delivery"
        ordering = ["-invoice_date", "invoice_no"]

    def __str__(self):
        return f"{self.invoice_no} · {self.awb_no or '—'}"


# ── LOB MASTER (ExportLOBMaster) ─────────────────────────────────────────────
class LobMaster(UploadedRow):
    """Matl Grp Desc. (All Order Dump) → LOB; anything not listed is "Others" (services/lob.py)."""

    matl_grp_desc = models.CharField(max_length=120, db_index=True)
    lob           = _char(80)

    class Meta:
        db_table = "e2c_lob_master"
        verbose_name = "LOB Mapping"
        verbose_name_plural = "LOB Master"
        ordering = ["matl_grp_desc"]

    def __str__(self):
        return f"{self.matl_grp_desc} → {self.lob or '—'}"


class AlternateCode(UploadedRow):
    """Primary FG code → an alternate code its stock may be allocated from.

    The requirements say allocation must be possible from an alternate
    location / FG code when the primary code has no stock, but give no rule for
    recognising it in the allocation file. This master is that rule, kept in
    data the business maintains (see ASSUMPTIONS.md A-4)."""

    material       = models.CharField(max_length=60, db_index=True)   # the code on the order
    alternate_code = models.CharField(max_length=60, db_index=True)   # the code the stock is allocated under
    note           = _char(200)

    class Meta:
        db_table = "e2c_alternate_code"
        verbose_name = "Alternate FG Code"
        verbose_name_plural = "Alternate FG Codes"
        ordering = ["material", "alternate_code"]

    def __str__(self):
        return f"{self.material} ⇄ {self.alternate_code}"


# ── CONFIGURABLE RULES ───────────────────────────────────────────────────────
class E2EStatusRule(AuditSoftDeleteModel):
    """The text, owner and reason each E2E step produces.

    The step *conditions* are code (services/e2e.step_for, fully tested). What a
    step is called and who owns it are still being agreed with the business —
    the owner of "allocation shared, no PFI" is disputed in the notes — so they
    live here, editable on the Settings page, seeded from SQL Query 18."""

    step      = models.PositiveSmallIntegerField(unique=True)
    condition = models.CharField(max_length=200)        # what the code checks, for people reading the table
    status    = models.CharField(max_length=80)
    reason    = models.CharField(max_length=120)
    owner     = models.CharField(max_length=40)
    # Labels the manual Excel tracker uses for this step / owner, one per line;
    # the baseline comparison treats them as the same status / owner.
    baseline_status_aliases = models.TextField(blank=True)
    baseline_owner_aliases  = models.TextField(blank=True)

    class Meta:
        db_table = "e2c_status_rule"
        verbose_name = "E2E Status Rule"
        verbose_name_plural = "E2E Status Rules"
        ordering = ["step"]

    def __str__(self):
        return f"{self.step}: {self.status} → {self.owner}"


class OwnerTeam(AuditSoftDeleteModel):
    """Which user groups make up an owner (e.g. "Logistics Team"), so each
    owner can open "My pending items". The role-to-owner matrix is still to be
    confirmed, so it is data, not code."""

    name   = models.CharField(max_length=40)   # must match a status rule's owner
    groups = models.ManyToManyField("auth.Group", blank=True, related_name="e2c_owner_teams")

    class Meta:
        db_table = "e2c_owner_team"
        verbose_name = "Owner Team"
        verbose_name_plural = "Owner Teams"
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["name"], condition=models.Q(is_deleted=False),
                                    name="uniq_active_e2c_owner_team"),
        ]

    def __str__(self):
        return self.name


class E2EConfig(models.Model):
    """Module settings (a single row)."""

    age_warn_days  = models.PositiveSmallIntegerField(default=30)
    age_alert_days = models.PositiveSmallIntegerField(default=60)
    # Which SAP billing types are a PFI and which an invoice. SQL Query 18
    # hard-coded F5 and ZBUT; FOC-sample invoices (YSME) are left out unless
    # added here (ASSUMPTIONS.md A-17).
    pfi_billing_types     = models.CharField(max_length=120, default="F5")
    invoice_billing_types = models.CharField(max_length=120, default="ZBUT")
    updated_at     = models.DateTimeField(auto_now=True)
    updated_by     = models.CharField(max_length=150, blank=True, null=True)

    class Meta:
        db_table = "e2c_config"
        verbose_name = "E2E Settings"
        verbose_name_plural = "E2E Settings"

    def __str__(self):
        return f"Ageing: amber > {self.age_warn_days} d, red > {self.age_alert_days} d"

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @staticmethod
    def split_types(text):
        """"F5, ZF5" → {"F5", "ZF5"} (commas, spaces or new lines)."""
        return {t.strip().upper() for t in re.split(r"[\s,;]+", text or "") if t.strip()}

    @property
    def pfi_types(self):
        return self.split_types(self.pfi_billing_types)

    @property
    def invoice_types(self):
        return self.split_types(self.invoice_billing_types)


# ── BASELINE CHECK (system report vs the manual Excel tracker) ───────────────
class BaselineCheck(AuditSoftDeleteModel):
    """One comparison of the synced E2E report with an uploaded copy of the
    manually maintained tracker — the requirements' validation step."""

    file          = models.FileField(upload_to="export_e2c/baseline/%Y/%m/")
    original_name = models.CharField(max_length=255)
    run           = models.ForeignKey("E2ERun", on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name="baseline_checks")
    snapshot_owner = models.CharField(max_length=150, blank=True)
    snapshot_at   = models.DateTimeField(blank=True, null=True)

    baseline_rows     = models.IntegerField(default=0)
    compared          = models.IntegerField(default=0)   # lines found in both
    matched           = models.IntegerField(default=0)
    mismatched        = models.IntegerField(default=0)
    missing_in_system = models.IntegerField(default=0)   # in the tracker, not in the report
    missing_in_file   = models.IntegerField(default=0)   # in the report, not in the tracker
    message           = models.TextField(blank=True)
    results           = models.JSONField(default=list, blank=True)   # differing lines (first 20000)

    class Meta:
        db_table = "e2c_baseline_check"
        verbose_name = "Baseline Check"
        verbose_name_plural = "Baseline Checks"
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.original_name}: {self.mismatched} differing of {self.compared}"


# ── GENERATED SESSIONS ───────────────────────────────────────────────────────
class E2ERun(AuditSoftDeleteModel):
    """One press of Generate: the four uploads it read and the dashboard it
    produced (``lines``). Kept until someone deletes it, so any earlier
    session can be reopened exactly as it was."""

    orders_upload     = models.ForeignKey(E2CUpload, on_delete=models.PROTECT, related_name="+")
    allocation_upload = models.ForeignKey(E2CUpload, on_delete=models.PROTECT, related_name="+")
    billing_upload    = models.ForeignKey(E2CUpload, on_delete=models.PROTECT, related_name="+")
    shipment_upload   = models.ForeignKey(E2CUpload, on_delete=models.PROTECT, related_name="+")

    order_lines      = models.IntegerField(default=0)
    open_lines       = models.IntegerField(default=0)
    delivered_lines  = models.IntegerField(default=0)
    shipments        = models.IntegerField(default=0)
    shipments_linked = models.IntegerField(default=0)   # shipments whose invoice is on an order line
    # {normalized invoice no: {"lines": n, "orders": [SO, …]}} — how each
    # shipment ties back to this session's order lines.
    shipment_links   = models.JSONField(default=dict, blank=True)
    message          = models.TextField(blank=True)

    class Meta:
        db_table = "e2c_run"
        verbose_name = "E2E Session"
        verbose_name_plural = "E2E Sessions"
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"Session {self.pk} · {self.created_at:%d %b %Y %H:%M} · {self.order_lines} lines"

    @property
    def uploads(self):
        """(kind, upload) in the order the report reads them."""
        return [(E2CUpload.Kind.ALL_ORDERS, self.orders_upload),
                (E2CUpload.Kind.ALLOCATION, self.allocation_upload),
                (E2CUpload.Kind.BILLING, self.billing_upload),
                (E2CUpload.Kind.SHIPMENT_DELIVERY, self.shipment_upload)]

    @property
    def sources(self):
        return dict(self.uploads)


# ── E2E ORDERS (ExportE2EOrdersDetails) ──────────────────────────────────────
class E2EOrder(AuditSoftDeleteModel):
    """A computed row of the E2E order-tracking report (services/e2e.py).

    Not an upload: each Generate computes a session's lines from its four
    uploads plus the LOB and alternate-code masters."""

    run = models.ForeignKey(E2ERun, on_delete=models.CASCADE, null=True, blank=True, related_name="lines")
    all_orders_unique_no = models.CharField(max_length=120)
    billing_unique_no    = models.CharField(max_length=160)
    order_number    = models.CharField(max_length=40, db_index=True)
    order_date      = models.DateField(blank=True, null=True, db_index=True)
    sold_to_name    = _char(200)
    region          = _char(120)
    country         = _char(120)
    sub_or_non_sub  = _char(20)
    lob             = _char(80)
    sap_code        = _char(60)
    description     = _char(255)
    currency        = _char(10)
    batches         = _char(255)   # batches seen on the line's billing / allocation — traceability only
    allocated_from  = _char(255)   # the allocation codes counted (the line's own + any alternate)

    order_qty       = _decn()
    order_value     = _decn()
    delivered_qty   = _decn()
    delivered_value = _decn()
    pending_qty     = _decn()
    pending_value   = _decn()
    allocated_qty   = _decn()
    allocated_value = _decn()
    wip_qty         = _decn()
    wip_value       = _decn()
    month_end_available_qty   = _decn()
    month_end_available_value = _decn()
    tbm_qty         = _decn()
    tbm_value       = _decn()
    atp_for_tbm     = _char(120)

    pfi_number      = _char(40)
    pfi_date        = models.DateField(blank=True, null=True)
    pfi_value       = _decn()
    pfi_qty         = _decn()   # Σ billed qty of the PFI's (highest F5 number's) lines
    billed_qty      = _decn()   # Σ billed qty of every other billing line
    invoice_no      = _char(40)
    invoice_date    = models.DateField(blank=True, null=True)
    invoice_value   = _decn()
    wh_dispatch_date = models.DateField(blank=True, null=True)
    awb_number      = _char(60)
    awb_date        = models.DateField(blank=True, null=True)
    shipment_status = _char(60)
    delivered_date  = models.DateField(blank=True, null=True)

    invoice_to_wh_dispatch_tat = models.IntegerField(blank=True, null=True)
    invoice_to_awb_tat         = models.IntegerField(blank=True, null=True)
    dispatch_to_connection_tat = models.IntegerField(blank=True, null=True)
    connection_to_delivery_tat = models.IntegerField(blank=True, null=True)
    invoice_to_delivery_tat    = models.IntegerField(blank=True, null=True)

    step         = models.IntegerField(db_index=True)
    status       = models.CharField(max_length=80, db_index=True)
    reason       = models.CharField(max_length=120)
    owner        = models.CharField(max_length=40, db_index=True)
    final_status = models.CharField(max_length=10, db_index=True)
    month        = models.CharField(max_length=10, blank=True, db_index=True)   # "Aug-25"

    class Meta:
        db_table = "e2c_e2e_order"
        verbose_name = "E2E Order"
        verbose_name_plural = "E2E Orders"
        ordering = ["-order_date", "order_number"]

    def __str__(self):
        return f"{self.order_number} · {self.sap_code} · {self.status}"
