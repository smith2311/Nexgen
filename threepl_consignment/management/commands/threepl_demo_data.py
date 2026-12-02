"""
Demo data for 3PL Consignment: surgery use, lot expiry and a document trail.

    python manage.py threepl_demo_data               # surgery use + lot expiry + documents
    python manage.py threepl_demo_data --usage       # surgery use and lot expiry only
    python manage.py threepl_demo_data --documents   # the document trail only
    python manage.py threepl_demo_data --salespeople # the DEMO salesperson roster — see the warning below
    python manage.py threepl_demo_data --flush       # remove everything it made

A management command, like gsp_demo_data: it never runs on a deployment by
accident, and it can be undone. It works on whatever shipments are loaded and
never touches them — it only adds what comes after a shipment: what was used
in surgery, when the lots expire, and the four documents of the flow.

--salespeople IS OPT-IN, AND USUALLY WRONG
Migration 0005 put the real salespeople and their hospitals in place of the
demo ones. --salespeople hands every account back to a made-up demo person,
so it belongs on an empty database only; `threepl_load_salespeople` puts the
real owners back afterwards.

SAFE TO RE-RUN
Every entry is keyed: a surgery use by its case reference (DEMO-...), a lot's
expiry by the lot, a document by its file name (DEMO_...), a salesperson by
name. Surgery use is planned against the stock as it stands *without* this
command's own entries, so a second run plans exactly the same days and writes
only what is missing.

WHAT IT MAKES
  * surgery use at every hospital — a quarter to a half of what it was sent,
    on weekdays, one to three items a day, taking the oldest stock first and
    never more than is on hand, so shipped − used = on hand still holds;
    a few entries are voided with a reason, as a real month has;
  * an expiry date for every lot that has none, most of them comfortable but
    a few expired, urgent or due within 90 days, so the Lot expiry panel and
    the stock table have something to show;
  * one-page PDFs stamped DEMO for the four uploads: the 3PL's delivery note
    for almost every note, a proof of delivery for most notes older than two
    weeks (recent ones stay pending, as they would be), and for each day of
    surgery use a usage form / PO, plus a sales invoice once the day is a
    week old. The Tracker then shows a realistic mix of done and pending
    instead of everything pending;
  * with --salespeople, per country a country head and one or two sales
    representatives — more accounts, more reps — with e-mails on
    demo.merillife.com, so they are recognisable as demo people and --flush
    can find them, and every account handed to a rep of its country.
"""

import hashlib
import io
import re
import unicodedata
from collections import Counter, namedtuple
from datetime import datetime, time, timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from threepl_consignment import documents
from threepl_consignment import masters
from threepl_consignment import stock
from threepl_consignment.models import (
    AccountSalesperson,
    Consignee,
    Consumption,
    Document,
    LotExpiry,
    Salesperson,
    ShipmentLine,
)

DEMO_DOMAIN = "demo.merillife.com"
PREFIX = "DEMO_"  # demo document file names
CASE_PREFIX = "DEMO-"  # demo surgery-use case references
POD_AFTER_DAYS = 14  # a note this old usually has its proof of delivery back
INVOICE_AFTER_DAYS = 7  # a day of use this old is usually invoiced

# Surgery use, all deterministic per hospital and per day.
USE_SHARE = (25, 55)  # % of the units a hospital holds that have been used
FIRST_USE_AFTER = (3, 12)  # days between a unit arriving and the first surgery that could use it
USE_PER_DAY = (1, 3)  # items used on one surgery day
USE_GAP_MIN = 2  # the closest two surgery days ever fall
USE_GAP_JITTER = 3  # days either side of an account's own rhythm
WEEKDAYS = 5 / 7  # surgery days fall on weekdays, so only this much of a span can carry one
VOIDED = 3  # entries voided with a reason, so the void trail is not empty
VOID_REASON = "Recorded against the wrong account — re-entered on the correct one."
# Most entries carry no note; the rest read like a cath-lab log. No patient details.
CASE_NOTES = ["", "", "", "", "Elective case", "Day-case procedure", "Scheduled PCI",
              "Cath lab 2", "Emergency admission", "Staged procedure"]

