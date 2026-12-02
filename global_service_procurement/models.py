"""
Global Service Procurement — data model
─────────────────────────────────────────────────────────────────────────────
Five tables, mirroring the sub-modules: the user master that maps a person to
a Collective Number, the two purchase registers behind the purchase
dashboards, and the two lease registers (ORIX and MIZZO) under Lease
Management.

Conventions taken from the rest of NexGen (see grocery_stock/models.py for the
same set):

  * Every model inherits ``AuditSoftDeleteModel`` (logistics_performance),
    which supplies created_at / updated_at / created_by / updated_by and the
    is_deleted / deleted_by / deleted_at trio. created_by and updated_by are
    stamped by CurrentUserMiddleware — never set them by hand, and never call
    obj.delete(); call obj.soft_delete(username).
  * Model names carry a ``Gsp`` prefix, matching Grocery*/Vat*/Visa*.
  * ``db_table`` is set explicitly with a ``gsp_`` prefix so the tables cannot
    collide with another module's in the shared database.

Column names are the snake_case forms declared in columns.py. Nothing here
invents a name: if a column is not in columns.py it is not on the sheet.

NUMERIC PRECISION — the suggested schema in the specification is followed
exactly: DECIMAL(18,4) for every rate, quantity and amount, and DECIMAL(18,6)
for the stored "Saving in %". Nothing is a float. Note that the two dashboard
percentages are *recomputed* from the summed amounts rather than averaged out
of this column: averaging a percentage across rows of different sizes gives
the wrong answer, and the specification's formula is explicit that the card is
(Total Saving / Total Order Value) x 100.
"""
from django.db import models

from logistics_performance.models import AuditSoftDeleteModel

# The precision contract above, in one place.
AMOUNT_DIGITS, AMOUNT_DP = 18, 4

# How a row names itself in the admin and in logs: "PO-1 · Acme".
ROW_LABEL = "{} · {}"
PERCENT_DIGITS, PERCENT_DP = 18, 6


def amount(**kwargs):
    """A rate, quantity or value column. Nullable: the sheets have gaps."""
    kwargs.setdefault("null", True)
    kwargs.setdefault("blank", True)
    return models.DecimalField(
        max_digits=AMOUNT_DIGITS, decimal_places=AMOUNT_DP, **kwargs)


def percent(**kwargs):
    kwargs.setdefault("null", True)
    kwargs.setdefault("blank", True)
    return models.DecimalField(
        max_digits=PERCENT_DIGITS, decimal_places=PERCENT_DP, **kwargs)


def text(length, **kwargs):
    """
    A free-text column.

    ``blank=True`` with ``default=""`` rather than ``null=True``: an absent
    string is the empty string throughout this module, so the aggregation
    queries never have to say ``Q(x="") | Q(x=None)`` and a filter dropdown
    cannot show both a blank and a null entry for the same missing value.
    """
    kwargs.setdefault("blank", True)
    kwargs.setdefault("default", "")
    return models.CharField(max_length=length, **kwargs)


# ═══════════════════════════════════════════════════════════════════════════
# 1. USER MASTER
# ═══════════════════════════════════════════════════════════════════════════

class GspUserRole(models.TextChoices):
    """
    Which of the two access levels in the specification this row grants.

    ADMIN is here as well as in the ``GSP-Admin`` Django group so that an
    administrator can be promoted from the User Master screen without a trip
    to Django admin. roles.py treats either as full access.
    """
    ADMIN = "admin", "Admin"
    USER = "user", "Buyer"


