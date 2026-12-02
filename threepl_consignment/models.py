"""3PL Consignment — consigned stock the 3PL warehouse ships to hospitals.

Was part of MeriTrack (as its 3PL Consignment tab) until it became an app of
its own. Migration 0002 copied every row out of the old meritrack_threepl*
tables, keeping ids, before MeriTrack's migration 0025 dropped them.

Models:
 • Upload — every Shipments Report / Usage sheet / typed-in note, with its file
 • Consignee — a ship-to party, mapped to a country and a display name
 • ShipmentLine — one line of a delivery note (current or superseded copy)
 • DeliveryNote — salesperson and documents of a delivery note
 • Salesperson / AccountSalesperson — salesperson master and account handovers
 • Document — delivery note, proof of delivery, usage form / PO, sales invoice
 • Consumption — surgery use, never deleted, voided with a reason
 • StockReturn — units a hospital handed back, marked before the 3PL report shows them
 • LotExpiry — expiry of one lot of one product
 • AuditLog — who changed what, and when
"""

from django.contrib.auth.models import User
from django.db import models
from django.db.models.functions import Lower


class Upload(models.Model):
    """One Shipments Report file uploaded from the 3PL warehouse system.

    The 3PL ships consigned stock straight to hospitals and distributors, so
    those movements never pass through a MeriTrack scanning session. This is
    the journal of the files that brought them in. A delivery note typed in
    by hand is journalled the same way, as a one-note upload with no file.
    """

    SOURCE_CHOICES = [
        ("excel", "Excel upload"),
        ("manual", "Manual entry"),
        ("usage", "Usage sheet"),
    ]

    original_filename = models.CharField(max_length=255)
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default="excel")
    uploaded_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="threepl_uploads"
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    rows_read = models.PositiveIntegerField(default=0)
    rows_imported = models.PositiveIntegerField(default=0)
    rows_skipped = models.PositiveIntegerField(default=0)
    delivery_notes_new = models.PositiveIntegerField(default=0)
    delivery_notes_replaced = models.PositiveIntegerField(default=0)
    first_ship_date = models.DateField(null=True, blank=True)
    last_ship_date = models.DateField(null=True, blank=True)
    errors = models.JSONField(default=list, blank=True)
    file_data = models.BinaryField(null=True, blank=True, editable=False, help_text="The uploaded .xlsx, kept as sent")
    file_size = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-uploaded_at"]
        verbose_name = "Upload"
        verbose_name_plural = "Uploads"

    def __str__(self):
        return f"{self.original_filename} @ {self.uploaded_at:%Y-%m-%d %H:%M}"


class Consignee(models.Model):
    """A ship-to party named in the 3PL report, mapped to a country.

    The report carries no country column, so the country lives here. It is
    guessed from the company's legal form on first sight (Kft. → Hungary,
    UAB → Lithuania …) and stays unconfirmed until a manager sets it.
    Typo variants of one company ("Cor Deivce Kft.") are merged by giving
    them the same display_name.
    """

    ship_to_desc = models.CharField(max_length=255, unique=True, help_text="Name exactly as the 3PL report prints it")
    ship_to_code = models.CharField(max_length=50, blank=True, default="")
    display_name = models.CharField(max_length=255, help_text="Name the dashboard groups by")
    country = models.CharField(max_length=100, blank=True, default="")
    country_confirmed = models.BooleanField(default=False, help_text="False while the country is only auto-detected")
    updated_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="threepl_consignee_updates"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["display_name"]
        verbose_name = "Consignee"
        verbose_name_plural = "Consignees"

    def __str__(self):
        return f"{self.display_name} ({self.country or 'no country'})"


