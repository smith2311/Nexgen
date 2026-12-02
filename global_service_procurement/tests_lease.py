"""
Global Service Procurement — Lease Management tests
─────────────────────────────────────────────────────────────────────────────
The workbooks here are built in memory but reproduce every quirk of the
reference file (ORIX MIZZO SHEET.xlsx): a totals row above the header, the
header on row 2 (ORIX) or row 3 (MIZZO), one sheet per financial year, the
extra empty column in the 2026-2027 ORIX sheet, MIZZO's two unnamed columns
and its three "Final Rate (Each Qty)" headers, formula errors in numeric
cells, and "Pending" in a date column.
"""
import datetime as dt
import io
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.contrib.sessions.backends.db import SessionStore
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from . import views_pages
from .lease_columns import MIZZO_COLUMNS, ORIX_COLUMNS
from .models import GspMizzoLease, GspOrixLease
from .roles import ADMIN_GROUP
from .services import analytics
from .services.lease_import import fy_from_sheet, label_headers, read_lease_workbook

ORIX_HEADERS = [c["header"] for c in ORIX_COLUMNS]
MIZZO_HEADERS = [c["header"] for c in MIZZO_COLUMNS]


def workbook_file(sheets, name="lease.xlsx"):
    """``[(title, [row, ...]), ...]`` -> an uploaded .xlsx."""
    workbook = Workbook()
    workbook.remove(workbook.active)
    for title, rows in sheets:
        worksheet = workbook.create_sheet(title)
        for row in rows:
            worksheet.append(list(row))
    buffer = io.BytesIO()
    workbook.save(buffer)
    return SimpleUploadedFile(name, buffer.getvalue())


def orix_row(**values):
    by_header = {c["field"]: c["header"] for c in ORIX_COLUMNS}
    row = {h: None for h in ORIX_HEADERS}
    for field, value in values.items():
        row[by_header[field]] = value
    return [row[h] for h in ORIX_HEADERS]


def orix_sheet(rows, extra_blank_col=False):
    """Totals on row 1, header on row 2 — as the source sheet has it."""
    header = list(ORIX_HEADERS)
    if extra_blank_col:
        # The 2026-2027 sheet: an empty column between Release Date and
        # Stamp legal clarity.
        at = header.index("Stamp legal clarity")
        header.insert(at, None)
        rows = [r[:at] + [None] + r[at:] for r in rows]
    totals = [None] * 15 + [999, None, 123456789]
    return [totals, header] + rows


def mizzo_header():
    """The MIZZO header as the source spells it: cols 24/25 blank, and
    "Final Rate (Each Qty)" three times."""
    header = list(MIZZO_HEADERS)
    header[23] = None      # col 24
    header[24] = None      # col 25
    return header


def mizzo_row(**values):
    fields = [c["field"] for c in MIZZO_COLUMNS]
    return [values.get(f) for f in fields]


def page_request(user):
    request = RequestFactory().get("/")
    request.user = user
    request.session = SessionStore()
    return request


class LeaseColumnSpecTests(TestCase):

    def test_orix_has_44_columns_in_source_order_with_its_quirks(self):
        self.assertEqual(len(ORIX_COLUMNS), 44)
        self.assertEqual(ORIX_HEADERS[0], "SR.NO")
        self.assertEqual(ORIX_HEADERS[11], "PR ")
        self.assertEqual(ORIX_HEADERS[16], "Intial Rate")
        self.assertEqual(ORIX_HEADERS[25], "Leas SAVING (3 Years)")
        self.assertEqual(ORIX_HEADERS[-1], "Delivery Address")

    def test_mizzo_has_41_columns_in_source_order_with_its_quirks(self):
        self.assertEqual(len(MIZZO_COLUMNS), 41)
        self.assertEqual(MIZZO_HEADERS[15], "Asset ")
        self.assertEqual(MIZZO_HEADERS[29], "GST@18%")
        self.assertEqual(MIZZO_HEADERS[38], "4  Qtr in a year")
        self.assertEqual(MIZZO_HEADERS[40], "vendorAddress")
        self.assertEqual(MIZZO_HEADERS.count("Final Rate (Each Qty)"), 3)

    def test_every_field_is_a_model_column_and_unique(self):
        for columns, model in ((ORIX_COLUMNS, GspOrixLease),
                               (MIZZO_COLUMNS, GspMizzoLease)):
            fields = [c["field"] for c in columns]
            self.assertEqual(len(fields), len(set(fields)))
            for field in fields:
                model._meta.get_field(field)


