"""3PL consignment — the status board: what is pending, by country, salesperson and account.

Consigned stock moves through four stages, each with its upload (threepl_documents):

    shipped ──▶ delivered ──▶ used ──────▶ invoiced
    delivery    proof of      usage form    sales
    note (3PL)  delivery      / PO          invoice

An outbound delivery note is pending until the 3PL's delivery note document and
its proof of delivery are on file;
a day of surgery use at a hospital is pending until its usage form / PO and
its sales invoice are. Returns need nothing. Every pending item sits in the
bucket of the salesperson responsible (Owners):

  * for a delivery note — the salesperson named on it, else its account's;
  * for an account's days of use and its stock — the account's salesperson:
    its assignment in the account master (threepl_masters) when it has one,
    else the salesperson on its most recent delivery note that names anyone.

The board reads Country (with its country heads) → Salesperson → Account,
and each account also shows what it holds in stock now. Stock is never
date-filtered; notes and days of use follow the date range.
"""

from collections import defaultdict

from . import masters
from .documents import EMPTY_DAY, EMPTY_NOTE

UNASSIGNED = "__none__"
NOBODY = {"name": "", "email": "", "phone": ""}


def account_salespeople(lines, info):
    """{hospital: salesperson} read from the notes alone — the one on its latest note that names anyone."""
    accounts = {}
    for line in sorted(lines, key=lambda ln: (ln.ship_date, ln.id)):
        note = info.get(line.delivery_note)
        if note and note["salesperson"]:
            accounts[line.consignee.display_name] = {
                "name": note["salesperson"], "email": note["salesperson_email"], "phone": note["salesperson_phone"],
            }
    return accounts


class Owners:
    """Who answers for a delivery note or an account.

    A note: the salesperson named on it → its account's. An account: its
    assignment in the account master → the salesperson its notes name. A
    name found in the salesperson master is shown with the master's spelling
    and contact details. With both masters empty this is exactly the
    notes-only reading.
    """

    def __init__(self, lines, info, hospitals=None):
        self.info = info
        self.people = masters.directory()
        self.assigned = masters.current_assignments(hospitals)
        self.inferred = account_salespeople(lines, info)

    def person(self, name, email="", phone=""):
        known = self.people.get(name.casefold())
        if known:
            return {"name": known["name"], "email": known["email"] or email, "phone": known["phone"] or phone}
        return {"name": name, "email": email, "phone": phone}

    def account(self, hospital):
        row = self.assigned.get(hospital)
        if row is not None:  # assigned in the master — possibly to nobody
            return self.person(row.salesperson.name) if row.salesperson else NOBODY
        named = self.inferred.get(hospital)
        return self.person(named["name"], named["email"], named["phone"]) if named else NOBODY

    def account_source(self, hospital):
        """("master", since) / ("notes", None) / ("", None) — where the account's salesperson comes from."""
        row = self.assigned.get(hospital)
        if row is not None:
            return "master", row.since.isoformat()
        return ("notes" if hospital in self.inferred else ""), None

    def note(self, delivery_note, hospital):
        note = self.info.get(delivery_note)
        if note and note["salesperson"]:
            return self.person(note["salesperson"], note["salesperson_email"], note["salesperson_phone"])
        return self.account(hospital)


def salesperson_matches(name, wanted):
    """Does a salesperson pass the filter ("" = anyone, "__none__" = nobody named)?"""
    if not wanted:
        return True
    if wanted == UNASSIGNED:
        return not name
    return name.casefold() == wanted.casefold()


# pod / usage / invoice: items still missing that document. notes, delivered:
# outbound notes and those with a POD. days, used, invoiced: days of use, and
# those with a usage form / PO and with a sales invoice.
def _counts():
    return {"dn": 0, "pod": 0, "usage": 0, "invoice": 0, "notes": 0, "with_dn": 0, "delivered": 0, "days": 0,
            "used": 0, "invoiced": 0, "on_hand": 0, "lots": 0}


def _tally(counts, other):
    for key in counts:
        counts[key] += other[key]


def _finish(counts):
    pending = counts["dn"] + counts["pod"] + counts["usage"] + counts["invoice"]
    # The four uploads: a delivery note and a POD per note, a usage form and an invoice per day of use.
    required = 2 * counts["notes"] + 2 * counts["days"]
    return {**counts, "pending": pending, "required": required, "done": required - pending}