class ShipmentLine(models.Model):
    """One line of a 3PL Shipments Report — an item shipped on a delivery note.

    Every upload keeps its own lines, so any past upload can be viewed exactly
    as it arrived. A delivery note is the unit of currency: when a newer upload
    carries a note again, the older copy's lines drop to is_current=False and
    the dashboard's "latest data" view reads only current lines — re-uploading
    a cumulative report never double-counts.
    """

    upload = models.ForeignKey(
        Upload, on_delete=models.SET_NULL, null=True, blank=True, related_name="lines"
    )
    consignee = models.ForeignKey(Consignee, on_delete=models.PROTECT, related_name="lines")
    shipment_id = models.CharField(max_length=100)
    ship_date = models.DateField()
    delivery_note = models.CharField(max_length=50)
    ship_to_code = models.CharField(max_length=50, blank=True, default="")
    item_code = models.CharField(max_length=50, help_text="GTIN / 3PL item code")
    item_description = models.CharField(max_length=255, blank=True, default="")
    lot = models.CharField(max_length=100, blank=True, default="")
    serial_number = models.CharField(max_length=100, blank=True, default="")
    company = models.CharField(max_length=100, blank=True, default="")
    quantity = models.IntegerField(default=1)
    expiry_date = models.DateField(null=True, blank=True, help_text="EXP DATE column, when the report has one")
    is_return = models.BooleanField(default=False, help_text="Shipment ID marks it as a return")
    is_current = models.BooleanField(
        default=True, help_text="False once a newer upload carries this delivery note again"
    )
    row_number = models.PositiveIntegerField(default=0, help_text="Row in the uploaded sheet")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-ship_date", "delivery_note", "row_number"]
        verbose_name = "Shipment Line"
        verbose_name_plural = "Shipment Lines"
        indexes = [
            models.Index(fields=["is_current", "delivery_note"]),
            models.Index(fields=["upload", "ship_date"]),
            models.Index(fields=["delivery_note"]),
            models.Index(fields=["ship_date"]),
            models.Index(fields=["serial_number"]),
            models.Index(fields=["consignee", "ship_date"]),
        ]

    def __str__(self):
        return f"DN {self.delivery_note} | {self.item_description} x{self.quantity}"


class DeliveryNote(models.Model):
    """What this module adds to a delivery note: who is responsible, and its documents.

    Keyed by the note's number, never by its lines. The 3PL report is
    cumulative, so a note arrives again and again, and each copy replaces the
    lines of the last one; a copy without the optional salesperson columns
    must not wipe the salesperson an earlier upload or a manual entry named.
    """

    delivery_note = models.CharField(max_length=50, unique=True)
    salesperson_name = models.CharField(max_length=150, blank=True, default="")
    salesperson_email = models.EmailField(blank=True, default="")
    salesperson_phone = models.CharField(max_length=50, blank=True, default="")
    updated_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="threepl_delivery_note_updates"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["delivery_note"]
        verbose_name = "Delivery Note"
        verbose_name_plural = "Delivery Notes"

    def __str__(self):
        return f"DN {self.delivery_note}" + (f" — {self.salesperson_name}" if self.salesperson_name else "")


class Salesperson(models.Model):
    """Salesperson master for 3PL consignment: who they are and which country they cover.

    Optional — the module works without it, from the names typed on delivery
    notes. It fills itself: naming someone on a delivery note, an account or
    a sheet adds them here, and new contact details replace old ones. Names
    match without regard to case, so "anna kovács" is Anna Kovács.
    """

    ROLE_CHOICES = [
        ("rep", "Sales representative"),
        ("head", "Country head"),
    ]

    name = models.CharField(max_length=150)
    email = models.EmailField(blank=True, default="")
    phone = models.CharField(max_length=50, blank=True, default="")
    country = models.CharField(max_length=100, blank=True, default="", help_text="Country they cover")
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default="rep")
    is_active = models.BooleanField(default=True)
    updated_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="threepl_salesperson_updates"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Salesperson"
        verbose_name_plural = "Salespeople"
        constraints = [models.UniqueConstraint(Lower("name"), name="threepl_salesperson_name_uniq")]

    def __str__(self):
        return self.name


class AccountSalesperson(models.Model):
    """An account (hospital) handed to a salesperson from a date.

    The latest row per hospital is the current owner; older rows are the
    handover history. An empty salesperson means the account was unassigned
    from that date. Without any row, the owner is read from the account's
    delivery notes, as before the master existed.
    """

    hospital = models.CharField(max_length=255, help_text="Hospital as the dashboard groups it (display name)")
    salesperson = models.ForeignKey(
        Salesperson, on_delete=models.CASCADE, null=True, blank=True, related_name="assignments"
    )
    since = models.DateField()
    assigned_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="threepl_account_assignments"
    )
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["hospital", "-since", "-id"]
        verbose_name = "Account Assignment"
        verbose_name_plural = "Account Assignments"
        indexes = [models.Index(fields=["hospital", "since"])]

    def __str__(self):
        return f"{self.hospital} → {self.salesperson or 'nobody'} from {self.since}"


