
"""
reconciliation/models.py — GST / E-Invoice / E-Way Bill reconciliation storage.

ReconRecord is one reconciled document, backed by source columns generated
from schema.py, derived analytical columns, and an audit tail.

Text fields use empty strings where missing text is appropriate.
Nullable date and numeric fields preserve missing source values.
Deletes are soft: IsDeleted marks records as deleted.
"""

from decimal import Decimal, InvalidOperation
from typing import cast

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models.deletion import ProtectedError
from django.db.models.functions import Lower
from django.utils import timezone

from . import schema


DECIMAL_DIGITS = 19
DECIMAL_PLACES = 4
_QUANT = Decimal("0.0001")
_MAX_DECIMAL = Decimal(10) ** (DECIMAL_DIGITS - DECIMAL_PLACES)

#: The source columns stored as text. They are NOT NULL since 0011, while the
#: parser still hands a blank cell over as None, so ``ReconRecord.set`` writes
#: "" for it. Dates and numbers stay nullable.
TEXT_COLUMNS = (frozenset(schema.ALL_COLUMNS) - schema.DATE_COLUMNS
                - schema.INT_COLUMNS - schema.DECIMAL_COLUMNS)


def quantize_decimal(value):
    """Convert a value to a NUMERIC(19,4)-compatible Decimal or None."""
    if value is None:
        return None

    try:
        dec = value if isinstance(value, Decimal) else Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        return None

    if not dec.is_finite() or abs(dec) >= _MAX_DECIMAL:
        return None

    try:
        result = dec.quantize(_QUANT)
    except InvalidOperation:
        return None

    # Quantization can increase the number of integer digits.
    if abs(result) >= _MAX_DECIMAL:
        return None

    return result


def _field_for(column):
    """Return the Django field for a source column.

    Text columns use an empty string for missing values.
    Dates and numeric columns remain nullable so missing source data
    is not misrepresented as a real date or financial amount.
    """
    if column in schema.DATE_COLUMNS:
        return models.DateField(null=True, blank=True)

    if column in schema.INT_COLUMNS:
        return models.IntegerField(null=True, blank=True)

    if column in schema.DECIMAL_COLUMNS:
        return models.DecimalField(
            max_digits=DECIMAL_DIGITS,
            decimal_places=DECIMAL_PLACES,
            null=True,
            blank=True,
        )

    return models.TextField(blank=True, default="")


class ReconRecordQuerySet(models.QuerySet):
    def active(self):
        return self.filter(IsDeleted=False)

    def deleted(self):
        return self.filter(IsDeleted=True)


