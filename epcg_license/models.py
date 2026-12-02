"""
epcg_license/models.py

Django port of the legacy ASP.NET page docs/EPCG_Licence-App/EPCGLicenseApplication.aspx.

The legacy page kept every grid in ViewState and wrote to these SQL Server tables:

    EPCGPurchaseIndentDetails        → EPCGApplication      (header card)
    EPCGPlantMachineryDetails        → EPCGMachineryDetail  (Capital Goods grid)
    EPCGPlantMachineryAdditionalInfo → EPCGAdditionalInfoA  (Additional Information A)
    (ViewState only)                 → EPCGAdditionalInfoB  (Additional Information B)
    (ViewState only)                 → EPCGDutyCalculation  (Additional Information C)
    EPCG_Part2                       → EPCGPart2            (Part II)
    (ViewState only)                 → EPCGPart3            (Part III)
    (ViewState only)                 → EPCGPart4            (Part IV)

Every grid row carries `row_no`, because the legacy "Add New Row" button appended a
row to *all* grids at once — row *i* of every grid describes the same machine.
"""
from decimal import Decimal

from django.conf import settings
from django.db import models

from logistics_performance.models import AuditSoftDeleteModel

# Money / rate columns. Wide enough for INR duty values (crores) at 4 dp.
DEC = dict(max_digits=20, decimal_places=4, null=True, blank=True)

YES_NO = [("True", "Yes"), ("False", "No")]


# ─────────────────────────────────────────────────────────────────────────────
# COMPANY MASTER  (legacy: Company_Master → the "Company" dropdown)
# ─────────────────────────────────────────────────────────────────────────────
class EPCGCompany(AuditSoftDeleteModel):
    """Rows the legacy page loaded with:

        select ShortAcronym, (CompanyName + ' - ' + Acronym) as CompanyName
        from Company_Master where IsDeleted = 'false'
    """

    short_acronym = models.CharField(max_length=30, unique=True)
    company_name = models.CharField(max_length=200)
    acronym = models.CharField(max_length=30, blank=True)

    class Meta:
        db_table = "epcg_company"
        ordering = ["company_name"]
        verbose_name = "EPCG Company"
        verbose_name_plural = "EPCG Companies"

    def __str__(self):
        return f"{self.company_name} - {self.acronym}".rstrip(" -")


# ─────────────────────────────────────────────────────────────────────────────
# HEADER  —  "Required Information for Application of EPCG License"
# ─────────────────────────────────────────────────────────────────────────────
class EPCGApplication(AuditSoftDeleteModel):
    indent_no = models.CharField(max_length=100, blank=True)
    indent_date = models.DateField(null=True, blank=True)
    purchase_order_no = models.CharField(max_length=100, blank=True)
    purchase_order_date = models.DateField(null=True, blank=True)
    proforma_invoice_no = models.CharField(max_length=100, blank=True)
    proforma_invoice_date = models.DateField(null=True, blank=True)
    supplier_name_address = models.TextField(blank=True)
    expected_delivery_date = models.DateField(null=True, blank=True)
    country = models.CharField(max_length=120, blank=True)
    port_name = models.CharField(max_length=120, blank=True)
    port_code = models.CharField(max_length=60, blank=True)
    company = models.ForeignKey(
        EPCGCompany,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="applications",
    )

    class Meta:
        db_table = "epcg_application"
        ordering = ["-updated_at"]
        verbose_name = "EPCG License Application"
        verbose_name_plural = "EPCG License Applications"

    def __str__(self):
        return self.indent_no or f"EPCG Application #{self.pk}"


class EPCGRow(AuditSoftDeleteModel):
    """Shared parent for every grid row on the page."""

    application = models.ForeignKey(
        EPCGApplication, on_delete=models.CASCADE, related_name="%(class)s_set"
    )
    row_no = models.PositiveIntegerField(default=1)

    class Meta:
        abstract = True

    def __str__(self):
        return f"{self.application_id} · row {self.row_no}"


# ─────────────────────────────────────────────────────────────────────────────
# GRID 1  —  Details of Capital Goods to be Imported (As per Proforma Invoice)
# ─────────────────────────────────────────────────────────────────────────────
class EPCGMachineryDetail(EPCGRow):
    description = models.CharField(max_length=500, blank=True)
    hsn_code = models.CharField(max_length=60, blank=True)
    quantity = models.DecimalField(**DEC)
    uom = models.CharField(max_length=40, blank=True)
    price_in_fc = models.DecimalField(**DEC)
    currency = models.CharField(max_length=20, blank=True)
    total_value_in_fc = models.DecimalField(**DEC)

    class Meta:
        db_table = "epcg_machinery_detail"
        ordering = ["row_no", "id"]
        verbose_name = "EPCG Capital Goods Row"
        verbose_name_plural = "EPCG Capital Goods Rows"


# ─────────────────────────────────────────────────────────────────────────────
# GRID 2  —  Additional Information A
# ─────────────────────────────────────────────────────────────────────────────
class EPCGAdditionalInfoA(EPCGRow):
    description = models.CharField(max_length=500, blank=True)
    application_function = models.CharField(max_length=500, blank=True)
    good_details = models.CharField(max_length=500, blank=True)
    good_hsn_code = models.CharField(max_length=60, blank=True)
    goods_type = models.CharField(max_length=60, blank=True)
    installation_site = models.CharField(max_length=500, blank=True)
    production_purpose = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "epcg_additional_info_a"
        ordering = ["row_no", "id"]
        verbose_name = "EPCG Additional Information A Row"
        verbose_name_plural = "EPCG Additional Information A Rows"


# ─────────────────────────────────────────────────────────────────────────────
# GRID 3  —  Additional Information B
# ─────────────────────────────────────────────────────────────────────────────
class EPCGAdditionalInfoB(EPCGRow):
    PRODUCER_CHOICES = [("By Self", "By Self"), ("Other Entity", "Other Entity")]

    producer = models.CharField(max_length=40, blank=True, choices=PRODUCER_CHOICES)
    entity_name = models.CharField(max_length=255, blank=True)
    ce_available = models.CharField(max_length=10, blank=True, choices=YES_NO)
    availability = models.CharField(max_length=255, blank=True)
    expected_month_year = models.CharField(max_length=10, blank=True)  # MM-YYYY
    other_remarks = models.CharField(max_length=500, blank=True)

    class Meta:
        db_table = "epcg_additional_info_b"
        ordering = ["row_no", "id"]
        verbose_name = "EPCG Additional Information B Row"
        verbose_name_plural = "EPCG Additional Information B Rows"


# ─────────────────────────────────────────────────────────────────────────────
# GRID 4  —  Additional Information C  (duty-saving calculation)
# ─────────────────────────────────────────────────────────────────────────────
class EPCGDutyCalculation(EPCGRow):
    freight_percent = models.DecimalField(**DEC)
    insurance_percent = models.DecimalField(**DEC)
    freight = models.DecimalField(**DEC)
    insurance = models.DecimalField(**DEC)
    cif_value = models.DecimalField(**DEC)
    exchange_rate = models.DecimalField(**DEC)
    assessable_value = models.DecimalField(**DEC)
    bcd_percent = models.DecimalField(**DEC)
    bcd_value = models.DecimalField(**DEC)
    sws_percent = models.DecimalField(**DEC)
    sws_value = models.DecimalField(**DEC)
    igst_percent = models.DecimalField(**DEC)
    igst_value = models.DecimalField(**DEC)
    duty_saved_inr = models.DecimalField(**DEC)
    duty_saved_fc = models.DecimalField(**DEC)
    export_obligation_inr = models.DecimalField(**DEC)
    export_obligation_fc = models.DecimalField(**DEC)

    class Meta:
        db_table = "epcg_duty_calculation"
        ordering = ["row_no", "id"]
        verbose_name = "EPCG Additional Information C Row"
        verbose_name_plural = "EPCG Additional Information C Rows"


