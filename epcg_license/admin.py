from django.contrib import admin

from .models import (
    EPCGAdditionalInfoA,
    EPCGAdditionalInfoB,
    EPCGApplication,
    EPCGCompany,
    EPCGDutyCalculation,
    EPCGMachineryDetail,
    EPCGApproval,
    EPCGAuditEvent,
    EPCGCapitalGood,
    EPCGDocument,
    EPCGLicenseRegister,
    EPCGMachineryRequirement,
    EPCGMergeGroup,
    EPCGPart2,
    EPCGPart3,
    EPCGPart4,
    EPCGPartBVersion,
    EPCGPartI,
    EPCGPartIItem,
    EPCGPartII,
    EPCGPartIIItem,
    EPCGPartIII,
    EPCGPartIIIExport,
    EPCGPartIIIItem,
    EPCGPartIPurchaseOrder,
    EPCGHsnRate,
    EPCGPort,
    EPCGPurchaseOrder,
    EPCGRequest,
)


@admin.register(EPCGCompany)
class EPCGCompanyAdmin(admin.ModelAdmin):
    list_display = ("short_acronym", "company_name", "acronym", "is_deleted")
    search_fields = ("short_acronym", "company_name", "acronym")
    list_filter = ("is_deleted",)


class _RowInline(admin.TabularInline):
    extra = 0
    show_change_link = True
    exclude = ("created_by", "updated_by", "deleted_by", "deleted_at")


class MachineryInline(_RowInline):
    model = EPCGMachineryDetail


class InfoAInline(_RowInline):
    model = EPCGAdditionalInfoA


class InfoBInline(_RowInline):
    model = EPCGAdditionalInfoB


class DutyCalcInline(_RowInline):
    model = EPCGDutyCalculation


@admin.register(EPCGApplication)
class EPCGApplicationAdmin(admin.ModelAdmin):
    list_display = (
        "indent_no",
        "indent_date",
        "purchase_order_no",
        "company",
        "country",
        "updated_at",
        "is_deleted",
    )
    list_filter = ("company", "is_deleted", "indent_date")
    search_fields = (
        "indent_no",
        "purchase_order_no",
        "proforma_invoice_no",
        "supplier_name_address",
    )
    date_hierarchy = "indent_date"
    inlines = [MachineryInline, InfoAInline, InfoBInline, DutyCalcInline]


@admin.register(EPCGPart2)
class EPCGPart2Admin(admin.ModelAdmin):
    list_display = ("application", "row_no", "license_no", "license_date", "boe_no", "is_deleted")
    search_fields = ("license_no", "boe_no", "inv_no", "supplier")
    list_filter = ("is_deleted",)


@admin.register(EPCGPart3)
class EPCGPart3Admin(admin.ModelAdmin):
    list_display = ("application", "row_no", "license_no", "sb_no", "brc_no", "epcg_status", "is_deleted")
    search_fields = ("license_no", "sb_no", "brc_no", "export_invoice_no")
    list_filter = ("is_deleted",)


@admin.register(EPCGPart4)
class EPCGPart4Admin(admin.ModelAdmin):
    list_display = ("application", "row_no", "license_no", "bank_name", "bg_no", "bg_bond_status", "is_deleted")
    search_fields = ("license_no", "bg_no", "bank_name", "recipient_name")
    list_filter = ("is_deleted",)


# ═════════════════════════════════════════════════════════════════════════════
# WORKFLOW TABLES
# ═════════════════════════════════════════════════════════════════════════════
#
# Registered so a superadmin can inspect and correct every table the workflow
# writes — without this, the request, its documents, its approvals and its
# audit trail were reachable only through the workflow screens, which
# deliberately refuse to show an admin someone else's half-finished Part B.
#
# The audit trail is registered read-only on purpose: a trail that an
# administrator can quietly rewrite is not a trail.

class _WorkflowRowInline(admin.TabularInline):
    extra = 0
    show_change_link = True
    exclude = ("created_by", "updated_by", "deleted_by", "deleted_at")


class MachineryRequirementInline(_WorkflowRowInline):
    model = EPCGMachineryRequirement


class PurchaseOrderInline(_WorkflowRowInline):
    model = EPCGPurchaseOrder


class CapitalGoodInline(_WorkflowRowInline):
    model = EPCGCapitalGood


class DocumentInline(_WorkflowRowInline):
    model = EPCGDocument


class ApprovalInline(_WorkflowRowInline):
    model = EPCGApproval


class PartIInline(admin.StackedInline):
    model = EPCGPartI
    extra = 0
    can_delete = False
    exclude = ("created_by", "updated_by", "deleted_by", "deleted_at")


@admin.register(EPCGRequest)
class EPCGRequestAdmin(admin.ModelAdmin):
    list_display = ("request_no", "company", "stage", "indent_no",
                    "hod_assignee_email",
                    "purchase_assignee_email", "import_assignee_email",
                    "gst_assignee_email", "rectification_round", "created_at")
    list_filter = ("stage", "company", "indent_source", "is_deleted")
    search_fields = ("request_no", "indent_no", "purchase_orders__po_no",
                     "purchase_orders__pi_no",
                     "purchase_orders__supplier_name_address", "created_by")
    date_hierarchy = "created_at"
    # Allocated by the workflow and referenced in every email already sent;
    # editing it here would orphan those links.
    readonly_fields = ("request_no", "part_b_version", "part_a_round",
                       "submitted_at", "hod_approved_at", "completed_at")
    inlines = [MachineryRequirementInline, PurchaseOrderInline,
               CapitalGoodInline, DocumentInline, ApprovalInline, PartIInline]