class Document(models.Model):
    """A supporting document at one stage of the consignment flow.

        shipped: delivery note ─▶ delivered: proof of delivery ─▶ used: usage form / PO ─▶ invoiced: sales invoice

    The delivery note (the 3PL partner's document for the consignment
    fill-up) and the proof of delivery belong to a delivery note. The usage
    form (or the hospital's PO) and the sales invoice belong to one
    hospital's surgery use on one day — every day with use needs its own —
    so they name the hospital (through a consignee) and the date, never
    single consumption entries.
    """

    KIND_CHOICES = [
        ("dn", "Delivery note (3PL)"),
        ("pod", "Proof of delivery"),
        ("usage", "Usage form / PO"),
        ("invoice", "Sales invoice"),
    ]

    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    delivery_note = models.ForeignKey(
        DeliveryNote, on_delete=models.CASCADE, null=True, blank=True, related_name="documents"
    )
    consignee = models.ForeignKey(
        Consignee, on_delete=models.PROTECT, null=True, blank=True, related_name="usage_documents",
        help_text="Usage form / sales invoice: the hospital",
    )
    usage_date = models.DateField(null=True, blank=True, help_text="Usage form / sales invoice: the day of surgery use")
    original_filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100)
    file_size = models.PositiveIntegerField(default=0)
    file_data = models.BinaryField(editable=False)
    uploaded_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="threepl_documents"
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["uploaded_at", "id"]
        verbose_name = "Document"
        verbose_name_plural = "Documents"
        indexes = [models.Index(fields=["kind", "usage_date"], name="threepl_doc_kind_date_idx")]

    def __str__(self):
        return f"{self.get_kind_display()}: {self.original_filename}"


class Consumption(models.Model):
    """A 3PL-consigned item used in surgery, entered on the dashboard or from a Usage sheet.

    Deliberately independent of uploads: it names the hospital (through a
    consignee), product, lot and serial, never a shipment line, so a new
    Excel upload can add or correct shipments without ever touching what was
    consumed. Entries are never deleted — a mistake is voided with a reason,
    so the monthly report can always account for every unit.
    """

    consignee = models.ForeignKey(Consignee, on_delete=models.PROTECT, related_name="consumptions")
    item_code = models.CharField(max_length=50)
    item_description = models.CharField(max_length=255, blank=True, default="")
    lot = models.CharField(max_length=100, blank=True, default="")
    serial_number = models.CharField(max_length=100, blank=True, default="")
    quantity = models.PositiveIntegerField(default=1)
    consumption_date = models.DateField(help_text="Date of the surgery")
    patient_reference = models.CharField(
        max_length=100, blank=True, default="", help_text="Hospital case / patient ID — no names"
    )
    label_data = models.TextField(blank=True, default="", help_text="Raw GS1 label scan, when one was scanned")
    notes = models.CharField(max_length=500, blank=True, default="")
    upload = models.ForeignKey(
        Upload, on_delete=models.SET_NULL, null=True, blank=True, related_name="consumptions",
        help_text="The usage sheet it came from; empty when typed in",
    )
    recorded_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="threepl_consumptions"
    )
    recorded_at = models.DateTimeField(auto_now_add=True)
    voided = models.BooleanField(default=False)
    void_reason = models.CharField(max_length=255, blank=True, default="")
    voided_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="threepl_consumption_voids"
    )
    voided_at = models.DateTimeField(null=True, blank=True)
    edited_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="threepl_consumption_edits"
    )
    edited_at = models.DateTimeField(null=True, blank=True, help_text="Last changed by a 3PL admin")

    class Meta:
        ordering = ["-consumption_date", "-id"]
        verbose_name = "Consumption"
        verbose_name_plural = "Consumption"
        indexes = [
            models.Index(fields=["consumption_date"]),
            models.Index(fields=["consignee", "consumption_date"]),
            models.Index(fields=["item_code", "lot"]),
        ]

    def __str__(self):
        return f"{self.consumption_date} {self.item_description or self.item_code} x{self.quantity}"


