"""
Global Service Procurement — Django admin
─────────────────────────────────────────────────────────────────────────────
A back door for support, not the working screens: the module's own pages are
where this data is meant to be maintained. Registered anyway because the User
Master decides who sees which rows, and being able to inspect and correct that
mapping without the web UI is worth having when access goes wrong.
"""
from django.contrib import admin

from .models import (
    GspCategoryMaster,
    GspDomesticPurchase,
    GspMizzoLease,
    GspOrixLease,
    GspSubsidiariesAttachment,
    GspSubsidiariesPurchase,
    GspUserMaster,
    GspVendorMaster,
)


@admin.register(GspUserMaster)
class GspUserMasterAdmin(admin.ModelAdmin):
    list_display = ("name", "collective_number", "email_id", "role",
                    "is_deleted", "updated_at")
    list_filter = ("role", "is_deleted")
    search_fields = ("name", "collective_number", "email_id")
    ordering = ("name",)
    readonly_fields = ("created_at", "updated_at", "created_by", "updated_by",
                       "deleted_at", "deleted_by")


@admin.register(GspDomesticPurchase)
class GspDomesticPurchaseAdmin(admin.ModelAdmin):
    list_display = ("po_no", "pr_no", "coll_no", "client", "head", "vendor",
                    "month", "total_order_value_inr", "total_saving_inr")
    list_filter = ("month", "client", "head", "coll_no", "is_deleted")
    search_fields = ("pr_no", "po_no", "vendor", "short_text", "coll_no")
    date_hierarchy = "po_date"
    readonly_fields = ("created_at", "updated_at", "created_by", "updated_by",
                       "deleted_at", "deleted_by")


@admin.register(GspSubsidiariesPurchase)
class GspSubsidiariesPurchaseAdmin(admin.ModelAdmin):
    list_display = ("po_no", "sr_no", "country", "product_name", "vendor",
                    "month", "total_order_value_inr", "total_saving_inr")
    list_filter = ("month", "country", "is_deleted")
    search_fields = ("po_no", "vendor", "product_name", "short_text")
    date_hierarchy = "po_date"
    readonly_fields = ("created_at", "updated_at", "created_by", "updated_by",
                       "deleted_at", "deleted_by")


@admin.register(GspOrixLease)
class GspOrixLeaseAdmin(admin.ModelAdmin):
    list_display = ("order_no", "year", "month", "vendor_name", "lessee_name",
                    "type", "total", "total_saving", "payment_released")
    list_filter = ("year", "type", "payment_released", "is_deleted")
    search_fields = ("order_no", "mla_no", "vendor_name", "lessee_name", "make")
    readonly_fields = ("created_at", "updated_at", "created_by", "updated_by",
                       "deleted_at", "deleted_by")


@admin.register(GspMizzoLease)
class GspMizzoLeaseAdmin(admin.ModelAdmin):
    list_display = ("po_order_no", "year", "month", "vendor_name", "lessee_name",
                    "asset", "final_rate_total", "saving", "payment_date")
    list_filter = ("year", "asset", "is_deleted")
    search_fields = ("po_order_no", "pr_no", "vendor_name", "lessee_name",
                     "description")
    readonly_fields = ("created_at", "updated_at", "created_by", "updated_by",
                       "deleted_at", "deleted_by")


_AUDIT = ("created_at", "updated_at", "created_by", "updated_by",
          "deleted_at", "deleted_by")


@admin.register(GspCategoryMaster)
class GspCategoryMasterAdmin(admin.ModelAdmin):
    list_display = ("name", "module", "is_deleted", "updated_at")
    list_filter = ("module", "is_deleted")
    search_fields = ("name",)
    readonly_fields = _AUDIT


@admin.register(GspVendorMaster)
class GspVendorMasterAdmin(admin.ModelAdmin):
    list_display = ("name", "module", "vendor_code", "gstin", "city",
                    "is_deleted")
    list_filter = ("module", "is_deleted")
    search_fields = ("name", "vendor_code", "gstin")
    readonly_fields = _AUDIT


@admin.register(GspSubsidiariesAttachment)
class GspSubsidiariesAttachmentAdmin(admin.ModelAdmin):
    list_display = ("original_name", "purchase", "size_bytes", "created_by",
                    "created_at", "is_deleted")
    list_filter = ("is_deleted",)
    search_fields = ("original_name",)
    readonly_fields = _AUDIT