def build(lines, entries, ledger, info, day_docs, group_country, iso, *, hospital_ok, salesperson, date_from,
          date_to, needle, owners=None):
    """The board for the latest data.

    lines: current shipment lines (consignee loaded); entries: non-void
    consumption; day_docs: {(hospital, day): {"usage": n, "invoice": n}}.
    hospital_ok(hospital) is the dashboard's country/hospital scope; the rest
    are its other filters. `owners` (an Owners) is built when not given.
    """
    owners = owners or Owners(lines, info)

    def wanted(owner, *texts):
        if not salesperson_matches(owner["name"], salesperson):
            return False
        return not needle or needle in " ".join((*texts, owner["name"], owner["email"])).casefold()

    def in_range(day):
        return not (date_from and day < date_from) and not (date_to and day > date_to)

    board = defaultdict(dict)  # country → salesperson key → {"salesperson", "accounts": {hospital: account}}
    heads = masters.heads_by_country(owners.people)

    def account(hospital, owner):
        bucket = board[group_country.get(hospital, "")].setdefault(
            owner["name"].casefold(), {"salesperson": owner, "accounts": {}}
        )
        return bucket["accounts"].setdefault(
            hospital, {"hospital": hospital, "notes": [], "usage": [], "counts": _counts()}
        )

    # Shipped → delivered: the 3PL's delivery note and a proof of delivery for every outbound note.
    notes = {}
    for ln in lines:
        note = notes.setdefault(ln.delivery_note, {
            "delivery_note": ln.delivery_note, "hospital": ln.consignee.display_name, "ship_date": ln.ship_date,
            "shipment_id": ln.shipment_id, "is_return": ln.is_return, "units": 0,
        })
        note["units"] += ln.quantity
    for dn, note in notes.items():
        hospital = note["hospital"]
        owner = owners.note(dn, hospital)
        if not hospital_ok(hospital) or not in_range(note["ship_date"]) or not wanted(owner, dn, note["shipment_id"], hospital):
            continue
        docs = info.get(dn, EMPTY_NOTE)
        pending = [] if note["is_return"] else [kind for kind in ("dn", "pod") if not docs[kind]]
        acc = account(hospital, owner)
        acc["notes"].append({
            **note, "ship_date": note["ship_date"].isoformat(), "dn": docs["dn"], "pod": docs["pod"],
            "pending": pending, "salesperson": owner["name"],
        })
        if not note["is_return"]:
            counts = acc["counts"]
            counts["notes"] += 1
            counts["with_dn"] += bool(docs["dn"])
            counts["delivered"] += bool(docs["pod"])
            for kind in pending:
                counts[kind] += 1

    # Used → invoiced: a usage form / PO and a sales invoice for every day of use.
    days = {}
    for c in entries:
        key = (c.consignee.display_name, c.consumption_date)
        day = days.setdefault(key, {"units": 0, "entries": 0, "products": set()})
        day["units"] += c.quantity
        day["entries"] += 1
        day["products"].add(c.item_description or c.item_code)
    for (hospital, when), day in days.items():
        owner = owners.account(hospital)
        if not hospital_ok(hospital) or not in_range(when) or not wanted(owner, hospital):
            continue
        docs = day_docs.get((hospital, when), EMPTY_DAY)
        pending = [kind for kind in ("usage", "invoice") if not docs[kind]]
        acc = account(hospital, owner)
        acc["usage"].append({
            "date": when.isoformat(), "units": day["units"], "entries": day["entries"],
            "products": sorted(day["products"]), "usage_docs": docs["usage"], "invoice_docs": docs["invoice"],
            "pending": pending,
        })
        counts = acc["counts"]
        counts["days"] += 1
        counts["used"] += bool(docs["usage"])
        counts["invoiced"] += bool(docs["invoice"])
        for kind in pending:
            counts[kind] += 1

    # Stock held now, under the account's salesperson.
    held = defaultdict(lambda: [0, 0])
    for (hospital, _, _), lot in ledger.lots.items():
        held[hospital][0] += lot.on_hand
        held[hospital][1] += lot.on_hand > 0
    for hospital, (on_hand, lots) in held.items():
        owner = owners.account(hospital)
        if not (on_hand or lots) or not hospital_ok(hospital) or not wanted(owner, hospital):
            continue
        counts = account(hospital, owner)["counts"]
        counts["on_hand"] += on_hand
        counts["lots"] += lots

    countries, total = [], _counts()
    for country, buckets in board.items():
        country_counts, people = _counts(), []
        for bucket in buckets.values():
            person_counts, rows = _counts(), []
            for acc in bucket["accounts"].values():
                _tally(person_counts, acc["counts"])
                acc["notes"].sort(key=lambda n: (not n["pending"], n["ship_date"]))
                acc["usage"].sort(key=lambda d: (not d["pending"], d["date"]))
                # note_rows / day_rows: the counts already use "notes" and "usage".
                rows.append({"hospital": acc["hospital"], **_finish(acc["counts"]),
                             "note_rows": acc["notes"], "day_rows": acc["usage"]})
            _tally(country_counts, person_counts)
            rows.sort(key=lambda a: (-a["pending"], a["hospital"].casefold()))
            known = owners.people.get(bucket["salesperson"]["name"].casefold(), {})
            people.append({**bucket["salesperson"], "role": known.get("role", ""), **_finish(person_counts), "accounts": rows})
        _tally(total, country_counts)
        people.sort(key=lambda p: (not p["name"], -p["pending"], p["name"].casefold()))
        countries.append({"country": country, "iso2": iso.get(country, ""), **_finish(country_counts),
                          "heads": heads.get(country, []), "salespeople": people})
    countries.sort(key=lambda c: (not c["country"], -c["pending"], c["country"]))
    # `accounts`: every account's salesperson and where it comes from, whatever the filters — for its dialog.
    accounts = {}
    for hospital in {ln.consignee.display_name for ln in lines}:
        source, since = owners.account_source(hospital)
        accounts[hospital] = {**owners.account(hospital), "source": source, "since": since}
    return {"flow": _finish(total), "countries": countries, "accounts": accounts}
