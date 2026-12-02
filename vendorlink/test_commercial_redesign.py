from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase
from django.test import RequestFactory

from vendorlink import quoteheatmap
from vendorlink import commercial
from vendorlink.commercial import with_expiry_state
from vendorlink.models import VendorCommercial


class CommercialStatusTests(SimpleTestCase):
    def test_validity_precedence_and_day_boundaries(self):
        today = date(2026, 10, 29)
        cases = [
            (0, "soon"), (60, "soon"), (61, "ok"), (-1, "expired"),
        ]
        with patch("django.utils.timezone.localdate", return_value=today):
            for days, expected in cases:
                with self.subTest(days=days):
                    card = VendorCommercial(
                        price_validity=today + timedelta(days=days),
                        # Price validity wins even when contract_end differs.
                        contract_end=today - timedelta(days=5),
                    )
                    self.assertEqual(card.expiry_date, today + timedelta(days=days))
                    self.assertEqual(card.expiry_state, expected)

            card = VendorCommercial(contract_end=today + timedelta(days=10))
            self.assertEqual(card.expiry_date, today + timedelta(days=10))
            self.assertEqual(card.expiry_state, "soon")
            self.assertEqual(VendorCommercial().expiry_state, "none")

    def test_blank_and_zero_cost_lines_remain_distinct(self):
        card = VendorCommercial(storage_cost=None, inbound_cost=Decimal("0.00"))
        costs = dict(card.cost_fields)
        self.assertIsNone(costs["Storage Cost"])
        self.assertEqual(costs["Inbound Cost"], Decimal("0.00"))


class CommercialExpiryAnnotationTests(TestCase):
    def test_status_annotation_can_filter_each_boundary(self):
        # Annotation and property use the same Kolkata-local date boundary.
        from vendorlink.models import Vendor

        vendor = Vendor.objects.create(vendor_name="Expiry Test", country="India")
        today = date(2026, 10, 29)
        with patch("django.utils.timezone.localdate", return_value=today):
            for n in (0, 60, 61, -1):
                VendorCommercial.objects.create(
                    vendor=vendor, currency="USD", storage_cost=1,
                    price_validity=today + timedelta(days=n),
                )
            states = list(with_expiry_state(VendorCommercial.objects.order_by("pk"))
                          .values_list("commercial_expiry_state", flat=True))
        self.assertEqual(states, ["soon", "soon", "ok", "expired"])


class CommercialFilterTests(SimpleTestCase):
    def test_source_country_currency_and_search_filters_combine(self):
        card = SimpleNamespace(source="card", vendor_name="Card Vendor", country="Germany",
                               insurance="", currency="EUR", is_bid=False, rfi=None)
        bid = SimpleNamespace(source="bid", vendor_name="Bid Vendor", country="Germany",
                              insurance="", currency="EUR", is_bid=True,
                              source_detail="RFI #2 · Cold chain", rfi=SimpleNamespace(subject="Cold chain"))
        request = RequestFactory().get("/commercial/", {
            "source": "bids", "country": "Germany", "currency": "EUR", "q": "cold",
        })
        with patch.object(commercial, "_card_entries", return_value=[card]), \
             patch.object(commercial, "_bid_entries", return_value=[bid]):
            rows, applied = commercial.filtered_cards(request)
        self.assertEqual(rows, [bid])
        self.assertEqual(applied["source"], "bids")
        self.assertEqual(applied["country"], "Germany")
        self.assertEqual(applied["currency"], "EUR")

    def test_excel_export_delegates_to_the_same_filtered_query(self):
        request = RequestFactory().get("/commercial/export/?q=cold&currency=EUR&status=expired&source=cards")
        view = commercial.commercial_export
        while hasattr(view, "__wrapped__"):
            view = view.__wrapped__
        with patch.object(commercial, "filtered_cards", return_value=([], {})) as filters, \
             patch.object(commercial, "_export_rows", return_value=[]):
            response = view(request)
        filters.assert_called_once_with(request)
        self.assertEqual(response.status_code, 200)
        self.assertIn("spreadsheetml", response["Content-Type"])


class QuoteHeatmapTests(SimpleTestCase):
    @staticmethod
    def _row(pk, bids):
        request = SimpleNamespace(pk=pk, subject=f"RFI {pk}", country="India", created_at=None)
        groups = []
        for name, currency, amount, selected in bids:
            bid = SimpleNamespace(currency=currency, total_cost=Decimal(amount), is_selected=selected)
            group = next((g for g in groups if g["vendor_name"] == name), None)
            if group is None:
                group = {"vendor_name": name, "bids": []}
                groups.append(group)
            group["bids"].append(bid)
        return {"request": request, "vendor_groups": groups}

    def test_ties_and_mixed_currencies_are_separate_comparisons(self):
        result = quoteheatmap.build([self._row(1, [
            ("A", "USD", "10", False), ("B", "USD", "10", False),
            ("C", "USD", "15", False), ("A", "INR", "800", False),
            ("B", "INR", "1000", False),
        ])])
        self.assertEqual({c["currency"] for c in result["columns"]}, {"USD", "INR"})
        self.assertEqual(result["winner_count"], 3)
        usd = next(i for i, c in enumerate(result["columns"]) if c["currency"] == "USD")
        rows = {r["vendor"]: r for r in result["rows"]}
        self.assertTrue(rows["A"]["cells"][usd]["is_best"])
        self.assertTrue(rows["B"]["cells"][usd]["is_best"])
        self.assertEqual(rows["C"]["cells"][usd]["premium"], 50.0)

    def test_single_bid_columns_are_not_compared_to_themselves(self):
        result = quoteheatmap.build([self._row(2, [("Only", "USD", "0", False)])])
        self.assertFalse(result["has_data"])
        self.assertEqual(result["dropped_single"], 1)