class GspUserMaster(AuditSoftDeleteModel):
    """
    Maps a person to the Collective Number whose Domestic Purchase rows they
    own.

    ``collective_number`` is the join key to GspDomesticPurchase.coll_no — it
    is a code typed into a spreadsheet, not a foreign key, so the link is by
    value and is compared case-insensitively everywhere it is used.

    ``email_id`` is the login identity: the signed-in Django user is matched
    to a row here by e-mail, which is why it is indexed.

    It is deliberately NOT unique, unlike the suggested schema. The supplied
    user list has hetakshi.patel@merillife.com against two Collective Numbers
    (HK and HKP), so a unique constraint would make that list impossible to
    load. Two rows sharing an e-mail is a data-quality question for whoever
    owns the list, not something this table can decide, so it is stored as
    given — roles.user_master_row resolves the ambiguity in a documented,
    stable way rather than at random.
    """

    name = models.CharField(max_length=200, verbose_name="Name")
    # Required for a Buyer — it is what scopes their rows — but not for an
    # Admin, who is never scoped to one. An Admin without one is stored as
    # NULL rather than "", so the unique constraint allows any number of them.
    collective_number = models.CharField(
        max_length=50, unique=True, null=True, blank=True,
        verbose_name="Collective Number")
    email_id = models.CharField(
        max_length=200, verbose_name="E-mail ID",
        help_text="Used to match the signed-in user to this Collective Number.")
    role = models.CharField(
        max_length=20, choices=GspUserRole.choices, default=GspUserRole.USER)

    class Meta:
        db_table = "gsp_user_master"
        ordering = ["name"]
        verbose_name = "GSP User Master"
        verbose_name_plural = "GSP User Master"
        indexes = [
            models.Index(fields=["email_id"], name="gsp_um_email_idx"),
            models.Index(fields=["collective_number"], name="gsp_um_collno_idx"),
        ]

    def __str__(self):
        return "{} ({})".format(self.name, self.collective_number or self.get_role_display())


# ═══════════════════════════════════════════════════════════════════════════
# 2. DOMESTIC PURCHASE — the 35 columns of the "Domestic Purchase" sheet
# ═══════════════════════════════════════════════════════════════════════════

class GspDomesticPurchase(AuditSoftDeleteModel):
    """One row of the Domestic Purchase sheet.

    Field order below follows the sheet's column order exactly, so the model
    can be read side by side with columns.DOMESTIC_COLUMNS.
    """

    client = text(100)                                   # Client
    pr_no = text(50)                                     # PR No.
    pr_date = models.DateField(null=True, blank=True)    # PR Date
    received_on = models.DateField(null=True, blank=True)   # Received On
    released_on = models.DateField(null=True, blank=True)   # Released On
    # Coll. No. — the row-level access key. Indexed because every non-admin
    # request filters on it.
    coll_no = text(50)
    head = text(100)                                     # Head
    amended_head = text(100)                             # Amended Head
    product_service = text(200)                          # Product/Service
    po_no = text(50)                                     # PO No.
    po_date = models.DateField(null=True, blank=True)    # PO Date
    month = text(20)                                     # Month
    vendor = text(300)                                   # Vendor
    short_text = text(500)                               # Short Text
    order_qty = amount()                                 # Order Qty
    uom = text(20)                                       # UoM
    currency = text(10)                                  # Currency
    exch_rate = amount()                                 # Exch. Rate
    initial_rate = amount()                              # Initial Rate
    initial_rate_inr = amount()                          # Initial Rate (INR)
    negotiate_rate = amount()                            # Negotiate Rate
    negotiate_rate_in_inr = amount()                     # Negotiate Rate in INR
    total_order_value = amount()                         # Total Order Value
    total_order_value_inr = amount()                     # Total Order Value (INR)
    saving_per_unit_inr = amount()                       # Saving/Unit (INR)
    total_saving_inr = amount()                          # Total Saving (INR)
    saving_in_percent = percent()                        # Saving in %
    nego_by_purchase = text(20)                          # Nego by Purchase
    potential_for_future = text(20)                      # Potential for Future
    exact_comodity = text(200)                           # Exact Comodity
    regularization = text(20)                            # Regularization
    remark_1 = models.TextField(blank=True, default="")      # Remark 1
    addl_remark = models.TextField(blank=True, default="")   # Addl. Remark
    nego_by = text(200)                                  # Nego. By
    apprv_remark = models.TextField(blank=True, default="")  # Apprv. Remark

    class Meta:
        db_table = "gsp_domestic_purchase"
        ordering = ["-po_date", "-id"]
        verbose_name = "GSP Domestic Purchase"
        verbose_name_plural = "GSP Domestic Purchases"
        indexes = [
            models.Index(fields=["coll_no"], name="gsp_dp_collno_idx"),
            models.Index(fields=["month"], name="gsp_dp_month_idx"),
            models.Index(fields=["client"], name="gsp_dp_client_idx"),
            models.Index(fields=["head"], name="gsp_dp_head_idx"),
            models.Index(fields=["vendor"], name="gsp_dp_vendor_idx"),
            models.Index(fields=["po_date"], name="gsp_dp_podate_idx"),
            # Looking a row up by its PR or PO number is the commonest thing
            # anyone does on this table by hand. It is deliberately not a
            # unique constraint: a register repeats the same PR and PO across
            # call-offs, and the upload stores every row it is given.
            models.Index(fields=["pr_no", "po_no"], name="gsp_dp_prpo_idx"),
        ]

    def __str__(self):
        return ROW_LABEL.format(self.po_no or self.pr_no or "—", self.vendor)

    def save(self, *args, **kwargs):
        # Month, Total Order Value and the INR and saving columns are worked
        # out here on every write path — see services/subsidiaries_pricing.py.
        from .services import subsidiaries_pricing
        subsidiaries_pricing.apply_to_domestic(self)
        super().save(*args, **kwargs)


