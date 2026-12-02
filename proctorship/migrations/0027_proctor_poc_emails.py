"""The proctors' Meril points of contact by email (Vishesh's updated sheet, 13 Nov 2026).

The first sheet named the points of contact without their emails, so nobody was copied. The updated one
(proctorship/data/proctors_2026-11.xlsx, same 60 proctors) gives their addresses, one per line in the POC cell:

  • Each proctor's Meril contacts become those addresses, comma-separated — copied on the availability request and
    the confirmation from then on.
  • Each address joins Masters → Meril team as a point of contact, with the name the emails use ("Lena May will be
    in touch") and the countries of their proctors. Someone already there keeps their record; a missing email or
    country is filled in.

A fresh database (no proctors yet) is left as it is, as in 0026. Historical models only. Nobody is emailed.
"""

import re
from pathlib import Path

from django.db import migrations

DATA = Path(__file__).resolve().parent.parent / "data" / "proctors_2026-11.xlsx"
# Addresses that aren't firstname.lastname — named as the first sheet wrote them.
NAMES = {
    "fasser.christian@merillife.com": "Christian Fasser",
    "marcella.decarlo@merillife.com": "Marcella De Carlo",
    "sarment.c@merillife.com": "Carmen Sarmentera",
    "academy.germany.cardio@merillife.com": "Meril Academy Germany (Cardio)",
}


def _key(text):
    return re.sub(r"[^0-9a-z]", "", str(text or "").casefold())


def _addresses(text):
    return list(dict.fromkeys(a for a in re.split(r"[\s,;/]+", (text or "").lower()) if "@" in a))


def rows(path=DATA):
    """(name, country, [their addresses], [POC addresses]) for each proctor on the sheet."""
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=True)
    try:
        table = [["" if cell is None else str(cell).strip() for cell in row]
                 for row in book.worksheets[0].iter_rows(values_only=True)]
    finally:
        book.close()
    header = [_key(cell) for cell in table[0]]
    at = {field: next(i for i, h in enumerate(header) if h in names) for field, names in {
        "name": ("fullname", "name", "proctor", "proctorname"),
        "country": ("country",),
        "email": ("email", "emailaddress", "mail"),
        "poc": ("poc", "merilpoc", "pointofcontact", "merilcontacts"),
    }.items()}
    for row in table[1:]:
        cell = {field: (row[i] if i < len(row) else "") for field, i in at.items()}
        if cell["name"]:
            yield cell["name"], cell["country"], _addresses(cell["email"]), _addresses(cell["poc"])


def name_for(address):
    """ "lena.may@merillife.com" → "Lena May"; the few that don't follow the pattern are in NAMES."""
    if address in NAMES:
        return NAMES[address]
    return " ".join(word.capitalize() for word in re.split(r"[._-]+", address.split("@")[0]) if word)


def load(apps, schema_editor):
    Proctor = apps.get_model("proctorship", "Proctor")
    MerilContact = apps.get_model("proctorship", "MerilContact")
    ProctorCountry = apps.get_model("proctorship", "ProctorCountry")
    if not Proctor.objects.exists():
        return  # a fresh database: no real people in it

    country_name = dict(ProctorCountry.objects.values_list("code", "name"))
    covers, set_on, missing = {}, 0, []
    for name, country, own, pocs in rows():
        if not pocs:
            continue
        proctor = ((Proctor.objects.filter(email__iexact=own[0]).first() if own else None)
                   or Proctor.objects.filter(name__iexact=name).first())
        if proctor is None:
            missing.append(name)
            continue
        text = ", ".join(pocs)[:300]
        if proctor.meril_contacts != text:
            proctor.meril_contacts = text
            proctor.save()
            set_on += 1
        for address in pocs:
            covers.setdefault(address, []).append(country_name.get(proctor.country) or country)

    added = 0
    for address, places in covers.items():
        places = ", ".join(dict.fromkeys(p for p in places if p))[:200]
        contact = (MerilContact.objects.filter(email__iexact=address).first()
                   or MerilContact.objects.filter(name__iexact=name_for(address), email="").first())
        if contact is None:
            MerilContact.objects.create(name=name_for(address), email=address, is_poc=True, covers=places,
                                        source="seed")
            added += 1
            continue
        contact.email = contact.email or address
        contact.is_poc = True
        contact.covers = contact.covers or places
        if contact.needs_approval:
            contact.needs_approval, contact.active = False, True
        contact.save()
    print(f"\n  proctorship: points of contact set on {set_on} proctor(s); {added} added to the Meril team, "
          f"{len(covers) - added} already there" + (f"; not on file: {', '.join(missing)}" if missing else ""))


class Migration(migrations.Migration):

    dependencies = [
        ('proctorship', '0026_real_proctors'),
    ]

    operations = [
        migrations.RunPython(load, migrations.RunPython.noop),
    ]
