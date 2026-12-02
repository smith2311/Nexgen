from django.db import models
from django.utils import timezone


# ─────────────────────────────────────────────────────────────────────────────
# REUSABLE BASE — Audit trail + Soft delete
# Inherited by every model in this module (and any future submodule).
# Each child gets these columns in its OWN table:
#   created_at, updated_at, created_by, updated_by,
#   is_deleted (0=active, 1=deleted), deleted_by, deleted_at
# Managers:  objects -> active only (default) ; all_objects -> includes deleted
# Never call obj.delete(); use obj.soft_delete(request.user.username).
# ─────────────────────────────────────────────────────────────────────────────
class ActiveManager(models.Manager):
    """Default manager — hides soft-deleted rows everywhere."""

    def get_queryset(self):
        return super().get_queryset().filter(is_deleted=False)


class AuditSoftDeleteModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.CharField(max_length=150, blank=True, null=True)
    updated_by = models.CharField(max_length=150, blank=True, null=True)

    is_deleted = models.BooleanField(default=False)
    deleted_by = models.CharField(max_length=150, blank=True, null=True)
    deleted_at = models.DateTimeField(blank=True, null=True)

    objects = ActiveManager()        # active-only (default)
    all_objects = models.Manager()   # includes soft-deleted

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        """Auto-stamp created_by (on create) and updated_by (on every change)
        with the currently logged-in user."""
        from .middleware import get_current_username
        username = get_current_username()
        # Never blank out created_by on an update — keep the original value.
        if self.pk and not self._state.adding and not self.created_by:
            original = type(self).all_objects.filter(pk=self.pk).values_list(
                'created_by', flat=True).first()
            if original:
                self.created_by = original
        if username:
            if self._state.adding and not self.created_by:
                self.created_by = username
            self.updated_by = username
            uf = kwargs.get('update_fields')
            if uf is not None:
                uf = set(uf) | {'updated_by'}
                if self._state.adding:
                    uf |= {'created_by'}
                kwargs['update_fields'] = uf
        super().save(*args, **kwargs)

    def soft_delete(self, username=None):
        """Mark the row deleted instead of removing it from the database."""
        self.is_deleted = True
        self.deleted_by = username
        self.deleted_at = timezone.now()
        self.save(update_fields=['is_deleted', 'deleted_by', 'deleted_at', 'updated_at'])


class PincodeMaster(AuditSoftDeleteModel):
    # Core Location Fields
    name = models.CharField(max_length=100, blank=True, null=True)
    location = models.CharField(max_length=100)
    state = models.CharField(max_length=50, blank=True, null=True)
    state_name = models.CharField(max_length=50)
    zone = models.CharField(max_length=100, blank=True, null=True)
    pincode = models.CharField(max_length=10)

    # Courier Details
    courier_code = models.CharField(max_length=50, blank=True, null=True)
    # Not required on the way in: the code identifies the courier and this is
    # filled from the Courier Master, so it is derived rather than entered.
    courier_name = models.CharField(max_length=100, blank=True)
    mode = models.CharField(max_length=50, blank=True, null=True)
    service_type = models.CharField(max_length=100, blank=True, null=True)

    # Delivery Details
    tat = models.PositiveIntegerField(help_text="Turnaround time in days")
    rate = models.DecimalField(max_digits=10, decimal_places=2)
    min_weight = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    oda_nonoda = models.CharField(max_length=50, blank=True, null=True)

    # Meta Fields
    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True, null=True)

    class Meta:
        verbose_name = "Pincode Master"
        verbose_name_plural = "Pincode Masters"
        ordering = ['-updated_at']
        constraints = [
            # Keyed on courier_code, not courier_name: the code identifies the
            # courier, the name is display text the Courier Master can restyle.
            # Uniqueness applies only to ACTIVE rows, so a soft-deleted row
            # does not block re-adding the same combination as a new record.
            models.UniqueConstraint(
                fields=['name', 'pincode', 'courier_code', 'mode'],
                condition=models.Q(is_deleted=False),
                name='uniq_active_pincode',
            )
        ]

    def __str__(self):
        return f"{self.pincode} - {self.location}"


def private_storage():
    """
    Storage for files that must never be served from /media/.

    A callable rather than an instance so the path is resolved at runtime and
    migrations do not bake an absolute directory from one machine into the
    history.
    """
    from django.conf import settings
    from django.core.files.storage import FileSystemStorage
    return FileSystemStorage(location=settings.PRIVATE_MEDIA_ROOT)


