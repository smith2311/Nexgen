from django.contrib import admin

from .models import (
    RealEstateAttachment, RealEstateAuditLog, RealEstateMaster,
    RealEstatePayment,
)


@admin.register(RealEstateMaster)
class RealEstateMasterAdmin(admin.ModelAdmin):
    list_display = ('id', 'country', 'city', 'landlord_vendor', 'property_type',
                    'lease_end_date', 'monthly_rent', 'currency')
    list_filter = ('country', 'property_type', 'currency', 'payment_method')
    search_fields = ('country', 'city', 'subsidiary', 'landlord_vendor')
    date_hierarchy = 'lease_end_date'
    ordering = ('country', 'city')


@admin.register(RealEstatePayment)
class RealEstatePaymentAdmin(admin.ModelAdmin):
    list_display = ('id', 'invoice_no', 'vendor', 'invoice_date',
                    'payment_due_date', 'total_due', 'currency',
                    'payment_status', 'is_overdue')
    list_filter = ('payment_status', 'currency', 'country')
    search_fields = ('invoice_no', 'vendor__landlord_vendor', 'remarks')
    date_hierarchy = 'invoice_date'
    autocomplete_fields = ('vendor',)
    # Derived on save; editing them here would be overwritten anyway.
    readonly_fields = ('tax_amount', 'other_charges_amount', 'total_due')

    @admin.display(boolean=True, description='Overdue')
    def is_overdue(self, obj):
        return obj.is_overdue


@admin.register(RealEstateAttachment)
class RealEstateAttachmentAdmin(admin.ModelAdmin):
    list_display = ('id', 'kind', 'original_name', 'estate', 'payment',
                    'uploaded_at', 'uploaded_by')
    # The foreign keys are nullable, which the changelist's automatic
    # select_related skips — three extra queries per row without this.
    list_select_related = ('estate', 'payment', 'uploaded_by')
    list_filter = ('kind',)
    search_fields = ('original_name',)


@admin.register(RealEstateAuditLog)
class RealEstateAuditLogAdmin(admin.ModelAdmin):
    list_display = ('timestamp', 'entity', 'action', 'object_id',
                    'object_label', 'performed_by')
    list_select_related = ('performed_by',)
    list_filter = ('entity', 'action')
    search_fields = ('object_label', 'notes', 'filename')
    date_hierarchy = 'timestamp'
    # The log is a record of what happened. Editing it here would defeat it.
    readonly_fields = [f.name for f in RealEstateAuditLog._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
