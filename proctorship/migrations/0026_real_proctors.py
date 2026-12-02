"""Go live with the real proctors: the sample data out, the master sheet in (12 Nov 2026).

Runs once, on the next deploy, as production starts (its start-up `migrate`), after the deploy job has rehearsed
it on a copy of production's database.

  • Out: the sample proctors — emails on example.com / example.test, or "(SAMPLE)" in the name — with their
    calendars, link emails and offers; and the "(SAMPLE)" congress. Requests, real congresses and public holidays
    stay.
  • In: the 60 proctors of proctorship/data/proctors_2026-11.xlsx (Full Name, Country, Hospital, City, Email, POC).
    A proctor already on file — same email, or same name still without one — is updated, not doubled. Two
    addresses in one Email cell: the first is theirs, the second is copied on every email (Proctor.email_cc).

A fresh database — the tests, the CI smoke run, a new install — has no proctors yet and is left as it is, so the
real people never land in a throwaway database. The historical models are used throughout, never the app's code,
so later changes to the models can't break this step.

Nothing is emailed: links go out only when an admin sends them.
"""

import re
from pathlib import Path

from django.db import migrations
from django.db.models import Q

DATA = Path(__file__).resolve().parent.parent / "data" / "proctors_2026-11.xlsx"
SAMPLE = Q(email__iendswith="@example.com") | Q(email__iendswith="@example.test") | Q(name__contains="(SAMPLE)")
HEADERS = {
    "name": ("fullname", "name", "proctor", "proctorname"),
    "country": ("country",),
    "hospital": ("hospital", "institution"),
    "city": ("city",),
    "email": ("email", "emailaddress", "mail"),
    "meril_contacts": ("poc", "merilpoc", "pointofcontact", "merilcontacts"),
}


def _key(text):
    return re.sub(r"[^0-9a-z]", "", str(text or "").casefold())


def rows(path=DATA):
    """The sheet's proctors, as {field: text}, each with the row number it's on."""
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=True)
    try:
        table = [["" if cell is None else str(cell).strip() for cell in row]
                 for row in book.worksheets[0].iter_rows(values_only=True)]
    finally:
        book.close()
    header = [_key(cell) for cell in table[0]]
    where = {field: next(i for i, h in enumerate(header) if h in names) for field, names in HEADERS.items()}
    for number, row in enumerate(table[1:], start=2):
        values = {field: (row[i] if i < len(row) else "") for field, i in where.items()}
        if values["name"]:
            yield number, values


def _country(countries, text):
    """A country as the sheet names it ("UK", "Germany") → its proctor-country code; "" if unknown."""
    key = text.strip().casefold()
    for code, name, aliases in countries:
        if key in {code.casefold(), name.casefold(), *(a.strip().casefold() for a in aliases.split(",") if a.strip())}:
            return code
    return ""


def load(apps, schema_editor):
    Proctor = apps.get_model("proctorship", "Proctor")
    Congress = apps.get_model("proctorship", "Congress")
    ProctorCountry = apps.get_model("proctorship", "ProctorCountry")
    if not Proctor.objects.exists():
        return  # a fresh database: nothing to replace, and no real people in it

    _, deleted = Proctor.objects.filter(SAMPLE).delete()
    Congress.objects.filter(name__contains="(SAMPLE)").delete()
    countries = list(ProctorCountry.objects.values_list("code", "name", "aliases"))
    created = updated = 0
    skipped = []
    for number, v in rows():
        addresses = [a for a in re.split(r"[;,/\s]+", v["email"].lower()) if "@" in a]
        email, also = (addresses + ["", ""])[:2]
        code = _country(countries, v["country"])
        if not code:
            skipped.append(f"row {number}: unknown country {v['country']!r}")
            continue
        proctor = ((Proctor.objects.filter(email__iexact=email).first() if email else None)
                   or Proctor.objects.filter(name__iexact=v["name"], email="").first())
        if proctor is None:
            proctor = Proctor(name=v["name"][:200], email=email)
            created += 1
        else:
            proctor.email = proctor.email or email
            updated += 1
        proctor.country = code
        for field, size in (("hospital", 200), ("city", 100), ("meril_contacts", 300)):
            if v[field]:
                setattr(proctor, field, v[field][:size])
        if also and also != proctor.email:
            proctor.email_cc = proctor.email_cc or also
        proctor.save()
    print(f"\n  proctorship: {deleted.get('proctorship.Proctor', 0)} sample proctor(s) removed; "
          f"{created} proctor(s) added, {updated} updated from {DATA.name}"
          + (f"; skipped: {'; '.join(skipped)}" if skipped else ""))


class Migration(migrations.Migration):

    dependencies = [
        ('proctorship', '0025_proctor_email_cc'),
    ]

    operations = [
        # Not undone: the sample data isn't worth restoring, and the real proctors stay either way.
        migrations.RunPython(load, migrations.RunPython.noop),
    ]