# ─────────────────────────────────────────────────────────────────────────────
# GRID 5  —  Part II
# ─────────────────────────────────────────────────────────────────────────────
class EPCGPart2(EPCGRow):
    license_no = models.CharField(max_length=100, blank=True)
    license_date = models.DateField(null=True, blank=True)
    bank_guarantee_no = models.CharField(max_length=100, blank=True)
    bank_guarantee_date = models.DateField(null=True, blank=True)
    bank_guarantee_amount = models.DecimalField(**DEC)
    supplier = models.CharField(max_length=500, blank=True)
    country = models.CharField(max_length=120, blank=True)
    po_no = models.CharField(max_length=100, blank=True)
    po_date = models.DateField(null=True, blank=True)
    value_fc = models.DecimalField(**DEC)
    description = models.CharField(max_length=500, blank=True)
    qty = models.DecimalField(**DEC)
    make = models.CharField(max_length=255, blank=True)
    application_function = models.CharField(max_length=500, blank=True)
    fg_details = models.CharField(max_length=500, blank=True)
    fg_hsn_code = models.CharField(max_length=60, blank=True)
    duty_saved_inr = models.DecimalField(**DEC)
    duty_saved_usd = models.DecimalField(**DEC)
    export_obligation_inr = models.DecimalField(**DEC)
    export_obligation_fc = models.DecimalField(**DEC)
    inv_no = models.CharField(max_length=100, blank=True)
    inv_date = models.DateField(null=True, blank=True)
    boe_no = models.CharField(max_length=100, blank=True)
    boe_date = models.DateField(null=True, blank=True)
    invoice_value_fc = models.DecimalField(**DEC)
    freight = models.DecimalField(**DEC)
    insurance = models.DecimalField(**DEC)
    exchange_rate_boe = models.DecimalField(**DEC)
    currency = models.CharField(max_length=20, blank=True)
    assessable_value_boe = models.DecimalField(**DEC)
    bcd_percent = models.DecimalField(**DEC)
    bcd_value = models.DecimalField(**DEC)
    sws_percent = models.DecimalField(**DEC)
    sws_value = models.DecimalField(**DEC)
    igst_percent = models.DecimalField(**DEC)
    igst_value = models.DecimalField(**DEC)
    actual_duty_saved_inr = models.DecimalField(**DEC)
    actual_duty_saved_usd = models.DecimalField(**DEC)
    obligation_inr = models.DecimalField(**DEC)
    obligation_usd = models.DecimalField(**DEC)
    installation_date = models.DateField(null=True, blank=True)
    acceptance_date = models.DateField(null=True, blank=True)

    class Meta:
        db_table = "epcg_part2"
        ordering = ["row_no", "id"]
        verbose_name = "EPCG Part II Row"
        verbose_name_plural = "EPCG Part II Rows"


# ─────────────────────────────────────────────────────────────────────────────
# GRID 6  —  Part III
# ─────────────────────────────────────────────────────────────────────────────
class EPCGPart3(EPCGRow):
    license_no = models.CharField(max_length=100, blank=True)
    license_date = models.DateField(null=True, blank=True)
    supplier = models.CharField(max_length=500, blank=True)
    imported_goods = models.CharField(max_length=500, blank=True)
    qty = models.DecimalField(**DEC)
    duty_saved_inr = models.DecimalField(**DEC)
    duty_saved_usd = models.DecimalField(**DEC)
    export_obligation_inr = models.DecimalField(**DEC)
    export_obligation_fc = models.DecimalField(**DEC)
    actual_duty_saved_inr = models.DecimalField(**DEC)
    actual_duty_saved_usd = models.DecimalField(**DEC)
    obligation_lic_inr = models.DecimalField(**DEC)
    obligation_lic_usd = models.DecimalField(**DEC)
    goods_exported = models.CharField(max_length=500, blank=True)
    hsn_code = models.CharField(max_length=60, blank=True)
    export_invoice_no = models.CharField(max_length=100, blank=True)
    export_invoice_date = models.DateField(null=True, blank=True)
    export_invoice_value = models.DecimalField(**DEC)
    sb_no = models.CharField(max_length=100, blank=True)
    sb_date = models.DateField(null=True, blank=True)
    port_code = models.CharField(max_length=60, blank=True)
    brc_no = models.CharField(max_length=100, blank=True)
    brc_date = models.DateField(null=True, blank=True)
    export_proceeds = models.DecimalField(**DEC)
    currency = models.CharField(max_length=20, blank=True)
    difference_in_receipt = models.DecimalField(**DEC)
    fob_value = models.DecimalField(**DEC)
    exchange_rate_fc = models.DecimalField(**DEC)
    exchange_rate_usd = models.DecimalField(**DEC)
    eo_fob_fc = models.DecimalField(**DEC)
    eodc_submitted = models.CharField(max_length=10, blank=True, choices=YES_NO)
    eodc_submitted_date = models.DateField(null=True, blank=True)
    deficiency_memo = models.CharField(max_length=10, blank=True, choices=YES_NO)
    deficiency_description = models.CharField(max_length=500, blank=True)
    reply_date = models.DateField(null=True, blank=True)
    eodc_issued_date = models.DateField(null=True, blank=True)
    epcg_status = models.CharField(max_length=120, blank=True)

    class Meta:
        db_table = "epcg_part3"
        ordering = ["row_no", "id"]
        verbose_name = "EPCG Part III Row"
        verbose_name_plural = "EPCG Part III Rows"


# ─────────────────────────────────────────────────────────────────────────────
# GRID 7  —  Part IV  (bank guarantee tracking)
# ─────────────────────────────────────────────────────────────────────────────
class EPCGPart4(EPCGRow):
    license_no = models.CharField(max_length=100, blank=True)
    license_date = models.DateField(null=True, blank=True)
    license_status = models.CharField(max_length=120, blank=True)
    bank_name = models.CharField(max_length=255, blank=True)
    bg_no = models.CharField(max_length=100, blank=True)
    bg_date = models.DateField(null=True, blank=True)
    bg_amount = models.DecimalField(**DEC)
    bg_closure_done = models.CharField(
        max_length=10, blank=True, choices=[("Yes", "Yes"), ("No", "No")]
    )
    application_date = models.DateField(null=True, blank=True)
    approval_date = models.DateField(null=True, blank=True)
    bg_bond_status = models.CharField(max_length=120, blank=True)
    treasury_submitted_date = models.DateField(null=True, blank=True)
    recipient_name = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "epcg_part4"
        ordering = ["row_no", "id"]
        verbose_name = "EPCG Part IV Row"
        verbose_name_plural = "EPCG Part IV Rows"


# ═════════════════════════════════════════════════════════════════════════════
# EPCG WORKFLOW  —  4 stages, 4 roles, parallel approval, rectification loop
# ═════════════════════════════════════════════════════════════════════════════
#
# WHY THESE ARE NEW MODELS RATHER THAN AN EXTENSION OF EPCGApplication
#
# Everything above this line is a 1:1 port of a single legacy ASP.NET screen:
# one header plus seven grids, saved in one POST, with `row_no` tying row i of
# every grid to the same machine because the legacy "Add New Row" button
# appended to all grids at once.
#
# The workflow below has a different shape and a different lifecycle. Part A
# rows are owned by Production and frozen at submit; Part B rows are owned by
# Purchase and re-versioned on every rectification round; documents, approvals
# and the audit trail have no legacy counterpart at all. Bending the legacy
# row_no grids to carry that would make both halves harder to read, and the
# legacy table holds no data (0 application rows at the time of writing), so
# nothing is being migrated or lost. The legacy screen stays live and untouched
# until the workflow replaces it.
#
# What IS shared: EPCGCompany (the company master, already seeded with 11 rows)
# and AuditSoftDeleteModel (created_by / updated_by / soft delete), so the new
# tables behave like every other table in the platform.


class EPCGPort(AuditSoftDeleteModel):
    """Ports master for the Part B port dropdown.

    The spec calls for "a dropdown from ports master". No ports master existed
    — the legacy screen stored port name and code as free text on
    EPCGApplication, which is why the same port appears under several
    spellings. This is that master; the workflow references it by FK so a port
    has one spelling, and the legacy free-text columns are left alone.
    """

    # Port code is the identity: the Port Master refuses a second port with
    # the same code in any letter case, and bulk upload updates by it.
    port_code = models.CharField(max_length=60, unique=True)
    port_name = models.CharField(max_length=160)
    # Sea / Air / ICD / Land … — free text so a new kind needs no release.
    category = models.CharField(max_length=60, blank=True, default="")
    state = models.CharField(max_length=100, blank=True, default="")
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "epcg_port"
        ordering = ["port_name"]
        verbose_name = "EPCG Port"
        verbose_name_plural = "EPCG Ports"

    def __str__(self):
        return f"{self.port_name} ({self.port_code})"