class LeaseHeaderTests(TestCase):

    def test_blank_headers_after_the_anchor_are_named_in_order(self):
        keys = label_headers(["Saving", None, None, "Lease 3 Years", None],
                             {"Saving": ["Saving In %", "Total Saving (Actual)"]})
        self.assertEqual(keys, ["saving", "saving in %", "total saving (actual)",
                                "lease 3 years", ""])

    def test_a_repeated_header_is_numbered_by_occurrence(self):
        keys = label_headers(["Final Rate (Each Qty)", "X",
                              "Final Rate (Each Qty)", "Final Rate (Each Qty)"])
        self.assertEqual(keys[2], "final rate (each qty) [2]")
        self.assertEqual(keys[3], "final rate (each qty) [3]")

    def test_financial_year_from_sheet_name(self):
        self.assertEqual(fy_from_sheet("2025-2026 orix Summary"), "2025-2026")
        self.assertEqual(fy_from_sheet("2026 -2027 Mizzo "), "2026-2027")
        self.assertEqual(fy_from_sheet("FY 2025-26"), "2025-2026")
        self.assertEqual(fy_from_sheet("ORIX Lease"), "")


class OrixReaderTests(TestCase):

    def read(self, upload):
        return read_lease_workbook(upload, upload.name, ORIX_COLUMNS,
                                   sheet_words=("orix",), register="ORIX")

    def test_reads_every_orix_sheet_below_its_header_and_ignores_others(self):
        upload = workbook_file([
            ("2025-2026 orix Summary", orix_sheet([
                orix_row(sr_no=1, order_no="QU1", vendor_name="Techburg",
                         year="2025-2026", total=960000),
            ])),
            ("2026-2027 orix summary", orix_sheet([
                # No Year of its own — takes it from the sheet name.
                orix_row(sr_no=1, order_no="QU2", vendor_name="CPS",
                         total=100, remarks="Common"),
                # A totals line inside the data: numbers, no text, no SR.NO.
                orix_row(total=5000, total_saving=10),
            ], extra_blank_col=True)),
            ("2025-2026 MIZZO", [mizzo_header()]),
        ])
        rows, extra = self.read(upload)
        records = [r for _, r in rows]
        self.assertEqual([r["order_no"] for r in records], ["QU1", "QU2"])
        self.assertEqual(records[1]["year"], "2026-2027")
        self.assertEqual(records[1]["remarks"], "Common")
        self.assertEqual(rows[0][0], 3)          # Excel row, below the header
        self.assertEqual(extra, [])

    def test_a_missing_column_is_named(self):
        header = [h for h in ORIX_HEADERS if h != "MLA No."]
        upload = workbook_file([("orix", [header, ["1"] * len(header)])])
        with self.assertRaisesMessage(Exception,
                                      "Missing column: MLA No. in ORIX upload"):
            self.read(upload)

    def test_formula_errors_read_as_blank(self):
        upload = workbook_file([("orix", orix_sheet([
            orix_row(sr_no=1, order_no="QU1", vendor_name="V", gst="#REF!"),
        ]))])
        rows, _ = self.read(upload)
        self.assertIsNone(rows[0][1]["gst"])


class MizzoReaderTests(TestCase):

    def test_unnamed_and_repeated_columns_land_in_their_own_fields(self):
        header = mizzo_header()
        row = mizzo_row(sr_no=1, po_order_no="MSP/1", vendor_name="Black Box",
                        description="Networking", saving=3815000,
                        saving_in_percent=19.26, total_saving_actual=3815000,
                        final_rate_each_qty=15985000,
                        final_rate_each_qty_2=None, final_rate_each_qty_3="-",
                        invoice_date=dt.datetime(2026, 1, 29),
                        payment_date="Pending", lease_3_years="#REF!")
        upload = workbook_file([("2025-2026 MIZZO", [[], [None] * 17 + [732],
                                                     header, row])])
        rows, _ = read_lease_workbook(
            upload, upload.name, MIZZO_COLUMNS, sheet_words=("mizzo", "mizuho"),
            register="MIZZO", blank_after={"Saving": ["Saving In %",
                                                      "Total Saving (Actual)"]})
        record = rows[0][1]
        self.assertEqual(rows[0][0], 4)
        self.assertEqual(record["saving_in_percent"], 19.26)
        self.assertEqual(record["total_saving_actual"], 3815000)
        self.assertEqual(record["final_rate_each_qty"], 15985000)
        self.assertEqual(record["final_rate_each_qty_3"], "-")
        self.assertEqual(record["invoice_date"], "29.01.2026")
        self.assertEqual(record["payment_date"], "Pending")
        self.assertIsNone(record["lease_3_years"])
        self.assertEqual(record["year"], "2025-2026")