# ═══════════════════════════════════════════════════════════════════════════
# 3. SUBSIDIARIES PURCHASE — the 21 columns of the "Subsidiaries Purchase" sheet
# ═══════════════════════════════════════════════════════════════════════════

class GspSubsidiariesPurchase(AuditSoftDeleteModel):
    """One row of the Subsidiaries Purchase sheet."""

    # Sr No. is the row number the uploader's own sheet carried. It is kept
    # because the specification lists it as a column, but nothing joins on it
    # — it restarts at 1 in every file.
    sr_no = models.IntegerField(null=True, blank=True)   # Sr No.
    country = text(100)                                  # Country
    product_name = text(200)                             # Product Name
    po_no = text(50)                                     # PO No.
    po_date = models.DateField(null=True, blank=True)    # PO Date
    month = text(20)                                     # Month
    vendor = text(300)                                   # Vendor
    short_text = text(500)                               # Short Text
    order_qty = amount()                                 # Order Qty
    uom = text(20)                                       # UoM
    currency = text(10)                                  # Currency
    exch_rate = amount()                                 # Exch. Rate
    initial_rate = amount()                              # Initial Rate
    initial_rate_inr = amount()                          # Initial Rate (INR)
    negotiate_rate = amount()                            # Negotiate Rate
    negotiate_rate_inr = amount()                        # Negotiate Rate (INR)
    total_order_value = amount()                         # Total Order Value
    total_order_value_inr = amount()                     # Total Order Value (INR)
    saving_per_unit_inr = amount()                       # Saving/Unit (INR)
    total_saving_inr = amount()                          # Total Saving (INR)
    saving_in_percent = percent()                        # Saving in %

    class Meta:
        db_table = "gsp_subsidiaries_purchase"
        ordering = ["-po_date", "-id"]
        verbose_name = "GSP Subsidiaries Purchase"
        verbose_name_plural = "GSP Subsidiaries Purchases"
        indexes = [
            models.Index(fields=["country"], name="gsp_sp_country_idx"),
            models.Index(fields=["month"], name="gsp_sp_month_idx"),
            models.Index(fields=["vendor"], name="gsp_sp_vendor_idx"),
            models.Index(fields=["po_date"], name="gsp_sp_podate_idx"),
            models.Index(fields=["po_no"], name="gsp_sp_pono_idx"),
        ]

    def __str__(self):
        return ROW_LABEL.format(self.po_no or "—", self.country)

    # ── the derived columns ────────────────────────────────────────────────
    #
    # Every write path — the Add/Edit card, the bulk upload, a management
    # command — ends in save(), so this is the one place the exchange rate is
    # resolved and the INR and saving columns are worked out. See
    # services/subsidiaries_pricing.py for the rules.

    @classmethod
    def from_db(cls, db, field_names, values):
        instance = super().from_db(db, field_names, values)
        # What the rate was looked up for, so save() can tell whether the
        # Currency or PO Date has since changed and the rate is stale.
        instance._fx_loaded = (instance.__dict__.get("currency"),
                               instance.__dict__.get("po_date"))
        return instance

    def save(self, *args, **kwargs):
        from .services import subsidiaries_pricing
        subsidiaries_pricing.apply_to_instance(
            self, loaded=getattr(self, "_fx_loaded", None))
        super().save(*args, **kwargs)
        self._fx_loaded = (self.currency, self.po_date)


