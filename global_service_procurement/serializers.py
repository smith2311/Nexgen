"""
Global Service Procurement — serializers
─────────────────────────────────────────────────────────────────────────────
Audit columns are exposed read-only everywhere: created_by / updated_by are
stamped by CurrentUserMiddleware, so a client that sends them is ignored
rather than trusted. Decimals serialise as strings (DRF's default), which is
what keeps a ₹1,23,45,678.9012 order value intact on its way to the browser.
"""
from django.urls import reverse
from rest_framework import serializers

from .columns import (
    DOMESTIC_COLUMNS,
    DOMESTIC_COMPUTED_FIELDS,
    SUBSIDIARIES_COLUMNS,
    SUBSIDIARIES_COMPUTED_FIELDS,
    field_names,
)
from .lease_columns import MIZZO_COLUMNS, ORIX_COLUMNS
from .models import (
    GspCategoryMaster,
    GspCurrencyMaster,
    GspDomesticPurchase,
    GspMizzoLease,
    GspOrixLease,
    GspSubsidiariesAttachment,
    GspSubsidiariesPurchase,
    GspUserMaster,
    GspUserRole,
    GspVendorMaster,
)

AUDIT_FIELDS = ("created_at", "updated_at", "created_by", "updated_by")


class GspUserMasterSerializer(serializers.ModelSerializer):
    """
    The three uploaded columns plus the role flag.

    ``collective_number`` carries the model's unique constraint, so a second
    row with the same number is rejected here rather than at the database —
    the upload turns that rejection into an "update the existing row" instead.
    """

    class Meta:
        model = GspUserMaster
        fields = ("id", "name", "collective_number", "email_id", "role") + AUDIT_FIELDS
        read_only_fields = AUDIT_FIELDS

    def validate_collective_number(self, value):
        # Blank is stored as NULL, so any number of Admins may go without one
        # under the unique constraint. Whether blank is allowed at all depends
        # on the role — see validate().
        return (value or "").strip() or None

    def validate(self, attrs):
        attrs = super().validate(attrs)
        # On a PATCH (the role dropdown in the table) a field not sent keeps
        # the value the row already has.
        current = self.instance
        role = attrs.get("role", current.role if current else GspUserRole.USER)
        if "collective_number" in attrs:
            number = attrs["collective_number"]
        else:
            number = current.collective_number if current else None
        if role != GspUserRole.ADMIN and not number:
            raise serializers.ValidationError({
                "collective_number": "A Buyer needs a Collective Number — it "
                                     "decides which Domestic Purchase rows they see.",
            })
        return attrs

    def validate_email_id(self, value):
        value = (value or "").strip()
        if "@" not in value:
            raise serializers.ValidationError("Enter a valid e-mail address.")
        return value.lower()


class GspDomesticPurchaseSerializer(serializers.ModelSerializer):
    class Meta:
        model = GspDomesticPurchase
        fields = ("id",) + tuple(field_names(DOMESTIC_COLUMNS)) + AUDIT_FIELDS
        # Worked out on save, like the Subsidiaries ones — never taken from a
        # client.
        read_only_fields = tuple(DOMESTIC_COMPUTED_FIELDS) + AUDIT_FIELDS


class GspSubsidiariesAttachmentSerializer(serializers.ModelSerializer):
    """What the Add/Edit modal needs to list, preview and remove one file."""

    name = serializers.CharField(source="original_name", read_only=True)
    size = serializers.CharField(source="size_label", read_only=True)
    icon = serializers.CharField(source="icon_class", read_only=True)
    is_image = serializers.BooleanField(read_only=True)
    previewable = serializers.SerializerMethodField()
    download_url = serializers.SerializerMethodField()
    preview_url = serializers.SerializerMethodField()

    class Meta:
        model = GspSubsidiariesAttachment
        fields = ("id", "name", "size", "icon", "is_image", "previewable",
                  "download_url", "preview_url", "created_at", "created_by")

    def get_previewable(self, obj):
        return obj.preview_type is not None

    def get_download_url(self, obj):
        return reverse("gsp:subsidiaries_attachment", args=[obj.pk])

    def get_preview_url(self, obj):
        return reverse("gsp:subsidiaries_attachment_preview", args=[obj.pk])