class ReconRecord(models.Model):
    """One document as GSTR-1, the IRP, and the e-way bill portal see it."""

    # -- Derived analytical columns -----------------------------------------

    Presence = models.CharField(max_length=3, blank=True, default="")
    ReasonRemark = models.CharField(max_length=200, blank=True, default="")
    Segment = models.CharField(max_length=40, blank=True, default="")
    Gstr1Section = models.CharField(max_length=40, blank=True, default="")
    Health = models.CharField(max_length=10, blank=True, default="")

    MaxGap = models.DecimalField(
        max_digits=DECIMAL_DIGITS,
        decimal_places=DECIMAL_PLACES,
        default=Decimal("0"),
    )

    ManualReason = models.BooleanField(default=False)
    # The hex fingerprint of the classifier (classify.py + billing_types.py +
    # sales_types.py + the active master rows + the B2CL threshold) that was in
    # force the last time this row was classified. A NULL means "last touched
    # before the stale-rules guard existed", which is treated as stale too.
    # Empty string represents an uninitialized rules fingerprint.
    # Pinned rows are kept at the current fingerprint on every classify call,
    # so a human verdict never shows up on the dashboard as stale against rules
    # it was never trying to agree with.
    RulesVersion = models.CharField(max_length=64, blank=True, default="")

    # -- Audit --------------------------------------------------------------

    CreatedBy = models.CharField(max_length=150, blank=True, default="")
    # When this row first entered the database, as opposed to ``UploadedAt``,
    # which moves to the newest file that touched the row on every upsert.
    # Null on rows that predate the column and could not be dated.
    CreatedAt = models.DateTimeField(null=True, blank=True, db_index=True)
    SourceFile = models.CharField(max_length=260, blank=True, default="")
    IsDeleted = models.BooleanField(default=False)
    DeletedAt = models.DateTimeField(null=True, blank=True)
    DeletedBy = models.CharField(max_length=150, blank=True, default="")
    UpdatedAt = models.DateTimeField(auto_now=True)
    # When the file that put this row into the database was uploaded. Set on
    # insert and on each upsert so the records grid can be filtered by *the
    # date the file was uploaded* rather than the GST date on the invoice —
    # the business team uploads one file per month and invoice dates spill
    # across months, so filtering by invoice date mixes batches.
    UploadedAt = models.DateTimeField(null=True, blank=True)
    ReconciledAt = models.DateTimeField(null=True, blank=True)
    ReconciledByJob = models.ForeignKey(
        "ReconImportJob", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="resolved_records")

    objects = ReconRecordQuerySet.as_manager()

    class Meta:
        db_table = "recon_records"
        verbose_name = "reconciliation record"
        verbose_name_plural = "reconciliation records"
        indexes = [
            models.Index(
                fields=["EntityGstin", "DocumentNumber", "DocumentType"],
                name="recon_doc_key_idx",
            ),
            models.Index(fields=["ReasonRemark"], name="recon_reason_idx"),
            models.Index(fields=["IsDeleted", "EntityGstin"], name="recon_deleted_idx"),
            models.Index(fields=["GstDocumentDate"], name="recon_gst_date_idx"),
            models.Index(fields=["Health"], name="recon_health_idx"),
            models.Index(fields=["UploadedAt"], name="recon_uploaded_idx"),
        ]

    def __str__(self):
        document_number = self.get("DocumentNumber") or "(no number)"
        document_type = self.get("DocumentType") or "?"
        return f"{document_number} · {document_type}"

    # -- Column access by name ---------------------------------------------

    def get(self, column):
        return getattr(self, column, None)

    def set(self, column, value):
        if value is None and column in TEXT_COLUMNS:
            value = ""
        setattr(self, column, value)

    #: Where a counterparty name may be stored, in the order to prefer them.
    #: Named here rather than inline in the property so a caller that needs to
    #: ``.only(...)`` these columns cannot drift out of step with the property
    #: that reads them (see views.py's records grid).
    PARTY_COLUMNS = (
        "EINVBillToTradeName",
        "EWBBillToTradeName",
        "GSTBillToTradeName",
        "GSTBillToLegalName",
    )

    @property
    def display_party(self):
        """The counterparty name for display only.

        Reads whichever source happens to carry it, without merging or
        renaming the stored columns — the export fills a different one of
        these depending on how the document was raised.
        """
        for column in self.PARTY_COLUMNS:
            value = getattr(self, column, None)
            if value and value.strip():
                return value.strip()
        return ""


# Attach the source columns in workbook order.
for _column in schema.ALL_COLUMNS:
    ReconRecord.add_to_class(_column, _field_for(_column))

del _column