class EPCGHsnRate(AuditSoftDeleteModel):
    """HSN Master — the duty rates Part I fills a machine row with.

    A blank country is the rate for every country; a row with a country
    applies only to goods from that country and wins over the blank one.
    services/hsn.py does the matching. HSN codes come in no fixed length, so
    the code is stored as its digits only and matched by longest prefix.
    """

    hsn_code = models.CharField(max_length=20)
    # A name from countries.COUNTRIES, the same spelling the PO grid stores.
    country = models.CharField(max_length=120, blank=True, default="")
    bcd_percent = models.DecimalField(max_digits=7, decimal_places=3)
    sws_percent = models.DecimalField(max_digits=7, decimal_places=3)
    igst_percent = models.DecimalField(max_digits=7, decimal_places=3)
    # Kept for reference only: no Part I calculation uses it yet.
    eidc_percent = models.DecimalField(max_digits=7, decimal_places=3,
                                       null=True, blank=True)

    class Meta:
        db_table = "epcg_hsn_rate"
        ordering = ["hsn_code", "country"]
        verbose_name = "EPCG HSN Rate"
        verbose_name_plural = "EPCG HSN Rates"
        # One live rate per HSN and country; a deleted row frees the pair.
        constraints = [
            models.UniqueConstraint(
                fields=["hsn_code", "country"],
                condition=models.Q(is_deleted=False),
                name="epcg_hsn_rate_unique_live"),
        ]

    def __str__(self):
        return f"{self.hsn_code} ({self.country or 'All countries'})"


