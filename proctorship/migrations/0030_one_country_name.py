"""One name per country everywhere (Xavier, 16 Nov).

The request form's country list said "UK" and "Türkiye" where the proctors' countries say "United Kingdom" and
"Turkey". Time zones and country managers already matched through each country's other names, but two spellings
of one country read as two countries. The form's list now uses the proctors' names, keeping the old one as an
alias, and the requests, hospitals, drafts and country managers that used the old name are renamed with it.
"""

import re

from django.db import migrations

RENAMED = {"UK": "United Kingdom", "Türkiye": "Turkey"}


def rename(apps, schema_editor):
    ListItem = apps.get_model("proctorship", "ListItem")
    Request = apps.get_model("proctorship", "ProctorshipRequest")
    Hospital = apps.get_model("proctorship", "Hospital")
    RequestDraft = apps.get_model("proctorship", "RequestDraft")
    MerilContact = apps.get_model("proctorship", "MerilContact")
    for old, new in RENAMED.items():
        item = ListItem.objects.filter(kind="country", name=old).first()
        if item is not None:
            if ListItem.objects.filter(kind="country", name=new).exclude(pk=item.pk).exists():
                item.delete()  # the new name is on the list already: one entry is enough
            else:
                aliases = [a.strip() for a in item.aliases.split(",") if a.strip()]
                if old.casefold() not in {a.casefold() for a in aliases}:
                    aliases.append(old)
                item.name, item.aliases = new, ", ".join(aliases)[:300]
                item.save(update_fields=["name", "aliases"])
        Request.objects.filter(country=old).update(country=new)
        Hospital.objects.filter(country=old).update(country=new)
        for draft in RequestDraft.objects.all():
            if (draft.data or {}).get("country") == old:
                draft.data["country"] = new
                draft.save(update_fields=["data"])
        word = re.compile(rf"(?<![\w]){re.escape(old)}(?![\w])")
        for contact in MerilContact.objects.all():
            covers = word.sub(new, contact.covers or "")
            if covers != contact.covers:
                contact.covers = covers[:200]
                contact.save(update_fields=["covers"])


class Migration(migrations.Migration):

    dependencies = [
        ('proctorship', '0029_expired_and_no_proctor_told'),
    ]

    operations = [
        migrations.RunPython(rename, migrations.RunPython.noop),
    ]