class ReconBillingType(models.Model):
    """Editable billing-type master used by the classifier."""

    HEALTH_CHOICES = [
        ("ok", "Clear"),
        ("warn", "Watch"),
        ("bad", "Exception"),
    ]

    code = models.CharField(max_length=20, unique=True)
    description = models.CharField(max_length=120, blank=True, default="")
    doc_type = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text="The master's vocabulary: Invoice, Service, Challan, Jobwork, etc.",
    )
    gst_applicable = models.BooleanField(default=True)
    einv_applicable = models.BooleanField(default=True)
    ewb_applicable = models.BooleanField(default=True)

    final_remark = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text="Reason remark for a fully compliant row of this type.",
    )
    pending_remark = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text=(
            "Overrides the Dispatched Pending wording for this billing type. "
            "Leave blank to use the default wording."
        ),
    )
    health = models.CharField(max_length=10, choices=HEALTH_CHOICES, default="ok")
    other_conditions = models.TextField(blank=True, default="")
    is_active = models.BooleanField(
        default=True,
        help_text="Inactive codes fall through to generic rules.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "recon_billing_types"
        ordering = ["code"]
        verbose_name = "billing type"

    def __str__(self):
        return f"{self.code} — {self.description}"

    def as_rule(self):
        from .billing_types import BillingTypeRule

        return BillingTypeRule(
            code=self.code,
            description=self.description,
            doc_type=self.doc_type,
            gst_applicable=self.gst_applicable,
            einv_applicable=self.einv_applicable,
            ewb_applicable=self.ewb_applicable,
            final_remark=self.final_remark,
            health=self.health,
            other_conditions=self.other_conditions,
            pending_remark=self.pending_remark,
        )


class ReconSalesType(models.Model):
    """Editable sales-type master used for GSTR-1 classification."""

    code = models.CharField(
        max_length=20,
        unique=True,
        help_text="GstTransactionType exactly as the export spells it.",
    )
    description = models.CharField(max_length=120, blank=True, default="")
    gstr1_section = models.CharField(
        max_length=40,
        help_text="GSTR-1 section for documents of this type.",
    )
    is_export = models.BooleanField(
        default=False,
        help_text="Export section takes precedence over credit/debit-note rules.",
    )
    is_b2c = models.BooleanField(
        default=False,
        help_text="Apply the B2CL inter-state threshold rule.",
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Inactive codes fall through to built-in rules.",
    )
    notes = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "recon_sales_types"
        ordering = ["code"]
        verbose_name = "sales type"

    def __str__(self):
        return f"{self.code} — {self.description}"

    def as_rule(self):
        from .sales_types import SalesTypeRule

        return SalesTypeRule(
            code=self.code,
            description=self.description,
            gstr1_section=self.gstr1_section,
            is_export=self.is_export,
            is_b2c=self.is_b2c,
            notes=self.notes,
        )


class ReconReasonRule(models.Model):
    """Portal-authored rules that refine the classifier's verdict."""

    SEGMENT_CHOICES = [
        ("GST", "GST"),
        ("NAP", "NAP"),
        ("GST_Hold", "GST on hold"),
        ("REVIEW", "Review"),
        ("GATEPASS", "Gatepass"),
        ("ITC_REV", "ITC Reversal"),
    ]

    HEALTH_CHOICES = ReconBillingType.HEALTH_CHOICES

    SIGN_CHOICES = [
        ("+", "Positive"),
        ("-", "Negative"),
        ("0", "Zero"),
        ("", "Any"),
    ]

    name = models.CharField(max_length=120)
    priority = models.PositiveIntegerField(
        default=100,
        help_text="Lower priority numbers run first.",
    )
    is_active = models.BooleanField(default=True)

    # Optional match criteria.
    billing_type_code = models.CharField(max_length=20, blank=True, default="")
    document_type = models.CharField(max_length=40, blank=True, default="")
    presence_mask = models.CharField(
        max_length=3,
        blank=True,
        default="",
        help_text="Three characters from G, E, W, and -.",
    )
    gstr1_section_in = models.CharField(max_length=80, blank=True, default="")
    gst_txn_type = models.CharField(max_length=20, blank=True, default="")
    is_credit_note = models.BooleanField(null=True, blank=True)
    gst_value_sign = models.CharField(
        max_length=1,
        choices=SIGN_CHOICES,
        blank=True,
        default="",
    )
    condition_expr = models.TextField(
        blank=True,
        default="",
        help_text="Reserved for a future expression DSL; not evaluated yet.",
    )

    # Non-empty output fields override the classifier's answer.
    segment = models.CharField(max_length=20, choices=SEGMENT_CHOICES)
    gstr1_section = models.CharField(max_length=60, blank=True, default="")
    reason_remark = models.CharField(max_length=200, blank=True, default="")
    health = models.CharField(
        max_length=10,
        choices=HEALTH_CHOICES,
        default="ok",
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "recon_reason_rules"
        ordering = ("priority", "name")
        verbose_name = "reason rule"
        verbose_name_plural = "Reason Rules"

    def __str__(self):
        return f"[{self.priority}] {self.name}"


class ReconImportJob(models.Model):
    """Track progress and results for one import or classification job."""

    KIND_READ = "read"
    KIND_IMPORT = "import"
    KIND_RERUN = "rerun"

    KIND_CHOICES = [
        (KIND_READ, "Reading file"),
        (KIND_IMPORT, "Importing"),
        (KIND_RERUN, "Re-running rules"),
    ]

    STATE_QUEUED = "queued"
    STATE_RUNNING = "running"
    STATE_DONE = "done"
    STATE_ERROR = "error"

    STATE_CHOICES = [
        (STATE_QUEUED, "Queued"),
        (STATE_RUNNING, "Running"),
        (STATE_DONE, "Done"),
        (STATE_ERROR, "Failed"),
    ]

    MODE_UPSERT = "upsert"
    MODE_APPEND = "append"

    MODE_CHOICES = [
        (MODE_UPSERT, "Update matching document"),
        (MODE_APPEND, "Append"),
    ]

    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    state = models.CharField(
        max_length=10,
        choices=STATE_CHOICES,
        default=STATE_QUEUED,
    )
    mode = models.CharField(
        max_length=10,
        choices=MODE_CHOICES,
        default=MODE_UPSERT,
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="recon_import_jobs",
    )
    # The role the uploader held *at the time of the upload*, so the upload
    # card reports who did it under which authority rather than under whatever
    # authority they happen to hold when someone reads the page. Blank on jobs
    # that predate the column; ``uploader_role_label`` falls back for those.
    created_by_role = models.CharField(max_length=32, blank=True, default="")

    filename = models.CharField(max_length=260, blank=True, default="")
    stage_path = models.CharField(max_length=500, blank=True, default="")
    source_path = models.CharField(max_length=500, blank=True, default="")
    vertical_name = models.CharField(max_length=200, blank=True, default="")
    # ``vertical_name`` is retained for the historical single-vertical jobs.
    # New jobs keep their complete, explicit import scope here.  A JSON list
    # lets a user select two assigned verticals from an all-vertical dump
    # without granting visibility of, or importing, every other row.
    vertical_names = models.JSONField(default=list, blank=True)
    # The parent codes selected by the operator (for example ``MHPL``).  This
    # deliberately does not persist a state name: a later MHPL state in the
    # same dump remains in the scope the operator selected.
    vertical_codes = models.JSONField(default=list, blank=True)

    phase = models.CharField(max_length=80, blank=True, default="")
    done = models.IntegerField(default=0)
    total = models.IntegerField(default=0)
    message = models.TextField(blank=True, default="")

    row_count = models.IntegerField(default=0)
    matched_headers = models.IntegerField(default=0)
    unclassified = models.IntegerField(default=0)
    inserted = models.IntegerField(default=0)
    updated = models.IntegerField(default=0)
    skipped_manual = models.IntegerField(default=0)
    summary = models.JSONField(default=dict, blank=True)
    #: Set by a cancel that arrives while the job is queued or running. The
    #: job checks it at safe points and tears itself down — discarding its own
    #: stage — rather than having the stage deleted under it mid-run.
    cancel_requested = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    #: Set when the job is given one of the server's job slots (jobs.py).
    started_at = models.DateTimeField(null=True, blank=True)
    #: Touched on every progress report. A running job whose heartbeat stops
    #: is one whose thread died with its server process — see jobs.py.
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    #: Set once, by the runner that claims the job (jobs.claim). A second
    #: delivery of the same job finds it set and does nothing.
    run_token = models.CharField(max_length=32, blank=True, default="")
    #: Where it ran: celery, thread or inline (core/background.dispatch).
    run_mode = models.CharField(max_length=10, blank=True, default="")
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "recon_import_jobs"
        ordering = ["-created_at"]
        verbose_name = "import job"

    def __str__(self):
        kind_display = dict(self.KIND_CHOICES).get(self.kind, self.kind)
        return f"{kind_display} · {self.filename or '—'} · {self.state}"

    @property
    def selected_verticals(self):
        """The explicit import scope, with legacy jobs kept readable."""
        values = self.vertical_names or ([self.vertical_name] if self.vertical_name else [])
        return list(dict.fromkeys(
            value.strip() for value in values if isinstance(value, str) and value.strip()))

    @property
    def selected_vertical_codes(self):
        """Parent codes for this job, including readable legacy jobs."""
        values = self.vertical_codes or self.selected_verticals
        return list(dict.fromkeys(
            self.vertical_code(value) for value in values
            if isinstance(value, str) and self.vertical_code(value)))

    @staticmethod
    def vertical_code(value):
        return (value or "").strip().partition("_")[0].strip().upper()

    @property
    def vertical_label(self):
        return ", ".join(self.selected_vertical_codes)

    @property
    def percent(self):
        if self.total <= 0:
            return 2
        return max(2, min(100, round(self.done / self.total * 100)))

    @property
    def uploader_name(self):
        """Who uploaded this file, as a person reads it."""
        user = self.created_by
        if user is None:
            return "Unknown"
        return (user.get_full_name() or "").strip() or user.get_username()

    @property
    def uploader_role_label(self):
        """``Admin`` or ``User`` — the role stamped at upload time.

        Falls back to the uploader's current role for jobs written before the
        column existed, and to an explicit blank when neither is available: an
        account can be revoked, and inventing "User" for someone who no longer
        holds a role would be worse than saying nothing.
        """
        from .roles import ROLE_LABELS, role_of

        if self.created_by_role:
            return ROLE_LABELS.get(self.created_by_role, self.created_by_role)
        return ROLE_LABELS.get(role_of(self.created_by), "")


class ReconExportJob(models.Model):
    """One export, built in the background and downloaded when it is ready.

    Large exports used to be built inside the download request: a filing
    summary of ~19,000 documents took a minute, which is past most proxies'
    request timeout, and every one of them ran inside the web process. Now the
    request only records what was asked for; a job slot (jobs.py) builds the
    file to disk, the page shows "X of Y", and the file is fetched from
    :attr:`result_path` once it is done.
    """

    KIND_RECORDS = "records"
    KIND_SUMMARY = "summary"
    KIND_TRACE = "trace"
    KIND_MONTH_UPLOADS = "month"
    KIND_CHOICES = [
        (KIND_RECORDS, "Records export"),
        (KIND_SUMMARY, "Filing summary"),
        (KIND_TRACE, "Classification trace"),
        (KIND_MONTH_UPLOADS, "Month-wise uploads"),
    ]
    FORMAT_EXCEL = "excel"
    FORMAT_PDF = "pdf"
    FORMAT_CHOICES = [(FORMAT_EXCEL, "Excel"), (FORMAT_PDF, "PDF")]

    STATE_QUEUED = ReconImportJob.STATE_QUEUED
    STATE_RUNNING = ReconImportJob.STATE_RUNNING
    STATE_DONE = ReconImportJob.STATE_DONE
    STATE_ERROR = ReconImportJob.STATE_ERROR
    STATE_CHOICES = ReconImportJob.STATE_CHOICES

    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    format = models.CharField(max_length=10, choices=FORMAT_CHOICES, default=FORMAT_EXCEL)
    #: The page's query string, as a dict of lists — the export is rebuilt
    #: from exactly the filters the person had on screen.
    params = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="recon_export_jobs")
    state = models.CharField(max_length=10, choices=STATE_CHOICES, default=STATE_QUEUED)
    phase = models.CharField(max_length=80, blank=True, default="")
    done = models.IntegerField(default=0)
    total = models.IntegerField(default=0)
    rows = models.IntegerField(default=0)
    message = models.TextField(blank=True, default="")
    cancel_requested = models.BooleanField(default=False)
    result_path = models.CharField(max_length=500, blank=True, default="")
    filename = models.CharField(max_length=260, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    run_token = models.CharField(max_length=32, blank=True, default="")
    run_mode = models.CharField(max_length=10, blank=True, default="")
    finished_at = models.DateTimeField(null=True, blank=True)
    downloaded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "recon_export_jobs"
        ordering = ["-created_at"]
        verbose_name = "export job"
        indexes = [models.Index(fields=["state", "created_at"], name="recon_export_state_idx")]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.get_format_display()} · {self.state}"

    @property
    def percent(self):
        if self.total <= 0:
            return 2
        return max(2, min(100, round(self.done / self.total * 100)))


class ReconVerticalMaster(models.Model):
    """One parent vertical, for example ``MHPL``.

    A dump row may still use an EntityName such as ``MHPL_GJ`` or
    ``MHPL_Delhi``.  The state suffix is source data, not a master or access
    boundary: this model stores only the parent code, and that code grants its
    holder every current and future state row beneath it.
    """

    name = models.CharField(max_length=200)
    code = models.CharField(max_length=40, blank=True, default="", db_index=True)
    state = models.CharField(max_length=80, blank=True, default="")
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="recon_verticals_created")

    class Meta:
        db_table = "recon_vertical_master"
        ordering = ("code", "name")
        constraints = [
            # `name` mirrors `code` for legacy integrations; both remain
            # case-insensitively unique so there is exactly one parent row.
            models.UniqueConstraint(Lower("name"), name="recon_vertical_name_ci_unique"),
            models.UniqueConstraint(Lower("code"), name="recon_vertical_code_ci_unique"),
        ]
        indexes = [
            models.Index(fields=("code",), name="recon_vertical_parent_idx"),
        ]

    def __str__(self):
        return self.name

    @staticmethod
    def split_name(name):
        """Return the parent code from ``MHPL`` or legacy ``MHPL_GJ`` input."""
        head, _, tail = (name or "").strip().partition("_")
        return head.strip().upper(), tail.strip()

    def save(self, *args, **kwargs):
        self.code = self.split_name(self.code or self.name)[0]
        self.name = self.code
        # Retained only for migration compatibility. State is never entered,
        # displayed, or used to decide access after parent-code migration.
        self.state = ""
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        in_use = (
            ReconRecord.objects.filter(
                models.Q(EntityName__iexact=self.code)
                | models.Q(EntityName__istartswith=f"{self.code}_")
            ).exists()
            or ReconImportJob.objects.filter(vertical_name=self.code).exists()
            or any(self.code in job.selected_verticals or self.code in job.selected_vertical_codes
                   for job in ReconImportJob.objects.only(
                       "vertical_name", "vertical_names", "vertical_codes").iterator())
            or ReconMonthlyRun.objects.filter(vertical_name=self.code).exists()
            or ReconUserVertical.objects.filter(code=self.code).exists()
        )
        if in_use:
            raise ProtectedError(
                "This vertical is in use. Deactivate it to preserve historical data.",
                [self],
            )
        return super().delete(*args, **kwargs)


