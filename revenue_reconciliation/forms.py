from decimal import Decimal

from django import forms
from django.core.validators import RegexValidator

from . import parsing

_TEXT = {"class": "revenue-input"}


class RunForm(forms.Form):
    """The three reports to compare, and the options that scope the comparison."""

    title = forms.CharField(
        max_length=150, required=False,
        widget=forms.TextInput(attrs={**_TEXT, "placeholder": "e.g. October 2026 domestic sales"}),
    )
    company = forms.CharField(
        max_length=150, required=False,
        widget=forms.TextInput(attrs={**_TEXT, "placeholder": "Company or entity"}),
    )
    currency = forms.CharField(
        max_length=3, required=False, initial="INR",
        validators=[RegexValidator(r"^[A-Za-z]{3}$", "Use a three-letter currency code, e.g. INR.")],
        widget=forms.TextInput(attrs={**_TEXT, "maxlength": 3}),
        help_text="Only a label: all three reports must already be in the same currency.",
    )
    period_from = forms.DateField(required=False, widget=forms.DateInput(attrs={**_TEXT, "type": "date"}))
    period_to = forms.DateField(required=False, widget=forms.DateInput(attrs={**_TEXT, "type": "date"}))
    tolerance = forms.DecimalField(
        required=False, min_value=Decimal("0"), max_value=Decimal("100000"),
        decimal_places=2, initial=Decimal("1.00"),
        widget=forms.NumberInput(attrs={**_TEXT, "step": "0.01", "min": "0"}),
        help_text="Differences up to this amount count as matching.",
    )
    account_prefix = forms.CharField(
        max_length=20, required=False,
        validators=[RegexValidator(r"^[A-Za-z0-9._-]*$", "Use letters, numbers, dots or dashes only.")],
        widget=forms.TextInput(attrs={**_TEXT, "placeholder": "e.g. 4"}),
        help_text="Leave empty to use every account in the General Ledger file.",
    )
    register_file = forms.FileField(label="Sales Register")
    gl_file = forms.FileField(label="General Ledger")
    tb_file = forms.FileField(label="Trial Balance")

    def _check_file(self, name, label):
        uploaded = self.cleaned_data[name]
        try:
            parsing.check_upload(uploaded, label)
        except parsing.SourceError as exc:
            raise forms.ValidationError(str(exc)) from None
        return uploaded

    def clean_register_file(self):
        return self._check_file("register_file", parsing.REGISTER.label)

    def clean_gl_file(self):
        return self._check_file("gl_file", parsing.GENERAL_LEDGER.label)

    def clean_tb_file(self):
        return self._check_file("tb_file", parsing.TRIAL_BALANCE.label)

    def clean(self):
        data = super().clean()
        start, end = data.get("period_from"), data.get("period_to")
        if start and end and end < start:
            self.add_error("period_to", "The end of the period cannot be before its start.")
        data["currency"] = (data.get("currency") or "INR").upper()
        if data.get("tolerance") is None:
            data["tolerance"] = Decimal("1.00")
        data["account_prefix"] = (data.get("account_prefix") or "").strip()
        return data