class GspSubsidiariesPurchaseSerializer(serializers.ModelSerializer):
    # Read-only: files arrive through their own multipart endpoint, never in
    # the JSON row the Add/Edit modal posts.
    attachments = GspSubsidiariesAttachmentSerializer(many=True, read_only=True)

    class Meta:
        model = GspSubsidiariesPurchase
        fields = (("id",) + tuple(field_names(SUBSIDIARIES_COLUMNS))
                  + ("attachments",) + AUDIT_FIELDS)
        # The INR and saving columns are worked out on save — see
        # services/subsidiaries_pricing.py — never taken from a client.
        read_only_fields = tuple(SUBSIDIARIES_COMPUTED_FIELDS) + AUDIT_FIELDS

    def validate_currency(self, value):
        problem = subsidiaries_currency_problem(value)
        if problem:
            raise serializers.ValidationError(problem)
        return (value or "").strip().upper()


def subsidiaries_currency_problem(value):
    """Why ``value`` cannot be a Subsidiaries row's Currency, or None.

    Shared by the Add card (above) and the Edit card (views_api), so both
    refuse a code the Currency Master does not hold in the same words. Blank
    is allowed, as every column on this sheet may be blank."""
    from .services import currency_master

    code = (value or "").strip().upper()
    if code and code not in currency_master.codes():
        return ('"{}" is not in the Currency Master — add it there first.'
                .format(code))
    return None


class GspCurrencyMasterSerializer(serializers.ModelSerializer):
    """
    Country, Currency and Code. The Code must be a real three-letter currency
    code (one the rates service can convert) and may appear once among the
    active rows.
    """

    class Meta:
        model = GspCurrencyMaster
        fields = ("id", "country", "currency", "code") + AUDIT_FIELDS
        read_only_fields = AUDIT_FIELDS

    def validate_country(self, value):
        value = " ".join((value or "").split())
        if not value:
            raise serializers.ValidationError("Country is required.")
        return value

    def validate_currency(self, value):
        value = " ".join((value or "").split())
        if not value:
            raise serializers.ValidationError("Currency is required.")
        return value

    def validate_code(self, value):
        from .services import currency_master

        problem = currency_master.code_problem(value)
        if problem:
            raise serializers.ValidationError(problem)
        code = value.strip().upper()
        clash = GspCurrencyMaster.objects.filter(code__iexact=code)
        if self.instance is not None:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError(
                "{} is already in the Currency Master.".format(code))
        return code


class GspOrixLeaseSerializer(serializers.ModelSerializer):
    class Meta:
        model = GspOrixLease
        fields = ("id",) + tuple(field_names(ORIX_COLUMNS)) + AUDIT_FIELDS
        read_only_fields = AUDIT_FIELDS


class GspMizzoLeaseSerializer(serializers.ModelSerializer):
    class Meta:
        model = GspMizzoLease
        fields = ("id",) + tuple(field_names(MIZZO_COLUMNS)) + AUDIT_FIELDS
        read_only_fields = AUDIT_FIELDS


class _ModuleMasterSerializer(serializers.ModelSerializer):
    """
    Shared by the Category and Vendor masters: ``module`` is set by the view
    from the URL, and a name may appear once per module (case-insensitively,
    among rows that are not deleted).
    """

    def validate_name(self, value):
        value = " ".join((value or "").split())
        if not value:
            raise serializers.ValidationError("Name is required.")
        module = self.context.get("module") or getattr(self.instance, "module", None)
        clash = self.Meta.model.objects.filter(module=module, name__iexact=value)
        if self.instance is not None:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError(
                "“{}” is already in this master.".format(value))
        return value


class GspCategoryMasterSerializer(_ModuleMasterSerializer):
    class Meta:
        model = GspCategoryMaster
        fields = ("id", "module", "name", "description") + AUDIT_FIELDS
        read_only_fields = ("module",) + AUDIT_FIELDS


class GspVendorMasterSerializer(_ModuleMasterSerializer):
    class Meta:
        model = GspVendorMaster
        fields = ("id", "module", "name", "vendor_code", "gstin",
                  "contact_person", "email", "phone", "city", "country",
                  "address") + AUDIT_FIELDS
        read_only_fields = ("module",) + AUDIT_FIELDS

    def validate_email(self, value):
        value = (value or "").strip()
        if value and "@" not in value:
            raise serializers.ValidationError("Enter a valid e-mail address.")
        return value.lower()