class ReconVerticalGstin(models.Model):
    """One state's GST registration for one parent vertical.

    ``ReconVerticalMaster`` deliberately holds no state and no GSTIN: a vertical
    is a company code, and that code is registered separately in every state it
    trades in. Hanging the GSTIN off the parent as a flat column would force a
    single value on a vertical that legitimately has one per state, which is
    exactly what this table exists to stop.

    ``state`` stores the dump's own spelling — ``GJ`` beside ``Delhi`` — for the
    reason ``states.py`` sets out: the token has to match
    ``ReconRecord.EntityName`` or the lookup finds nothing. It is matched
    case-insensitively so ``gj`` and ``GJ`` cannot both be registered.
    """

    vertical = models.ForeignKey(
        ReconVerticalMaster, on_delete=models.CASCADE, related_name="gstins")
    state = models.CharField(
        max_length=80,
        help_text="The state token as the dump spells it, for example GJ or Delhi.")
    gstin = models.CharField(max_length=15)
    # What kind of registration this is. Entered by hand — nothing infers it —
    # so that a state holding two GSTINs says which one is the SEZ unit.
    # Reconciliation does not read it: every active GSTIN of a state counts.
    REGULAR, SEZ_UNIT, ADDITIONAL = "regular", "sez_unit", "additional"
    REGISTRATION_CHOICES = (
        (REGULAR, "Regular"),
        (SEZ_UNIT, "SEZ unit"),
        (ADDITIONAL, "Additional registration"),
    )
    registration_type = models.CharField(
        max_length=20, choices=REGISTRATION_CHOICES, default=REGULAR,
        help_text="Regular, SEZ unit, or another registration in the same state.")
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="recon_vertical_gstins_created")

    class Meta:
        db_table = "recon_vertical_gstins"
        ordering = ("vertical__code", "state")
        verbose_name = "vertical GSTIN"
        constraints = [
            # No (vertical, state) constraint: a vertical can hold two GSTINs
            # in one state — a second registration, an SEZ unit — and each is
            # its own row. Migration 0030 removed the constraint that refused it.
            #
            # A GSTIN identifies one registration of one legal entity in one
            # state, so it cannot belong to two verticals. Enforced here because
            # the mistake it catches — pasting the same value into two rows —
            # produces data that looks fine and reconciles against the wrong
            # vertical for as long as nobody checks.
            models.UniqueConstraint(Lower("gstin"), name="recon_vertical_gstin_unique"),
        ]
        indexes = [
            models.Index(fields=("gstin",), name="recon_vertical_gstin_idx"),
        ]

    def __str__(self):
        return f"{self.vertical.code}_{self.state} · {self.gstin}"

    @property
    def entity_name(self):
        """The ``CODE_State`` value this row resolves for."""
        return f"{self.vertical.code}_{self.state}"

    @property
    def state_label(self):
        from .states import state_label

        return state_label(self.state)

    def save(self, *args, **kwargs):
        from .gstins import normalise

        self.state = (self.state or "").strip()
        self.gstin = normalise(self.gstin)
        super().save(*args, **kwargs)