class LocationUpload(AuditSoftDeleteModel):
    """
    One row per bulk Location Master upload — the job the UI polls.

    A 688,000-row sheet cannot be validated and written inside an HTTP
    request: the work runs for minutes, the gateway times out long before it
    finishes, and a browser refresh used to lose everything. So the file is
    saved, a row is created here, and the work happens elsewhere. This row is
    the only thing the page needs to draw a progress bar, and it survives the
    user closing the tab.

    Mirrors billing_dashboard.BillingUpload, which solved the same problem for
    the SAP dump — same status vocabulary, same progress fields, so the two
    behave alike for anyone maintaining them.
    """

    class Status(models.TextChoices):
        PENDING    = "PENDING",    "Pending"
        PROCESSING = "PROCESSING", "Processing"
        COMPLETED  = "COMPLETED",  "Completed"
        FAILED     = "FAILED",     "Failed"

    class Phase(models.TextChoices):
        QUEUED     = "QUEUED",     "Waiting to start"
        READING    = "READING",    "Reading the file"
        PREPARING  = "PREPARING",  "Loading master data"
        VALIDATING = "VALIDATING", "Checking rows"
        WRITING    = "WRITING",    "Saving to the database"
        DONE       = "DONE",       "Finished"

    file          = models.FileField(
        upload_to="location_uploads/%Y/%m/", storage=private_storage)
    original_name = models.CharField(max_length=255)
    status        = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    phase         = models.CharField(max_length=12, choices=Phase.choices, default=Phase.QUEUED)

    # What the progress bar reads.
    total_rows     = models.IntegerField(default=0)
    processed_rows = models.IntegerField(default=0)
    progress_pct   = models.IntegerField(default=0)

    # The outcome, in the same words the preview screen uses.
    created_count   = models.IntegerField(default=0)
    updated_count   = models.IntegerField(default=0)
    unchanged_count = models.IntegerField(default=0)
    duplicate_count = models.IntegerField(default=0)
    error_count     = models.IntegerField(default=0)

    message     = models.TextField(blank=True, null=True)
    started_at  = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    # Check the file without importing it. The old preview screen could not
    # survive a sheet this size, but the question it answered — "what is wrong
    # with my file?" — still needs answering before anything is written.
    dry_run = models.BooleanField(
        default=False,
        help_text='Validate and report only; write nothing to the database.',
    )

    # Every rejected row, with its reason, as a workbook the uploader can open
    # in Excel, fix, and send back. A count is not actionable; 39,000 reasons
    # in a text box is not either.
    rejects_file = models.FileField(
        upload_to='location_rejects/%Y/%m/', storage=private_storage,
        blank=True, null=True,
    )

    # The first few hundred rows that need a decision — duplicates and
    # rejects — so the check pass can put them on screen instead of only in a
    # downloaded file. Capped when written (see _SampleRows): a sheet can
    # reject every one of its 600,000 rows, and the point of this field is to
    # fill one table, not to mirror the workbook.
    sample_rows = models.JSONField(default=list, blank=True)

    # The check pass this import was launched from. An upload is now always
    # checked before anything is written, and pressing Import creates a second
    # job against the same saved file — this is the link back to the first.
    source_upload = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='commits',
    )

    class Meta:
        verbose_name = "Location Upload"
        verbose_name_plural = "Location Uploads"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.original_name} ({self.get_status_display()})"

    @property
    def is_running(self):
        return self.status in (self.Status.PENDING, self.Status.PROCESSING)

    @property
    def duration_seconds(self):
        if not self.started_at:
            return None
        end = self.finished_at or timezone.now()
        return int((end - self.started_at).total_seconds())


class CourierMaster(AuditSoftDeleteModel):
    """Authoritative list of couriers (code + name). Used as the validation
    source for Location Master uploads: a location row's courier_code +
    courier_name must match an entry here."""
    courier_code = models.CharField(max_length=50)
    courier_name = models.CharField(max_length=100)

    class Meta:
        verbose_name = "Courier Master"
        verbose_name_plural = "Courier Masters"
        ordering = ['-updated_at']
        unique_together = [['courier_code', 'courier_name']]

    def __str__(self):
        return f"{self.courier_code} - {self.courier_name}"


class ZoneMaster(AuditSoftDeleteModel):
    """Authoritative list of zones. Used as the validation source for Location
    Master uploads: a location row's zone must match an entry here."""
    zone = models.CharField(max_length=100, unique=True)

    class Meta:
        verbose_name = "Zone Master"
        verbose_name_plural = "Zone Masters"
        ordering = ['zone']

    def __str__(self):
        return self.zone


class ModeMaster(AuditSoftDeleteModel):
    """Authoritative list of transport modes. Validation source for Location
    Master and Logistics Performance uploads: a row's mode must match an entry here."""
    mode = models.CharField(max_length=100, unique=True)

    class Meta:
        verbose_name = "Mode Master"
        verbose_name_plural = "Mode Masters"
        ordering = ['mode']

    def __str__(self):
        return self.mode


