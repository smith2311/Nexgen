from django.contrib import admin

from .models import (
    AllocationLine, AllOrder, AlternateCode, BaselineCheck, BillingLine, E2CUpload, E2EConfig, E2EOrder, E2ERun,
    E2EStatusRule, LobMaster, OwnerTeam, ShipmentDelivery,
)

AUDIT = ("created_at", "created_by", "updated_at", "updated_by", "deleted_at", "deleted_by")


@admin.register(E2CUpload)
class E2CUploadAdmin(admin.ModelAdmin):
    list_display = ("original_name", "kind", "status", "total_rows", "inserted", "updated",
                    "duplicates", "skipped", "created_by", "created_at")
    list_filter = ("kind", "status")
    search_fields = ("original_name", "created_by")
    readonly_fields = AUDIT + ("headers", "column_map", "unmapped_headers", "missing_columns", "file_sha256",
                               "issue_count", "row_issues")
    date_hierarchy = "created_at"


class _RowAdmin(admin.ModelAdmin):
    list_filter = ("is_deleted",)
    readonly_fields = AUDIT + ("upload", "raw")
    list_per_page = 50


@admin.register(AllOrder)
class AllOrderAdmin(_RowAdmin):
    list_display = ("sales_document", "document_date", "material", "sold_to_name", "order_quantity", "status")
    search_fields = ("sales_document", "material", "sold_to_name")


@admin.register(AllocationLine)
class AllocationLineAdmin(_RowAdmin):
    list_display = ("so_number", "sap_code", "name", "allocated_quantity", "wip_qty", "tbm_qty")
    search_fields = ("so_number", "sap_code", "name")


@admin.register(BillingLine)
class BillingLineAdmin(_RowAdmin):
    list_display = ("billing_doc", "material", "billing_date", "billing_type", "so_sto", "invoice_value_lc",
                    "is_deleted")
    list_filter = ("billing_type", "is_deleted")
    search_fields = ("billing_doc", "material", "sold_to_name", "so_sto")


@admin.register(ShipmentDelivery)
class ShipmentDeliveryAdmin(_RowAdmin):
    list_display = ("invoice_no", "so_number", "awb_no", "dispatch_date", "actual_arrival", "status")
    search_fields = ("invoice_no", "so_number", "awb_no")


@admin.register(LobMaster)
class LobMasterAdmin(_RowAdmin):
    list_display = ("matl_grp_desc", "lob", "created_by")
    search_fields = ("matl_grp_desc", "lob")


@admin.register(E2ERun)
class E2ERunAdmin(admin.ModelAdmin):
    list_display = ("pk", "created_at", "created_by", "order_lines", "open_lines", "delivered_lines", "shipments",
                    "shipments_linked")
    readonly_fields = AUDIT + ("orders_upload", "allocation_upload", "billing_upload", "shipment_upload",
                               "shipment_links")
    date_hierarchy = "created_at"


@admin.register(E2EOrder)
class E2EOrderAdmin(admin.ModelAdmin):
    list_display = ("order_number", "sap_code", "order_date", "step", "status", "owner", "final_status", "run")
    list_filter = ("step", "owner", "final_status", "is_deleted")
    raw_id_fields = ("run",)
    search_fields = ("order_number", "sap_code", "sold_to_name")
    readonly_fields = AUDIT


@admin.register(AlternateCode)
class AlternateCodeAdmin(_RowAdmin):
    list_display = ("material", "alternate_code", "note", "created_by")
    search_fields = ("material", "alternate_code")


@admin.register(E2EStatusRule)
class E2EStatusRuleAdmin(admin.ModelAdmin):
    list_display = ("step", "status", "owner", "reason")
    readonly_fields = AUDIT + ("step", "condition")
    ordering = ("step",)


@admin.register(OwnerTeam)
class OwnerTeamAdmin(admin.ModelAdmin):
    list_display = ("name", "is_deleted")
    filter_horizontal = ("groups",)
    readonly_fields = AUDIT


@admin.register(E2EConfig)
class E2EConfigAdmin(admin.ModelAdmin):
    list_display = ("__str__", "updated_by", "updated_at")


@admin.register(BaselineCheck)
class BaselineCheckAdmin(admin.ModelAdmin):
    list_display = ("original_name", "compared", "matched", "mismatched", "missing_in_system", "missing_in_file",
                    "created_by", "created_at")
    readonly_fields = AUDIT + ("results",)
