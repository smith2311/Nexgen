"""Sample data for local testing.

Dates are set relative to today so every lease bucket and every payment bucket
is populated whenever the command runs — fixed dates would drift into a single
bucket within months and the dashboard would look broken rather than empty.
"""
from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.utils import timezone

from real_estate.models import RealEstateMaster, RealEstatePayment

# (country, city, subsidiary, type, landlord, area, unit, lease offset days,
#  rent, currency, payment method)
PROPERTIES = [
    ('Germany', 'Bonn', 'Meril GmbH, Bonn', 'Office + WH',
     'Rheinweg Immobilien GmbH', 888, 'Sqm', -45, 4250, 'EUR', 'Auto-Debit'),
    ('Canada', 'Mississauga', 'Meril Life Canada Limited', 'Office',
     'Northline Property Trust', 4200, 'Sqft', 38, 6800, 'CAD',
     'Manual Transfer / Bank Transfer'),
    ('India', 'Vapi', 'Meril Life Sciences Private Limited', 'Own WH',
     'Meril Estates', 12, 'Acres', 900, None, 'INR', 'Not Applicable'),
    ('India', 'Mumbai', 'Meril Life Sciences Private Limited', 'Office',
     'Nariman Commercial LLP', 6500, 'Sqft', 122, 480000, 'INR', 'Cheque'),
    ('United States', 'Chicago', 'Meril Life Sciences USA Inc.', 'Office',
     'Lakeshore Realty Partners', 3100, 'Sqft', 214, 9200, 'USD', 'Auto-Debit'),
    ('Brazil', 'São Paulo', 'Meril Brasil Ltda.', 'WH',
     'Vila Nova Logistica SA', 1500, 'Sqm', 301, 21000, 'BRL',
     'Manual Transfer / Bank Transfer'),
    ('Poland', 'Warsaw', 'Meril Polska Sp. z o.o.', 'Office',
     'Mokotow Business Centre', 210, 'Sqm', 480, 7400, 'PLN', 'Auto-Debit'),
    ('South Africa', 'Johannesburg', 'Meril South Africa (Pty) Ltd', 'Office + WH',
     'Sandton Park Holdings', 640, 'Sqm', 640, None, '', 'Cheque'),
    ('Vietnam', 'Hanoi', 'Meril Vietnam Co. Ltd', 'Office',
     'Ba Dinh Tower JSC', 180, 'Sqm', -12, 32000000, 'VND', 'Cash'),
    ('United Kingdom', 'Manchester', 'Meril UK Limited', 'WH',
     'Trafford Industrial Estates', 2400, 'Sqft', 75, 5100, 'GBP', 'Auto-Debit'),
]

# (property index, invoice suffix, invoice offset, due offset, paid offset,
#  period, due amount, tax, vat %, other charges, status)
INVOICES = [
    (0, '0041', -75, -60, -58, "Jun'26", 4250, 'Included', 0.19, '', 'Paid'),
    (0, '0042', -40, -25, None, "Jul'26", 4250, 807.50, 0.19, 120, 'Pending'),
    (0, '0043', -8, 12, None, "Aug'26", 4250, 807.50, 0.19, '', 'Pending'),
    (1, '5510', -55, -40, -39, "Jun'26", 6800, 884, 0.13, 'Included', 'Paid'),
    (1, '5511', -20, -5, None, "Jul'26", 6800, 884, 0.13, 250, 'Pending'),
    (3, 'MUM-201', -62, -32, -30, "Jun'26", 480000, 86400, 0.18, '', 'Paid'),
    (3, 'MUM-202', -30, -2, None, "Jul'26", 480000, 86400, 0.18, 15000, 'Pending'),
    (4, 'CHI-771', -18, 14, None, "Aug'26", 9200, 'Included', None, '', 'Pending'),
    (4, 'CHI-770', -48, -18, -20, "Jul'26", 9200, 'Included', None, 400, 'Paid'),
    (5, 'SP-3390', -35, -5, None, "Jul'26", 21000, 3780, 0.18, '', 'Partially Paid'),
    (6, 'WAW-118', -25, 5, None, "Aug'26", 7400, 1702, 0.23, 'Included',
     'Pending'),
    (9, 'MAN-604', -70, -55, -55, "Jun'26", 5100, 1020, 0.20, '', 'Paid'),
    (9, 'MAN-605', -33, -3, None, "Jul'26", 5100, 1020, 0.20, 180,
     'Partially Paid'),
]


class Command(BaseCommand):
    help = 'Load sample Real Estate properties and invoices for local testing'

    def add_arguments(self, parser):
        parser.add_argument('--reset', action='store_true',
                            help='Delete existing Real Estate rows first')

    def handle(self, *args, **options):
        today = timezone.localdate()

        if options['reset']:
            # Payments first — the property foreign key is PROTECT.
            RealEstatePayment.objects.all().delete()
            RealEstateMaster.objects.all().delete()
            self.stdout.write('  Cleared existing rows.')

        created = []
        for (country, city, sub, ptype, landlord, area, unit, offset,
             rent, currency, method) in PROPERTIES:
            obj, is_new = RealEstateMaster.objects.get_or_create(
                country=country, city=city, landlord_vendor=landlord,
                defaults={
                    'subsidiary': sub, 'property_type': ptype,
                    'space_area': Decimal(str(area)) if area else None,
                    'unit': unit,
                    'lease_end_date': today + timedelta(days=offset),
                    'monthly_rent': Decimal(str(rent)) if rent else None,
                    'currency': currency, 'payment_method': method,
                })
            created.append(obj)
            if is_new:
                self.stdout.write('  + {}'.format(obj))

        made = 0
        for (idx, suffix, inv_off, due_off, paid_off, period, due, tax, vat,
             other, status) in INVOICES:
            prop = created[idx]
            invoice_no = 'INV-{}-{}'.format(today.year, suffix)
            if RealEstatePayment.objects.filter(vendor=prop,
                                                invoice_no=invoice_no).exists():
                continue

            RealEstatePayment.objects.create(
                vendor=prop, country=prop.country, city=prop.city,
                invoice_no=invoice_no,
                invoice_date=today + timedelta(days=inv_off),
                payment_due_date=today + timedelta(days=due_off),
                payment_date=(today + timedelta(days=paid_off)
                              if paid_off is not None else None),
                rent_period=period,
                due_amount=Decimal(str(due)),
                tax_raw=str(tax), vat_percent=Decimal(str(vat)) if vat else None,
                other_charges_raw=str(other),
                currency=prop.currency or 'EUR',
                payment_status=status,
                remarks='Office Rent + Kitchen + Parking',
            )
            made += 1

        self.stdout.write(self.style.SUCCESS(
            'Real Estate demo data ready — {} properties, {} invoices.'.format(
                len(created), made)))