# Lot expiry: (share of lots, days from today). Below 100 % the lots are comfortable.
EXPIRY_TIERS = [(4, (-60, -5)), (11, (2, 30)), (23, (31, 90))]
EXPIRY_FAR = (120, 900)

# Country → (head, [reps]). Each person is (name, phone). --salespeople only.
ROSTER = {
    "Hungary": (("Péter Szabó", "+36 30 555 0101"),
                [("Anna Kovács", "+36 30 555 0142"), ("Bence Nagy", "+36 20 555 0178")]),
    "Slovenia": (("Maja Horvat", "+386 41 555 201"), [("Luka Novak", "+386 40 555 233")]),
    "Croatia": (("Ivana Babić", "+385 91 555 3010"), [("Marko Kovačević", "+385 98 555 3042")]),
    "Greece": (("Eleni Georgiou", "+30 69 5550 4010"), [("Nikos Papadopoulos", "+30 69 5550 4077")]),
    "Lithuania": (("Rūta Petrauskienė", "+370 6 555 5010"), [("Tomas Kazlauskas", "+370 6 555 5066")]),
    "Latvia": (("Ilze Ozola", "+371 2 555 6010"), [("Jānis Bērziņš", "+371 2 555 6044")]),
    "Estonia": (("Kadri Tamm", "+372 5 555 7010"), [("Mart Saar", "+372 5 555 7031")]),
    "Spain": (("Carmen Ruiz", "+34 6 5550 8010"), [("Lucía Fernández", "+34 6 5550 8077")]),
    "Poland": (("Agnieszka Wójcik", "+48 5 5550 9010"), [("Katarzyna Wiśniewska", "+48 5 5550 9066")]),
    "Czech Republic": (("Petra Svobodová", "+420 7 555 1010"), [("Jan Dvořák", "+420 7 555 1044")]),
    "Slovakia": (("Martina Horváthová", "+421 9 555 1110"), [("Tomáš Kováč", "+421 9 555 1155")]),
    "Austria": (("Sabine Gruber", "+43 6 555 1210"), [("Lukas Huber", "+43 6 555 1266")]),
    "Romania": (("Andreea Popescu", "+40 7 555 1310"), [("Mihai Ionescu", "+40 7 555 1377")]),
    "Bulgaria": (("Elena Dimitrova", "+359 8 555 1410"), [("Georgi Ivanov", "+359 8 555 1444")]),
    "Serbia": (("Jelena Jovanović", "+381 6 555 1510"), [("Nikola Petrović", "+381 6 555 1566")]),
    "Italy": (("Giulia Romano", "+39 3 555 1610"), [("Marco Rossi", "+39 3 555 1688")]),
    "Germany": (("Katrin Schmidt", "+49 1 555 1710"), [("Jonas Müller", "+49 1 555 1755")]),
}
# Hospitals without a country (yet) go to a regional rep.
REGIONAL = ("Daniel Weber", "+43 6 555 1999")

# One planned surgery use. The reference is its key: the same plan every run.
Use = namedtuple("Use", "hospital day item_code lot description serial quantity ref")


def _ascii(text):
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def _email(name):
    return re.sub(r"[^a-z]+", ".", _ascii(name).lower()).strip(".") + "@" + DEMO_DOMAIN


def _digest(text):
    return int(hashlib.sha1(text.encode()).hexdigest(), 16)


def _stable(text, percent):
    """A deterministic yes for about `percent` % of texts — the same answer on every run."""
    return _digest(text) % 100 < percent


def _spread(text, low, high):
    """A deterministic number in [low, high] for a key — the same number on every run."""
    return low + _digest(text) % (high - low + 1)


def _slug(text):
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")[:40]


def _case_code(hospital):
    """A short, stable code for a hospital's case references: initials plus two hex digits."""
    initials = "".join(word[0] for word in _ascii(hospital).split() if word[:1].isalnum())[:4].upper()
    return f"{initials or 'H'}{_digest('case|' + hospital) % 256:02X}"


def _weekday(day):
    """Surgery days fall on weekdays."""
    return day + timedelta(days=7 - day.weekday() if day.weekday() >= 5 else 0)


