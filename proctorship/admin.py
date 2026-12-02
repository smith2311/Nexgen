from django.contrib import admin

from .models import (Availability, Congress, FollowUp, Holiday, HolidayLoad, Hospital, LinkEmail, ListItem,
                     MerilContact, Offer, Proctor, ProctorCountry, ProctorshipRequest, RequestFile, RequestSettings)


@admin.register(Proctor)
class ProctorAdmin(admin.ModelAdmin):
    list_display = ("name", "email", "phone", "country", "hospital", "is_active", "last_opened_at",
                    "availability_updated_at")
    list_filter = ("is_active", "country")
    search_fields = ("name", "email", "hospital", "city", "mats_number")
    readonly_fields = ("token", "token_created_at", "last_opened_at", "availability_updated_at", "created_at",
                       "updated_at", "created_by")


@admin.register(Availability)
class AvailabilityAdmin(admin.ModelAdmin):
    list_display = ("proctor", "date", "status", "changed_by", "updated_at")
    list_filter = ("status",)
    search_fields = ("proctor__name", "proctor__email")
    date_hierarchy = "date"
    raw_id_fields = ("proctor",)


@admin.register(Holiday)
class HolidayAdmin(admin.ModelAdmin):
    list_display = ("date", "country", "name", "source", "is_active")
    list_filter = ("source", "is_active", "country")
    search_fields = ("name",)
    date_hierarchy = "date"


@admin.register(HolidayLoad)
class HolidayLoadAdmin(admin.ModelAdmin):
    list_display = ("country", "year", "loaded_at")
    list_filter = ("year",)


@admin.register(Congress)
class CongressAdmin(admin.ModelAdmin):
    list_display = ("name", "start_date", "end_date", "city", "country")
    search_fields = ("name", "city")


@admin.register(LinkEmail)
class LinkEmailAdmin(admin.ModelAdmin):
    list_display = ("proctor", "intended_to", "sent_to", "regenerated", "ok", "sent_by", "sent_at")
    list_filter = ("ok", "regenerated")
    search_fields = ("proctor__name", "intended_to")

    def has_add_permission(self, request):
        return False


class OfferInline(admin.TabularInline):
    model = Offer
    extra = 0
    fields = ("priority", "proctor", "status", "sent_at", "expires_at", "responded_at", "decided_at", "email_error")
    readonly_fields = ("sent_at", "expires_at", "responded_at", "decided_at", "email_error")
    raw_id_fields = ("proctor",)


@admin.register(ProctorshipRequest)
class ProctorshipRequestAdmin(admin.ModelAdmin):
    list_display = ("reference", "hospital", "city", "country", "first_date", "last_date", "status", "created_by",
                    "created_at")
    list_filter = ("status",)
    search_fields = ("hospital", "city", "physician", "poc")
    date_hierarchy = "first_date"
    readonly_fields = ("created_at", "updated_at", "closed_at", "closed_by", "created_by")
    inlines = [OfferInline]


@admin.register(Offer)
class OfferAdmin(admin.ModelAdmin):
    list_display = ("request", "priority", "proctor", "status", "sent_at", "expires_at", "responded_at")
    list_filter = ("status",)
    search_fields = ("proctor__name", "request__hospital")
    raw_id_fields = ("request", "proctor")
    readonly_fields = ("token",)


# The masters — kept on the dashboard's Masters tab; here as well for the odd fix.
@admin.register(ListItem)
class ListItemAdmin(admin.ModelAdmin):
    list_display = ("name", "kind", "parent", "skill", "behaviour", "code", "active", "order", "source")
    list_filter = ("kind", "active", "source")
    search_fields = ("name", "aliases", "code")


@admin.register(ProctorCountry)
class ProctorCountryAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "timezone", "active")
    search_fields = ("name", "code", "aliases")


@admin.register(MerilContact)
class MerilContactAdmin(admin.ModelAdmin):
    list_display = ("name", "email", "is_poc", "is_cs", "active", "source")
    list_filter = ("is_poc", "is_cs", "active")
    search_fields = ("name", "email")


@admin.register(Hospital)
class HospitalAdmin(admin.ModelAdmin):
    list_display = ("name", "city", "country", "active", "source")
    search_fields = ("name", "city", "country")


@admin.register(RequestFile)
class RequestFileAdmin(admin.ModelAdmin):
    list_display = ("request", "kind", "name", "size", "uploaded_by", "uploaded_at")
    list_filter = ("kind",)
    readonly_fields = ("file", "size", "uploaded_by", "uploaded_at")


@admin.register(FollowUp)
class FollowUpAdmin(admin.ModelAdmin):
    list_display = ("request", "kind", "name", "email", "sent_at", "answered_at")
    list_filter = ("kind",)
    readonly_fields = ("token",)


@admin.register(RequestSettings)
class RequestSettingsAdmin(admin.ModelAdmin):
    list_display = ("__str__", "reply_hours", "test_mode", "test_recipients", "updated_at")