class LotExpiry(models.Model):
    """Expiry date of one lot of one product — the same for every unit in it."""

    SOURCE_CHOICES = [
        ("report", "3PL report"),
        ("label", "Label scan"),
        ("manual", "Entered by hand"),
    ]

    item_code = models.CharField(max_length=50)
    lot = models.CharField(max_length=100)
    expiry_date = models.DateField()
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default="manual")
    updated_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="threepl_lot_expiry_updates"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Lot Expiry"
        verbose_name_plural = "Lot Expiry"
        constraints = [models.UniqueConstraint(fields=["item_code", "lot"], name="threepl_lot_expiry_uniq")]

    def __str__(self):
        return f"{self.item_code} / {self.lot} → {self.expiry_date}"


class StockReturn(models.Model):
    """Units a hospital handed back, marked on the dashboard before any 3PL report shows them.

    Kept like Consumption: it names the hospital, product, lot and serial —
    never a shipment line — and a mistake is voided with a reason, not
    deleted. When a Shipments Report later carries the same return (a RETURN
    line for that hospital, product, lot and serial, dated on or after it),
    that line settles it and the stock goes down once (stock.match_returns).
    """

    consignee = models.ForeignKey(Consignee, on_delete=models.PROTECT, related_name="returns")
    item_code = models.CharField(max_length=50)
    item_description = models.CharField(max_length=255, blank=True, default="")
    lot = models.CharField(max_length=100, blank=True, default="")
    serial_number = models.CharField(max_length=100, blank=True, default="")
    quantity = models.PositiveIntegerField(default=1)
    return_date = models.DateField(help_text="Day the hospital handed it back")
    reason = models.CharField(max_length=500, blank=True, default="")
    label_data = models.TextField(blank=True, default="", help_text="Raw GS1 label scan, when one was scanned")
    recorded_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="threepl_returns"
    )
    recorded_at = models.DateTimeField(auto_now_add=True)
    edited_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="threepl_return_edits"
    )
    edited_at = models.DateTimeField(null=True, blank=True, help_text="Last changed by a 3PL admin")
    voided = models.BooleanField(default=False)
    void_reason = models.CharField(max_length=255, blank=True, default="")
    voided_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="threepl_return_voids"
    )
    voided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-return_date", "-id"]
        verbose_name = "Return"
        verbose_name_plural = "Returns"
        indexes = [
            models.Index(fields=["return_date"]),
            models.Index(fields=["consignee", "return_date"]),
            models.Index(fields=["item_code", "lot"]),
        ]

    def __str__(self):
        return f"{self.return_date} {self.item_description or self.item_code} x{self.quantity} returned"


class AuditLog(models.Model):
    """One change made in 3PL Consignment: who, when, what, and the values before and after.

    Written by threepl_consignment.audit.record and never changed afterwards —
    Django admin shows it read-only.
    """

    ACTIONS = [
        ("upload", "Report or sheet uploaded"),
        ("upload_deleted", "Upload deleted"),
        ("note_entered", "Delivery note entered"),
        ("note_edited", "Delivery note edited"),
        ("note_salesperson", "Delivery note salesperson set"),
        ("account_salesperson", "Account salesperson set"),
        ("salesperson_saved", "Salesperson saved"),
        ("reminders_sent", "Reminders sent"),
        ("documents_added", "Documents attached"),
        ("document_removed", "Document removed"),
        ("consignee_changed", "Consignee changed"),
        ("use_recorded", "Surgery use recorded"),
        ("use_edited", "Surgery use edited"),
        ("use_voided", "Surgery use voided"),
        ("return_marked", "Return marked"),
        ("return_edited", "Return edited"),
        ("return_voided", "Return voided"),
        ("lot_expiry", "Lot expiry set"),
        ("report_exported", "Report downloaded"),
    ]

    at = models.DateTimeField(auto_now_add=True)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="threepl_audit")
    username = models.CharField(max_length=150, blank=True, default="", help_text="Kept if the user is removed")
    action = models.CharField(max_length=30, choices=ACTIONS)
    target = models.CharField(max_length=255, blank=True, default="", help_text="What it was done to")
    summary = models.CharField(max_length=500, blank=True, default="")
    changes = models.JSONField(default=dict, blank=True, help_text="field → [before, after]")

    class Meta:
        ordering = ["-at", "-id"]
        verbose_name = "Audit log entry"
        verbose_name_plural = "Audit log"
        indexes = [
            models.Index(fields=["at"]),
            models.Index(fields=["action", "at"]),
            models.Index(fields=["user", "at"]),
        ]

    def __str__(self):
        return f"{self.at:%Y-%m-%d %H:%M} {self.username} {self.action} {self.target}"
