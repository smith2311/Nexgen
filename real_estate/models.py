"""Real Estate Management — property master, payment tracker, attachments, audit.

Two tables carry the module: `real_estate_master` holds the leased and owned
properties, `real_estate_payments` holds the rent invoices against them. A
payment points at its property by foreign key, so the tracker and the master can
never drift apart on who the landlord is.

Overdue is not a stored status. It is derived from Pending plus a due date in
the past, both on the instance (`status_bucket`) and in SQL (`bucket_case`), so
a report and a badge on the same row always agree.
"""
from django.contrib.auth import get_user_model
from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.db.models import Case, Q, Value, When
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone

from . import constants as C

User = get_user_model()


# ─────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────
def _to_amount(raw):
    """Numeric value of a field that may hold a number or the word "Included".

    Returns None for "Included" and for anything unparseable. Callers treat None
    as zero when summing, but keep the original text for display — the two are
    different facts and collapsing them loses the distinction between "nothing
    charged" and "charged, but bundled into the rent".
    """
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text.lower() in C.INCLUDED_TOKENS:
        return None
    try:
        return round(float(text.replace(',', '')), 2)
    except (TypeError, ValueError):
        return None


def attachment_path(instance, filename):
    """Under media/private/, which /media/ refuses to serve: leases and
    invoices are handed out only by views.attachment_download_api, behind the
    module's 'view' permission. Files uploaded before this lived at
    media/real_estate/, which core/urls.py now refuses too."""
    return 'private/real_estate/{}/{}'.format(instance.kind, filename)


# ─────────────────────────────────────────────
# REAL ESTATE MASTER
# ─────────────────────────────────────────────
class RealEstateMaster(models.Model):
    """One leased or owned property. "Sr. No." on screen is this row's pk."""

    country = models.CharField(max_length=100, choices=C.as_choices(C.COUNTRIES))
    city = models.CharField(max_length=120)
    subsidiary = models.CharField(
        max_length=200, verbose_name='Subsidiary / Legal Entity')
    property_type = models.CharField(
        max_length=30, choices=C.as_choices(C.PROPERTY_TYPES))
    landlord_vendor = models.CharField(
        max_length=200, verbose_name='Landlord / Vendor')

    space_area = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(0)], verbose_name='Space / Area')
    unit = models.CharField(
        max_length=20, choices=C.as_choices(C.UNITS), blank=True)

    lease_end_date = models.DateField()

    # Optional by specification, but their absence is reported on the dashboard
    # as a data-quality alert rather than passed over in silence.
    monthly_rent = models.DecimalField(
        max_digits=16, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(0)])
    currency = models.CharField(
        max_length=3, choices=C.as_choices(C.CURRENCIES), blank=True)

    payment_method = models.CharField(
        max_length=40, choices=C.as_choices(C.PAYMENT_METHODS), blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='re_properties_created')
    updated_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='re_properties_updated')

    class Meta:
        db_table = 'real_estate_master'
        ordering = ['country', 'city', 'landlord_vendor']
        verbose_name = 'Real Estate Property'
        verbose_name_plural = 'Real Estate Master'
        indexes = [
            models.Index(fields=['country'], name='re_master_country_idx'),
            models.Index(fields=['lease_end_date'], name='re_master_lease_end_idx'),
            models.Index(fields=['property_type'], name='re_master_type_idx'),
            models.Index(fields=['currency'], name='re_master_currency_idx'),
            # The dashboard's country panel groups on both at once.
            models.Index(fields=['country', 'currency'], name='re_master_ctry_curr_idx'),
        ]

    def __str__(self):
        return '{} — {}, {}'.format(self.landlord_vendor, self.city, self.country)

    # ── derived ──
    @property
    def days_left(self):
        """Days until the lease ends; negative once expired."""
        if not self.lease_end_date:
            return None
        return (self.lease_end_date - timezone.localdate()).days

    @property
    def priority(self):
        return C.priority_for(self.days_left)[0]

    @property
    def priority_tone(self):
        return C.priority_for(self.days_left)[1]