# ═══════════════════════════════════════════════════════════════════════════
# 4. LEASE MANAGEMENT — ORIX (44 columns) and MIZZO (41 columns)
# ═══════════════════════════════════════════════════════════════════════════
#
# Two tables, not one: the two lessors track different fields, and a merged
# table would be mostly NULLs with two meanings for "Total". Field order
# follows lease_columns.py, which follows the source workbook; the comment on
# each line is that column's exact header, typos and trailing spaces
# included.

class GspOrixLease(AuditSoftDeleteModel):
    """One row of an ORIX lease summary sheet."""

    sr_no = models.IntegerField(null=True, blank=True)       # SR.NO
    mla_no = text(50)                                        # MLA No.
    mla_date = models.DateField(null=True, blank=True)       # MLA Date
    # Order No — the upsert key. Unique across both financial years in the
    # reference workbook; indexed because every upload looks rows up by it.
    order_no = text(50)                                      # Order No
    pi_no = text(100)                                        # PI no.
    vendor_name = text(300)                                  # Vendor Name
    invoice_no = text(100)                                   # Invoice No.
    invoice_date = models.DateField(null=True, blank=True)   # Invoice Date
    month = text(20)                                         # MONTH
    year = text(20)                                          # Year ('2025-2026')
    lessee_name = text(300)                                  # Lessee Name
    pr = text(50)                                            # PR  (trailing space)
    po = text(50)                                            # PO
    make = text(200)                                         # MAKE
    type = text(100)                                         # Type
    qty_1 = amount()                                         # QTY-1
    intial_rate = amount()                                   # Intial Rate
    total_rate = amount()                                    # Total rate
    final_rate_each_qty = amount()                           # Final Rate (Each Qty)
    total = amount()                                         # Total — order value
    total_saving_per_unit = amount()                         # Total Saving/unit
    total_saving = amount()                                  # Total Saving
    saving_in_percent = percent()                            # Saving In %
    lease_for_one_year = amount()                            # Lease for One Year
    total_saving_actual_plus_lease = amount()                # Total Saving (Actual +Lease)
    leas_saving_3_years = amount()                           # Leas SAVING (3 Years)
    base_cost = amount()                                     # Base Cost
    gst = amount()                                           # GST
    gross_cost = amount()                                    # Gross Cost
    sd = amount()                                            # SD (security deposit)
    rental = amount()                                        # rental
    gst_on_rental = amount()                                 # GST On rental
    rental_inclu_of_taxes_qtr = amount()                     # rental inclu of Taxes (QTR)
    four_qtr_in_a_year = amount()                            # 4 Qtr in a year
    twelve_qtr_in_a_year = amount()                          # 12 Qtr in a year
    stamping_amount = amount()                               # Stamping Amount
    po_date = models.DateField(null=True, blank=True)        # Po date
    dm_no = text(50)                                         # DM No
    delivery_date = models.DateField(null=True, blank=True)  # Delivery date
    payment_released = text(50)                              # Payment released
    release_date = models.DateField(null=True, blank=True)   # Release Date
    stamp_legal_clarity = models.TextField(blank=True, default="")  # Stamp legal clarity
    remarks = models.TextField(blank=True, default="")              # Remarks
    delivery_address = models.TextField(blank=True, default="")     # Delivery Address

    class Meta:
        db_table = "gsp_orix_lease"
        ordering = ["-year", "sr_no", "id"]
        verbose_name = "GSP ORIX Lease"
        verbose_name_plural = "GSP ORIX Leases"
        indexes = [
            models.Index(fields=["year"], name="gsp_orix_year_idx"),
            models.Index(fields=["month"], name="gsp_orix_month_idx"),
            models.Index(fields=["vendor_name"], name="gsp_orix_vendor_idx"),
            models.Index(fields=["lessee_name"], name="gsp_orix_lessee_idx"),
            models.Index(fields=["order_no"], name="gsp_orix_order_idx"),
        ]

    def __str__(self):
        return ROW_LABEL.format(self.order_no or "—", self.vendor_name)