class ReconUserAccess(models.Model):
    """Independent module capabilities; group membership still names the role."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name="recon_access")
    can_view = models.BooleanField(default=False)
    can_upload = models.BooleanField(default=False)
    can_export = models.BooleanField(default=False)
    all_verticals = models.BooleanField(default=False)
    is_revoked = models.BooleanField(default=False)
    revoked_role = models.CharField(max_length=32, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="recon_access_updates")

    class Meta:
        db_table = "recon_user_access"


class ReconUserVertical(models.Model):
    """One parent vertical code a person may see (for example ``MHPL``)."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="recon_verticals")
    name = models.CharField(max_length=200, db_index=True)
    code = models.CharField(max_length=40, blank=True, default="", db_index=True)
    vertical = models.ForeignKey(
        ReconVerticalMaster, null=True, blank=True, on_delete=models.PROTECT,
        related_name="user_assignments")

    class Meta:
        db_table = "recon_user_verticals"
        constraints = [
            # The same vertical cannot be handed to the same person twice.
            models.UniqueConstraint(fields=("user", "name"),
                                    name="recon_user_vertical_unique"),
            models.UniqueConstraint(fields=("user", "code"),
                                    name="recon_user_vertical_code_unique"),
        ]

    def __str__(self):
        return f"{self.user} -> {self.code or self.name}"

    def save(self, *args, **kwargs):
        if self.vertical_id:
            self.name = self.vertical.name
        self.name = (self.name or "").strip()
        self.code = ReconVerticalMaster.split_name(self.name or self.code)[0]
        super().save(*args, **kwargs)