def _demo_expiry(item_code, lot, today):
    """A deterministic expiry for a lot — mostly comfortable, a few expired, urgent or due soon."""
    key = f"expiry|{item_code}|{lot}"
    roll = _digest(key) % 100
    low, high = next((span for edge, span in EXPIRY_TIERS if roll < edge), EXPIRY_FAR)
    return today + timedelta(days=_spread(key + "|days", low, high))


def _pdf(title, subtitle, facts, rows=None):
    """A one-page demo document: title, facts, an optional item table, signature line, DEMO stamp."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4, invariant=1)  # invariant: the same bytes on every run
    width, height = A4
    c.setFillColor(colors.HexColor("#0056B3"))
    c.rect(0, height - 90, width, 90, stroke=0, fill=1)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 22)
    c.drawString(40, height - 50, title)
    c.setFont("Helvetica", 11)
    c.drawString(40, height - 72, subtitle)
    y = height - 130
    c.setFillColor(colors.HexColor("#212529"))
    for label, value in facts:
        c.setFont("Helvetica-Bold", 10)
        c.drawString(40, y, label)
        c.setFont("Helvetica", 10)
        c.drawString(170, y, str(value)[:70])
        y -= 18
    if rows:
        y -= 14
        c.setFont("Helvetica-Bold", 9)
        c.setFillColor(colors.HexColor("#6C757D"))
        for x, head in zip((40, 330, 420, 500), ("PRODUCT", "LOT", "SERIAL", "QTY")):
            c.drawString(x, y, head)
        c.setFillColor(colors.HexColor("#212529"))
        c.setFont("Helvetica", 9)
        for product, lot, serial, qty in rows[:28]:
            y -= 16
            c.drawString(40, y, str(product)[:52])
            c.drawString(330, y, str(lot)[:14])
            c.drawString(420, y, str(serial)[:14])
            c.drawRightString(530, y, str(qty))
    c.setStrokeColor(colors.HexColor("#ADB5BD"))
    c.line(40, 110, 250, 110)
    c.line(330, 110, 540, 110)
    c.setFont("Helvetica", 9)
    c.setFillColor(colors.HexColor("#6C757D"))
    c.drawString(40, 96, "Received by — name and signature")
    c.drawString(330, 96, "Date and hospital stamp")
    c.saveState()
    c.translate(width / 2, height / 2)
    c.rotate(35)
    c.setFillColor(colors.Color(0.86, 0.21, 0.27, alpha=0.12))
    c.setFont("Helvetica-Bold", 120)
    c.drawCentredString(0, 0, "DEMO")
    c.restoreState()
    c.showPage()
    c.save()
    return buffer.getvalue()


class Command(BaseCommand):
    help = "Demo surgery use, lot expiry and a document trail for 3PL Consignment."

    def add_arguments(self, parser):
        parser.add_argument("--usage", action="store_true",
                            help="surgery use and lot expiry only")
        parser.add_argument("--documents", action="store_true",
                            help="the delivery notes, proofs of delivery, usage forms and invoices only")
        parser.add_argument("--salespeople", action="store_true",
                            help="the DEMO salesperson roster — hands every account to a made-up person, "
                                 "replacing the real owners; for an empty database only")
        parser.add_argument("--flush", action="store_true", help="remove everything this command made")

    def handle(self, *args, **options):
        if options["flush"]:
            return self.flush()
        chosen = {part: options[part] for part in ("usage", "documents", "salespeople")}
        if not any(chosen.values()):  # the safe fill: everything but the salespeople
            chosen["usage"] = chosen["documents"] = True

        if chosen["salespeople"]:
            self.stdout.write(self.style.WARNING(
                "--salespeople replaces the real account owners with demo people. "
                "Run `manage.py threepl_load_salespeople` afterwards to put the real ones back."))
            with transaction.atomic():
                reps = self.salespeople()
                handed = self.assign(reps)
            people = Salesperson.objects.filter(email__iendswith="@" + DEMO_DOMAIN).count()
            self.stdout.write(self.style.SUCCESS(
                f"{people} demo salespeople across {len(reps) - 1} countries; {handed} account(s) handed over."))

        if chosen["usage"]:
            with transaction.atomic():
                dated = self.expiries()
                used, voided = self.usage()
            self.stdout.write(self.style.SUCCESS(
                f"{used} surgery use entry/entries ({voided} of them voided); {dated} lot expiry date(s)."))

        if chosen["documents"]:
            with transaction.atomic():
                notes, days = self.documents()
            self.stdout.write(self.style.SUCCESS(
                f"{notes} demo delivery note / proof of delivery file(s); {days} demo usage form / invoice file(s)."))

    # ── Salespeople ─────────────────────────────────────────────────────
    def countries(self):
        return sorted({c for c in Consignee.objects.values_list("country", flat=True) if c})

    def person(self, name, phone, country, role):
        person = Salesperson.objects.filter(name__iexact=name).first() or Salesperson(name=name)
        person.email = person.email or _email(name)
        person.phone = person.phone or phone
        person.country = country
        person.role = role
        person.is_active = True
        person.save()
        return person

    def salespeople(self):
        """{country: [reps]} — the head and reps of every country that has hospitals, and the regional rep."""
        reps = {}
        for country in self.countries():
            head, crew = ROSTER.get(country, ((f"{country} Head of Sales", ""), [(f"{country} Sales", "")]))
            self.person(*head, country, "head")
            reps[country] = [self.person(name, phone, country, "rep") for name, phone in crew]
        reps[""] = [self.person(*REGIONAL, "", "rep")]
        return reps

    def assign(self, reps):
        """Hand every account to a rep of its country, biggest accounts first, round robin."""
        units = Counter()
        country_of = {}
        for line in ShipmentLine.objects.filter(is_current=True).select_related("consignee"):
            units[line.consignee.display_name] += line.quantity
            country_of.setdefault(line.consignee.display_name, line.consignee.country)
        handed = 0
        turn = Counter()
        for hospital, _ in sorted(units.items(), key=lambda kv: (-kv[1], kv[0])):
            crew = reps.get(country_of[hospital]) or reps[""]
            person = crew[turn[country_of[hospital]] % len(crew)]
            turn[country_of[hospital]] += 1
            # A hospital's ship history starts at its first shipment; the assignment does too.
            first = ShipmentLine.objects.filter(consignee__display_name=hospital).order_by("ship_date") \
                .values_list("ship_date", flat=True).first()
            _, changed = masters.assign(hospital, person, since=first)
            handed += changed
        return handed

    # ── Lot expiry ──────────────────────────────────────────────────────
    def expiries(self):
        """An expiry date for every shipped lot that has none. Left as the 3PL report would carry it."""
        today = timezone.localdate()
        known = set(LotExpiry.objects.values_list("item_code", "lot"))
        shipped = set(ShipmentLine.objects.filter(is_current=True).values_list("item_code", "lot"))
        dated = 0
        for item_code, lot in sorted(shipped - known):
            # updated_by stays empty — that is what tells a demo expiry from an uploaded one.
            stock.save_lot_expiry(item_code, lot, _demo_expiry(item_code, lot, today), "report", None)
            dated += 1
        return dated

    # ── Surgery use ─────────────────────────────────────────────────────
    def usage(self):
        """Record the planned surgery use that is not on file yet."""
        today = timezone.localdate()
        lines = list(ShipmentLine.objects.filter(is_current=True).select_related("consignee"))
        # Plan against the stock as it stands WITHOUT this command's own entries, so
        # every run plans the same days and only the missing ones are written.
        theirs = [c for c in Consumption.objects.filter(voided=False).select_related("consignee")
                  if not c.patient_reference.startswith(CASE_PREFIX)]
        plan = self.plan(stock.build_ledger(lines, theirs), today)
        on_file = set(Consumption.objects.filter(patient_reference__startswith=CASE_PREFIX)
                      .values_list("patient_reference", flat=True))
        consignees = {}
        made = voided = 0
        for use in plan:
            if use.ref in on_file:
                continue
            if use.hospital not in consignees:
                consignees[use.hospital] = stock._group_consignee(use.hospital)
            is_void = use.ref.endswith("-V")
            entry = Consumption.objects.create(
                consignee=consignees[use.hospital],
                item_code=use.item_code,
                item_description=use.description,
                lot=use.lot,
                serial_number=use.serial,
                quantity=use.quantity,
                consumption_date=use.day,
                patient_reference=use.ref,
                notes=CASE_NOTES[_spread("note|" + use.ref, 0, len(CASE_NOTES) - 1)],
                voided=is_void,
                void_reason=VOID_REASON if is_void else "",
            )
            # create() stamps recorded_at with now; a use was written up on the day.
            written = timezone.make_aware(datetime.combine(
                use.day, time(_spread("hour|" + use.ref, 8, 18), _spread("min|" + use.ref, 0, 59))))
            Consumption.objects.filter(pk=entry.pk).update(
                recorded_at=written, voided_at=written + timedelta(days=1) if is_void else None)
            made += 1
            voided += is_void
        return made, voided

    def plan(self, ledger, today):
        """[Use] for every hospital — the same list on every run, and never more than is on hand.

        A hospital uses a quarter to a half of what it holds, on weekdays, one
        to three items a day, oldest stock first. A unit can only be used on or
        after the day it arrived, so shipped − used = on hand still holds.
        """
        plan = []
        for hospital in sorted({key[0] for key in ledger.lots}):
            units = []  # (arrival, item_code, lot, description, serial) — one entry per unit on hand
            for lot in ledger.for_hospital(hospital):
                units += [(when, lot.item_code, lot.lot, lot.item_description, serial)
                          for serial, when in lot.serials.items()]
                for when, quantity in lot.batches:
                    units += [(when, lot.item_code, lot.lot, lot.item_description, "")] * quantity
            if not units:
                continue
            units.sort(key=lambda unit: (unit[0], unit[1], unit[2], unit[4]))
            spent = [False] * len(units)
            target = max(1, round(len(units) * _spread(f"share|{hospital}", *USE_SHARE) / 100))
            # Surgery days are spaced so the target is within reach: a busy
            # account operates more often, not in ever bigger batches.
            span = max(round((today - units[0][0]).days * WEEKDAYS), 1)
            pace = max(1, round(target / (sum(USE_PER_DAY) / 2)))  # surgery days it needs
            gap = max(USE_GAP_MIN, span // pace)
            taken = 0
            day = _weekday(units[0][0] + timedelta(days=_spread(f"first|{hospital}", *FIRST_USE_AFTER)))
            while day <= today and taken < target:
                room = min(_spread(f"items|{hospital}|{day}", *USE_PER_DAY), target - taken)
                picked = Counter()
                for index, unit in enumerate(units):
                    if not room:
                        break
                    if spent[index] or unit[0] > day:
                        continue
                    spent[index] = True
                    picked[(unit[1], unit[2], unit[3], unit[4])] += 1
                    taken += 1
                    room -= 1
                # Loose units of one lot used on one day are one entry; a serial is its own.
                for seq, ((item_code, lot, description, serial), quantity) in enumerate(sorted(picked.items()), 1):
                    plan.append(Use(hospital, day, item_code, lot, description, serial, quantity,
                                    f"{CASE_PREFIX}{_case_code(hospital)}-{day:%y%m%d}-{seq}"))
                day = _weekday(day + timedelta(days=_spread(
                    f"gap|{hospital}|{day}", max(USE_GAP_MIN, gap - USE_GAP_JITTER), gap + USE_GAP_JITTER)))
        # A real month has a few entries put right. A voided entry holds no stock,
        # so these are twins of planned ones and the balance is untouched.
        mistakes = sorted(plan, key=lambda use: _digest("void|" + use.ref))[:min(VOIDED, max(1, len(plan) // 3))]
        return plan + [use._replace(ref=use.ref + "-V") for use in mistakes]

    # ── Documents ───────────────────────────────────────────────────────
    def documents(self):
        today = timezone.localdate()
        on_file = set(Document.objects.filter(original_filename__startswith=PREFIX)
                      .values_list("original_filename", flat=True))
        notes = {}
        for line in ShipmentLine.objects.filter(is_current=True).select_related("consignee").order_by("row_number"):
            note = notes.setdefault(line.delivery_note, {"line": line, "rows": []})
            note["rows"].append((line.item_description, line.lot, line.serial_number or "—", line.quantity))
        pods = 0
        for dn, note in notes.items():
            line = note["line"]
            facts = [("Delivery note", dn), ("Shipment ID", line.shipment_id), ("Hospital", line.consignee.display_name),
                     ("Ship date", f"{line.ship_date:%d.%m.%Y}")]
            # The 3PL's delivery note comes with the consignment fill-up, so almost every note has one.
            dn_name = f"{PREFIX}DN_{dn}.pdf"
            if dn_name not in on_file and _stable("dn" + dn, 95):
                body = _pdf("Delivery note", "3PL partner · consignment fill-up · demo document", facts, note["rows"])
                pods += len(documents.attach_to_note(dn, "dn", [(dn_name, "application/pdf", body)], None))
            name = f"{PREFIX}POD_{dn}.pdf"
            if line.is_return or name in on_file or line.ship_date > today - timedelta(days=POD_AFTER_DAYS):
                continue
            if not _stable(dn, 85):  # a few older notes are still chasing their POD
                continue
            body = _pdf("Proof of delivery", f"Delivery note {dn} · demo document",
                        [*facts, ("Delivered", f"{line.ship_date + timedelta(days=2):%d.%m.%Y}")], note["rows"])
            pods += len(documents.attach_to_note(dn, "pod", [(name, "application/pdf", body)], None))

        days = {}
        for use in Consumption.objects.filter(voided=False).select_related("consignee"):
            day = days.setdefault((use.consignee.display_name, use.consumption_date), [])
            day.append((use.item_description, use.lot, use.serial_number or "—", use.quantity))
        files = 0
        for (hospital, when), rows in sorted(days.items()):
            facts = [("Hospital", hospital), ("Day of surgery", f"{when:%d.%m.%Y}"), ("Units used", sum(r[3] for r in rows))]
            stem = f"{_slug(hospital)}_{when:%Y%m%d}"
            usage_name = f"{PREFIX}USAGE_{stem}.pdf"
            used_form = usage_name in on_file or _stable(stem, 85)
            if usage_name not in on_file and used_form:
                body = _pdf("Usage form", f"{hospital} · {when:%d.%m.%Y} · demo document", facts, rows)
                files += len(documents.attach_to_days(hospital, [when], "usage", [(usage_name, "application/pdf", body)], None))
            invoice_name = f"{PREFIX}INV_{stem}.pdf"
            # A day is invoiced once its usage form / PO is in, never before.
            if used_form and invoice_name not in on_file and when <= today - timedelta(days=INVOICE_AFTER_DAYS):
                body = _pdf("Sales invoice", f"{hospital} · {when:%d.%m.%Y} · demo document",
                            [*facts, ("Invoice no.", f"DEMO-{when:%y%m%d}-{_slug(hospital)[:6].upper()}")], rows)
                files += len(documents.attach_to_days(hospital, [when], "invoice", [(invoice_name, "application/pdf", body)], None))
        return pods, files

    # ── Undo ────────────────────────────────────────────────────────────
    @transaction.atomic
    def flush(self):
        docs, _ = Document.objects.filter(original_filename__startswith=PREFIX).delete()
        uses, _ = Consumption.objects.filter(patient_reference__startswith=CASE_PREFIX).delete()
        # Only this command leaves an expiry from the "3PL report" with nobody behind it.
        dated, _ = LotExpiry.objects.filter(source="report", updated_by__isnull=True).delete()
        demo = Salesperson.objects.filter(email__iendswith="@" + DEMO_DOMAIN)
        rows, _ = AccountSalesperson.objects.filter(salesperson__in=demo).delete()
        people, _ = demo.delete()
        self.stdout.write(self.style.SUCCESS(
            f"Removed {docs} demo document row(s), {uses} surgery use entry/entries, {dated} lot expiry date(s), "
            f"{rows} assignment row(s) and the demo salespeople ({people} rows)."))
