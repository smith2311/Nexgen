from decimal import Decimal

from django.conf import settings
from django.db import models


class ReconciliationRun(models.Model):
    """One reconciliation of a Sales Register, a General Ledger and a Trial Balance.

    The uploaded files themselves are not kept: the run stores what was compared
    (names, row counts, options), the headline figures (``summary``) and one
    :class:`RunLine` per document and per account, which is everything the
    results page and the Excel export need.
    """

    title = models.CharField(max_length=150, blank=True)
    company = models.CharField(max_length=150, blank=True)
    currency = models.CharField(max_length=3, default="INR")
    period_from = models.DateField(null=True, blank=True)
    period_to = models.DateField(null=True, blank=True)
    tolerance = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("1.00"))
    account_prefix = models.CharField(max_length=20, blank=True)
    register_filename = models.CharField(max_length=255)
    gl_filename = models.CharField(max_length=255)
    tb_filename = models.CharField(max_length=255)
    summary = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return self.display_title

    @property
    def display_title(self):
        if self.title:
            return self.title
        if self.period_from and self.period_to:
            return f"Revenue reconciliation {self.period_from:%d %b %Y} – {self.period_to:%d %b %Y}"
        return f"Revenue reconciliation #{self.pk}" if self.pk else "Revenue reconciliation"

    @property
    def period_label(self):
        if self.period_from and self.period_to:
            return f"{self.period_from:%d %b %Y} – {self.period_to:%d %b %Y}"
        if self.period_from:
            return f"From {self.period_from:%d %b %Y}"
        if self.period_to:
            return f"Up to {self.period_to:%d %b %Y}"
        return "All dates in the files"


class RunLine(models.Model):
    """One compared item: a document (Register vs GL) or an account (GL vs Trial Balance)."""

    class Section(models.TextChoices):
        DOCUMENT = "DOC", "Document"
        ACCOUNT = "ACC", "Account"

    class Status(models.TextChoices):
        MATCHED = "MATCHED", "Matched"
        DIFFERENCE = "DIFFERENCE", "Amount differs"
        ONLY_LEFT = "ONLY_LEFT", "Only on the left"
        ONLY_RIGHT = "ONLY_RIGHT", "Only on the right"

    run = models.ForeignKey(ReconciliationRun, on_delete=models.CASCADE, related_name="lines")
    section = models.CharField(max_length=3, choices=Section.choices)
    key = models.CharField(max_length=120)
    name = models.CharField(max_length=255, blank=True)
    left_amount = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"))
    right_amount = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"))
    difference = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"))
    status = models.CharField(max_length=12, choices=Status.choices)
    detail = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["pk"]
        indexes = [models.Index(fields=["run", "section", "status"], name="revrec_line_run_sec_st")]

    def __str__(self):
        return f"{self.get_section_display()} {self.key}"

    @property
    def status_label(self):
        """The status in the words of this line's own comparison."""
        if self.status == self.Status.ONLY_LEFT:
            return "Only in Register" if self.section == self.Section.DOCUMENT else "Only in GL"
        if self.status == self.Status.ONLY_RIGHT:
            return "Only in GL" if self.section == self.Section.DOCUMENT else "Only in Trial Balance"
        return self.get_status_display()