@admin.register(EPCGPort)
class EPCGPortAdmin(admin.ModelAdmin):
    list_display = ("port_code", "port_name", "category", "state",
                    "is_active", "is_deleted")
    search_fields = ("port_code", "port_name", "category", "state")
    list_filter = ("category", "is_active", "is_deleted")


@admin.register(EPCGHsnRate)
class EPCGHsnRateAdmin(admin.ModelAdmin):
    list_display = ("hsn_code", "country", "bcd_percent", "sws_percent",
                    "igst_percent", "eidc_percent", "is_deleted")
    search_fields = ("hsn_code", "country")
    list_filter = ("is_deleted",)


class PartIPurchaseOrderInline(admin.TabularInline):
    model = EPCGPartIPurchaseOrder
    extra = 0
    exclude = ("created_by", "updated_by", "deleted_by", "deleted_at")


class PartIItemInline(admin.TabularInline):
    model = EPCGPartIItem
    extra = 0
    exclude = ("created_by", "updated_by", "deleted_by", "deleted_at")


@admin.register(EPCGPartI)
class EPCGPartIAdmin(admin.ModelAdmin):
    list_display = ("request", "dgft_lic_sr_no", "indent_no",
                    "application_file_no", "epcg_license_no", "license_status",
                    "merge_group", "duty_saved_inr", "submitted_at")
    search_fields = ("request__request_no", "indent_no",
                     "purchase_orders__po_no", "epcg_license_no", "application_file_no",
                     "dgft_lic_sr_no", "merge_group__group_no")
    list_filter = ("license_status",)
    inlines = [PartIPurchaseOrderInline, PartIItemInline]


class PartIIItemInline(admin.TabularInline):
    model = EPCGPartIIItem
    extra = 0
    exclude = ("created_by", "updated_by", "deleted_by", "deleted_at")
    raw_id_fields = ("part_i_item",)


@admin.register(EPCGPartII)
class EPCGPartIIAdmin(admin.ModelAdmin):
    list_display = ("request", "import_status", "ic_file_no",
                    "ic_approval_date", "saved_at")
    search_fields = ("request__request_no", "ic_file_no",
                     "items__boe_no", "items__invoice_no")
    list_filter = ("import_status",)
    inlines = [PartIIItemInline]


class PartIIIItemInline(admin.TabularInline):
    model = EPCGPartIIIItem
    extra = 0
    exclude = ("created_by", "updated_by", "deleted_by", "deleted_at")
    raw_id_fields = ("part_i_item",)


class PartIIIExportInline(admin.TabularInline):
    model = EPCGPartIIIExport
    extra = 0
    exclude = ("created_by", "updated_by", "deleted_by", "deleted_at")


@admin.register(EPCGPartIII)
class EPCGPartIIIAdmin(admin.ModelAdmin):
    list_display = ("request", "eo_status", "license_status", "file_no",
                    "saved_at")
    search_fields = ("request__request_no", "file_no", "exports__sb_no",
                     "exports__invoice_no", "exports__brc_no")
    list_filter = ("eo_status", "license_status")
    inlines = [PartIIIItemInline, PartIIIExportInline]


@admin.register(EPCGMergeGroup)
class EPCGMergeGroupAdmin(admin.ModelAdmin):
    list_display = ("group_no", "company", "created_by", "created_at",
                    "is_deleted")
    search_fields = ("group_no",)
    list_filter = ("company", "is_deleted")


@admin.register(EPCGLicenseRegister)
class EPCGLicenseRegisterAdmin(admin.ModelAdmin):
    list_display = ("license_no", "license_date", "license_status",
                    "dgft_lic_sr_no", "po_no", "company", "country",
                    "duty_saved_inr", "export_obligation_inr", "registered_at")
    search_fields = ("license_no", "po_no", "dgft_lic_sr_no",
                     "supplier_name_address", "country")
    list_filter = ("license_status", "company", "country")
    date_hierarchy = "registered_at"


@admin.register(EPCGAuditEvent)
class EPCGAuditEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "request", "action", "actor_email",
                    "actor_role", "rectification_round", "summary")
    list_filter = ("action", "actor_role")
    search_fields = ("request__request_no", "actor_email", "summary")
    date_hierarchy = "created_at"

    # Read-only throughout. An audit trail an administrator can edit is not
    # evidence of anything.
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(EPCGPartBVersion)
class EPCGPartBVersionAdmin(admin.ModelAdmin):
    list_display = ("request", "version", "rectification_round",
                    "submitted_by", "created_at")
    search_fields = ("request__request_no",)
    # Frozen snapshots of what was submitted. Editing one would rewrite history.
    readonly_fields = ("request", "version", "rectification_round",
                       "submitted_by", "payload")

    def has_add_permission(self, request):
        return False
