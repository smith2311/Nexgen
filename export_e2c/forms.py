"""export_e2c/forms.py — the Settings page (E2E-Admin only)."""
from django import forms
from django.contrib.auth.models import Group
from django.forms import modelformset_factory

from .access import GROUP_PREFIX
from .models import E2EConfig, E2EStatusRule, OwnerTeam


class StatusRuleForm(forms.ModelForm):
    class Meta:
        model = E2EStatusRule
        fields = ["status", "reason", "owner", "baseline_status_aliases", "baseline_owner_aliases"]
        widgets = {
            "baseline_status_aliases": forms.Textarea(attrs={"rows": 2}),
            "baseline_owner_aliases": forms.Textarea(attrs={"rows": 2}),
        }

    def clean(self):
        data = super().clean()
        for f in ("status", "reason", "owner"):
            if not (data.get(f) or "").strip():
                self.add_error(f, "Required.")
            else:
                data[f] = data[f].strip()
        return data


StatusRuleFormSet = modelformset_factory(E2EStatusRule, form=StatusRuleForm, extra=0, can_delete=False)


class OwnerTeamForm(forms.ModelForm):
    groups = forms.ModelMultipleChoiceField(
        queryset=Group.objects.order_by("name"), required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Members of these groups see this owner's lines under “My pending items”.")

    class Meta:
        model = OwnerTeam
        fields = ["name", "groups"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Only the module's own groups ("E2E-…"), plus any group the team is
        # already linked to, so an existing link is never dropped unseen.
        choices = Group.objects.filter(name__istartswith=GROUP_PREFIX)
        if self.instance.pk:
            choices = choices | Group.objects.filter(pk__in=self.instance.groups.values("pk"))
        self.fields["groups"].queryset = choices.distinct().order_by("name")

    def clean_name(self):
        return (self.cleaned_data.get("name") or "").strip()


OwnerTeamFormSet = modelformset_factory(OwnerTeam, form=OwnerTeamForm, extra=1, can_delete=True)


class ConfigForm(forms.ModelForm):
    class Meta:
        model = E2EConfig
        fields = ["age_warn_days", "age_alert_days", "pfi_billing_types", "invoice_billing_types"]
        labels = {"age_warn_days": "Amber after (days open)", "age_alert_days": "Red after (days open)",
                  "pfi_billing_types": "PFI billing types", "invoice_billing_types": "Invoice billing types"}
        help_texts = {"pfi_billing_types": "SAP billing types read as a PFI, comma-separated. Query 18: F5.",
                      "invoice_billing_types": "Read as an invoice. Query 18: ZBUT. Add YSME to include "
                                               "FOC-sample invoices."}

    def clean(self):
        data = super().clean()
        warn, alert = data.get("age_warn_days"), data.get("age_alert_days")
        if warn is not None and alert is not None and warn >= alert:
            self.add_error("age_alert_days", "Must be more days than the amber threshold.")
        pfi = E2EConfig.split_types(data.get("pfi_billing_types"))
        invoice = E2EConfig.split_types(data.get("invoice_billing_types"))
        for f, types in (("pfi_billing_types", pfi), ("invoice_billing_types", invoice)):
            if not types:
                self.add_error(f, "List at least one billing type.")
            else:
                data[f] = ", ".join(sorted(types))
        if pfi & invoice:
            self.add_error("invoice_billing_types", f"{', '.join(sorted(pfi & invoice))} cannot be both a PFI "
                                                    "and an invoice.")
        return data
