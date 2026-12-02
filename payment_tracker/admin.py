from django.contrib import admin

from .models import CountryCurrency, PaymentRecord, PaymentUpload


@admin.register(CountryCurrency)
class CountryCurrencyAdmin(admin.ModelAdmin):
    list_display = ("country_name", "country_code", "currency_name", "currency_code", "currency_symbol", "is_active")
    list_filter = ("is_active",)
    search_fields = ("country_name", "country_code", "currency_name", "currency_code")
    ordering = ("country_name",)


@admin.register(PaymentUpload)
class PaymentUploadAdmin(admin.ModelAdmin):
    list_display = ("original_name", "status", "total_rows", "detected_columns", "uploaded_by", "created_at")
    list_filter = ("status", "created_at")
    search_fields = ("original_name", "uploaded_by")
    readonly_fields = ("headers", "message", "created_at")


@admin.register(PaymentRecord)
class PaymentRecordAdmin(admin.ModelAdmin):
    list_display = ("upload", "row_number", "country", "bill_month", "payment_status", "amount")
    list_filter = ("payment_status", "bill_month")
    search_fields = ("country",)