class ReconAccessAudit(models.Model):
    """Immutable field-level history for module access changes."""

    target_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="recon_access_audit")
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
        related_name="recon_access_changes")
    field = models.CharField(max_length=40)
    old_value = models.TextField(blank=True, default="")
    new_value = models.TextField(blank=True, default="")
    changed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "recon_access_audit"
        ordering = ("-changed_at", "-pk")


class ReconActivityLog(models.Model):
    """One line per thing a person did in this module.

    The upload history already lives on ``ReconImportJob`` and access changes on
    ``ReconAccessAudit``; both are richer than a generic log and are read
    directly by the activity dashboard. This covers what nothing else records —
    exports, bulk removals, rule re-runs and individual record edits — so a
    superadmin can answer "who did that, and when" for the whole module.

    Shape follows the platform's existing ``ActivityLog`` (merilv) so the two
    read the same way: a free-text action, an optional target, and a JSON bag
    for whatever that action needs to explain itself.
    """

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="recon_activity")
    action = models.CharField(max_length=100, db_index=True)
    target_type = models.CharField(max_length=100, blank=True, default="")
    target_id = models.CharField(max_length=100, blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "recon_activity_log"
        ordering = ("-created_at", "-pk")
        verbose_name = "activity log entry"
        verbose_name_plural = "activity log"
        indexes = [
            models.Index(fields=("-created_at",), name="recon_activity_time_idx"),
            models.Index(fields=("actor", "-created_at"),
                         name="recon_activity_actor_idx"),
        ]

    def __str__(self):
        return f"{self.action} by {self.actor_id or 'system'}"


class ReconRecordRevision(models.Model):
    """Immutable pre-update source and verdict for latest-upload-wins audits."""

    record = models.ForeignKey(ReconRecord, on_delete=models.CASCADE,
                               related_name="revisions")
    upload_job = models.ForeignKey(ReconImportJob, null=True, on_delete=models.SET_NULL)
    changed_at = models.DateTimeField(default=timezone.now)
    previous_values = models.JSONField()

    class Meta:
        db_table = "recon_record_revisions"


class ReconMonthlyRun(models.Model):
    """One persisted reconciliation run per upload, vertical, and GST month."""

    upload_job = models.ForeignKey(ReconImportJob, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="monthly_runs")
    vertical_name = models.CharField(max_length=200, db_index=True)
    financial_year = models.CharField(max_length=7)
    month = models.PositiveSmallIntegerField()
    record_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "recon_monthly_runs"
        indexes = [models.Index(fields=("vertical_name", "financial_year", "month"),
                                name="recon_month_lookup_idx")]


class ReconRunItem(models.Model):
    """Immutable invoice result as it stood at the end of one upload run."""

    monthly_run = models.ForeignKey(ReconMonthlyRun, on_delete=models.CASCADE,
                                    related_name="items")
    record = models.ForeignKey(ReconRecord, null=True, on_delete=models.SET_NULL)
    uploaded_at = models.DateTimeField(null=True, db_index=True)
    snapshot = models.JSONField()

    class Meta:
        db_table = "recon_run_items"


_UserModel = cast(type[AbstractUser], get_user_model())


class ReconciliationAccess(_UserModel):
    """Proxy user model for reconciliation module access management."""

    class Meta:
        proxy = True
        verbose_name = "module access"
        verbose_name_plural = "module access"
        default_permissions = ()
