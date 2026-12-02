from django.contrib import admin

from .models import (
    AccountSalesperson,
    AuditLog,
    Consignee,
    Consumption,
    DeliveryNote,
    Document,
    LotExpiry,
    Salesperson,
    ShipmentLine,
    StockReturn,
    Upload,
)


@admin.register(Upload)
class UploadAdmin(admin.ModelAdmin):
    list_display = ("original_filename", "uploaded_by", "uploaded_at", "rows_imported", "rows_skipped",
                    "delivery_notes_new", "delivery_notes_replaced")
    # The stored .xlsx is downloaded from the 3PL Consignment page, not dumped here as bytes.
    readonly_fields = [f.name for f in Upload._meta.fields if f.name != "file_data"]
    exclude = ("file_data",)

    def has_add_permission(self, request):
        return False


@admin.register(Consignee)
class ConsigneeAdmin(admin.ModelAdmin):
    list_display = ("ship_to_desc", "ship_to_code", "display_name", "country", "country_confirmed")
    list_filter = ("country", "country_confirmed")
    search_fields = ("ship_to_desc", "display_name", "ship_to_code")


@admin.register(ShipmentLine)
class ShipmentLineAdmin(admin.ModelAdmin):
    list_display = ("ship_date", "delivery_note", "shipment_id", "consignee", "item_description", "lot",
                    "serial_number", "quantity", "is_return")
    list_filter = ("is_return", "consignee__country")
    search_fields = ("delivery_note", "shipment_id", "serial_number", "lot", "item_code", "item_description")
    raw_id_fields = ("consignee", "upload")
    date_hierarchy = "ship_date"


class NoteDocumentInline(admin.TabularInline):
    model = Document
    # The files open from the 3PL Consignment page, not dumped here as bytes.
    exclude = ("file_data", "consignee", "usage_date")
    readonly_fields = ("kind", "original_filename", "content_type", "file_size", "uploaded_by", "uploaded_at")
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(DeliveryNote)
class DeliveryNoteAdmin(admin.ModelAdmin):
    list_display = ("delivery_note", "salesperson_name", "salesperson_email", "salesperson_phone", "updated_at")
    search_fields = ("delivery_note", "salesperson_name", "salesperson_email")
    readonly_fields = ("updated_by", "created_at", "updated_at")
    inlines = [NoteDocumentInline]


@admin.register(Salesperson)
class SalespersonAdmin(admin.ModelAdmin):
    list_display = ("name", "role", "country", "email", "phone", "is_active", "updated_at")
    list_filter = ("role", "country", "is_active")
    search_fields = ("name", "email", "phone")


@admin.register(AccountSalesperson)
class AccountSalespersonAdmin(admin.ModelAdmin):
    list_display = ("hospital", "salesperson", "since", "assigned_by", "assigned_at")
    list_filter = ("salesperson",)
    search_fields = ("hospital", "salesperson__name")
    date_hierarchy = "since"


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ("kind", "original_filename", "delivery_note", "consignee", "usage_date", "uploaded_by", "uploaded_at")
    list_filter = ("kind",)
    search_fields = ("original_filename", "delivery_note__delivery_note", "consignee__display_name")
    exclude = ("file_data",)
    readonly_fields = [f.name for f in Document._meta.fields if f.name != "file_data"]

    def has_add_permission(self, request):
        return False


@admin.register(Consumption)
class ConsumptionAdmin(admin.ModelAdmin):
    """Read-only: surgery use is recorded, edited and voided on the 3PL Consignment page — where each is audited."""

    list_display = ("consumption_date", "consignee", "item_description", "lot", "serial_number", "quantity",
                    "voided", "recorded_by")
    list_filter = ("voided", "consignee__country")
    search_fields = ("item_code", "item_description", "lot", "serial_number", "patient_reference")
    date_hierarchy = "consumption_date"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LotExpiry)
class LotExpiryAdmin(admin.ModelAdmin):
    list_display = ("item_code", "lot", "expiry_date", "source", "updated_by", "updated_at")
    list_filter = ("source",)
    search_fields = ("item_code", "lot")


class _ReadOnly(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(StockReturn)
class StockReturnAdmin(_ReadOnly):
    """Read-only: returns are marked, edited and voided on the 3PL Consignment page — where each is audited."""

    list_display = ("return_date", "consignee", "item_description", "lot", "serial_number", "quantity",
                    "voided", "recorded_by")
    list_filter = ("voided", "consignee__country")
    search_fields = ("item_code", "item_description", "lot", "serial_number", "reason")
    date_hierarchy = "return_date"


@admin.register(AuditLog)
class AuditLogAdmin(_ReadOnly):
    """The 3PL audit trail. Nobody edits or deletes it, superusers included."""

    list_display = ("at", "username", "action", "target", "summary")
    list_filter = ("action",)
    search_fields = ("username", "target", "summary")
    date_hierarchy = "at"