class GspMizzoLease(AuditSoftDeleteModel):
    """One row of a MIZZO (Mizuho) lease sheet."""

    sr_no = models.IntegerField(null=True, blank=True)       # SR.NO
    po_date = models.DateField(null=True, blank=True)        # PO Date
    month = text(20)                                         # Month
    year = text(20)                                          # Year
    po_order_no = text(100)                                  # PO -Order No
    pr_date = models.DateField(null=True, blank=True)        # PR Date
    pr_no = text(100)                                        # PR No
    lessee_name = text(300)                                  # Lessee Name
    meril_pr = text(50)                                      # Meril PR
    meril_po = text(50)                                      # Meril PO
    vendor_name = text(300)                                  # Vendor Name
    invoice_no = text(200)                                   # Invoice No.
    # The three dates below are text on purpose: the sheet mixes real dates
    # with "Pending" and "10.05.2026, 15.05.2026", and a DATE column would
    # reject those rows. Payment Date is text for the same reason even though
    # the suggested schema made it a DATE — the reference data has both.
    invoice_date = text(50)                                  # Invoice Date
    delivery_date = text(50)                                 # Delivery Date
    payment_date = text(50)                                  # Payment Date
    asset = text(200)                                        # Asset  (trailing space)
    description = text(300)                                  # Description
    qty_1 = amount()                                         # QTY-1
    intial_rate = amount()                                   # Intial Rate
    intial_rate_total = amount()                             # Intial Rate total
    final_rate_each_qty = amount()                           # Final Rate (Each Qty)
    final_rate_total = amount()                              # Final Rate Total — order value
    saving = amount()                                        # Saving
    saving_in_percent = percent()                            # (unnamed col 24) Saving In %
    total_saving_actual = amount()                           # (unnamed col 25) Total Saving (Actual)
    final_rate_each_qty_2 = amount()                         # Final Rate (Each Qty) — 2nd, col 26
    final_rate_each_qty_3 = amount()                         # Final Rate (Each Qty) — 3rd, col 27
    lease_3_years = amount()                                 # Lease 3 Years
    base_amt = amount()                                      # Base Amt
    gst_18_percent = amount()                                # GST@18%
    gross_cost = amount()                                    # Gross Cost
    rs_no = text(50)                                         # RS NO
    interim_rental = amount()                                # Interim Rental
    gst_on_interim = amount()                                # GST on Interim
    interim_incl_of_taxes = amount()                         # Interim Incl of taxes
    rental = amount()                                        # rental
    gst_on_rental = amount()                                 # GST On rental
    rental_inclu_of_taxes_qtr = amount()                     # rental inclu of Taxes (QTR)
    four_qtr_in_a_year = amount()                            # 4  Qtr in a year (double space)
    stamping_amount = amount()                               # Stamping Amount
    vendor_address = models.TextField(blank=True, default="")  # vendorAddress

    class Meta:
        db_table = "gsp_mizzo_lease"
        ordering = ["-year", "sr_no", "id"]
        verbose_name = "GSP MIZZO Lease"
        verbose_name_plural = "GSP MIZZO Leases"
        indexes = [
            models.Index(fields=["year"], name="gsp_mizzo_year_idx"),
            models.Index(fields=["month"], name="gsp_mizzo_month_idx"),
            models.Index(fields=["vendor_name"], name="gsp_mizzo_vendor_idx"),
            models.Index(fields=["lessee_name"], name="gsp_mizzo_lessee_idx"),
            models.Index(fields=["po_order_no"], name="gsp_mizzo_order_idx"),
        ]

    def __str__(self):
        return ROW_LABEL.format(self.po_order_no or "—", self.description)


