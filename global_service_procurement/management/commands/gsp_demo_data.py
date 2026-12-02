"""
Demo data for the Global Service Procurement module.

    python manage.py gsp_demo_data                 # users + both registers
    python manage.py gsp_demo_data --users         # the User Master only
    python manage.py gsp_demo_data --months 18     # a longer trend line
    python manage.py gsp_demo_data --flush         # remove everything it made

A management command rather than a migration, following
grocery_stock/management/commands/grocery_demo_data.py: it never runs on a
real deployment by accident, and it can be undone.

SAFE TO RE-RUN
Every row is written with update_or_create against the same natural key the
upload uses — Collective Number for a user, (PR No., PO No., Short Text) for a
Domestic row, (PO No., Short Text) for a Subsidiaries one — and the generator
is seeded, so a second run rewrites the same rows instead of doubling them.
That also means it exercises the upload's own upsert path, which is worth
knowing works before anyone trusts it with a real sheet.

WHAT THE NUMBERS ARE FOR
The dashboards are the point of this module, so the data is shaped to make
them legible rather than to look random:

  * spread over the last twelve months, so the trend chart has a shape
  * a long tail of vendors under a few large ones, so "Top 10" means something
  * savings that vary by head — Manpower negotiates hard, Utilities barely at
    all — so the head-wise and Coll. No. breakdowns differ from each other
  * Coll. No. drawn from the User Master, so signing in as one of those people
    demonstrates the row-level access rule with real rows behind it
  * a handful of foreign-currency rows on both sheets, so the (INR) columns
    are visibly doing conversion work rather than repeating the plain ones

Every derived figure is computed, never invented: Saving/Unit is the
difference of the two INR rates, Total Saving is that times quantity, and
Saving in % is Total Saving over Total Order Value (INR) — the same formula
the dashboard cards use, so a row and the card above it agree.
"""
import datetime as dt
import io
import math
import random
from decimal import Decimal, ROUND_HALF_UP

from django.core.management.base import BaseCommand, OutputWrapper
from django.db import transaction
from django.utils import timezone

from global_service_procurement.models import (
    GspDomesticPurchase,
    GspSubsidiariesPurchase,
    GspUserMaster,
    GspUserRole,
)

SEED = 20260907

# ── User Master — the twenty people from the reference list ─────────────────
#
# Reproduced exactly as supplied, including the two quirks worth knowing about
# before anyone treats this table as clean:
#   * Gireesh Patel's Collective Number is literally "G\B".
#   * Hetakshi Patel (HK) and Hetal Keyur Patel (HKP) share one e-mail, so
#     that address resolves to HK — see roles.user_master_row.
USERS = [
    ("Anees Ali", "AA", "anees.ali@merillife.com"),
    ("Gautam Kaushal", "GK", "gautam.kaushal@merillife.com"),
    ("Gireesh Patel", "G\\B", "gireesh.patel@merillife.com"),
    ("Hetakshi Patel", "HK", "hetakshi.patel@merillife.com"),
    ("Hetal Keyur Patel", "HKP", "hetakshi.patel@merillife.com"),
    ("Komal Ghumare", "KG", "komal.ghumare@merillife.com"),
    ("Krupal Vinod", "KV", "krupal.vinod@merillife.com"),
    ("Pankaj Akhare", "PA", "pankaj.akhare@merillife.com"),
    ("Pooja Suryakar", "PRS", "pooja.suryakar@merillife.com"),
    ("Pritesh Mishra", "PM", "pritesh.mishra@merillife.com"),
    ("Riyaz Thobhani", "RT", "riyaz.thobhani@merillife.com"),
    ("Rohit Yadav", "RY", "rohit.yadav@merillife.com"),
    ("Samruddhi Shirvalkar", "SS", "samruddhi.shirvalkar@merillife.com"),
    ("Sheetal Oza", "SO", "sheetal.oza@merillife.com"),
    ("Shefali Tawde", "SH", "shefali.tawde@merillife.com"),
    ("Shreyas Chanekar", "SC", "shreyas.chanekar@merillife.com"),
    ("Soham Patel", "SAP", "soham.patel@merillife.com"),
    ("Sunny Bhonsle", "SB", "sunny.bhonsle@merillife.com"),
    ("Suyash Desai", "SD", "suyash.desai@merillife.com"),
    ("Vidhi Desai", "VD", "vidhi.desai@merillife.com"),
]

# ── Domestic Purchase reference data ────────────────────────────────────────