class EPCGRequest(AuditSoftDeleteModel):
    """One EPCG licence request, from Production draft to registered licence.

    This is the aggregate root. Part A lives on it directly (Production fills
    it once and it is then read-only); Part B also lives on it but is snapshot
    into EPCGPartBVersion on every submit so a rectification round can be
    compared against what came before. Part I is a nullable one-to-one that
    only exists once Stage 4 begins.
    """

    # ── stages ──────────────────────────────────────────────────────────────
    # Stage names are the workflow, so they are spelled out rather than left as
    # loose strings: every transition in services/workflow.py names one of
    # these, and the list screen colours its pill from the same set.
    STAGE_DRAFT = "draft"                    # Stage 1 — Production, editable
    STAGE_HOD = "hod"                        # Stage 1b — HOD approves Part A
    STAGE_PART_A_RECTIFICATION = "part_a_rectification"  # back to Production
    STAGE_PURCHASE = "purchase"              # Stage 2 — with Purchase
    STAGE_PARALLEL = "parallel"              # Stage 3 — Import + GST at once
    STAGE_RECTIFICATION = "rectification"    # bounced back to Purchase
    STAGE_GST_PART_I = "gst_part_i"          # Stage 4 — GST fills Part I
    STAGE_COMPLETED = "completed"
    STAGE_REJECTED = "rejected"

    STAGE_CHOICES = [
        (STAGE_DRAFT, "Production Draft"),
        (STAGE_HOD, "With HOD"),
        (STAGE_PART_A_RECTIFICATION, "Rectification (Part A)"),
        (STAGE_PURCHASE, "With Purchase"),
        (STAGE_PARALLEL, "In Parallel Approval"),
        (STAGE_RECTIFICATION, "Rectification"),
        (STAGE_GST_PART_I, "With GST (Part I)"),
        (STAGE_COMPLETED, "Completed"),
        (STAGE_REJECTED, "Rejected"),
    ]

    # Pill colour per stage, kept next to the stages themselves so a new stage
    # cannot be added without deciding how it looks.
    STAGE_CSS = {
        STAGE_DRAFT: "slate",
        STAGE_HOD: "navy",
        STAGE_PART_A_RECTIFICATION: "amber",
        STAGE_PURCHASE: "blue",
        STAGE_PARALLEL: "purple",
        STAGE_RECTIFICATION: "amber",
        STAGE_GST_PART_I: "teal",
        STAGE_COMPLETED: "green",
        STAGE_REJECTED: "red",
    }

    request_no = models.CharField(max_length=30, unique=True, editable=False)
    stage = models.CharField(max_length=20, choices=STAGE_CHOICES,
                             default=STAGE_DRAFT, db_index=True)

    company = models.ForeignKey(EPCGCompany, null=True, blank=True,
                                on_delete=models.PROTECT,
                                related_name="requests")

    # ── Stage 1 · Part A — Production ───────────────────────────────────────
    indent_no = models.CharField(max_length=100, blank=True)
    indent_date = models.DateField(null=True, blank=True)

    # Whether the indent came back from SAP or was keyed by hand. The spec asks
    # for a manual entry to be "flagged in the audit log"; recording it on the
    # row as well means the list and the Part I sheet can show it without
    # replaying the audit trail.
    INDENT_SOURCE_SAP = "sap"
    INDENT_SOURCE_MANUAL = "manual"
    indent_source = models.CharField(
        max_length=10, blank=True,
        choices=[(INDENT_SOURCE_SAP, "Fetched from SAP"),
                 (INDENT_SOURCE_MANUAL, "Entered manually")])

    # Part A "Additional Details" block.
    fg_consumed_in = models.CharField(max_length=500, blank=True)
    exported_by_self = models.CharField(max_length=10, blank=True, choices=YES_NO)
    other_entity_name = models.CharField(max_length=255, blank=True)
    ce_usfda_available = models.CharField(max_length=10, blank=True, choices=YES_NO)
    ce_usfda_expected = models.CharField(max_length=60, blank=True)
    expected_export_year = models.CharField(max_length=20, blank=True)
    production_remarks = models.TextField(blank=True)

    # Part A sign-off block.
    indent_raised_by = models.CharField(max_length=160, blank=True)
    production_incharge_name = models.CharField(max_length=160, blank=True)
    production_incharge_phone = models.CharField(max_length=40, blank=True)
    plant_head_name = models.CharField(max_length=160, blank=True)
    plant_head_phone = models.CharField(max_length=40, blank=True)

    # ── Stage 2 · Part B — Purchase ─────────────────────────────────────────
    # One indent can be bought on several POs, so the PO / PI / supplier /
    # country / port block is a grid of EPCGPurchaseOrder rows, not fields here.
    applicant_raised_by = models.CharField(max_length=160, blank=True)
    purchase_head_name = models.CharField(max_length=160, blank=True)
    purchase_head_phone = models.CharField(max_length=40, blank=True)

    # ── assignment ──────────────────────────────────────────────────────────
    # Both the user FK and the raw email are stored. The FK is what permission
    # checks use; the email is what was actually typed and mailed, and it
    # survives the user being deactivated or renamed later.

    # Production names its HOD / reporting head on Part A. Nothing reaches
    # Purchase until that person has approved Part A, so the head of the
    # department raising the capital spend has signed off on it first.
    hod_assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="epcg_hod_assignments")
    hod_assignee_name = models.CharField(max_length=160, blank=True)
    hod_assignee_email = models.EmailField(blank=True)
    # Stamped on the latest HOD approval. Also what tells Purchase visibility
    # that this request has been released to them at least once.
    hod_approved_at = models.DateTimeField(null=True, blank=True)

    purchase_assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="epcg_purchase_assignments")
    purchase_assignee_name = models.CharField(max_length=160, blank=True)
    purchase_assignee_email = models.EmailField(blank=True)

    # Purchase names the Import reviewer as well as the GST one (confirmed with
    # the product owner over the group-queue alternative), so Stage 3 has two
    # named people rather than one named person and one department queue.
    # Accountability is explicit; an absent assignee is handled by the admin
    # reassign path rather than by anyone in the group being able to act.
    import_assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="epcg_import_assignments")
    import_assignee_name = models.CharField(max_length=160, blank=True)
    import_assignee_email = models.EmailField(blank=True)

    gst_assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="epcg_gst_assignments")
    gst_assignee_name = models.CharField(max_length=160, blank=True)
    gst_assignee_email = models.EmailField(blank=True)

    # ── workflow bookkeeping ────────────────────────────────────────────────
    # Incremented every time Import or GST sends the request back. Shown in the
    # history so a request on its third round is visibly different from one on
    # its first.
    rectification_round = models.PositiveIntegerField(default=0)
    part_b_version = models.PositiveIntegerField(default=0)
    # Incremented every time the HOD or Purchase sends Part A back to
    # Production. Kept apart from rectification_round, which counts Part B
    # rounds: the two loops are independent and mixing them would make a
    # round-2 Import decision look stale after a Part A correction.
    part_a_round = models.PositiveIntegerField(default=0)

    submitted_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "epcg_request"
        ordering = ["-created_at"]
        verbose_name = "EPCG Request"
        verbose_name_plural = "EPCG Requests"
        indexes = [
            models.Index(fields=["stage", "-created_at"], name="epcg_req_stage_created"),
            models.Index(fields=["purchase_assignee", "stage"], name="epcg_req_purch_stage"),
            models.Index(fields=["gst_assignee", "stage"], name="epcg_req_gst_stage"),
            models.Index(fields=["import_assignee", "stage"], name="epcg_req_imp_stage"),
            models.Index(fields=["hod_assignee", "stage"], name="epcg_req_hod_stage"),
        ]

    def __str__(self):
        return self.request_no or f"EPCG Request #{self.pk}"

    # ── derived state ───────────────────────────────────────────────────────
    @property
    def stage_label(self):
        if self.stage == self.STAGE_COMPLETED:
            return self._after_registration()[0]
        return dict(self.STAGE_CHOICES).get(self.stage, self.stage)

    @property
    def stage_css(self):
        if self.stage == self.STAGE_COMPLETED:
            return self._after_registration()[1]
        return self.STAGE_CSS.get(self.stage, "slate")

    def post_registration(self):
        """Where a registered request stands: (licence issued, Part II done,
        Part III done).

        `completed` means Part I is registered; the licence then still has to
        be issued, the goods imported and installed (Part II) and the export
        obligation discharged (Part III). Those are not stages — GST keeps
        Parts II and III up to date in parallel — so they are read from the
        parts themselves.
        """
        part_i = getattr(self, "part_i", None)
        if part_i is None or not (part_i.epcg_license_no or "").strip():
            return False, False, False
        part_ii = getattr(self, "part_ii", None)
        part_iii = getattr(self, "part_iii", None)
        return (
            True,
            bool(part_ii and part_ii.import_status == EPCGPartII.IMPORT_COMPLETED
                 and part_ii.ic_approval_date),
            bool(part_iii and part_iii.eo_status == EPCGPartIII.EO_FULFILLED),
        )

    def _after_registration(self):
        issued, part_ii_done, part_iii_done = self.post_registration()
        if not issued:
            return "Awaiting Licence No.", "purple"
        if part_ii_done and part_iii_done:
            return "Completed", "green"
        if part_ii_done:
            return "With GST (Part III)", "teal"
        if part_iii_done:
            return "With GST (Part II)", "teal"
        return "With GST (Part II & III)", "teal"

    @property
    def is_terminal(self):
        return self.stage in (self.STAGE_COMPLETED, self.STAGE_REJECTED)

    @property
    def is_part_a_open(self):
        """Part A is with Production: a fresh draft or sent back to fix."""
        return self.stage in (self.STAGE_DRAFT, self.STAGE_PART_A_RECTIFICATION)

    @property
    def reached_purchase(self):
        """Whether the HOD has released this request to Purchase at least once.

        Before that, Part B, its documents and the Purchase queue have nothing
        to show. After it, Purchase keeps sight of the request even while Part
        A is back with Production for a correction Purchase may have asked for.
        """
        return bool(self.hod_approved_at) or self.stage not in (
            self.STAGE_DRAFT, self.STAGE_HOD, self.STAGE_PART_A_RECTIFICATION)

    # The tracker collapses the nine stages onto the eight steps a requester
    # thinks in. A rectification is the same step as the one it returned to,
    # drawn as "returned" so it does not read as progress.
    PROGRESS_STEPS = ["Part A", "HOD", "Purchase", "Import / GST", "Part I",
                      "Part II", "Part III", "Done"]
    STAGE_STEP = {
        STAGE_DRAFT: 0,
        STAGE_PART_A_RECTIFICATION: 0,
        STAGE_HOD: 1,
        STAGE_PURCHASE: 2,
        STAGE_RECTIFICATION: 2,
        STAGE_PARALLEL: 3,
        STAGE_GST_PART_I: 4,
        STAGE_COMPLETED: 5,
    }

    @property
    def progress_steps(self):
        """[{label, state}] for the tracker; state is one of done, current,
        returned, rejected or todo."""
        last_step = len(self.PROGRESS_STEPS) - 1
        if self.stage == self.STAGE_REJECTED:
            # Only a reject decision ends a request, so the step that stopped
            # it is the role of the last reject recorded.
            last = (self.approvals
                    .filter(decision=EPCGApproval.DECISION_REJECTED)
                    .order_by("-created_at").first())
            at = {"hod": 1, "purchase": 2}.get(last.role if last else "", 3)
            states = ["done"] * at + ["rejected"] + ["todo"] * (last_step - at)
        elif self.stage == self.STAGE_COMPLETED:
            # Part I stays current until DGFT's licence number is in; Parts
            # II and III then run side by side, so both may be current.
            issued, part_ii_done, part_iii_done = self.post_registration()
            if not issued:
                states = ["done"] * 4 + ["current"] + ["todo"] * 3
            else:
                states = ["done"] * 5 + [
                    "done" if part_ii_done else "current",
                    "done" if part_iii_done else "current",
                    "done" if part_ii_done and part_iii_done else "todo"]
        else:
            at = self.STAGE_STEP.get(self.stage, 0)
            here = ("returned" if self.stage in (self.STAGE_PART_A_RECTIFICATION,
                                                 self.STAGE_RECTIFICATION)
                    else "current")
            states = ["done"] * at + [here] + ["todo"] * (last_step - at)
        return [{"label": label, "state": state}
                for label, state in zip(self.PROGRESS_STEPS, states)]

    def latest_hod_approval(self):
        """The HOD's decision for the CURRENT Part A round, if any."""
        return (self.approvals
                .filter(role=EPCGApproval.ROLE_HOD, part_a_round=self.part_a_round)
                .order_by("-created_at")
                .first())

    def last_part_a_send_back(self):
        """Most recent send-back of Part A, by the HOD or by Purchase."""
        return (self.approvals
                .filter(role__in=[EPCGApproval.ROLE_HOD, EPCGApproval.ROLE_PURCHASE],
                        decision=EPCGApproval.DECISION_RECTIFICATION)
                .order_by("-created_at")
                .first())

    def latest_approval(self, role):
        """Most recent Import or GST decision for the CURRENT round.

        Scoped to the round because a rectification makes every earlier
        decision historical: after a bounce both approvers must look again, and
        a stale approval from round 1 must not satisfy the gate in round 2.
        """
        return (self.approvals
                .filter(role=role, rectification_round=self.rectification_round)
                .order_by("-created_at")
                .first())


class EPCGMachineryRequirement(AuditSoftDeleteModel):
    """Part A — one row of the Production machinery requirement table."""

    TYPE_CHOICES = [("RM", "RM"), ("SFG", "SFG"), ("FG", "FG")]

    request = models.ForeignKey(EPCGRequest, on_delete=models.CASCADE,
                                related_name="machinery")
    row_no = models.PositiveIntegerField(default=1)

    description = models.CharField(max_length=500, blank=True)
    application_function = models.CharField(max_length=500, blank=True)
    goods_produced = models.CharField(max_length=500, blank=True)
    # SAP `Material` from the purchase requisition upload, or typed.
    material_code = models.CharField(max_length=60, blank=True)
    hsn_code = models.CharField(max_length=60, blank=True)
    goods_type = models.CharField(max_length=10, blank=True, choices=TYPE_CHOICES)
    quantity = models.PositiveIntegerField(null=True, blank=True)
    plant_location = models.CharField(max_length=500, blank=True)
    machine_used_for = models.CharField(max_length=120, blank=True)

    class Meta:
        db_table = "epcg_machinery_requirement"
        ordering = ["row_no", "id"]
        verbose_name = "EPCG Machinery Requirement Row"
        verbose_name_plural = "EPCG Machinery Requirement Rows"


