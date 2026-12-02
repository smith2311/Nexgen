"""
export_e2c/datasets.py

One entry per file the module reads: the header spec it is read with, how its
rows are stored, and how it is presented.

* The four **session files** — All Order Dump, Maximum SAP Allocation, Billing
  for Automation and the Merigate Export Shipment Master — are uploaded together
  on the Generate page. Each upload keeps all of its rows (``snapshot``): a
  session reads only its own four uploads, so nothing is merged or replaced
  across files and an older session never changes.
* The two **reference lists** — LOB Master and Alternate FG Codes — are small
  masters an E2E-Admin maintains on the Settings page, and every session uses
  the current list. An Alternate FG Codes row already present is not inserted
  again (``insert_new``, the old ExportLOBMaster rule). The LOB Master is the
  whole mapping each time, so an upload replaces it (``replace``).

Headers are matched by name (services/sheet.py). The aliases below cover both
the old ASP.NET templates and the real SAP / Merigate exports in
media/E2C/Files, so either layout reads the same way.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .models import AllocationLine, AllOrder, AlternateCode, BillingLine, E2CUpload, LobMaster, ShipmentDelivery
from .services.sheet import Col, Spec


@dataclass
class Dataset:
    kind: str
    title: str          # what the file is called where users get it
    icon: str
    blurb: str          # one line on the upload control
    model: type
    spec: Spec
    strategy: str       # "snapshot" | "insert_new" | "replace"
    key: tuple = ()     # identity fields for insert_new / replace
    source: str = ""    # the system the file comes from
    example: str = ""   # a typical file name
    skip_row: Callable | None = None   # parsed row → reason to leave it out, or None

    @property
    def grid_cols(self):
        return list(self.spec.by_field.values())


# ── ALL ORDER DUMP (the base layer) ──────────────────────────────────────────
ALL_ORDERS_SPEC = Spec(required=("sales_document",), cols=[
    Col("sales_org", "Sales Org", aliases=("Sales Organization",)),
    Col("sales_document", "Sales Document", aliases=("Sales Doc", "Sales Order", "Order Number")),
    Col("document_date", "Document Date", "date", aliases=("Order Date",)),
    Col("po_number", "PO Number", aliases=("Purchase Order No",)),
    Col("created_on", "Created on", "date"),
    Col("sales_district", "Sales district"),
    Col("sold_to_party", "Sold-to Party"),
    Col("sold_to_name", "Sold-to Name", aliases=("Soldto-Name",)),
    Col("sales_doc_type", "Sales Doc. Type", aliases=("Sales Document Type",)),
    Col("material_group", "Material Group"),
    Col("division", "Division"),
    Col("material", "Material", aliases=("SAP Code",)),
    Col("description", "Description"),
    Col("order_quantity", "Order quantity", "dec0", aliases=("Order Qty",)),
    Col("confirmed_qty", "Confirmed Qty", "dec0", aliases=("Confirmed Quantity",)),
    Col("delivered_qty", "Delivered Quantity", "dec0", aliases=("Delivered Qty",)),
    Col("pending_qty", "Pending Quantity", "dec0", aliases=("Pending Qty",)),
    Col("sales_unit", "Sales unit"),
    Col("net_price", "Net price", "dec0"),
    Col("net_value", "Net Value", "dec0"),
    Col("status", "Status"),
    Col("returns", "Returns"),
    Col("base_unit", "Base Unit"),
    Col("doc_currency", "Doc. Currency", aliases=("Document Currency", "Currency")),
    Col("plant", "Plant"),
    Col("header_status", "Header Status"),
    Col("sold_to_address", "Sold-to address"),
    Col("storage_location", "Stor. Location", aliases=("Storage Location",)),
    Col("sales_office_descr", "Sales Office Descr.", aliases=("Sales Office Description",)),
    # The query's "Country". The SAP All Order Dump has no Shipto City; its
    # country is "Sold-to Country Name" (ASSUMPTIONS.md A-18).
    Col("ship_to_city", "Shipto City", aliases=("Ship-to City", "Sold-to Country Name", "Ship to Country")),
])

# ── MAXIMUM SAP ALLOCATION ───────────────────────────────────────────────────
# Headers of the old Allocation Report template first, then the real file's
# (header on row 2, "Sheet2" is a stock list and is ignored).
ALLOCATION_SPEC = Spec(required=("so_number",), cols=[
    Col("vertical", "Vertical"),
    Col("so_number", "SO Number", aliases=("SO No", "Sales Order", "Order No")),
    Col("so_date", "SO Date", "date", aliases=("Document Date",)),
    Col("country", "Country"),
    Col("region", "Region"),
    Col("category", "Category"),
    Col("name", "Name", aliases=("Customer Name",)),
    Col("location_type_source", "Location Type Source"),
    Col("sap_code", "SAP Code", aliases=("Material",)),
    Col("description", "Description"),
    Col("doc_currency", "Doc Currency"),
    Col("unit_value_currency", "Unit Value Currency", "dec", aliases=("Price",)),
    Col("unit_value_inr", "Unit Value INR", "dec", aliases=("Price (INR)",)),
    Col("order_quantity", "Order quantity", "dec", aliases=("Order Qty",)),
    Col("pending_quantity", "Pending Quantity", "dec", aliases=("Pending Qty",)),
    Col("pending_value", "Pending Value", "dec", aliases=("Pending Value_INR",)),
    Col("allocated_quantity", "Allocated Quantity", "dec", aliases=("Allocated Qty",)),
    Col("allocated_value", "Allocated Value", "dec", aliases=("Allocated Value_INR",)),
    Col("alt_location", "Alternate Location"),
    Col("alt_location_qty", "Maximum Allocation", "dec", aliases=("Alternate Location Qty",)),
    Col("alt_location_value", "Max Value", "dec", aliases=("Alternate Location Value",)),
    Col("wip_qty", "Month-End Receiving (WIP) Qty", "dec", aliases=("WIP Qty", "WIP - 1 (Current Month)")),
    Col("wip_next_qty", "WIP (Next Month)", "dec"),
    Col("wip_value", "Month-End Receiving (WIP) Value", "dec", aliases=("WIP Value", "WIP Value_INR")),
    Col("month_end_available_qty", "Total Month-end Available Qty", "dec",
        aliases=("Final Allocated Quantity",)),
    Col("month_end_available_value", "Total Month-end Available Value", "dec",
        aliases=("Final Allocated Value_INR",)),
    Col("tbm_qty", "To be Manufactured (TBM) Qty", "dec", aliases=("TBM Qty", "Final Qty To be Manufacture")),
    Col("tbm_value", "To be Manufactured (TBM) Value", "dec",
        aliases=("TBM Value", "Final Qty To be Manufacture Value_INR")),
    Col("po_number", "Po Number"),
    Col("atp", "ATP"),
    Col("del_qty", "Del Qty", "dec"),
    Col("batch", "Batch"),
    Col("manuf_date", "Manuf Date", "date", aliases=("Manufacturing Date",)),
    Col("expiry_date", "Expiry Date", "date"),
])

# ── BILLING FOR AUTOMATION ───────────────────────────────────────────────────
BILLING_SPEC = Spec(required=("billing_doc", "material"), cols=[
    Col("sales_org", "Sales Org."),
    Col("billing_doc", "Billing Doc.", aliases=("Billing Document",)),
    Col("billing_date", "Billing Date", "date"),
    Col("billing_type", "Billing Type"),
    Col("item", "Item", aliases=("Billing Item",)),
    Col("so_sto_item", "SO/STO Itm", aliases=("SO/STO Item",)),
    Col("so_sto_date", "SO/STO Dt", "date", aliases=("SO/STO Date",)),
    Col("sold_to_party", "Sold-to party"),
    Col("sold_to_name", "Soldto-Name", aliases=("Sold-to Name",)),
    Col("billing_category", "Billing Category"),
    Col("material", "Material"),
    Col("description", "Description"),
    Col("sales_unit", "Sales unit"),
    Col("billed_qty", "Billed qty", "dec", aliases=("Billed Quantity",)),
    Col("plant", "Plant"),
    Col("invoice_value_lc", "Invoice Value in LC", "dec", aliases=("Invoice Value LC",)),
    Col("distr_channel", "Distr. Channel", aliases=("Distribution Channel",)),
    Col("document_cat", "Document cat.", aliases=("Document Category",)),
    Col("payer_country", "Payer-country"),
    Col("so_sto", "SO/STO"),
    Col("batch", "Batch"),
    Col("material_group", "Material Group"),
    Col("plant_region", "Plant Region"),
    Col("exchange_rate", "Exch.rate-acct.", "dec", aliases=("Exchange Rate Acct",)),
    Col("doc_currency", "Doc. Currency", aliases=("Document Currency",)),
])

# ── EXPORT SHIPMENT MASTER (Merigate) ────────────────────────────────────────
SHIPMENT_SPEC = Spec(required=("invoice_no",), cols=[
    Col("vertical", "Vertical"),
    Col("country", "Country"),
    Col("consignee_name", "Consignee name", aliases=("Consignee",)),
    Col("so_number", "SO Number", aliases=("SO No",)),
    Col("invoice_no", "Invoice No", aliases=("Invoice Number",)),
    Col("invoice_date", "Invoice date", "date"),
    Col("invoice_qty", "Invoice Qty", "dec"),
    Col("invoice_value", "Invoice Value", "dec"),
    Col("currency_type", "Currency Type", aliases=("Currency",)),
    Col("incoterms", "Incoterms"),
    Col("forwarder", "Forwarder"),
    Col("awb_no", "AWB No", aliases=("AWB Number",)),
    Col("awb_date", "AWB Date", "date"),
    Col("airline", "Airline"),
    Col("etd", "ETD", "date"),
    Col("eta", "ETA", "date"),
    Col("revised_etd", "Revised ETD", "date"),
    Col("revised_eta", "Revised ETA", "date"),
    Col("actual_arrival", "Actual Arrival", "date"),
    Col("status", "Status"),
    Col("remark", "Remark", aliases=("Remarks",)),
    Col("dispatch_date", "Dispatch Date", "date"),
    # Merigate's own delete flag: a row it marks deleted is not a shipment.
    Col("source_deleted", "IsDeleted", aliases=("Is Deleted",)),
])

_TRUE = {"true", "1", "yes", "y", "x"}


def _deleted_in_merigate(parsed):
    if str(parsed.get("source_deleted") or "").strip().lower() in _TRUE:
        return "marked deleted in Merigate (IsDeleted) — row left out"
    return None


# ── LOB MASTER ───────────────────────────────────────────────────────────────
LOB_SPEC = Spec(required=("matl_grp_desc",), cols=[
    Col("matl_grp_desc", "Matl Grp Desc.", aliases=("Material Group Desc.", "Material Grp Desc.")),
    Col("lob", "LOB", aliases=("Line of Business",)),
])

# ── ALTERNATE FG CODES ───────────────────────────────────────────────────────
ALTERNATE_SPEC = Spec(required=("material", "alternate_code"), cols=[
    Col("material", "FG Code", aliases=("Material", "Primary FG Code", "SAP Code")),
    Col("alternate_code", "Alternate FG Code", aliases=("Alternate Code", "Alt Code")),
    Col("note", "Note", aliases=("Remarks",)),
])


K = E2CUpload.Kind

DATASETS = {d.kind: d for d in [
    Dataset(
        K.ALL_ORDERS, "All Order Dump", "fa-boxes-stacked",
        "Every export order line — the base of the dashboard.",
        AllOrder, ALL_ORDERS_SPEC, "snapshot", source="SAP", example="All Order Dump.XLSX",
    ),
    Dataset(
        K.ALLOCATION, "Maximum SAP Allocation", "fa-warehouse",
        "Allocated, alternate-location, WIP and to-be-manufactured stock per order and code.",
        AllocationLine, ALLOCATION_SPEC, "snapshot", source="SAP",
        example="Maximum SAP Allocation - 30.09.2026.xlsx",
    ),
    Dataset(
        K.BILLING, "Billing for Automation", "fa-file-invoice-dollar",
        "PFIs (F5) and invoices (ZBUT) per order and code.",
        BillingLine, BILLING_SPEC, "snapshot", source="SAP", example="Billing for Automation.XLSX",
    ),
    Dataset(
        K.SHIPMENT_DELIVERY, "Export Shipment Master", "fa-plane-departure",
        "Dispatch, AWB, ETA, status and arrival for every invoice shipped.",
        ShipmentDelivery, SHIPMENT_SPEC, "snapshot", source="Merigate",
        example="Export_Shipment_Master….xls",
        skip_row=_deleted_in_merigate,
    ),
    Dataset(
        K.LOB_MASTER, "LOB Master", "fa-cubes",
        "Matl Grp Desc. (All Order Dump) → LOB. A description not listed is Others. Each upload replaces "
        "the whole list and updates every dashboard.",
        LobMaster, LOB_SPEC, "replace", ("matl_grp_desc",),
    ),
    Dataset(
        K.ALTERNATE_CODE, "Alternate FG Codes", "fa-right-left",
        "FG code → an alternate code its stock may be allocated under.",
        AlternateCode, ALTERNATE_SPEC, "insert_new", ("material", "alternate_code"),
    ),
]}

#: The four files a session is generated from, in the order the report reads them.
SESSION_KINDS = [K.ALL_ORDERS, K.ALLOCATION, K.BILLING, K.SHIPMENT_DELIVERY]
#: Reference lists kept on the Settings page.
MASTER_KINDS = [K.LOB_MASTER, K.ALTERNATE_CODE]