# ═══════════════════════════════════════════════════════════════════════════
# 5. MASTERS — Category Head and Vendor, one list per purchase register
# ═══════════════════════════════════════════════════════════════════════════
#
# Both registers keep their own lists (``module``): a Domestic category such
# as "Event Management" means nothing on the Subsidiaries sheet, and a vendor
# list shared across the two would mix an Indian supplier base with a foreign
# one. Uniqueness of a name within its module is checked case-insensitively by
# the serializer rather than by a database constraint, because a soft-deleted
# row must not block its own name from being added again.

class GspModule(models.TextChoices):
    DOMESTIC = "domestic", "Domestic Purchase"
    SUBSIDIARIES = "subsidiaries", "Subsidiaries Purchase"


class GspCategoryMaster(AuditSoftDeleteModel):
    """
    One valid Category Head (the column the sheet used to call Amended Head).

    The Domestic upload checks every row's Category Head against this list and
    offers the closest name when a value is misspelt — see
    services/category_master.py and UploadSpec.suggest.
    """

    module = models.CharField(max_length=20, choices=GspModule.choices,
                              default=GspModule.DOMESTIC)
    name = models.CharField(max_length=100, verbose_name="Category Head")
    description = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        db_table = "gsp_category_master"
        ordering = ["module", "name"]
        verbose_name = "GSP Category Head"
        verbose_name_plural = "GSP Category Master"
        indexes = [
            models.Index(fields=["module", "name"], name="gsp_cat_mod_name_idx"),
        ]

    def __str__(self):
        return self.name


class GspVendorMaster(AuditSoftDeleteModel):
    """A supplier on one of the purchase registers."""

    module = models.CharField(max_length=20, choices=GspModule.choices,
                              default=GspModule.DOMESTIC)
    name = models.CharField(max_length=300, verbose_name="Vendor Name")
    vendor_code = text(50)
    gstin = text(20)
    contact_person = text(150)
    email = text(200)
    phone = text(30)
    city = text(100)
    country = text(100)
    address = models.TextField(blank=True, default="")

    class Meta:
        db_table = "gsp_vendor_master"
        ordering = ["module", "name"]
        verbose_name = "GSP Vendor"
        verbose_name_plural = "GSP Vendor Master"
        indexes = [
            models.Index(fields=["module", "name"], name="gsp_ven_mod_name_idx"),
        ]

    def __str__(self):
        return self.name


# ═══════════════════════════════════════════════════════════════════════════
# 5b. CURRENCY MASTER and the exchange-rate cache
# ═══════════════════════════════════════════════════════════════════════════

class GspCurrencyMaster(AuditSoftDeleteModel):
    """
    One currency a Subsidiaries Purchase row may be in.

    ``code`` is the ISO 4217 code (USD, EUR …) and is what the register's
    Currency column holds. It is unique among *active* rows — checked by the
    serializer and by the upload's upsert rather than by a database
    constraint, so a soft-deleted code does not block its own re-entry.
    """

    country = models.CharField(max_length=100, verbose_name="Country")
    currency = models.CharField(max_length=100, verbose_name="Currency")
    code = models.CharField(max_length=10, verbose_name="Code")

    class Meta:
        db_table = "gsp_currency_master"
        ordering = ["code"]
        verbose_name = "GSP Currency"
        verbose_name_plural = "GSP Currency Master"
        indexes = [
            models.Index(fields=["code"], name="gsp_cur_code_idx"),
        ]

    def __str__(self):
        return "{} — {}".format(self.code, self.currency)