class EPCGPurchaseOrder(AuditSoftDeleteModel):
    """Part B — one purchase order raised against the request's indent.

    An indent may be bought from several suppliers, so Purchase lists every PO
    here (typed, or bulk-uploaded from the template) and completes each with
    its country and port before submitting.
    """

    request = models.ForeignKey(EPCGRequest, on_delete=models.CASCADE,
                                related_name="purchase_orders")
    row_no = models.PositiveIntegerField(default=1)

    po_no = models.CharField(max_length=100, blank=True)
    po_date = models.DateField(null=True, blank=True)
    pi_no = models.CharField(max_length=100, blank=True)
    pi_date = models.DateField(null=True, blank=True)
    expected_delivery_date = models.DateField(null=True, blank=True)
    supplier_name_address = models.TextField(blank=True)
    country = models.CharField(max_length=120, blank=True)
    port = models.ForeignKey(EPCGPort, null=True, blank=True,
                             on_delete=models.PROTECT,
                             related_name="purchase_orders")

    class Meta:
        db_table = "epcg_purchase_order"
        ordering = ["row_no", "id"]
        verbose_name = "EPCG Purchase Order"
        verbose_name_plural = "EPCG Purchase Orders"

    def __str__(self):
        return self.po_no or f"PO row {self.row_no}"


class EPCGCapitalGood(AuditSoftDeleteModel):
    """Part B — one row of the Purchase capital-goods table.

    `total_value_in_fc` is stored rather than derived on read because it is the
    figure the supplier quoted and the figure Part I's FOB is summed from; a
    later correction to qty or unit price must not silently restate a value the
    licence was already applied for.
    """

    request = models.ForeignKey(EPCGRequest, on_delete=models.CASCADE,
                                related_name="capital_goods")
    row_no = models.PositiveIntegerField(default=1)

    description = models.CharField(max_length=500, blank=True)
    hsn_code = models.CharField(max_length=60, blank=True)
    # The SAP "Material" of the PO line — the asset code Part II reports.
    # Filled by the PO upload; typed by Purchase for a PO entered by hand.
    material_code = models.CharField(max_length=60, blank=True)
    quantity = models.DecimalField(**DEC)
    uom = models.CharField(max_length=40, blank=True)
    price_in_fc = models.DecimalField(**DEC)
    currency = models.CharField(max_length=20, blank=True)
    total_value_in_fc = models.DecimalField(**DEC)

    class Meta:
        db_table = "epcg_capital_good"
        ordering = ["row_no", "id"]
        verbose_name = "EPCG Capital Goods Row"
        verbose_name_plural = "EPCG Capital Goods Rows"


class EPCGPartBVersion(AuditSoftDeleteModel):
    """Frozen snapshot of Part B as submitted at the end of one round.

    The spec requires Part B to be versioned "so rectification history is
    preserved". Storing it as a JSON snapshot rather than as shadow tables
    keeps the live tables single-purpose: the snapshot is only ever read back
    for the history drawer and never queried across requests, so it does not
    need to be relational.
    """

    request = models.ForeignKey(EPCGRequest, on_delete=models.CASCADE,
                                related_name="part_b_versions")
    version = models.PositiveIntegerField()
    rectification_round = models.PositiveIntegerField(default=0)
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True,
                                     blank=True, on_delete=models.SET_NULL)
    payload = models.JSONField(default=dict)

    class Meta:
        db_table = "epcg_part_b_version"
        ordering = ["-version"]
        unique_together = [["request", "version"]]
        verbose_name = "EPCG Part B Version"
        verbose_name_plural = "EPCG Part B Versions"


def epcg_document_path(instance, filename):
    """epcg/{requestId}/{docType}_{timestamp}.pdf — the convention the brief
    specifies, matching how Logistic Cost names its invoice PDFs.

    The timestamp is what keeps a replaced document from overwriting the one an
    approver already looked at: a rectification round re-uploads the same
    doc_type, and the earlier file has to stay readable behind the superseded
    record.
    """
    from django.utils import timezone

    # Microseconds as well: several files of one type arrive in a single
    # multi-file upload, inside the same second.
    stamp = timezone.now().strftime("%Y%m%d%H%M%S%f")
    return f"epcg/{instance.request_id}/{instance.doc_type}_{stamp}.pdf"


def epcg_licence_path(instance, filename):
    """epcg/{requestId}/licence_{timestamp}{ext} — the licence DGFT issued.

    Unlike the Part B documents it may be any file type (a PDF, an Excel
    sheet, a scan), so the uploaded extension is kept. The timestamp keeps a
    replacement from overwriting a copy that was already mailed out.
    """
    import os

    from django.utils import timezone

    stamp = timezone.now().strftime("%Y%m%d%H%M%S%f")
    ext = os.path.splitext(filename or "")[1].lower()[:10]
    return f"epcg/{instance.request_id}/licence_{stamp}{ext}"


class EPCGDocument(AuditSoftDeleteModel):
    """One PDF under one of the three mandatory Part B document types.

    A type may hold several current files (a PO with amendments, a catalog in
    parts, more than one PI); at least one of each type is required to submit.

    Superseded uploads are kept (is_current=False) rather than deleted, because
    an approver who rejected round 1 must still be able to see the document
    they were looking at when they did.
    """

    DOC_PO = "po"
    DOC_CATALOG = "catalog"
    DOC_PI = "pi"
    DOC_CHOICES = [
        (DOC_PO, "Purchase Order"),
        (DOC_CATALOG, "Catalog"),
        (DOC_PI, "Proforma Invoice"),
    ]

    # All three are mandatory before Purchase can submit; the tuple is the
    # single source that both the validator and the upload UI read.
    REQUIRED = (DOC_PO, DOC_CATALOG, DOC_PI)

    MAX_BYTES = 10 * 1024 * 1024
    # Current files per type. A ceiling, not a target — it stops a mis-click
    # on a whole folder from attaching it to a licence application.
    MAX_FILES_PER_TYPE = 10

    request = models.ForeignKey(EPCGRequest, on_delete=models.CASCADE,
                                related_name="documents")
    doc_type = models.CharField(max_length=20, choices=DOC_CHOICES)
    file = models.FileField(upload_to=epcg_document_path)
    original_name = models.CharField(max_length=255, blank=True)
    size_bytes = models.PositiveIntegerField(default=0)
    rectification_round = models.PositiveIntegerField(default=0)
    is_current = models.BooleanField(default=True)

    class Meta:
        db_table = "epcg_document"
        ordering = ["doc_type", "-created_at"]
        verbose_name = "EPCG Document"
        verbose_name_plural = "EPCG Documents"
        indexes = [
            models.Index(fields=["request", "doc_type", "is_current"],
                         name="epcg_doc_current"),
        ]

    def __str__(self):
        return f"{self.get_doc_type_display()} · {self.original_name}"


class EPCGApproval(AuditSoftDeleteModel):
    """One decision on a request: the HOD on Part A, Purchase sending Part A
    back, or Import / GST in Stage 3.

    A row per decision per round, never updated in place, so the audit drawer
    can show that Import approved in round 1, requested rectification in round
    2 and approved again in round 3.
    """

    ROLE_HOD = "hod"
    ROLE_PURCHASE = "purchase"
    ROLE_IMPORT = "import"
    ROLE_GST = "gst"
    ROLE_CHOICES = [
        (ROLE_HOD, "HOD / Reporting Head"),
        (ROLE_PURCHASE, "Purchase Department"),
        (ROLE_IMPORT, "Import Department"),
        (ROLE_GST, "GST Team"),
    ]

    DECISION_APPROVED = "approved"
    DECISION_REJECTED = "rejected"
    DECISION_RECTIFICATION = "rectification"
    DECISION_CHOICES = [
        (DECISION_APPROVED, "Approved"),
        (DECISION_REJECTED, "Rejected (Final)"),
        (DECISION_RECTIFICATION, "Rectification Requested"),
    ]

    request = models.ForeignKey(EPCGRequest, on_delete=models.CASCADE,
                                related_name="approvals")
    role = models.CharField(max_length=10, choices=ROLE_CHOICES)
    decision = models.CharField(max_length=20, choices=DECISION_CHOICES)
    remark = models.TextField(blank=True)
    rectification_round = models.PositiveIntegerField(default=0)
    # The Part A round this decision belongs to. Only meaningful for HOD and
    # Purchase rows; Import and GST decisions are scoped by rectification_round.
    part_a_round = models.PositiveIntegerField(default=0)

    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True,
                                   blank=True, on_delete=models.SET_NULL)
    decided_by_email = models.EmailField(blank=True)

    # Set when GST approves over a standing Import rejection. The reason is
    # mandatory at the service layer — an override is the one action here that
    # discards another department's decision, so it may not be silent.
    is_override = models.BooleanField(default=False)
    override_reason = models.TextField(blank=True)

    class Meta:
        db_table = "epcg_approval"
        ordering = ["-created_at"]
        verbose_name = "EPCG Approval"
        verbose_name_plural = "EPCG Approvals"
        indexes = [
            models.Index(fields=["request", "role", "rectification_round"],
                         name="epcg_appr_round"),
        ]