# ─────────────────────────────────────────────
# PAYMENT TRACKER
# ─────────────────────────────────────────────
def overdue_q(today=None, prefix=''):
    """THE overdue rule: Pending and past its due date.

    The one definition every count, filter, badge and export uses — it was
    written out seven times, and one copy (is_overdue) read the server's
    date.today() while the rest read the local date, so a row could badge
    Overdue while the Overdue filter left it out. A row with no due date cannot
    be overdue: there is nothing to be late against. ``prefix`` is the path to
    the payment, for querying across a relation.
    """
    today = today or timezone.localdate()
    return Q(**{prefix + 'payment_status': C.STATUS_PENDING,
                prefix + 'payment_due_date__isnull': False,
                prefix + 'payment_due_date__lt': today})


class RealEstatePaymentQuerySet(models.QuerySet):
    """Bucket logic expressed in SQL, so aggregates and badges cannot disagree."""

    def with_bucket(self):
        return self.annotate(bucket=Case(
            When(payment_status=C.STATUS_PAID, then=Value(C.BUCKET_PAID)),
            When(payment_status=C.STATUS_PARTIAL, then=Value(C.BUCKET_PARTIAL)),
            When(overdue_q(), then=Value(C.BUCKET_OVERDUE)),
            default=Value(C.BUCKET_PENDING),
            output_field=models.CharField(),
        ))

    def in_buckets(self, buckets):
        """Rows in any of the named display buckets — the list's and the
        export's Status filter. Overdue is not a stored status, so each bucket
        is translated into its defining condition. Unknown names are ignored;
        none known leaves the queryset as it is."""
        overdue = overdue_q()
        conditions = {
            C.BUCKET_PAID: Q(payment_status=C.STATUS_PAID),
            C.BUCKET_PARTIAL: Q(payment_status=C.STATUS_PARTIAL),
            C.BUCKET_OVERDUE: overdue,
            C.BUCKET_PENDING: Q(payment_status=C.STATUS_PENDING) & ~overdue,
        }
        combined = Q()
        for bucket in buckets:
            if bucket in conditions:
                combined |= conditions[bucket]
        return self.filter(combined) if combined else self

    def overdue(self):
        return self.filter(overdue_q())

    def pending(self):
        """Every unpaid invoice, overdue ones included.

        The dashboard KPI "Pending Payments" counts this, and "Overdue Payments"
        counts a subset of it — the two tiles deliberately overlap, because a
        manager reading "12 pending, 5 overdue" wants the 5 to be part of the 12.
        The four display buckets split them apart; these two do not.
        """
        return self.filter(payment_status=C.STATUS_PENDING)