CLIENTS = [
    ("Meril Life Sciences", 40),
    ("Meril Diagnostics", 20),
    ("Meril Endo Surgery", 15),
    ("Meril Healthcare", 15),
    ("Meril Medical Innovations", 10),
]

# head -> (weight, typical saving band, commodity, the services bought under it)
#
# The saving band is what makes the head-wise chart worth looking at: manpower
# and printing are competitively tendered, utilities and statutory fees are
# not, and the dashboard should show that difference rather than one flat rate.
HEADS = {
    "Manpower": (16, (0.09, 0.22), "Contract Staffing", [
        "Housekeeping deployment — 14 staff, Vapi plant",
        "Security manpower — 9 guards, three shifts",
        "Warehouse loaders on call-off, monthly",
        "Data entry operators, 6 seats",
    ]),
    "Marketing": (14, (0.07, 0.19), "Brand & Events", [
        "Annual sales conference — AV and stage",
        "Exhibition stall fabrication, 6x3 m",
        "Product brochure design and artwork",
        "Digital campaign — three months",
        "Doctor engagement meet, Ahmedabad",
    ]),
    "IT & Software": (13, (0.05, 0.17), "IT Services", [
        "Endpoint antivirus renewal, 400 seats",
        "SAP basis support — quarterly retainer",
        "Firewall AMC and rule review",
        "Cloud backup, 12 TB annual",
        "Laptop rental, 25 units, 11 months",
    ]),
    "Logistics": (12, (0.06, 0.16), "Freight & Transport", [
        "Surface freight, Vapi to Chennai lane",
        "Cold chain movement, 2-8 degC, monthly",
        "Container handling and CFS charges",
        "Last-mile delivery, west zone",
    ]),
    "Facilities": (11, (0.08, 0.20), "Facility Management", [
        "HVAC preventive maintenance contract",
        "DG set AMC — 3 units, 500 kVA",
        "Pest control, quarterly, all blocks",
        "Landscaping and horticulture, annual",
    ]),
    "Travel": (9, (0.04, 0.13), "Travel Management", [
        "Corporate hotel rate contract, Mumbai",
        "Airport transfers, monthly billing",
        "Domestic air travel desk fee",
    ]),
    "R&D Services": (8, (0.05, 0.15), "Laboratory Services", [
        "Biocompatibility testing, ISO 10993 panel",
        "Sterilisation validation study",
        "Equipment calibration — 40 instruments",
        "Stability chamber qualification",
    ]),
    "HR & Training": (7, (0.06, 0.18), "Training & Development", [
        "Leadership development programme, 2 batches",
        "Statutory compliance training, e-module",
        "Pre-employment background verification, 120 checks",
    ]),
    "Legal & Compliance": (6, (0.02, 0.09), "Professional Services", [
        "Trademark filing and prosecution",
        "Contract review retainer, quarterly",
        "Regulatory dossier consulting",
    ]),
    "Utilities": (4, (0.00, 0.04), "Utilities", [
        "Industrial water supply, monthly",
        "Effluent treatment charges",
        "Bulk LPG supply, plant canteen",
    ]),
}

# Vendors per head. The first is the incumbent and wins most of the volume,
# which is what gives the Top 10 chart a head rather than ten equal bars.
VENDORS = {
    "Manpower": ["Sparsh Facility Services Pvt Ltd", "Krystal Integrated Services",
                 "Updater Services Ltd", "Silverline Manpower, Vapi"],
    "Marketing": ["Bright Media Services Pvt Ltd", "Encompass Events Pvt Ltd",
                  "Percept Live Media", "Adroit Signage & Fabrication",
                  "Studio Nine Creatives"],
    "IT & Software": ["Softcell Technologies Ltd", "Redington India Ltd",
                      "Inspira Enterprise India", "Netcon Technologies",
                      "Orbit Infotech, Surat"],
    "Logistics": ["TCI Freight Ltd", "Gati-KWE Pvt Ltd", "Snowman Logistics Ltd",
                  "Balmer Lawrie & Co Ltd", "Vapi Roadlines"],
    "Facilities": ["Voltas Ltd — Service Division", "Blue Star Engineering",
                   "Pest Control India Pvt Ltd", "Greenscape Horticulture"],
    "Travel": ["FCM Travel Solutions", "Thomas Cook India Ltd",
               "Riya Travel & Tours"],
    "R&D Services": ["SGS India Pvt Ltd", "Intertek India Pvt Ltd",
                     "Bureau Veritas India", "Nucleus Life Sciences Labs"],
    "HR & Training": ["Dale Carnegie India", "AuthBridge Research Services",
                      "Skillmine Learning LLP"],
    "Legal & Compliance": ["Khaitan & Co", "Lakshmikumaran & Sridharan",
                           "Anand and Anand"],
    "Utilities": ["GIDC Vapi Notified Area", "Vapi Waste & Effluent Management",
                  "Hindustan Petroleum Corporation Ltd"],
}