class StateMaster(AuditSoftDeleteModel):
    """State & Zone Master: every state and the zone it belongs to.

    Validation source for Location Master uploads (a row's state must match an
    entry here) and the source of the row's zone: a location takes its zone
    from its state, so the zone is never typed. A state whose zone is blank
    leaves the row's own zone in place, checked against ZoneMaster as before.

    ZoneMaster stays as the list of known zones that other checks and
    dropdowns read; saving a state here adds its zone there."""
    state = models.CharField(max_length=100, unique=True)
    zone = models.CharField(max_length=100, blank=True, default='')

    class Meta:
        verbose_name = "State & Zone Master"
        verbose_name_plural = "State & Zone Masters"
        ordering = ['state']

    def __str__(self):
        return self.state


class PlantMaster(AuditSoftDeleteModel):
    """Authoritative list of plants. Validation source for Logistics Performance
    uploads: a row's plant name must match an entry here (else the row is rejected).

    A plant is considered a duplicate only when BOTH plant_name AND plant_address
    match — the same plant name at a different address is allowed.

    Soft-deleted via the shared base (is_deleted / deleted_by / deleted_at)."""
    plant_name    = models.CharField(max_length=150)
    plant_email   = models.EmailField(max_length=254, blank=True, null=True)
    plant_company = models.CharField(max_length=150, blank=True, null=True)
    plant_address = models.TextField(blank=True, null=True)

    class Meta:
        verbose_name = "Plant Master"
        verbose_name_plural = "Plant Masters"
        ordering = ['plant_name']
        constraints = [
            # Uniqueness applies only to ACTIVE rows (mirrors uniq_active_pincode),
            # so a soft-deleted row does not block re-adding the same plant.
            models.UniqueConstraint(
                fields=['plant_name', 'plant_address'],
                condition=models.Q(is_deleted=False),
                name='uniq_active_plant',
            )
        ]

    def __str__(self):
        return self.plant_name


class DomesticSalesCard(AuditSoftDeleteModel):
    # Division is validated against the Division master table (see below),
    # so no hard-coded choices list is kept here.
    division = models.CharField(max_length=20)
    sales_type = models.CharField(max_length=100)
    sales_type_description = models.TextField(blank=True, null=True)
    pending_show = models.BooleanField(default=False)

    class Meta:
        verbose_name = "Domestic Sales Card"
        verbose_name_plural = "Domestic Sales Cards"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.division} - {self.sales_type}"


class LogisticsPerformance(AuditSoftDeleteModel):
    # Core fields from Excel
    division        = models.CharField(max_length=20, blank=True, null=True)
    location        = models.CharField(max_length=100, blank=True, null=True)
    plant_name      = models.CharField(max_length=100, blank=True, null=True)
    billing_doc     = models.CharField(max_length=50, blank=True, null=True)
    billing_date    = models.DateField(blank=True, null=True)
    inv_value       = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    doc_type        = models.CharField(max_length=20, blank=True, null=True)
    # Decimal, and may be negative (returns / credit notes).
    billed_qty      = models.DecimalField(max_digits=14, decimal_places=3, blank=True, null=True)
    shipto_party    = models.CharField(max_length=50, blank=True, null=True)
    shipto_name     = models.CharField(max_length=200, blank=True, null=True)
    shipto_city     = models.CharField(max_length=100, blank=True, null=True)
    pincode         = models.CharField(max_length=10, blank=True, null=True)
    courier_no      = models.CharField(max_length=50, blank=True, null=True)
    courier_code    = models.CharField(max_length=50, blank=True, null=True)
    courier_name    = models.CharField(max_length=100, blank=True, null=True)
    docket_no       = models.CharField(max_length=100, blank=True, null=True)
    mode            = models.CharField(max_length=50, blank=True, null=True)
    boxes           = models.IntegerField(blank=True, null=True)
    ch_weight       = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    dispatch_date   = models.DateField(blank=True, null=True)
    delivery_date   = models.DateField(blank=True, null=True)
    basic_logistics_cost = models.DecimalField(max_digits=12, decimal_places=2, blank=True, null=True)
    other_charges   = models.DecimalField(max_digits=12, decimal_places=2, blank=True, null=True)
    remarks         = models.TextField(blank=True, null=True)
    cost_center     = models.CharField(max_length=50, blank=True, null=True)
    shipto_region   = models.CharField(max_length=100, blank=True, null=True)
    zone            = models.CharField(max_length=100, blank=True, null=True)
    creator         = models.CharField(max_length=100, blank=True, null=True)

    # Auto-calculated fields (from Location Master TAT lookup)
    tat_from_master             = models.IntegerField(blank=True, null=True)
    expected_delivery_date      = models.DateField(blank=True, null=True)
    dispatch_vs_edd_tat         = models.IntegerField(blank=True, null=True)
    dispatch_vs_delivery_tat    = models.IntegerField(blank=True, null=True)
    # Auto-calculated: basic_logistics_cost + other_charges
    actual_logistics_cost       = models.DecimalField(max_digits=12, decimal_places=2, blank=True, null=True)

    class Meta:
        verbose_name = "Logistics Performance"
        verbose_name_plural = "Logistics Performance"
        ordering = ['-created_at']
        # Until now this table carried no index but its primary key, so every
        # dashboard and report query sequentially scanned all 231k rows. Both
        # date columns are indexed because either can be the window the
        # dashboard measures on, and every query in the module starts by
        # narrowing to that window: adding billing_date alone took the default
        # dashboard payload from 1.27s to 0.53s.
        #
        # Partial on is_deleted=False to match ActiveManager, which is the
        # default manager and therefore present in nearly every query.
        # Deliberately only two: each one is write cost on an upload that
        # inserts rows in bulk, and a whole-table aggregate ('All time') gains
        # nothing from an index in any case.
        indexes = [
            models.Index(fields=['billing_date'],
                         condition=models.Q(is_deleted=False),
                         name='lp_active_billing_date'),
            models.Index(fields=['dispatch_date'],
                         condition=models.Q(is_deleted=False),
                         name='lp_active_dispatch_date'),
        ]

    def __str__(self):
        return f"{self.division} - {self.docket_no or self.billing_doc}"