class RealEstatePayment(models.Model):
    """One rent invoice. "Sr. No." on screen is this row's pk."""

    # The vendor IS the property, by foreign key -- and the field is named for
    # the column the spec puts on screen. It cannot be called `property`: that
    # shadows the built-in inside the class body and breaks every @property
    # below it.
    #
    # Country and city are stored alongside rather than always read through the
    # relation, because an invoice can be raised against a different city than
    # the property's registered one; they default to the property's values when
    # left blank.
    vendor = models.ForeignKey(
        RealEstateMaster, on_delete=models.PROTECT, related_name='payments',
        verbose_name='Vendor')

    country = models.CharField(max_length=100, choices=C.as_choices(C.COUNTRIES))
    city = models.CharField(max_length=120, blank=True)

    invoice_no = models.CharField(max_length=100, verbose_name='Invoice No.')
    invoice_date = models.DateField()
    payment_due_date = models.DateField(null=True, blank=True)
    payment_date = models.DateField(null=True, blank=True)
    rent_period = models.CharField(
        max_length=60, blank=True, help_text="e.g. Aug'26")

    due_amount = models.DecimalField(
        max_digits=16, decimal_places=2, default=0,
        validators=[MinValueValidator(0)])

    # Tax and Other Charges accept either a number or the word "Included". The
    # raw text is what the user typed and what the screen shows; the _amount
    # column is what every sum uses. One column could not do both jobs — a
    # decimal cannot hold "Included", and a text column cannot be summed.
    tax_raw = models.CharField(max_length=60, blank=True, verbose_name='Tax / VAT')
    tax_amount = models.DecimalField(
        max_digits=16, decimal_places=2, null=True, blank=True)
    vat_percent = models.DecimalField(
        max_digits=7, decimal_places=4, null=True, blank=True,
        verbose_name='VAT %', help_text='Fraction — 0.13 means 13%')

    other_charges_raw = models.CharField(
        max_length=60, blank=True, verbose_name='Other Charges')
    other_charges_amount = models.DecimalField(
        max_digits=16, decimal_places=2, null=True, blank=True)

    total_due = models.DecimalField(
        max_digits=16, decimal_places=2, default=0,
        help_text='Auto-calculated: Due Amount + Tax + Other Charges')

    currency = models.CharField(
        max_length=3, choices=C.as_choices(C.CURRENCIES))
    payment_status = models.CharField(
        max_length=20, choices=C.as_choices(C.PAYMENT_STATUSES),
        default=C.STATUS_PENDING)
    remarks = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='re_payments_created')
    updated_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='re_payments_updated')

    objects = RealEstatePaymentQuerySet.as_manager()

    class Meta:
        db_table = 'real_estate_payments'
        ordering = ['-invoice_date', '-id']
        verbose_name = 'Real Estate Payment'
        verbose_name_plural = 'Payment Tracker'
        constraints = [
            models.UniqueConstraint(
                fields=['vendor', 'invoice_no'],
                name='re_payment_unique_invoice_per_vendor'),
        ]
        indexes = [
            models.Index(fields=['country'], name='re_pay_country_idx'),
            models.Index(fields=['payment_status'], name='re_pay_status_idx'),
            models.Index(fields=['payment_due_date'], name='re_pay_due_idx'),
            models.Index(fields=['invoice_date'], name='re_pay_inv_date_idx'),
            models.Index(fields=['currency'], name='re_pay_currency_idx'),
            # Exactly the pair the overdue filter tests.
            models.Index(fields=['payment_status', 'payment_due_date'],
                         name='re_pay_status_due_idx'),
        ]

    def __str__(self):
        return '{} — {} {}'.format(self.invoice_no, self.currency, self.total_due)

    # ── derived ──
    @property
    def is_overdue(self):
        # overdue_q in Python, on the same local date as the SQL side.
        return bool(self.payment_status == C.STATUS_PENDING
                    and self.payment_due_date
                    and self.payment_due_date < timezone.localdate())

    @property
    def status_bucket(self):
        """One of the four mutually exclusive display buckets.

        Mirrors RealEstatePaymentQuerySet.with_bucket exactly. Both exist because
        a single row needs this in Python and a report needs it in SQL.
        """
        if self.payment_status == C.STATUS_PAID:
            return C.BUCKET_PAID
        if self.payment_status == C.STATUS_PARTIAL:
            return C.BUCKET_PARTIAL
        return C.BUCKET_OVERDUE if self.is_overdue else C.BUCKET_PENDING

    @property
    def status_label(self):
        return dict((b['key'], b['label']) for b in C.BUCKETS)[self.status_bucket]

    @property
    def status_tone(self):
        return dict((b['key'], b['tone']) for b in C.BUCKETS)[self.status_bucket]

    @property
    def days_overdue(self):
        if not self.is_overdue:
            return None
        return (timezone.localdate() - self.payment_due_date).days

    # ── persistence ──
    def recalculate(self):
        """Keep the derived columns in step with what the user typed.

        Called from save() so a row written by the API, the Excel importer, the
        admin or a shell script all end up with the same total. Putting this only
        in the form would let the importer write rows whose total_due did not
        match their own components.
        """
        self.tax_amount = _to_amount(self.tax_raw)
        self.other_charges_amount = _to_amount(self.other_charges_raw)
        self.total_due = round(
            float(self.due_amount or 0)
            + float(self.tax_amount or 0)
            + float(self.other_charges_amount or 0), 2)

        # A filled payment date means the money left the account — the status
        # follows the fact, not the other way round.
        if self.payment_date and self.payment_status != C.STATUS_PARTIAL:
            self.payment_status = C.STATUS_PAID

        if self.vendor_id:
            if not self.country:
                self.country = self.vendor.country
            if not self.city:
                self.city = self.vendor.city

    def save(self, *args, **kwargs):
        self.recalculate()
        super().save(*args, **kwargs)


