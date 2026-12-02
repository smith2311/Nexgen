"""Seed the EPCG company master.

The legacy page filled its "Company" dropdown from Company_Master:

    select ShortAcronym, (CompanyName + ' - ' + Acronym) as CompanyName
    from Company_Master where IsDeleted = 'false'

These are the Meril entities already used elsewhere in NexGen (see
visa_management.management.commands.seed_visa_data). Rows are business-editable
from the Django admin afterwards.
"""
from django.db import migrations

# (short_acronym, company_name, acronym)
SEED = [
    ("MLSPL", "Meril Life Sciences Pvt. Ltd.", "MLSPL"),
    ("MLSIPL", "Meril Life Sciences India Pvt. Ltd.", "MLSIPL"),
    ("MMIPL", "Meril Medical Innovations Pvt. Ltd.", "MMIPL"),
    ("MHPL", "Meril Healthcare Pvt. Ltd.", "MHPL"),
    ("MDPL", "Meril Diagnostics Pvt. Ltd.", "MDPL"),
    ("MEPL", "Meril Endo Surgery Pvt. Ltd.", "MEPL"),
    ("MERAI", "Merai Newage Pvt. Ltd.", "MERAI"),
    ("NUVOAI", "Nuvo AI Pvt. Ltd.", "NUVOAI"),
    ("NUVOLABS", "Nuvo Labs Pvt. Ltd.", "NUVOLABS"),
    ("MICROLS", "Micro Life Sciences Pvt. Ltd.", "MICROLS"),
    ("MICROCRISPR", "Micro CRISPR Pvt. Ltd.", "MICROCRISPR"),
]


def seed_companies(apps, schema_editor):
    Company = apps.get_model("epcg_license", "EPCGCompany")
    for short_acronym, name, acronym in SEED:
        Company.objects.update_or_create(
            short_acronym=short_acronym,
            defaults={"company_name": name, "acronym": acronym},
        )


def unseed_companies(apps, schema_editor):
    Company = apps.get_model("epcg_license", "EPCGCompany")
    Company.objects.filter(short_acronym__in=[s[0] for s in SEED]).delete()


class Migration(migrations.Migration):

    dependencies = [("epcg_license", "0001_initial")]

    operations = [migrations.RunPython(seed_companies, unseed_companies)]
