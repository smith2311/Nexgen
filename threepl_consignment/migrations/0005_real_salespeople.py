"""
Data migration: the real salespeople and their hospitals, in place of the demo people.

Reads from:  threepl_consignment/fixtures/salesperson_accounts.csv

The CSV is built from the Salesforce "Healthcare provider" account exports
(one per region: BeNeLux, East Europe, France/Monaco, Germany, Italy, Nordics,
Poland, Switzerland): each hospital with its country, city and account owner.
It holds 797 hospitals and 26 salespeople.

  1. The demo salespeople (e-mails on demo.merillife.com, from 0004 or the
     threepl_demo_data command) are removed; their account assignments go
     with them. Demo documents and shipments stay.
  2. Each account owner is added to the salesperson master — matched by
     e-mail, else by name; an existing person is never renamed — with the
     country where they own the most hospitals.
  3. Accounts are assigned:
       * every hospital in the CSV to its owner, by name — except a name that
         belongs to two owners (same name in two cities);
       * every 3PL consignee whose country the CSV covers, and that the CSV
         does not name, to the salesperson owning the most hospitals in that
         country (country-wise).
     An account someone assigned on the dashboard keeps its owner; only
     unassigned accounts, or ones last assigned by a migration, change.

Re-runnable after the CSV changes: `python manage.py threepl_load_salespeople`.
Skipped on a test database (the tests start from empty tables).
"""

import csv
import os
from collections import Counter, defaultdict

from django.db import migrations
from django.utils import timezone

FIXTURE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fixtures", "salesperson_accounts.csv")
DEMO_DOMAIN = "@demo.merillife.com"
TAG = "[threepl_consignment 0005]"


def read_accounts(path=FIXTURE):
    with open(path, encoding="utf-8", newline="") as fh:
        return [row for row in csv.DictReader(fh) if row["hospital"] and row["salesperson_email"]]


def load(apps, alias, rows=None, today=None, log=print):
    """Bring the master in line with the CSV. Returns a summary dict."""
    Salesperson = apps.get_model("threepl_consignment", "Salesperson")
    Assignment = apps.get_model("threepl_consignment", "AccountSalesperson")
    Consignee = apps.get_model("threepl_consignment", "Consignee")
    rows = read_accounts() if rows is None else rows
    today = today or timezone.localdate()
    people_qs = Salesperson.objects.using(alias)

    # 1. Demo people out; their assignments cascade with them.
    demo = people_qs.filter(email__iendswith=DEMO_DOMAIN)
    removed = demo.count()
    demo.delete()

    # 2. Real people in.
    names, countries = {}, defaultdict(Counter)
    for row in rows:
        email = row["salesperson_email"].strip().lower()
        names.setdefault(email, row["salesperson_name"].strip())
        countries[email][row["country"]] += 1
    people, added = {}, 0
    for email in sorted(names):
        main_country = sorted(countries[email].items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        person = people_qs.filter(email__iexact=email).first() or people_qs.filter(name__iexact=names[email]).first()
        if person is None:
            person = people_qs.create(name=names[email], email=email, country=main_country, role="rep")
            added += 1
        else:
            changed = []
            if not person.email:
                person.email, changed = email, changed + ["email"]
            if not person.country:
                person.country, changed = main_country, changed + ["country"]
            if changed:
                person.save(update_fields=changed)
        people[email] = person

    # 3. Who each account should go to.
    by_name = {}
    owners = defaultdict(set)
    for row in rows:
        key = row["hospital"].casefold()
        by_name.setdefault(key, row["hospital"])
        owners[key].add(row["salesperson_email"].strip().lower())
    wanted = {by_name[k]: people[next(iter(v))] for k, v in owners.items() if len(v) == 1}
    ambiguous = sorted(by_name[k] for k, v in owners.items() if len(v) > 1)
    held = defaultdict(Counter)
    for row in rows:
        held[row["country"]][row["salesperson_email"].strip().lower()] += 1
    lead = {country: sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[0][0] for country, c in held.items()}
    named = {name.casefold() for name in wanted} | set(owners)
    by_country = []
    for consignee in Consignee.objects.using(alias).exclude(country="").order_by("display_name"):
        hospital = consignee.display_name
        if hospital.casefold() not in named and consignee.country in lead and hospital not in wanted:
            wanted[hospital] = people[lead[consignee.country]]
            by_country.append(hospital)

    current = {}
    for row in Assignment.objects.using(alias).filter(since__lte=today).order_by("hospital", "-since", "-id"):
        current.setdefault(row.hospital, row)
    assigned = kept = 0
    for hospital, person in wanted.items():
        row = current.get(hospital)
        if row is not None and (row.assigned_by_id is not None or row.salesperson_id == person.id):
            kept += 1  # chosen on the dashboard, or already this person
            continue
        Assignment.objects.using(alias).create(hospital=hospital, salesperson=person, since=today)
        assigned += 1

    summary = {"demo_removed": removed, "people_added": added, "people": len(people), "assigned": assigned,
               "kept": kept, "by_country": by_country, "ambiguous": ambiguous}
    log(f"{TAG} demo people removed: {removed}; salespeople added: {added} of {len(people)}; "
        f"accounts assigned: {assigned}, kept: {kept}")
    if by_country:
        log(f"{TAG} assigned country-wise: {', '.join(by_country)}")
    if ambiguous:
        log(f"{TAG} left unassigned (one name, two owners): {', '.join(ambiguous)}")
    return summary


def forwards(apps, schema_editor):
    connection = schema_editor.connection
    if connection.settings_dict["NAME"].startswith("test_"):
        return
    load(apps, connection.alias)


class Migration(migrations.Migration):

    dependencies = [
        ("threepl_consignment", "0004_demo_seed"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