# ─────────────────────────────────────────────
# ATTACHMENTS
# ─────────────────────────────────────────────
class RealEstateAttachment(models.Model):
    """A file hung off a property or an invoice.

    Two nullable foreign keys rather than a generic relation: there are exactly
    two owners, both known at design time, and real columns keep the joins and
    the cascade behaviour obvious.
    """
    KIND_PROPERTY = 'property'
    KIND_PAYMENT = 'payment'
    KIND_CHOICES = [
        (KIND_PROPERTY, 'Property document'),
        (KIND_PAYMENT, 'Invoice / payment proof'),
    ]

    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    # `estate` rather than `property` for the same shadowing reason as above.
    estate = models.ForeignKey(
        RealEstateMaster, on_delete=models.CASCADE, null=True, blank=True,
        related_name='attachments')
    payment = models.ForeignKey(
        RealEstatePayment, on_delete=models.CASCADE, null=True, blank=True,
        related_name='attachments')

    file = models.FileField(upload_to=attachment_path)
    original_name = models.CharField(max_length=255, blank=True)
    content_type = models.CharField(max_length=100, blank=True)
    size_bytes = models.PositiveBigIntegerField(default=0)

    uploaded_at = models.DateTimeField(auto_now_add=True)
    uploaded_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='re_attachments')

    class Meta:
        db_table = 'real_estate_attachments'
        ordering = ['-uploaded_at']
        constraints = [
            # Exactly one owner. Without this a row could attach to both, or to
            # neither, and the file would be unreachable from either screen.
            models.CheckConstraint(
                name='re_attachment_exactly_one_owner',
                condition=(Q(estate__isnull=False, payment__isnull=True)
                           | Q(estate__isnull=True, payment__isnull=False)),
            ),
        ]

    def __str__(self):
        return self.original_name or self.file.name


# ─────────────────────────────────────────────
# AUDIT TRAIL
# ─────────────────────────────────────────────
class RealEstateAuditLog(models.Model):
    """Who changed what, when, and what it looked like before and after.

    Follows VisaApplicationLog's shape — action, actor, timestamp, notes — and
    adds the before/after snapshots that log does not keep. Stored as JSON of the
    changed fields only, so a one-field edit does not record the whole row.
    """
    ACTION_CREATE = 'create'
    ACTION_UPDATE = 'update'
    ACTION_DELETE = 'delete'
    ACTION_IMPORT = 'import'
    ACTION_UPLOAD = 'attachment'
    ACTION_CHOICES = [
        (ACTION_CREATE, 'Created'),
        (ACTION_UPDATE, 'Updated'),
        (ACTION_DELETE, 'Deleted'),
        (ACTION_IMPORT, 'Imported'),
        (ACTION_UPLOAD, 'Attachment'),
    ]

    ENTITY_PROPERTY = 'property'
    ENTITY_PAYMENT = 'payment'
    ENTITY_CHOICES = [
        (ENTITY_PROPERTY, 'Real Estate Master'),
        (ENTITY_PAYMENT, 'Payment Tracker'),
    ]

    entity = models.CharField(max_length=20, choices=ENTITY_CHOICES)
    # Not a foreign key: a delete must leave its own audit row behind, and a
    # cascade would erase exactly the record you need after a bad deletion.
    object_id = models.PositiveIntegerField(null=True, blank=True)
    object_label = models.CharField(max_length=255, blank=True)

    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    performed_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, related_name='re_audit_logs')
    timestamp = models.DateTimeField(auto_now_add=True)

    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    notes = models.TextField(blank=True)

    # Import runs only: filename and the imported/skipped/error counts.
    filename = models.CharField(max_length=255, blank=True)
    rows_imported = models.PositiveIntegerField(default=0)
    rows_skipped = models.PositiveIntegerField(default=0)
    rows_failed = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = 'real_estate_audit_log'
        ordering = ['-timestamp']
        verbose_name = 'Real Estate Audit Entry'
        verbose_name_plural = 'Real Estate Audit Log'
        indexes = [
            models.Index(fields=['entity', 'object_id'], name='re_audit_entity_obj_idx'),
            models.Index(fields=['-timestamp'], name='re_audit_ts_idx'),
        ]

    def __str__(self):
        return '{} {} #{} by {}'.format(
            self.action, self.entity, self.object_id, self.performed_by_id)


@receiver(post_delete, sender=RealEstateAttachment)
def _remove_attachment_file(sender, instance, **kwargs):
    """Remove the file once its row is gone, however the row went.

    A FileField never deletes its file. Only the per-attachment delete did, so
    deleting a property or an invoice cascaded its attachment rows away and
    left every lease and invoice PDF on disk with nothing pointing at it. On
    commit, so a delete that rolls back keeps its file.
    """
    if instance.file:
        storage, name = instance.file.storage, instance.file.name
        transaction.on_commit(lambda: storage.delete(name))
