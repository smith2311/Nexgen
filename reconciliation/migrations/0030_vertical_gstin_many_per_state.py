"""A vertical may hold more than one GSTIN in the same state.

A company can be registered twice in one state — a second registration, or an
SEZ unit with its own GSTIN. The (vertical, state) constraint refused the
second number, so it could not be entered, and every document filed under it
was reported as a GSTIN mismatch. A GSTIN still belongs to one vertical only
(``recon_vertical_gstin_unique`` is kept).

Reversing re-adds the constraint, which fails while any vertical holds two
GSTINs in one state; remove the extra rows first.
"""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [("reconciliation", "0029_reconimportjob_cancel_requested")]

    operations = [
        migrations.RemoveConstraint(
            model_name="reconverticalgstin",
            name="recon_vertical_state_unique",
        ),
    ]
