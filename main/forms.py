"""Forms behind the profile page (main/views.py: profile_*)."""

import uuid

from django import forms
from django.core.validators import FileExtensionValidator, RegexValidator

from .models import UserProfile

AVATAR_MAX_BYTES = 5 * 1024 * 1024
AVATAR_EXTENSIONS = ("jpg", "jpeg", "png", "webp")

phone_validator = RegexValidator(r"^[0-9+()\-.\s]*$", "Use digits, spaces and + - ( ) only.")


class ProfileDetailsForm(forms.ModelForm):
    """The editable details. The name is only editable for accounts that don't sign in through Zoho:
    Zoho rewrites first and last name on every SSO sign-in, so an edit here would quietly revert.
    The email is never editable here: it is the account's identity, and several modules decide
    access from its domain."""

    first_name = forms.CharField(max_length=150, required=False)
    last_name = forms.CharField(max_length=150, required=False)

    class Meta:
        model = UserProfile
        fields = ["phone", "designation", "department", "location", "bio"]
        widgets = {
            "bio": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, user, names_editable, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        if names_editable:
            self.fields["first_name"].initial = user.first_name
            self.fields["last_name"].initial = user.last_name
        else:
            del self.fields["first_name"]
            del self.fields["last_name"]
        self.fields["phone"].validators.append(phone_validator)
        attrs = {
            "first_name": {"autocomplete": "given-name"},
            "last_name": {"autocomplete": "family-name"},
            "phone": {"autocomplete": "tel", "inputmode": "tel", "placeholder": "+91 98765 43210"},
            "designation": {"autocomplete": "organization-title", "placeholder": "e.g. Sales Manager"},
            "department": {"placeholder": "e.g. Supply Chain"},
            "location": {"autocomplete": "address-level2", "placeholder": "e.g. Vapi, India"},
            "bio": {"placeholder": "A line or two about your work", "maxlength": 500},
        }
        for name, field in self.fields.items():
            field.widget.attrs.update({"class": "pf-input", **attrs.get(name, {})})

    def save(self, commit=True):
        profile = super().save(commit=commit)
        if "first_name" in self.fields:
            self.user.first_name = self.cleaned_data["first_name"]
            self.user.last_name = self.cleaned_data["last_name"]
            if commit:
                self.user.save(update_fields=["first_name", "last_name"])
        return profile


class PreferencesForm(forms.ModelForm):
    """Time zone and the notification switches that something actually reads: email
    (product_scanning.notification_service), in-app (the bell in base.html) and scan & shipment
    updates (in-app, product_scanning). notif_orders and notif_inventory are read by nothing,
    so they aren't offered."""

    class Meta:
        model = UserProfile
        fields = ["timezone", "notif_email", "notif_browser", "notif_shipment"]
        widgets = {"timezone": forms.Select(attrs={"class": "pf-input", "id": "pfTimezone"})}


class AvatarForm(forms.Form):
    avatar = forms.ImageField(validators=[FileExtensionValidator(AVATAR_EXTENSIONS)])

    def clean_avatar(self):
        avatar = self.cleaned_data["avatar"]
        if avatar.size > AVATAR_MAX_BYTES:
            raise forms.ValidationError("That photo is over 5 MB. Choose a smaller one.")
        # Pillow has read it as an image by now; store it under a name of our own, not the uploader's.
        ext = avatar.name.rsplit(".", 1)[-1].lower()
        avatar.name = f"{uuid.uuid4().hex}.{'jpg' if ext == 'jpeg' else ext}"
        return avatar
