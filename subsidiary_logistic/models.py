from django.db import models

from logistics_performance.models import AuditSoftDeleteModel

# Warehouse arrangement, as the legacy SubsidiaryLogCost report shows it.
WH_OWN = "Own"
WH_3PL = "3PL"
WH_TYPE_CHOICES = [(WH_OWN, "Own"), (WH_3PL, "3PL")]


class SubLogisticEntry(AuditSoftDeleteModel):
    """One subsidiary's logistics cost figures for a given period date.

    Mirrors the SubsidiaryLogCost table the legacy ASP.NET report reads, so the
    two produce the same numbers: subsidiary, country, the three cost buckets
    (import CHA, outbound logistics, warehouse) and sales.

    No percentage is stored. Log Cost % and Overall % are derived on read, the
    same way the legacy report computes them — a stored percentage would go
    stale the moment any underlying figure was corrected.
    """

    # Nullable because rows predating this column exist; the dashboard reports
    # the blanks as a data-quality gap rather than inventing a value.
    subsidiary_name = models.CharField(
        max_length=200, blank=True, null=True, verbose_name="Name of Subsidiary")
    country = models.CharField(max_length=120)

    total_sales = models.DecimalField(max_digits=12, decimal_places=2)

    import_cha_cost = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        verbose_name="Import CHA Cost")
    ob_logistics_cost = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        verbose_name="OB Logistics Cost")
    # Formerly `operational_cost`. Renamed rather than replaced so the existing
    # rows keep their values and feed straight into the Overall % formula.
    wh_cost = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        verbose_name="Warehouse Cost")
    wh_type = models.CharField(
        max_length=10, choices=WH_TYPE_CHOICES, blank=True, null=True,
        verbose_name="WH (Own / 3PL)")

    # Stock held by the subsidiary for this period. Not part of the legacy
    # SubsidiaryLogCost report, so it takes no part in Log Cost % or Overall %
    # — adding it to either would break parity with that report.
    inventory_value = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        verbose_name="Inventory")

    period_date = models.DateField()

    class Meta:
        db_table = "sub_logistic_entry"
        ordering = ["-period_date", "country"]
        verbose_name = "Sub Logistic Entry"
        verbose_name_plural = "Sub Logistic Entries"
        indexes = [
            models.Index(fields=["country"], name="sub_log_country_idx"),
            models.Index(fields=["period_date"], name="sub_log_period_idx"),
            models.Index(fields=["subsidiary_name"], name="sub_log_subsidiary_idx"),
            # The dashboard groups on this pair.
            models.Index(fields=["subsidiary_name", "country"],
                         name="sub_log_sub_ctry_idx"),
        ]

    def __str__(self):
        return "{} · {}".format(self.subsidiary_name or self.country,
                                self.period_date)

    # ── derived figures ──
    #
    # Both formulas are copied from SubsidiaryLogCost.aspx.cs exactly, so this
    # dashboard and the legacy report can be placed side by side and agree.

    @property
    def total_log_cost(self):
        """Import CHA + OB logistics + warehouse. Blanks count as zero."""
        return ((self.import_cha_cost or 0)
                + (self.ob_logistics_cost or 0)
                + (self.wh_cost or 0))

    @property
    def log_cost_pct(self):
        """Outbound only, over sales — the legacy report's "Log Cost % (G/I)".

        Deliberately excludes CHA and warehouse despite the name, because that
        is what the ASP.NET report has always reported and the two must
        reconcile.
        """
        if not self.total_sales:
            return None
        return float((self.ob_logistics_cost or 0) / self.total_sales * 100)

    @property
    def overall_pct(self):
        """(CHA + OB + WH) / Sales — the legacy "Overall % ((F+G+H)/I)"."""
        if not self.total_sales:
            return None
        return float(self.total_log_cost / self.total_sales * 100)
