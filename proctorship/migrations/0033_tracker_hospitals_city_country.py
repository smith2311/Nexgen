"""The tracker's hospitals get their city and country (Xavier's sheet of 18 Nov 2026).

0028 put Vishesh's 73 tracker hospitals on the list by name only. Xavier filled in the city and country of each
(proctorship/data/hospitals_2026-11-18.xlsx, the hospital template's first sheet — its "Notes for Manas" tab is
his working notes, not read here):

  • A hospital on the list by that name and still without a city gets the sheet's city and country. Picking it on
    the request form then fills both in — and they stay editable there.
  • The country must be on the request form's Countries list (Australia, Canada, Tunisia and Monaco are); one that
    isn't stays blank and is printed.
  • Nothing is overwritten, nothing is added: a hospital that already has a city keeps it, one not on the list stays
    off it. The pairs Xavier flagged as likely duplicates (CHUV / CHUV_Lausanne, Clinique / Institut Arnault
    Tzanck, CHU de la Réunion / CHU Félix Guyon) are filled in like the rest: Vishesh decides which to keep, in
    Masters → Hospitals. Clinic Kara has no details yet; Hopital Saint Joseph only its country.

A database with no proctors (the tests, the CI smoke run, a new install) is left as it is, as in 0026.
Historical models only; nobody is emailed.
"""

import re
from pathlib import Path

from django.db import migrations

DATA = Path(__file__).resolve().parent.parent / "data" / "hospitals_2026-11-18.xlsx"


def _key(text):
    return re.sub(r"[^0-9a-z]", "", str(text or "").casefold())


def rows(path=DATA):
    """(hospital, city, country) for each row of the sheet's first tab."""
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=True)
    try:
        table = [["" if cell is None else str(cell).strip() for cell in row]
                 for row in book.worksheets[0].iter_rows(values_only=True)]
    finally:
        book.close()
    header = [_key(cell) for cell in table[0]]
    at = {field: next(i for i, h in enumerate(header) if h in names) for field, names in {
        "name": ("hospital", "hospitalname", "name", "accountname"),
        "city": ("city", "billingcity"),
        "country": ("country", "billingcountry"),
    }.items()}
    for row in table[1:]:
        cell = {field: (row[i] if i < len(row) else "") for field, i in at.items()}
        if cell["name"]:
            yield cell["name"], cell["city"], cell["country"]


def fill(apps, schema_editor, path=DATA):
    Proctor = apps.get_model("proctorship", "Proctor")
    Hospital = apps.get_model("proctorship", "Hospital")
    ListItem = apps.get_model("proctorship", "ListItem")
    if not Proctor.objects.exists():
        return  # a fresh database

    names = {}
    for item in ListItem.objects.filter(kind="country", needs_approval=False):
        for spelling in [item.name, item.code, *(item.aliases or "").split(",")]:
            if _key(spelling):
                names.setdefault(_key(spelling), item.name)
    filled, unknown, kept = 0, [], 0
    for name, city, typed in rows(path):
        country = names.get(_key(typed), "") if typed else ""
        if typed and not country:
            unknown.append(f"{name} ({typed})")
        hospital = Hospital.objects.filter(name__iexact=name, city="").first()
        if hospital is None or (city and Hospital.objects.filter(name__iexact=name, city__iexact=city).exists()):
            kept += 1  # not on the list, or already there with its city
            continue
        new = (city[:100], hospital.country or country)
        if new == (hospital.city, hospital.country):  # nothing to give it (Clinic Kara), or given already
            kept += 1
            continue
        hospital.city, hospital.country = new
        hospital.save(update_fields=["city", "country", "updated_at"])
        filled += 1
    print(f"\n  proctorship: {filled} tracker hospitals given their city and country; {kept} left as they were"
          + (f"; country not on the list: {', '.join(unknown)}" if unknown else ""))


class Migration(migrations.Migration):

    dependencies = [
        ('proctorship', '0032_travel_desk_and_mats'),
    ]

    operations = [
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