class EPCGMergeGroup(AuditSoftDeleteModel):
    """Several Stage 4 requests filed as ONE EPCG application.

    GST may merge requests of the same company — different indents, different
    POs — so DGFT receives one application for them. Each member keeps its own
    Part I sheet (header and machinery rows); what the group shares is the
    licence block, which is written to every member's EPCGPartI so a demerge
    leaves each request holding the particulars it was filed under.

    The group number comes from the same EPCG-YYYY-NNNN sequence as requests,
    so it can never be confused with one. A demerge soft-deletes the group and
    each member goes back to its own request number.
    """

    group_no = models.CharField(max_length=30, unique=True, editable=False)
    company = models.ForeignKey(EPCGCompany, null=True, blank=True,
                                on_delete=models.PROTECT,
                                related_name="merge_groups")

    class Meta:
        db_table = "epcg_merge_group"
        ordering = ["-created_at"]
        verbose_name = "EPCG Merged Application"
        verbose_name_plural = "EPCG Merged Applications"

    def __str__(self):
        return self.group_no

    def members(self):
        """The requests filed under this application, oldest number first."""
        return (EPCGRequest.objects
                .filter(part_i__merge_group=self)
                .select_related("part_i")
                .order_by("request_no"))


class EPCGPartI(AuditSoftDeleteModel):
    """Stage 4 — the import duty calculation and licence particulars.

    Percentages and exchange rates are what GST types; every *_value column is
    computed by services/calculations.py and written here so the registered
    licence keeps the numbers it was filed with, even if a rate is corrected
    later. Nothing on this model is recalculated on read.
    """

    request = models.OneToOneField(EPCGRequest, on_delete=models.CASCADE,
                                   related_name="part_i")

    # ── Part I register header (the "Part I" sheet of Format.xlsx) ──────────
    # The carried-forward values are COPIED here rather than read from the
    # request, because the GST team may correct them on the register (a PO
    # date typo, a supplier address) without reopening Part A or Part B.
    # The POs themselves are EPCGPartIPurchaseOrder rows, one per Part B PO.
    dgft_lic_sr_no = models.CharField(max_length=60, blank=True)
    indent_no = models.CharField(max_length=100, blank=True)
    indent_date = models.DateField(null=True, blank=True)
    plant_location = models.CharField(max_length=500, blank=True)
    indent_raised_by = models.CharField(max_length=160, blank=True)
    production_incharge = models.CharField(max_length=255, blank=True)
    plant_head = models.CharField(max_length=255, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)

    STATUS_IN_PROGRESS = "Application In Progress"
    STATUS_APPLICATION_SUBMITTED = "Application Submitted"
    STATUS_LICENSE_ISSUED = "License Issued"

    # Set while this request is filed together with others; see EPCGMergeGroup.
    merge_group = models.ForeignKey(EPCGMergeGroup, null=True, blank=True,
                                    on_delete=models.SET_NULL,
                                    related_name="part_is")

    # Licence particulars.
    epcg_license_no = models.CharField(max_length=100, blank=True)
    epcg_license_date = models.DateField(null=True, blank=True)
    license_status = models.CharField(max_length=120, blank=True)
    application_file_no = models.CharField(max_length=100, blank=True)
    application_file_date = models.DateField(null=True, blank=True)
    # The licence document itself. Like the date it belongs to the licence
    # number: it can only be attached once a number is entered. On a merged
    # application every member points at the same stored file.
    license_file = models.FileField(upload_to=epcg_licence_path, blank=True,
                                    max_length=255)
    license_file_name = models.CharField(max_length=255, blank=True)
    license_file_size = models.PositiveIntegerField(default=0)

    # Request-level rates from the first version of Stage 4, which calculated
    # once on the summed FOB. Rates now live on each EPCGPartIItem; these are
    # kept only so drafts saved before the change still open in the admin.
    freight_percent = models.DecimalField(**DEC)
    insurance_percent = models.DecimalField(**DEC)
    exchange_rate_import = models.DecimalField(**DEC)
    bcd_percent = models.DecimalField(**DEC)
    sws_percent = models.DecimalField(**DEC)
    edu_cess_percent = models.DecimalField(**DEC)
    igst_percent = models.DecimalField(**DEC)
    exchange_rate_export = models.DecimalField(**DEC)

    # The multiplier is stored per row, not read from settings at display time,
    # because it is policy that can change: a licence filed at 6x must keep
    # reporting 6x after the default moves.
    export_obligation_multiplier = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("6.00"))

    # Derived — the TOTAL row of the item grid, written by the calculation
    # engine on every save and never edited directly. `fob_value_fc` holds the
    # summed Price in FC.
    fob_value_fc = models.DecimalField(**DEC)
    freight_value = models.DecimalField(**DEC)
    insurance_value = models.DecimalField(**DEC)
    cif_value = models.DecimalField(**DEC)
    assessable_value = models.DecimalField(**DEC)
    bcd_value = models.DecimalField(**DEC)
    sws_value = models.DecimalField(**DEC)
    edu_cess_value = models.DecimalField(**DEC)
    igst_value = models.DecimalField(**DEC)
    duty_saved_inr = models.DecimalField(**DEC)
    duty_saved_fc = models.DecimalField(**DEC)
    export_obligation_inr = models.DecimalField(**DEC)
    export_obligation_fc = models.DecimalField(**DEC)

    class Meta:
        db_table = "epcg_part_i"
        verbose_name = "EPCG Part I"
        verbose_name_plural = "EPCG Part I"

    def __str__(self):
        return f"Part I · {self.request_id}"

    @classmethod
    def status_for(cls, license_no, application_file_no=""):
        """Derived, never typed, so it cannot disagree with the numbers:
        a licence number means issued; otherwise a DGFT application file
        number means the application is submitted; neither means it is still
        being prepared."""
        if (license_no or "").strip():
            return cls.STATUS_LICENSE_ISSUED
        if (application_file_no or "").strip():
            return cls.STATUS_APPLICATION_SUBMITTED
        return cls.STATUS_IN_PROGRESS

    @property
    def current_status(self):
        return self.status_for(self.epcg_license_no, self.application_file_no)


class EPCGPartIPurchaseOrder(AuditSoftDeleteModel):
    """One PO on the Part I register, copied from Part B's purchase orders.

    A copy, like the rest of the register header, so GST can correct a PO
    date or supplier address on the register without reopening Part B. The
    port is kept as its "Name (CODE)" text for the same reason.
    """

    part_i = models.ForeignKey(EPCGPartI, on_delete=models.CASCADE,
                               related_name="purchase_orders")
    row_no = models.PositiveIntegerField(default=1)

    po_no = models.CharField(max_length=100, blank=True)
    po_date = models.DateField(null=True, blank=True)
    pi_no = models.CharField(max_length=100, blank=True)
    pi_date = models.DateField(null=True, blank=True)
    expected_delivery_date = models.DateField(null=True, blank=True)
    supplier_name_address = models.TextField(blank=True)
    country = models.CharField(max_length=120, blank=True)
    port = models.CharField(max_length=240, blank=True)

    class Meta:
        db_table = "epcg_part_i_purchase_order"
        ordering = ["row_no", "id"]
        verbose_name = "EPCG Part I Purchase Order"
        verbose_name_plural = "EPCG Part I Purchase Orders"

    def __str__(self):
        return f"{self.part_i_id} · PO {self.po_no or self.row_no}"


