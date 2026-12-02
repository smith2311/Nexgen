from django.contrib import admin

from .models import SubLogisticEntry


@admin.register(SubLogisticEntry)
class SubLogisticEntryAdmin(admin.ModelAdmin):
    list_display = ("subsidiary_name", "country", "total_sales",
                    "import_cha_cost", "ob_logistics_cost", "wh_cost",
                    "wh_type", "inventory_value", "period_date", "is_deleted")
    list_filter = ("wh_type", "period_date", "is_deleted")
    search_fields = ("subsidiary_name", "country")
    date_hierarchy = "period_date"
    ordering = ("-period_date", "country")
