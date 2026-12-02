"""The country managers, with their emails (Rachna's list of 25 Nov 2026).

proctorship/data/country_managers_2026-11-25.xlsx — its "By manager" tab gives each country manager, their email
and the countries they look after. They are copied on the confirmation email and the travel desk email of a visit
in those countries (offers.country_managers: the hospital's country and the proctor's).

  • Each one is ticked Country manager on Masters → Meril team, and their "Looks after" becomes exactly the sheet's
    countries, named as the request form's Countries list names them. That replaces what was there: seven of them
    were already on the list as points of contact, looking after their proctors' countries (0027) — Manoj Pillai
    "France", though he manages Portugal — and a manager is told about every country in that field.
  • Someone already there (matched by email, or by name while they have no email) keeps their name and their other
    ticks; anyone waiting for approval is approved. The rest are added.
  • Nobody else is changed. A country manager on the list but not on the sheet keeps their tick and is printed, to
    check by hand. Bosnia and Herzegovina, Iceland, Malta, Montenegro, North Macedonia and Ukraine have no manager
    on the sheet: no one is copied for them.

A database with no proctors (the tests, the CI smoke run, a new install) is left as it is, as in 0026.
Historical models only; nobody is emailed.
"""

import re
from pathlib import Path

from django.db import migrations

DATA = Path(__file__).resolve().parent.parent / "data" / "country_managers_2026-11-25.xlsx"
SHEET = "By manager"


def _key(text):
    return re.sub(r"[^0-9a-z]", "", str(text or "").casefold())


def rows(path=DATA):
    """(name, email, [countries]) for each country manager on the "By manager" tab."""
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = book[SHEET] if SHEET in book.sheetnames else book.worksheets[0]
        table = [["" if cell is None else str(cell).strip() for cell in row]
                 for row in sheet.iter_rows(values_only=True)]
    finally:
        book.close()
    header = [_key(cell) for cell in table[0]]
    at = {field: next(i for i, h in enumerate(header) if h in names) for field, names in {
        "name": ("countrymanager", "name", "fullname", "manager"),
        "email": ("email", "emailaddress", "mail"),
        "countries": ("countries", "country", "looksafter", "covers"),
    }.items()}
    for row in table[1:]:
        cell = {field: (row[i] if i < len(row) else "") for field, i in at.items()}
        if cell["name"] and "@" in cell["email"]:
            places = [p.strip() for p in re.split(r"[,;\n]+", cell["countries"]) if p.strip()]
            yield cell["name"], cell["email"].lower(), places


def load(apps, schema_editor, path=DATA):
    Proctor = apps.get_model("proctorship", "Proctor")
    MerilContact = apps.get_model("proctorship", "MerilContact")
    ListItem = apps.get_model("proctorship", "ListItem")
    if not Proctor.objects.exists():
        return  # a fresh database: no real people in it

    names = {}  # any spelling → the Countries list's name, which the request form gives a hospital
    for item in ListItem.objects.filter(kind="country", needs_approval=False):
        for spelling in [item.name, item.code, *(item.aliases or "").split(",")]:
            if _key(spelling):
                names.setdefault(_key(spelling), item.name)

    added, updated, unknown, on_sheet = [], [], [], set()
    for name, email, places in rows(path):
        covers = []
        for place in places:
            if _key(place) not in names:
                unknown.append(f"{place} ({name})")
            covers.append(names.get(_key(place), place))
        covers = ", ".join(dict.fromkeys(covers))[:200]
        contact = (MerilContact.objects.filter(email__iexact=email).first()
                   or MerilContact.objects.filter(name__iexact=name, email="").first())
        if contact is None:
            contact = MerilContact.objects.create(name=name[:200], email=email, is_country_manager=True,
                                                  covers=covers, source="seed")
            added.append(name)
        else:
            before = (contact.email, contact.is_country_manager, contact.covers, contact.active, contact.needs_approval)
            contact.email = contact.email or email
            contact.is_country_manager = True
            contact.covers = covers
            contact.active, contact.needs_approval = True, False
            if before != (contact.email, True, covers, True, False):
                contact.save()
                updated.append(contact.name)
        on_sheet.add(contact.pk)

    others = [f"{c.name} ({c.covers or 'no countries'})" for c in
              MerilContact.objects.filter(is_country_manager=True).exclude(pk__in=on_sheet).order_by("name")]
    print(f"\n  proctorship: country managers — {len(added)} added, {len(updated)} updated, "
          f"{len(on_sheet) - len(updated) - len(added)} already as on the sheet"
          + (f"; country not on the list: {', '.join(unknown)}" if unknown else "")
          + (f"; also ticked, not on the sheet: {', '.join(others)}" if others else ""))


class Migration(migrations.Migration):

    dependencies = [
        ('proctorship', '0033_tracker_hospitals_city_country'),
    ]

    operations = [
        migrations.RunPython(load, migrations.RunPython.noop),
    ]
