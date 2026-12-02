"""Entry forms for the Payment Tracker's masters.

Both forms normalise what people actually type before validating it. The model
validators are strict — a currency code is three capitals — but a person typing
"usd" has not made a mistake worth an error message, so the case is fixed here
rather than refused. Django runs field validators before ``Model.clean()``, so
this has to happen in the form, which is the first thing to see the input.
"""
from django import forms

from vendorlink.utils import continent_choices, continent_of

from .models import CountryCurrency, PaymentRecord, Vendor


def known_countries():
    """Every country worth offering: the master's own, plus any already billed.

    The master is the place to add one, but a fresh install has an empty master
    and a workbook full of real countries. Offering both means the vendor form
    works on day one and still points at the master as it fills up.
    """
    master = CountryCurrency.objects.filter(is_active=True).values_list("country_name", flat=True)
    billed = PaymentRecord.objects.exclude(country="").values_list("country", flat=True).distinct()
    # Case-insensitive, master first: a master row spelled "india" and bills
    # spelling it "India" are one country, and the master's spelling is the one
    # an administrator chose, so that is the one offered.
    chosen = {}
    for name in [*master, *billed]:
        if not name or not name.strip():
            continue
        tidy = " ".join(name.split())
        chosen.setdefault(tidy.casefold(), tidy)
    return sorted(chosen.values(), key=str.casefold)


class CountryCurrencyForm(forms.ModelForm):
    class Meta:
        model = CountryCurrency
        fields = ("country_name", "country_code", "continent", "currency_code",
                  "currency_name", "currency_symbol", "is_active")
        labels = {
            "country_name": "Country name",
            "country_code": "Country code",
            "continent": "Continent",
            "currency_code": "Currency code",
            "currency_name": "Currency name",
            "currency_symbol": "Currency symbol",
            "is_active": "Active",
        }
        help_texts = {
            "country_code": "Two letters, e.g. IN. Optional.",
            "continent": "Filled in from the country name when left blank.",
            "currency_code": "Three letters, e.g. INR.",
            "currency_name": "Optional.",
            "currency_symbol": "Optional.",
        }
        widgets = {
            "country_name": forms.TextInput(attrs={"placeholder": "India", "autofocus": True}),
            "country_code": forms.TextInput(attrs={"placeholder": "IN", "maxlength": 2}),
            "currency_code": forms.TextInput(attrs={"placeholder": "INR", "maxlength": 3}),
            "currency_name": forms.TextInput(attrs={"placeholder": "Indian Rupee"}),
            "currency_symbol": forms.TextInput(attrs={"placeholder": "₹", "maxlength": 10}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["continent"] = forms.ChoiceField(
            choices=continent_choices("Detect from the country name"),
            required=False,
            label="Continent",
            help_text=self.fields["continent"].help_text,
            initial=self.instance.continent,
        )

    def clean_country_code(self):
        return (self.cleaned_data.get("country_code") or "").strip().upper()

    def clean(self):
        cleaned = super().clean()
        # Left blank means "work it out": the geonames master knows most
        # spellings, and the few it does not are exactly why the field can be
        # set by hand.
        if not cleaned.get("continent"):
            cleaned["continent"] = continent_of(cleaned.get("country_name") or "")
        return cleaned

    def clean_currency_code(self):
        return (self.cleaned_data.get("currency_code") or "").strip().upper()


class VendorForm(forms.ModelForm):
    class Meta:
        model = Vendor
        fields = ("supplier_name", "company_type",
                  "contact_name", "contact_email", "contact_mobile",
                  "address", "city", "state", "zip_code", "country", "is_active")
        labels = {
            "supplier_name": "Supplier name",
            "company_type": "Company type",
            "contact_name": "Name",
            "contact_email": "Email ID",
            "contact_mobile": "Mobile number",
            "address": "Full address",
            "zip_code": "ZIP code",
            "is_active": "Active",
        }
        widgets = {
            "supplier_name": forms.TextInput(attrs={"placeholder": "Name of vendor", "autofocus": True}),
            "contact_name": forms.TextInput(attrs={"placeholder": "Contact person"}),
            "contact_email": forms.EmailInput(attrs={"placeholder": "name@example.com"}),
            "contact_mobile": forms.TextInput(attrs={"placeholder": "+91 98765 43210"}),
            "address": forms.Textarea(attrs={"rows": 3, "placeholder": "Street, building, area"}),
            "city": forms.TextInput(attrs={"placeholder": "City"}),
            "state": forms.TextInput(attrs={"placeholder": "State"}),
            "zip_code": forms.TextInput(attrs={"placeholder": "ZIP / PIN"}),
            # A list, not a free-text box, so a vendor's country matches the
            # spelling the bills and the country master already use.
            "country": forms.Select(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        countries = known_countries()
        current = (self.instance.country or "").strip()
        if current and current not in countries:
            # An existing vendor keeps its country even if it later leaves the
            # master, so editing one cannot quietly change its address.
            countries = sorted([*countries, current], key=str.casefold)
        self.fields["country"].widget.choices = [("", "Select a country")] + [
            (name, name) for name in countries
        ]

    def clean_contact_mobile(self):
        return " ".join((self.cleaned_data.get("contact_mobile") or "").split())