class LPUpload(AuditSoftDeleteModel):
    """
    One row per bulk Logistics Performance upload — the job the upload page
    polls.

    Same shape as LocationUpload, and for the same reason: a sheet too big to
    preview inside one request is saved, checked by a worker without writing
    anything, and imported by a second job only when the user presses Import.
    Shares its status and phase vocabulary so the two screens read alike.
    """

    Status = LocationUpload.Status
    Phase = LocationUpload.Phase

    file          = models.FileField(
        upload_to="lp_uploads/%Y/%m/", storage=private_storage)
    original_name = models.CharField(max_length=255)
    status        = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    phase         = models.CharField(max_length=12, choices=Phase.choices, default=Phase.QUEUED)

    total_rows     = models.IntegerField(default=0)
    processed_rows = models.IntegerField(default=0)
    progress_pct   = models.IntegerField(default=0)

    created_count   = models.IntegerField(default=0)
    updated_count   = models.IntegerField(default=0)
    duplicate_count = models.IntegerField(default=0)
    error_count     = models.IntegerField(default=0)

    message     = models.TextField(blank=True, null=True)
    started_at  = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    dry_run = models.BooleanField(
        default=False,
        help_text='Validate and report only; write nothing to the database.',
    )
    rejects_file = models.FileField(
        upload_to='lp_rejects/%Y/%m/', storage=private_storage,
        blank=True, null=True,
    )
    # The first few hundred updates, duplicates and rejects, for the review
    # table. Capped when written — see location_import._SampleRows.
    sample_rows = models.JSONField(default=list, blank=True)
    source_upload = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='commits',
    )

    class Meta:
        verbose_name = "Logistics Performance Upload"
        verbose_name_plural = "Logistics Performance Uploads"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.original_name} ({self.get_status_display()})"

    @property
    def is_running(self):
        return self.status in (self.Status.PENDING, self.Status.PROCESSING)

    @property
    def duration_seconds(self):
        if not self.started_at:
            return None
        end = self.finished_at or timezone.now()
        return int((end - self.started_at).total_seconds())


# ─────────────────────────────────────────────────────────────────────────────
# DIVISION MASTER  (business-editable — replaces hard-coded division values)
# ─────────────────────────────────────────────────────────────────────────────
class DivisionMaster(AuditSoftDeleteModel):
    """Master list of company divisions.

    Soft-deleted via the shared base (is_deleted / deleted_by / deleted_at).
    Used to validate the division on Sales Type Master uploads.
    """
    companyname   = models.CharField(max_length=150, blank=True, null=True)
    division      = models.CharField(max_length=100)
    code          = models.IntegerField()
    # Budget Logistics-Cost % used in the Cost report. Blank falls back to
    # services.common.DEFAULT_BUDGET_LC.
    budget_lc_percent = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        help_text="Budget Logistics-Cost % used in the Cost report.",
    )

    class Meta:
        verbose_name = "Division Master"
        verbose_name_plural = "Division Masters"
        ordering = ['-updated_at']

    def __str__(self):
        return f"{self.companyname or ''} - {self.division}".strip(' -')