UOM = ["AU", "NOS", "MON", "HR", "SET", "LOT"]

# Foreign-currency rows on the Domestic sheet exist — an Indian entity buying a
# software subscription is billed in dollars — so the (INR) columns have work
# to do. Rates are round enough to check by hand.
DOM_CURRENCIES = [("INR", Decimal("1"), 84), ("USD", Decimal("83.40"), 10),
                  ("EUR", Decimal("90.15"), 6)]

YES_NO = ["Yes", "No"]

REMARKS = [
    "Three comparative quotes obtained",
    "Rate benchmarked against last year's contract",
    "Single source — incumbent, contract extended",
    "Reverse auction conducted",
    "Negotiated in two rounds",
    "",
]

APPROVAL_REMARKS = ["Approved", "Approved with conditions",
                    "Approved — release in phases", ""]

# ── Subsidiaries Purchase reference data ────────────────────────────────────

# country -> (weight, currency, exchange rate to INR)
COUNTRIES = [
    ("Germany", 16, "EUR", Decimal("90.15")),
    ("Brazil", 13, "BRL", Decimal("15.20")),
    ("United States", 13, "USD", Decimal("83.40")),
    ("Turkey", 11, "TRY", Decimal("2.44")),
    ("Russia", 10, "RUB", Decimal("0.89")),
    ("United Arab Emirates", 9, "AED", Decimal("22.71")),
    ("Italy", 8, "EUR", Decimal("90.15")),
    ("South Africa", 8, "ZAR", Decimal("4.52")),
    ("Poland", 6, "PLN", Decimal("20.90")),
    ("Thailand", 6, "THB", Decimal("2.32")),
]

SUB_PRODUCTS = [
    ("Packaging Film", "Laminated film 120 micron", "MTR", (2000, 18000)),
    ("Printed Cartons", "Folding carton, 4-colour", "NOS", (5000, 40000)),
    ("Product Labels", "Self-adhesive label roll", "NOS", (10000, 90000)),
    ("Warehousing Service", "Bonded storage, per pallet month", "PLT", (60, 900)),
    ("Freight Forwarding", "Air freight consolidation", "KG", (200, 4000)),
    ("Sterile Pouches", "Tyvek pouch, medical grade", "NOS", (3000, 30000)),
    ("Calibration Service", "Instrument calibration, annual", "NOS", (10, 120)),
    ("IT Support Contract", "Managed desktop support", "MON", (6, 24)),
    ("Marketing Collateral", "Congress booth graphics", "SET", (1, 12)),
    ("Courier Service", "Express document courier", "NOS", (100, 2200)),
]

SUB_VENDORS = {
    "Germany": ["Rhein Verpackung GmbH", "Bayer Logistik AG", "Hoffmann Medizintechnik"],
    "Brazil": ["Embalagens Paulista Ltda", "TransRio Logistica SA"],
    "United States": ["Midwest Medical Packaging Inc", "Cardinal Freight Systems",
                      "Bluegrass Label Co"],
    "Turkey": ["Marmara Ambalaj AS", "Anadolu Lojistik Ltd"],
    "Russia": ["Volga Upakovka OOO", "SibTrans Logistics"],
    "United Arab Emirates": ["Gulf Pack Trading LLC", "Jebel Ali Freight Services"],
    "Italy": ["Imballaggi Lombardi SRL", "Adriatica Logistica SpA"],
    "South Africa": ["Cape Pack Solutions Pty", "Highveld Distribution Pty"],
    "Poland": ["Wisla Opakowania Sp z oo", "Krakow Logistyka SA"],
    "Thailand": ["Siam Packaging Co Ltd", "Bangkok Med Supplies Ltd"],
}


def money(value):
    """Round to the 4 decimal places the model stores."""
    return Decimal(value).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def percent(value):
    return Decimal(value).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def weighted(rng, pairs):
    """Pick from [(value, weight), ...]."""
    values = [p[0] for p in pairs]
    weights = [p[1] for p in pairs]
    return rng.choices(values, weights=weights, k=1)[0]


