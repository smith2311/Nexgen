from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models


class PaymentUpload(models.Model):
    class Status(models.TextChoices):
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"

    original_name = models.CharField(max_length=255)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.COMPLETED)
    uploaded_by = models.CharField(max_length=150, blank=True)
    total_rows = models.PositiveIntegerField(default=0)
    detected_columns = models.PositiveIntegerField(default=0)
    headers = models.JSONField(default=list, blank=True)
    message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return self.original_name


class PaymentRecord(models.Model):
    class PaymentStatus(models.TextChoices):
        PAID = "PAID", "Paid"
        PENDING = "PENDING", "Pending"

    upload = models.ForeignKey(PaymentUpload, on_delete=models.CASCADE, related_name="records")
    row_number = models.PositiveIntegerField()
    country = models.CharField(max_length=150, blank=True, db_index=True)
    service_provider = models.CharField(max_length=150, blank=True, db_index=True)
    bill_month = models.CharField(max_length=7, blank=True, db_index=True)
    bill_date = models.DateField(null=True, blank=True, db_index=True)
    payment_status = models.CharField(max_length=10, choices=PaymentStatus.choices, db_index=True)
    currency = models.CharField(max_length=3, blank=True)
    local_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    fx_rate_to_inr = models.DecimalField(max_digits=18, decimal_places=8, null=True, blank=True)
    fx_rate_date = models.DateField(null=True, blank=True)
    amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    paid_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    pending_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    raw_data = models.JSONField(default=dict)

    class Meta:
        ordering = ["row_number"]
        constraints = [
            models.UniqueConstraint(fields=["upload", "row_number"], name="payment_record_upload_row_uniq"),
        ]

    def __str__(self):
        return f"{self.upload.original_name} row {self.row_number}"


class HistoricalFxRate(models.Model):
    """What one unit of a currency was worth in INR on one day.

    A past day's rate never changes, so each one is fetched once and kept for
    good. Re-uploading a workbook — or another workbook with the same invoice
    dates — then needs no network at all, and an upload can no longer be
    slowed down, or half-converted, by the rate service having a bad minute.

    ``rate_date`` is the day that was asked about (the invoice date);
    ``effective_date`` is the day the source's rate was actually published for,
    which can be the previous working day for a weekend invoice.
    """

    currency = models.CharField(max_length=3)
    rate_date = models.DateField()
    rate = models.DecimalField(max_digits=24, decimal_places=12)
    effective_date = models.DateField()
    source = models.CharField(max_length=20)
    fetched_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["currency", "rate_date"]
        constraints = [
            models.UniqueConstraint(fields=["currency", "rate_date"], name="payment_fx_currency_date_uniq"),
        ]

    def __str__(self):
        return f"1 {self.currency} = {self.rate} INR on {self.rate_date}"


class CountryCurrency(models.Model):
    country_name = models.CharField(max_length=150, unique=True)
    country_code = models.CharField(
        max_length=2,
        blank=True,
        validators=[RegexValidator(r"^[A-Z]{2}$", "Use a two-letter ISO country code.")],
    )
    currency_name = models.CharField(max_length=100, blank=True)
    currency_code = models.CharField(
        max_length=3,
        validators=[RegexValidator(r"^[A-Z]{3}$", "Use a three-letter ISO currency code.")],
    )
    currency_symbol = models.CharField(max_length=10, blank=True)
    #: Geonames continent code ("AS", "EU", …). Stored rather than derived on
    #: read: the geonames lookup does not recognise every spelling a workbook
    #: uses — "Netherlands" is one it misses — so the master has to be able to
    #: say so explicitly. The form fills it in automatically when it can.
    continent = models.CharField(max_length=2, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["country_name"]
        verbose_name = "country and currency"
        verbose_name_plural = "country and currency"

    def clean(self):
        self.country_name = " ".join(self.country_name.split())
        self.country_code = self.country_code.upper()
        self.currency_code = self.currency_code.upper()
        duplicates = type(self).objects.filter(country_name__iexact=self.country_name)
        if self.pk:
            duplicates = duplicates.exclude(pk=self.pk)
        if duplicates.exists():
            raise ValidationError({"country_name": "A configuration for this country already exists."})
        if self.country_code:
            duplicate_code = type(self).objects.filter(country_code__iexact=self.country_code)
            if self.pk:
                duplicate_code = duplicate_code.exclude(pk=self.pk)
            if duplicate_code.exists():
                raise ValidationError({"country_code": "A configuration for this country code already exists."})

    @property
    def continent_label(self):
        """"AS" -> "Asia", via the same geonames master the picker uses."""
        from vendorlink.utils import continent_name
        return continent_name(self.continent)

    def __str__(self):
        return f"{self.country_name} ({self.currency_code})"


class Vendor(models.Model):
    """A supplier on the Payment Tracker's own master.

    Kept here, beside the bills, because this is the module the data is entered
    and read in. ``country`` is stored as text rather than a foreign key to
    ``CountryCurrency`` on purpose: retiring a country from the master must not
    silently rewrite — or refuse to delete — a vendor's recorded address.
    """

    class CompanyType(models.TextChoices):
        INDIVIDUAL = "INDIVIDUAL", "Individual"
        COMPANY = "COMPANY", "Company"
        PARTNERSHIP = "PARTNERSHIP", "Partnership"

    supplier_name = models.CharField("Supplier name", max_length=200)
    company_type = models.CharField(
        "Company type", max_length=20, choices=CompanyType.choices,
        default=CompanyType.COMPANY,
    )

    # ── Primary contact ──────────────────────────────────────────────────
    contact_name = models.CharField("Contact name", max_length=150)
    contact_email = models.EmailField("Email ID")
    contact_mobile = models.CharField("Mobile number", max_length=20)

    # ── Primary address ──────────────────────────────────────────────────
    address = models.TextField("Full address")
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=100)
    zip_code = models.CharField("ZIP code", max_length=20)
    country = models.CharField(max_length=150)

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["supplier_name"]

    def clean(self):
        self.supplier_name = " ".join(self.supplier_name.split())
        duplicates = type(self).objects.filter(supplier_name__iexact=self.supplier_name)
        if self.pk:
            duplicates = duplicates.exclude(pk=self.pk)
        if duplicates.exists():
            raise ValidationError({"supplier_name": "A vendor with this name already exists."})

    def __str__(self):
        return self.supplier_name
