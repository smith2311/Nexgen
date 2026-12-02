"""LVOT/Annular calcium as a case complexity, and Hôpital Saint Joseph's city (26 Nov 2026).

  • "LVOT/Annular calcium" joins Masters → Complexity tags, after BATMAN and before Not specified. The clinical
    specialist's Case Feedback and the request form share that list, so both offer it. Like Bicuspid it asks what
    made the case non-standard, and it needs no proctor expertise. The tracker record writes it as the others,
    `complexity=LVOT/Annular calcium` on the #CASE line. If the tag is already on the list under that name, typed on
    a request and waiting for approval or hidden, it is approved and shown instead of added twice.
  • Hôpital Saint Joseph is in Marseille. 0033 could give it only its country (France). The hospital of that name
    that still has no city gets Marseille; a Saint Joseph that already has a city is left alone.

Unlike the real-people migrations, this runs on every database, the tests' included: the lists are seeded on
every database (0005). Historical models only; nobody is emailed.
"""

from django.db import migrations

TAG = "LVOT/Annular calcium"
SAINT_JOSEPH = ("Hopital Saint Joseph", "Hôpital Saint Joseph")


def add(apps, schema_editor):
    ListItem = apps.get_model("proctorship", "ListItem")
    Hospital = apps.get_model("proctorship", "Hospital")

    tag = ListItem.objects.filter(kind="complexity", name__iexact=TAG).first()
    if tag is None:
        before = ListItem.objects.filter(kind="complexity", name__iexact="Not specified").first()
        order = before.order - 5 if before else 1 + max(
            ListItem.objects.filter(kind="complexity").values_list("order", flat=True), default=0)
        ListItem.objects.create(kind="complexity", name=TAG, order=order, behaviour="", source="seed")
    elif tag.needs_approval or not tag.active:
        tag.needs_approval, tag.active = False, True
        tag.save()

    for name in SAINT_JOSEPH:
        for hospital in Hospital.objects.filter(name__iexact=name, city=""):
            if not Hospital.objects.filter(name__iexact=hospital.name, city__iexact="Marseille").exists():
                hospital.city, hospital.country = "Marseille", hospital.country or "France"
                hospital.save(update_fields=["city", "country", "updated_at"])


class Migration(migrations.Migration):

    dependencies = [
        ('proctorship', '0034_country_managers'),
    ]

    operations = [
        migrations.RunPython(add, migrations.RunPython.noop),
    ]