def order_value(rng, low, high):
    """
    A plausible order value between ``low`` and ``high`` rupees.

    Log-uniform, not uniform. Real purchase registers are mostly small orders
    with a few large ones; a uniform draw between forty thousand and nine
    million makes the median four and a half million, which turns every chart
    into a row of near-identical bars and inflates the totals to nonsense.
    Drawing the exponent instead puts the median near the geometric mean and
    gives the long tail the Top 10 chart is supposed to show.
    """
    return Decimal(int(math.exp(rng.uniform(math.log(low), math.log(high)))))


def month_label(date):
    """"Apr-26" — the spelling the source sheets use for the Month column."""
    return date.strftime("%b-%y")


class Command(BaseCommand):
    help = "Create (or remove) demo data for the Global Service Procurement module."

    def add_arguments(self, parser):
        parser.add_argument("--flush", action="store_true",
                            help="Delete all demo data instead of creating it.")
        parser.add_argument("--users", action="store_true",
                            help="Create the User Master only — no purchase rows.")
        parser.add_argument("--months", type=int, default=12,
                            help="How many months back to spread the data (default 12).")
        parser.add_argument("--domestic", type=int, default=260,
                            help="Domestic Purchase rows to create (default 260).")
        parser.add_argument("--subsidiaries", type=int, default=150,
                            help="Subsidiaries Purchase rows to create (default 150).")

    def handle(self, *args, **options):
        # Honour --verbosity 0. The progress lines below are the point of the
        # command when a person runs it and pure noise when a test does, and
        # swapping the stream is less invasive than guarding thirty writes.
        if not options.get("verbosity", 1):
            self.stdout = OutputWrapper(io.StringIO())

        if options["flush"]:
            return self._flush()

        rng = random.Random(SEED)
        today = timezone.localdate()

        with transaction.atomic():
            self.stdout.write(self.style.MIGRATE_HEADING("User Master"))
            coll_numbers = self._users()

            if options["users"]:
                self.stdout.write(self.style.SUCCESS(
                    "\nUser Master created. Re-run without --users for the registers."))
                return

            self.stdout.write(self.style.MIGRATE_HEADING("\nDomestic Purchase"))
            self._domestic(rng, today, options["months"], options["domestic"],
                           coll_numbers)

            self.stdout.write(self.style.MIGRATE_HEADING("\nSubsidiaries Purchase"))
            self._subsidiaries(rng, today, options["months"],
                               options["subsidiaries"])

        self._summary()

    # ── User Master ─────────────────────────────────────────────────────────

    def _users(self):
        """
        The twenty people, upserted on Collective Number — the same key the
        upload uses.

        Everyone is created as a Coll. No. User. Nobody is made an admin here:
        module administrators belong in the GSP-Admin group, and quietly
        granting one through demo data is exactly the kind of surprise a demo
        dataset should not spring on a shared environment.
        """
        for name, collective_number, email in USERS:
            GspUserMaster.all_objects.update_or_create(
                collective_number=collective_number,
                defaults={
                    "name": name,
                    "email_id": email,
                    "role": GspUserRole.USER,
                    "is_deleted": False,
                    "deleted_at": None,
                    "deleted_by": None,
                },
            )
        self.stdout.write("  users       {}".format(len(USERS)))
        return [u[1] for u in USERS]

    # ── Domestic Purchase ───────────────────────────────────────────────────

    def _domestic(self, rng, today, months, count, coll_numbers):
        head_names = [(h, HEADS[h][0]) for h in HEADS]
        name_by_coll = {c: n for n, c, _ in USERS}

        created = updated = 0
        for index in range(1, count + 1):
            head = weighted(rng, head_names)
            _, saving_band, commodity, texts = HEADS[head]

            # Vendors are weighted so the incumbent (first in the list) takes
            # roughly half the head's spend.
            vendor_list = VENDORS[head]
            vendor = weighted(
                rng, [(v, 50 if i == 0 else 50 // (len(vendor_list) - 1 or 1))
                      for i, v in enumerate(vendor_list)])

            po_date = today - dt.timedelta(days=rng.randint(0, months * 30))
            released_on = po_date - dt.timedelta(days=rng.randint(1, 10))
            received_on = released_on - dt.timedelta(days=rng.randint(1, 4))
            pr_date = received_on - dt.timedelta(days=rng.randint(1, 3))

            currency, exch_rate = weighted(
                rng, [((code, rate), weight)
                      for code, rate, weight in DOM_CURRENCIES])

            qty = Decimal(rng.choice([1, 1, 1, 2, 3, 4, 6, 12, 25, 50, 100]))
            saving_fraction = Decimal(str(round(rng.uniform(*saving_band), 4)))

            # Work backwards from what the order is worth rather than forwards
            # from a unit rate. Picking a rate and a quantity independently
            # produces a hundred units at nine lakh each — arithmetically fine,
            # commercially absurd. Fixing the order value and dividing keeps
            # every row's rate sensible for its quantity.
            negotiate_rate_in_inr = money(order_value(rng, 40_000, 9_000_000) / qty)
            initial_rate_inr = money(
                negotiate_rate_in_inr / (Decimal("1") - saving_fraction))

            negotiate_rate = money(negotiate_rate_in_inr / exch_rate)
            initial_rate = money(initial_rate_inr / exch_rate)
            total_order_value = money(negotiate_rate * qty)
            total_order_value_inr = money(negotiate_rate_in_inr * qty)
            saving_per_unit_inr = money(initial_rate_inr - negotiate_rate_in_inr)
            total_saving_inr = money(saving_per_unit_inr * qty)
            # The card's formula, per row, so a row and the card agree.
            saving_in_percent = percent(
                total_saving_inr / total_order_value_inr * 100
                if total_order_value_inr else 0)

            coll_no = rng.choice(coll_numbers)
            pr_no = "PR-{}{:05d}".format(pr_date.year, index)
            po_no = "PO-{}{:05d}".format(po_date.year, index)
            short_text = rng.choice(texts)

            _, was_created = GspDomesticPurchase.all_objects.update_or_create(
                pr_no=pr_no, po_no=po_no, short_text=short_text,
                defaults={
                    "client": weighted(rng, CLIENTS),
                    "pr_date": pr_date,
                    "received_on": received_on,
                    "released_on": released_on,
                    "coll_no": coll_no,
                    "head": head,
                    # Amended Head is usually the same; occasionally a buy is
                    # reclassified after release, which is what the column is
                    # there to record.
                    "amended_head": (head if rng.random() > 0.12
                                     else weighted(rng, head_names)),
                    "product_service": commodity,
                    "po_date": po_date,
                    "month": month_label(po_date),
                    "vendor": vendor,
                    "order_qty": money(qty),
                    "uom": rng.choice(UOM),
                    "currency": currency,
                    "exch_rate": money(exch_rate),
                    "initial_rate": initial_rate,
                    "initial_rate_inr": initial_rate_inr,
                    "negotiate_rate": negotiate_rate,
                    "negotiate_rate_in_inr": negotiate_rate_in_inr,
                    "total_order_value": total_order_value,
                    "total_order_value_inr": total_order_value_inr,
                    "saving_per_unit_inr": saving_per_unit_inr,
                    "total_saving_inr": total_saving_inr,
                    "saving_in_percent": saving_in_percent,
                    "nego_by_purchase": "Yes" if saving_fraction > 0 else "No",
                    "potential_for_future": rng.choice(YES_NO),
                    "exact_comodity": commodity,
                    "regularization": "No" if rng.random() > 0.15 else "Yes",
                    "remark_1": rng.choice(REMARKS),
                    "addl_remark": "" if rng.random() > 0.25 else
                                   "Rate held for the full contract term",
                    "nego_by": name_by_coll.get(coll_no, ""),
                    "apprv_remark": rng.choice(APPROVAL_REMARKS),
                    "is_deleted": False,
                    "deleted_at": None,
                    "deleted_by": None,
                },
            )
            created += 1 if was_created else 0
            updated += 0 if was_created else 1

        self.stdout.write("  rows        {} created, {} refreshed".format(
            created, updated))

    # ── Subsidiaries Purchase ───────────────────────────────────────────────

    def _subsidiaries(self, rng, today, months, count):
        created = updated = 0
        for index in range(1, count + 1):
            country, _, currency, exch_rate = weighted(
                rng, [(c, c[1]) for c in COUNTRIES])

            product_name, short_text, uom, qty_band = rng.choice(SUB_PRODUCTS)
            vendor = rng.choice(SUB_VENDORS[country])

            po_date = today - dt.timedelta(days=rng.randint(0, months * 30))
            qty = Decimal(rng.randint(*qty_band))

            # Subsidiary buys are smaller and negotiated less hard than the
            # domestic ones — the two dashboards should not look identical.
            # Same reasoning as the Domestic generator: fix the order value,
            # then divide by quantity, so ninety thousand labels do not each
            # cost four hundred euros.
            saving_fraction = Decimal(str(round(rng.uniform(0.02, 0.16), 4)))
            negotiate_rate_inr = money(order_value(rng, 20_000, 2_500_000) / qty)
            initial_rate_inr = money(
                negotiate_rate_inr / (Decimal("1") - saving_fraction))

            negotiate_rate = money(negotiate_rate_inr / exch_rate)
            initial_rate = money(initial_rate_inr / exch_rate)
            total_order_value = money(negotiate_rate * qty)
            total_order_value_inr = money(negotiate_rate_inr * qty)
            saving_per_unit_inr = money(initial_rate_inr - negotiate_rate_inr)
            total_saving_inr = money(saving_per_unit_inr * qty)
            saving_in_percent = percent(
                total_saving_inr / total_order_value_inr * 100
                if total_order_value_inr else 0)

            po_no = "SPO-{}{:05d}".format(po_date.year, index)

            _, was_created = GspSubsidiariesPurchase.all_objects.update_or_create(
                po_no=po_no, short_text=short_text,
                defaults={
                    "sr_no": index,
                    "country": country,
                    "product_name": product_name,
                    "po_date": po_date,
                    "month": month_label(po_date),
                    "vendor": vendor,
                    "order_qty": money(qty),
                    "uom": uom,
                    "currency": currency,
                    "exch_rate": money(exch_rate),
                    "initial_rate": initial_rate,
                    "initial_rate_inr": initial_rate_inr,
                    "negotiate_rate": negotiate_rate,
                    "negotiate_rate_inr": negotiate_rate_inr,
                    "total_order_value": total_order_value,
                    "total_order_value_inr": total_order_value_inr,
                    "saving_per_unit_inr": saving_per_unit_inr,
                    "total_saving_inr": total_saving_inr,
                    "saving_in_percent": saving_in_percent,
                    "is_deleted": False,
                    "deleted_at": None,
                    "deleted_by": None,
                },
            )
            created += 1 if was_created else 0
            updated += 0 if was_created else 1

        self.stdout.write("  rows        {} created, {} refreshed".format(
            created, updated))

    # ── Removal ─────────────────────────────────────────────────────────────

    def _flush(self):
        """
        Remove everything the command creates.

        Hard deletes through all_objects: the audit base soft-deletes by
        default, and rows left soft-deleted would still occupy their natural
        keys and block a clean re-run.

        The GSP-Admin group is left alone — it is created by migration 0002,
        not by this command, and deleting it would strip whoever is in it of
        their access.
        """
        self.stdout.write(self.style.WARNING(
            "Removing Global Service Procurement demo data…"))

        with transaction.atomic():
            for label, model in (
                ("domestic rows", GspDomesticPurchase),
                ("subsidiaries rows", GspSubsidiariesPurchase),
                ("user master", GspUserMaster),
            ):
                count = model.all_objects.count()
                model.all_objects.all().delete()
                self.stdout.write("  {:<20} {} removed".format(label, count))

        self.stdout.write(self.style.SUCCESS(
            "\nDemo data removed. The GSP-Admin group was left in place."))

    # ── Summary ─────────────────────────────────────────────────────────────

    def _summary(self):
        from global_service_procurement.services import analytics

        domestic = analytics.cards(GspDomesticPurchase.objects.all())
        subsidiaries = analytics.cards(GspSubsidiariesPurchase.objects.all())

        self.stdout.write(self.style.SUCCESS("\nDemo data ready."))
        for title, cards in (("Domestic Purchase", domestic),
                             ("Subsidiaries Purchase", subsidiaries)):
            self.stdout.write("  {}".format(title))
            self.stdout.write("    rows              : {:,}".format(cards["row_count"]))
            self.stdout.write("    total order value : Rs {:,.2f}".format(
                float(cards["total_order_value"])))
            self.stdout.write("    total saving      : Rs {:,.2f}".format(
                float(cards["total_saving"])))
            self.stdout.write("    saving in %       : {}".format(
                cards["saving_in_percent"]))

        self.stdout.write("\nOpen /gsp/ as a GSP-Admin to see the dashboards.")
        self.stdout.write(
            "To see the Coll. No. restriction, sign in as one of the User Master "
            "e-mails — for example suyash.desai@merillife.com (SD) — and you "
            "should land straight on their own records with only Coll. No. editable."
        )
        self.stdout.write(self.style.WARNING(
            "To remove: python manage.py gsp_demo_data --flush"))