class EPCGPartIItem(AuditSoftDeleteModel):
    """One machine on the Part I register — one row of the sheet's grid.

    Each row carries its own rates because one PI can mix currencies and duty
    rates. Inputs are what GST typed; the *_value columns are written by
    services/calculations.compute_row and are never edited directly.
    """

    part_i = models.ForeignKey(EPCGPartI, on_delete=models.CASCADE,
                               related_name="items")
    row_no = models.PositiveIntegerField(default=1)

    # The machine as the PO names it (copied from Part B, read-only on screen)
    # and as GST words it on the EPCG application — the one filed with DGFT.
    description_po = models.CharField(max_length=500, blank=True)
    description = models.CharField(max_length=500, blank=True)
    # SAP Material of the PO line, from Part B — the asset code in Part II.
    material_code = models.CharField(max_length=60, blank=True)
    hsn_code = models.CharField(max_length=20, blank=True)
    quantity = models.DecimalField(**DEC)
    # The row's value as the PO states it — copied from Part B and read-only
    # on screen, so the register always shows what was bought at.
    price_in_fc_po = models.DecimalField(**DEC)
    # "Price in FC (Dollar)": the row's value in foreign currency as GST files
    # it — starts as the PO value, editable, and what freight, insurance and
    # the duties are calculated on (the sheet's column O).
    price_in_fc = models.DecimalField(**DEC)
    currency = models.CharField(max_length=20, blank=True)
    application_function = models.CharField(max_length=500, blank=True)
    fg_details = models.CharField(max_length=500, blank=True)
    fg_hsn_code = models.CharField(max_length=20, blank=True)

    # Inputs. Freight and insurance are decimal factors (0.20 = 20%); BCD, SWS
    # and IGST are percentages (7.5 = 7.5%) — both as the workbook has them.
    freight_percent = models.DecimalField(max_digits=20, decimal_places=6,
                                          null=True, blank=True)
    insurance_percent = models.DecimalField(max_digits=20, decimal_places=6,
                                            null=True, blank=True)
    exchange_rate_import = models.DecimalField(**DEC)
    bcd_percent = models.DecimalField(**DEC)
    sws_percent = models.DecimalField(**DEC)
    igst_percent = models.DecimalField(**DEC)
    exchange_rate_export = models.DecimalField(**DEC)
    export_obligation_multiplier = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("6.00"))

    # Derived.
    freight_value = models.DecimalField(**DEC)
    insurance_value = models.DecimalField(**DEC)
    cif_value = models.DecimalField(**DEC)
    assessable_value = models.DecimalField(**DEC)
    bcd_value = models.DecimalField(**DEC)
    sws_value = models.DecimalField(**DEC)
    igst_value = models.DecimalField(**DEC)
    duty_saved_inr = models.DecimalField(**DEC)
    duty_saved_fc = models.DecimalField(**DEC)
    export_obligation_inr = models.DecimalField(**DEC)
    export_obligation_fc = models.DecimalField(**DEC)

    class Meta:
        db_table = "epcg_part_i_item"
        ordering = ["row_no", "id"]
        verbose_name = "EPCG Part I Machine Row"
        verbose_name_plural = "EPCG Part I Machine Rows"

    def __str__(self):
        return f"{self.part_i_id} · row {self.row_no}"


class EPCGPartII(AuditSoftDeleteModel):
    """Part II (Form 2) — imports against an issued licence: one BOE per
    machine line, and the Installation Certificate.

    Opens once Part I is registered and DGFT has issued the licence number.
    It is never submitted: GST keeps it up to date as goods arrive, and the
    import status follows the lines. On a merged application the IC fields
    are written to every member, like the licence block of Part I.
    """

    IMPORT_PENDING = "Import Pending"
    IMPORT_PARTIAL = "Partially Imported"
    IMPORT_COMPLETED = "Import Completed"

    IC_PENDING = "Pending"
    IC_APPROVED = "Yes"

    request = models.OneToOneField(EPCGRequest, on_delete=models.CASCADE,
                                   related_name="part_ii")
    ic_file_no = models.CharField(max_length=100, blank=True)
    ic_file_date = models.DateField(null=True, blank=True)
    ic_approval_date = models.DateField(null=True, blank=True)
    # Derived from the lines on every save; stored so lists can filter on it.
    import_status = models.CharField(max_length=40, blank=True,
                                     default=IMPORT_PENDING)
    saved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "epcg_part_ii"
        verbose_name = "EPCG Part II"
        verbose_name_plural = "EPCG Part II"

    def __str__(self):
        return f"Part II · {self.request_id}"

    @property
    def ic_approval_status(self):
        return self.IC_APPROVED if self.ic_approval_date else self.IC_PENDING

    @classmethod
    def line_status(cls, boe_no, boe_date, received_qty, po_qty):
        """A line is pending until its BOE is entered, then completed when
        everything ordered has been received and partial otherwise."""
        if not ((boe_no or "").strip() and boe_date):
            return cls.IMPORT_PENDING
        if (received_qty is not None and po_qty is not None
                and received_qty == po_qty):
            return cls.IMPORT_COMPLETED
        return cls.IMPORT_PARTIAL

    @classmethod
    def overall_status(cls, statuses):
        statuses = list(statuses)
        if statuses and all(s == cls.IMPORT_COMPLETED for s in statuses):
            return cls.IMPORT_COMPLETED
        if not statuses or all(s == cls.IMPORT_PENDING for s in statuses):
            return cls.IMPORT_PENDING
        return cls.IMPORT_PARTIAL


class EPCGPartIIItem(AuditSoftDeleteModel):
    """One machine line of Part II — what GST types against a Part I line.

    Everything Part I already holds (descriptions, PO qty, the duty and
    obligation figures) is read from the Part I line, which is frozen once
    registered, rather than copied here.
    """

    part_ii = models.ForeignKey(EPCGPartII, on_delete=models.CASCADE,
                                related_name="items")
    part_i_item = models.ForeignKey(EPCGPartIItem, null=True, blank=True,
                                    on_delete=models.SET_NULL,
                                    related_name="part_ii_items")
    row_no = models.PositiveIntegerField(default=1)

    asset_code = models.CharField(max_length=60, blank=True)
    price_in_fc_boe = models.DecimalField(**DEC)
    currency_boe = models.CharField(max_length=20, blank=True)
    received_qty = models.DecimalField(**DEC)
    invoice_no = models.CharField(max_length=100, blank=True)
    invoice_date = models.DateField(null=True, blank=True)
    boe_no = models.CharField(max_length=100, blank=True)
    boe_date = models.DateField(null=True, blank=True)
    import_status = models.CharField(max_length=40, blank=True,
                                     default=EPCGPartII.IMPORT_PENDING)

    class Meta:
        db_table = "epcg_part_ii_item"
        ordering = ["row_no", "id"]
        verbose_name = "EPCG Part II Machine Row"
        verbose_name_plural = "EPCG Part II Machine Rows"

    def __str__(self):
        return f"{self.part_ii_id} · row {self.row_no}"


class EPCGPartIII(AuditSoftDeleteModel):
    """Part III (Form 3) — the export obligation against an issued licence.

    Opens with Part II, once DGFT has issued the licence number, and like it
    is never submitted: GST adds shipping bills as goods are exported and the
    EO status follows. Per machine line GST types the actual duty saved as per
    BOE and the installation date (EPCGPartIIIItem); per application the
    shipments (EPCGPartIIIExport) and the licence's own status.

    On a merged application the licence-level fields and the EO status are
    written to every member, like Part II's IC block; the shipments hang off
    the first member only, since they are exported against the licence, not
    against one request.
    """

    EO_PENDING = "EO Pending"
    EO_PARTIAL = "EO Partially Fulfilled"
    EO_FULFILLED = "EO Fulfilled"

    request = models.OneToOneField(EPCGRequest, on_delete=models.CASCADE,
                                   related_name="part_iii")
    # "Status of EPCG License", "File No." and "Action Remarks" of Format.xlsx.
    license_status = models.CharField(max_length=120, blank=True)
    file_no = models.CharField(max_length=100, blank=True)
    action_remarks = models.TextField(blank=True)
    # Derived over the whole application on every save; stored so the queue
    # and the launcher count can filter on it.
    eo_status = models.CharField(max_length=40, blank=True, default=EO_PENDING)
    saved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "epcg_part_iii"
        verbose_name = "EPCG Part III"
        verbose_name_plural = "EPCG Part III"

    def __str__(self):
        return f"Part III · {self.request_id}"

    @classmethod
    def status_for(cls, obligation, fulfilled):
        """Pending with nothing exported, fulfilled once the exports reach the
        obligation, partial in between."""
        if not fulfilled:
            return cls.EO_PENDING
        if obligation is not None and fulfilled >= obligation:
            return cls.EO_FULFILLED
        return cls.EO_PARTIAL