class LeaseApiTests(TestCase):

    def setUp(self):
        self.admin = User.objects.create_user("gsp.admin", "a@merillife.com", "pw")
        self.admin.groups.add(Group.objects.get_or_create(name=ADMIN_GROUP)[0])
        self.client.force_login(self.admin)

    def _orix_file(self, total_for_qu1=960000):
        return workbook_file([
            ("2025-2026 orix Summary", orix_sheet([
                orix_row(sr_no=1, order_no="QU1", vendor_name="Techburg",
                         lessee_name="MLSPL", type="Laptop", make="Lenovo",
                         month="Sep-2025", year="2025-2026",
                         total=total_for_qu1, total_saving=160000,
                         twelve_qtr_in_a_year=1295785, four_qtr_in_a_year=431928,
                         gross_cost=1132800, stamping_amount=8638,
                         rental_inclu_of_taxes_qtr=107982,
                         po_date=dt.datetime(2025, 9, 10),
                         invoice_date=dt.datetime(2025, 9, 13),
                         delivery_date=dt.datetime(2025, 9, 16),
                         release_date=dt.datetime(2025, 10, 17),
                         payment_released="Payment released"),
            ])),
            ("2026-2027 orix summary", orix_sheet([
                orix_row(sr_no=1, order_no="QU2", vendor_name="CPS",
                         lessee_name="MHPL", type="Workstation", make="HP",
                         month="Apr-2026", total=40000, total_saving=0,
                         twelve_qtr_in_a_year=100, four_qtr_in_a_year=50,
                         rental_inclu_of_taxes_qtr=20,
                         po_date=dt.datetime(2026, 4, 28)),
            ], extra_blank_col=True)),
        ])

    def _import(self, upload, key="orix"):
        data = self.client.post(reverse("gsp:{}_upload".format(key)),
                                {"file": upload}).json()
        self.assertTrue(data["success"], data)
        return data, self.client.post(
            reverse("gsp:{}_upload_confirm".format(key)),
            {"token": data["token"]}, content_type="application/json").json()

    def test_import_then_reimport_updates_instead_of_duplicating(self):
        preview, result = self._import(self._orix_file())
        self.assertEqual(preview["summary"]["new"], 2)
        self.assertEqual(result["created"], 2)

        preview, result = self._import(self._orix_file(total_for_qu1=900000))
        self.assertEqual(preview["summary"]["update"], 2)
        self.assertEqual((result["created"], result["updated"]), (0, 2))
        self.assertEqual(GspOrixLease.objects.count(), 2)
        row = GspOrixLease.objects.get(order_no="QU1")
        self.assertEqual(row.total, Decimal("900000"))
        self.assertEqual(GspOrixLease.objects.get(order_no="QU2").year, "2026-2027")

    def test_cards_recalculate_on_the_financial_year_filter(self):
        self._import(self._orix_file())
        body = self.client.get(reverse("gsp:orix_cards")).json()
        cards = body["cards"]
        self.assertEqual(Decimal(cards["total_order_value"]), Decimal("1000000"))
        self.assertEqual(Decimal(cards["total_saving"]), Decimal("160000"))
        self.assertEqual(cards["saving_in_percent"], 16.0)
        self.assertEqual(Decimal(cards["extra"]["twelve_qtr_in_a_year"]),
                         Decimal("1295885"))
        self.assertEqual(cards["row_count"], 2)

        stages = {s["field"]: s for s in body["timeline"]["stages"]}
        self.assertEqual(stages["po_date"]["reached"], 2)
        self.assertEqual(stages["release_date"]["pending"], 1)
        self.assertEqual(body["timeline"]["gaps"][0]["avg_days"], 3.0)

        body = self.client.get(reverse("gsp:orix_cards") + "?year=2026-2027").json()
        self.assertEqual(Decimal(body["cards"]["total_order_value"]), Decimal("40000"))
        self.assertEqual(body["cards"]["row_count"], 1)

    def test_payment_panel_keeps_the_not_released_leases(self):
        self._import(self._orix_file())
        body = self.client.get(reverse("gsp:orix_panel"),
                               {"dimension": "payment_released"}).json()
        names = {r["name"]: r["rows"] for r in body["rows"]}
        self.assertEqual(names, {"Payment released": 1, "Not released": 1})

        options = self.client.get(reverse("gsp:orix_filters")).json()
        self.assertIn("Not released", options["payment_released"])
        body = self.client.get(reverse("gsp:orix_cards")
                               + "?payment_released=Not+released").json()
        self.assertEqual(body["cards"]["row_count"], 1)

    def test_quarterly_rental_rolls_months_into_fy_quarters(self):
        self._import(self._orix_file())
        body = self.client.get(reverse("gsp:orix_panel"),
                               {"dimension": "quarter"}).json()
        self.assertEqual([r["name"] for r in body["rows"]],
                         ["Q2 FY25-26 (Jul–Sep)", "Q1 FY26-27 (Apr–Jun)"])
        self.assertEqual(Decimal(body["rows"][0]["rental_qtr"]), Decimal("107982"))

    def test_mizzo_sums_its_own_columns(self):
        header = mizzo_header()
        rows = [
            mizzo_row(sr_no=1, po_order_no="MSP/1", description="NE",
                      vendor_name="Black Box", final_rate_total=1000,
                      saving=100, lease_3_years=300, four_qtr_in_a_year=40,
                      interim_incl_of_taxes=7, po_date=dt.datetime(2026, 1, 29),
                      payment_date="13.03.2026"),
            mizzo_row(sr_no=2, po_order_no="MSP/1", description="Monitors",
                      vendor_name="Soni", final_rate_total=1000, saving=0,
                      payment_date="Pending"),
        ]
        self._import(workbook_file([("2025-2026 MIZZO", [[], [], header] + rows)]),
                     key="mizzo")
        self.assertEqual(GspMizzoLease.objects.count(), 2)
        cards = self.client.get(reverse("gsp:mizzo_cards")).json()["cards"]
        self.assertEqual(cards["saving_in_percent"], 5.0)
        self.assertEqual(Decimal(cards["extra"]["lease_3_years"]), Decimal("300"))
        self.assertEqual(Decimal(cards["extra"]["interim_incl_of_taxes"]),
                         Decimal("7"))

    def test_template_carries_the_exact_quirky_headers_and_round_trips(self):
        response = self.client.get(reverse("gsp:mizzo_template"))
        sheet = load_workbook(io.BytesIO(response.content))["MIZZO Lease"]
        found = [c.value for c in next(sheet.iter_rows(max_row=1))]
        self.assertEqual(found, MIZZO_HEADERS)

        response = self.client.get(reverse("gsp:orix_template"))
        workbook = load_workbook(io.BytesIO(response.content))
        found = [c.value for c in next(workbook["ORIX Lease"].iter_rows(max_row=1))]
        self.assertEqual(found, ORIX_HEADERS)
        self.assertIn("PR ", found)

        # A filled-in template uploads cleanly.
        worksheet = workbook["ORIX Lease"]
        worksheet.append(orix_row(sr_no=1, order_no="QU9", vendor_name="V",
                                  year="2026-2027"))
        buffer = io.BytesIO()
        workbook.save(buffer)
        _, result = self._import(SimpleUploadedFile("t.xlsx", buffer.getvalue()))
        self.assertEqual(result["created"], 1)

    def test_pages_render_for_an_admin(self):
        # Called through RequestFactory, like the rest of this module's page
        # tests: the test client's template instrumentation does not survive
        # Python 3.14.
        pages = [(views_pages.lease_home, {}), (views_pages.home, {})]
        for key in ("orix", "mizzo"):
            pages += [(views_pages.lease_dashboard, {"key": key}),
                      (views_pages.lease_records, {"key": key})]
        for view, kwargs in pages:
            request = page_request(self.admin)
            response = view(request, **kwargs)
            self.assertEqual(response.status_code, 200, view.__name__)
        home = views_pages.home(page_request(self.admin)).content.decode()
        self.assertIn(reverse("gsp:lease_home"), home)
        records = views_pages.lease_records(page_request(self.admin),
                                            key="mizzo").content.decode()
        self.assertIn("4  Qtr in a year", records)


class LeaseAccessTests(TestCase):

    def test_non_admins_are_refused_pages_and_data(self):
        user = User.objects.create_user("someone", "s@merillife.com", "pw")
        for view in (views_pages.lease_dashboard, views_pages.lease_records,
                     views_pages.lease_template):
            with self.assertRaises(PermissionDenied):
                view(page_request(user), key="orix")
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("gsp:orix_cards")).status_code, 403)
        self.assertEqual(self.client.get(reverse("gsp:mizzo_rows")).status_code, 403)


class FyQuarterTests(TestCase):

    def test_april_starts_the_financial_year(self):
        self.assertEqual(analytics.fy_quarter(dt.date(2026, 4, 1))[1],
                         "Q1 FY26-27 (Apr–Jun)")
        self.assertEqual(analytics.fy_quarter(dt.date(2026, 3, 31))[1],
                         "Q4 FY25-26 (Jan–Mar)")
        self.assertEqual(analytics.month_date("Sep-2025"), dt.date(2025, 9, 1))