class GspExchangeRate(models.Model):
    """
    A fetched rate: 1 unit of ``currency`` in INR on ``rate_date``.

    A cache, not a register — the source is the public rates API (see
    services/exchange_rates.py), and a rate for a past date does not change,
    so each (currency, date) is fetched once and then read from here. That is
    what keeps a 2,000-row upload from making 2,000 web requests.
    """

    currency = models.CharField(max_length=10)
    rate_date = models.DateField()
    rate = models.DecimalField(max_digits=AMOUNT_DIGITS, decimal_places=6)
    fetched_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "gsp_exchange_rate"
        ordering = ["-rate_date", "currency"]
        verbose_name = "GSP Exchange Rate"
        verbose_name_plural = "GSP Exchange Rates"
        constraints = [
            models.UniqueConstraint(fields=["currency", "rate_date"],
                                    name="gsp_fx_currency_date_uniq"),
        ]

    def __str__(self):
        return "{} {} = ₹{}".format(self.rate_date, self.currency, self.rate)


# ═══════════════════════════════════════════════════════════════════════════
# 6. ATTACHMENTS — supporting documents on a Subsidiaries Purchase row
# ═══════════════════════════════════════════════════════════════════════════
#
# The same shape as pr_tracker.PRDocument: the file lives under MEDIA_ROOT
# with a UUID-prefixed name, the name the user saw is kept separately, and the
# type a file is served back as comes from its extension, never from what the
# uploading browser claimed. Files are served through views_pages (behind the
# login), not as bare MEDIA_URL paths.

ATTACHMENT_PREVIEW_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".txt": "text/plain; charset=utf-8",
}

ATTACHMENT_ICONS = {
    ".pdf": "fa-file-pdf",
    ".doc": "fa-file-word", ".docx": "fa-file-word",
    ".xls": "fa-file-excel", ".xlsx": "fa-file-excel", ".csv": "fa-file-excel",
    ".ppt": "fa-file-powerpoint", ".pptx": "fa-file-powerpoint",
    ".zip": "fa-file-zipper",
    ".msg": "fa-envelope", ".eml": "fa-envelope",
    ".txt": "fa-file-lines",
    ".png": "fa-file-image", ".jpg": "fa-file-image", ".jpeg": "fa-file-image",
    ".gif": "fa-file-image", ".webp": "fa-file-image",
}


def subsidiaries_attachment_path(instance, filename):
    """``gsp_attachments/subsidiaries/<row id>/<uuid>_<safe name>``.

    Only the row id (an integer) and a sanitised file name go into the path,
    so nothing the uploader typed can choose the directory.
    """
    import uuid

    from django.core.exceptions import SuspiciousFileOperation
    from django.utils.text import get_valid_filename

    try:
        safe = get_valid_filename(filename or "") or "document"
    except SuspiciousFileOperation:
        safe = "document"
    return "gsp_attachments/subsidiaries/{}/{}_{}".format(
        instance.purchase_id or "unfiled", uuid.uuid4().hex[:12], safe)


class GspSubsidiariesAttachment(AuditSoftDeleteModel):
    purchase = models.ForeignKey(
        GspSubsidiariesPurchase, on_delete=models.CASCADE,
        related_name="attachments")
    file = models.FileField(upload_to=subsidiaries_attachment_path, max_length=500)
    original_name = models.CharField(max_length=255)
    size_bytes = models.PositiveBigIntegerField(default=0)
    content_type = models.CharField(max_length=120, blank=True, default="")

    class Meta:
        db_table = "gsp_subsidiaries_attachment"
        ordering = ["id"]
        verbose_name = "GSP Subsidiaries Attachment"
        verbose_name_plural = "GSP Subsidiaries Attachments"

    def __str__(self):
        return self.original_name

    @property
    def extension(self):
        name = self.original_name or ""
        return ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""

    @property
    def preview_type(self):
        return ATTACHMENT_PREVIEW_TYPES.get(self.extension)

    @property
    def is_image(self):
        return (self.preview_type or "").startswith("image/")

    @property
    def icon_class(self):
        return ATTACHMENT_ICONS.get(self.extension, "fa-file")

    @property
    def size_label(self):
        size = self.size_bytes or 0
        if size < 1024:
            return "{} B".format(size)
        if size < 1024 * 1024:
            return "{:.0f} KB".format(size / 1024)
        return "{:.1f} MB".format(size / (1024 * 1024))