class EPCGPartIIIItem(AuditSoftDeleteModel):
    """One machine line of Part III — the actual duty saved as per BOE and the
    installation date, typed against a Part I line. The licence figures are
    read from that line, not copied."""

    part_iii = models.ForeignKey(EPCGPartIII, on_delete=models.CASCADE,
                                 related_name="items")
    part_i_item = models.ForeignKey(EPCGPartIItem, null=True, blank=True,
                                    on_delete=models.SET_NULL,
                                    related_name="part_iii_items")
    row_no = models.PositiveIntegerField(default=1)

    actual_duty_saved_inr = models.DecimalField(**DEC)
    actual_duty_saved_fc = models.DecimalField(**DEC)
    installation_date = models.DateField(null=True, blank=True)
    # Derived: the actual duty times the line's export obligation multiplier.
    actual_export_obligation_inr = models.DecimalField(**DEC)
    actual_export_obligation_fc = models.DecimalField(**DEC)

    class Meta:
        db_table = "epcg_part_iii_item"
        ordering = ["row_no", "id"]
        verbose_name = "EPCG Part III Machine Row"
        verbose_name_plural = "EPCG Part III Machine Rows"

    def __str__(self):
        return f"{self.part_iii_id} · row {self.row_no}"


class EPCGPartIIIExport(AuditSoftDeleteModel):
    """One export shipment (shipping bill) counted towards the obligation.

    What GST types is the shipping bill, invoice, BRC and the rates; the
    *_inr / *_usd values and the difference in receipt are written by
    services/part_iii.py and never edited directly.
    """

    part_iii = models.ForeignKey(EPCGPartIII, on_delete=models.CASCADE,
                                 related_name="exports")
    row_no = models.PositiveIntegerField(default=1)

    goods_description = models.CharField(max_length=500, blank=True)
    hsn_code = models.CharField(max_length=20, blank=True)
    invoice_no = models.CharField(max_length=100, blank=True)
    invoice_date = models.DateField(null=True, blank=True)
    invoice_value = models.DecimalField(**DEC)
    sb_no = models.CharField(max_length=100, blank=True)
    sb_date = models.DateField(null=True, blank=True)
    port_code = models.CharField(max_length=60, blank=True)
    brc_no = models.CharField(max_length=100, blank=True)
    brc_date = models.DateField(null=True, blank=True)
    export_proceeds = models.DecimalField(**DEC)
    currency = models.CharField(max_length=20, blank=True)
    fob_value_fc = models.DecimalField(**DEC)
    # INR per unit of `currency`, and INR per USD.
    exchange_rate_fc = models.DecimalField(**DEC)
    exchange_rate_usd = models.DecimalField(**DEC)

    # Derived.
    difference_in_receipt = models.DecimalField(**DEC)
    fob_value_inr = models.DecimalField(**DEC)
    fob_value_usd = models.DecimalField(**DEC)

    class Meta:
        db_table = "epcg_part_iii_export"
        ordering = ["row_no", "id"]
        verbose_name = "EPCG Part III Export Shipment"
        verbose_name_plural = "EPCG Part III Export Shipments"

    def __str__(self):
        return f"{self.part_iii_id} · SB {self.sb_no or self.row_no}"


class EPCGLicenseRegister(AuditSoftDeleteModel):
    """Sheet-1 equivalent — the row created when Part I is finalised.

    Kept as its own table rather than a view over EPCGPartI because it is the
    hand-off point for Part II (BoE reconciliation) and Part III (export
    obligation tracking): those phases attach to a licence, which may later
    cover more than the one request that created it.
    """

    request = models.OneToOneField(EPCGRequest, on_delete=models.PROTECT,
                                   related_name="license_register")
    # Blank while the licence is applied for; filled in when DGFT issues it.
    license_no = models.CharField(max_length=100, blank=True, db_index=True)
    license_date = models.DateField(null=True, blank=True)
    license_status = models.CharField(max_length=60, blank=True)
    application_file_no = models.CharField(max_length=100, blank=True)
    application_file_date = models.DateField(null=True, blank=True)
    dgft_lic_sr_no = models.CharField(max_length=60, blank=True)
    # Part II (BoE / IC) finds its licence by licence number and PO number.
    # A request with several POs lists them all, comma-separated.
    po_no = models.CharField(max_length=500, blank=True, db_index=True)
    company = models.ForeignKey(EPCGCompany, null=True, blank=True,
                                on_delete=models.PROTECT)
    supplier_name_address = models.TextField(blank=True)
    country = models.CharField(max_length=500, blank=True)
    duty_saved_inr = models.DecimalField(**DEC)
    export_obligation_inr = models.DecimalField(**DEC)
    registered_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "epcg_license_register"
        ordering = ["-registered_at"]
        verbose_name = "EPCG License Register Entry"
        verbose_name_plural = "EPCG License Register"


class EPCGAuditEvent(AuditSoftDeleteModel):
    """Append-only trail behind the activity drawer.

    Mirrors VisaApplicationLog's shape so the drawer can reuse the Visa/LP
    activity-log markup, with two additions the EPCG workflow needs: the role
    the actor held at the time (a person can hold more than one), and the
    rectification round, so a three-round history reads in order.
    """

    ACTION_CHOICES = [
        ("created", "Request created"),
        ("draft_saved", "Draft saved"),
        ("field_changed", "Field changed"),
        ("sap_fetch", "Indent fetched from SAP"),
        ("sap_manual", "Indent entered manually"),
        ("submitted_to_hod", "Submitted to HOD"),
        ("hod_approved", "HOD approved"),
        ("hod_rejected", "HOD rejected"),
        ("hod_rectification", "HOD sent Part A back for rectification"),
        ("submitted_to_purchase", "Submitted to Purchase"),
        ("purchase_rectification", "Purchase sent Part A back for rectification"),
        ("purchase_rejected", "Rejected back to Production"),
        ("submitted_to_parallel", "Submitted for parallel approval"),
        ("import_approved", "Import Department approved"),
        ("import_rejected", "Import Department rejected"),
        ("import_rectification", "Import Department requested rectification"),
        ("gst_approved", "GST Team approved"),
        ("gst_rejected", "GST Team rejected"),
        ("gst_rectification", "GST Team requested rectification"),
        ("gst_override", "GST Team overrode Import decision"),
        ("document_uploaded", "Document uploaded"),
        ("document_replaced", "Document replaced"),
        ("part_i_saved", "Part I saved"),
        ("finalised", "Finalised and registered"),
        ("licence_updated", "Licence particulars updated"),
        ("licence_file_uploaded", "Licence document uploaded"),
        ("licence_mailed", "Licence document emailed"),
        ("part_ii_saved", "Part II saved"),
        ("part_iii_saved", "Part III saved"),
        ("merged", "Merged into one EPCG application"),
        ("demerged", "Demerged from EPCG application"),
        ("reassigned", "Reassigned"),
    ]

    request = models.ForeignKey(EPCGRequest, on_delete=models.CASCADE,
                                related_name="audit_events")
    action = models.CharField(max_length=40, choices=ACTION_CHOICES)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                              on_delete=models.SET_NULL)
    actor_email = models.EmailField(blank=True)
    actor_role = models.CharField(max_length=20, blank=True)
    rectification_round = models.PositiveIntegerField(default=0)

    # Free-text summary shown in the drawer.
    summary = models.CharField(max_length=500, blank=True)
    # Structured before/after for field_changed, so the drawer can render a
    # diff without parsing prose.
    detail = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "epcg_audit_event"
        ordering = ["-created_at", "-id"]
        verbose_name = "EPCG Audit Event"
        verbose_name_plural = "EPCG Audit Events"
        indexes = [
            models.Index(fields=["request", "-created_at"], name="epcg_audit_req"),
        ]

    def __str__(self):
        return f"{self.get_action_display()} · {self.actor_email}"
