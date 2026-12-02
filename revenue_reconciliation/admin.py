from django.contrib import admin

from .models import ReconciliationRun, RunLine


@admin.register(ReconciliationRun)
class ReconciliationRunAdmin(admin.ModelAdmin):
    list_display = ("display_title", "company", "period_from", "period_to", "created_by", "created_at")
    list_filter = ("created_at",)
    search_fields = ("title", "company", "created_by__username", "created_by__email")
    readonly_fields = ("summary", "created_at")


@admin.register(RunLine)
class RunLineAdmin(admin.ModelAdmin):
    list_display = ("run", "section", "key", "name", "difference", "status")
    list_filter = ("section", "status")
    search_fields = ("key", "name")
    raw_id_fields = ("run",)
