"""
export_e2c/services/e2e.py

The E2E order-tracking report — a port of media/E2C/Data/"SQL Query 18.txt"
(the step-based version the business chose over the older rules embedded in
ExportE2EOrdersUpload.aspx.cs).

One output row per (Sales Document, Material, Sold-to Name) of the All Order
Dump, enriched from:

    Maximum SAP Allocation  on Order No = Sales Document AND SAP Code = Material
    Billing for Automation  on SO/STO   = Sales Document AND Material = Material,
                               Billing Type F5 (PFI) or ZBUT (invoice) only
    Export Shipment Master  on Invoice No = any of those billing docs
    LOB                     services/lob.py: the line's Matl Grp Desc. in the
                               E2E LOB Master, else "Others"

A session (E2ERun) passes its own four uploads as ``sources``, so the report is
built from exactly the files generated together.

Three deliberate differences from the SQL, all of them defects in it:

1. **No join fan-out.** The SQL joined all four sources in one statement before
   SUM(), so an order line with (say) two allocation lines and two billing docs
   had its quantities counted four times. Each source is aggregated on its own
   join key here and then attached, so every SUM counts each source row once.
2. **Order Value = Σ Order qty × Net price**, like the Delivered and Pending
   values beside it (and like the tracker workbook the report was built from).
   The SQL's MAX(Net price) returned a unit price under the "Order Value" label.
3. **A blank shipment status is not "cancelled".** The SQL's
   ``ShipmentStatus NOT IN ('invoice cancel','cancel')`` is UNKNOWN for NULL, so
   every delivered shipment whose status cell was empty — most of them in the
   Shipment Delivery template — fell out of step 1 and was never "Delivered".

The 1900-01-01 placeholder rule, the "%meril%" subsidiary rule and Shipto
City as Country are the query's. The **step rules** are the ones the business
agreed on 1 Oct 2026, replacing the query's order (step_for): one status and
one owner per line, decided by the furthest document reached; before any
document, a line that cannot be completed (TBM, WIP) or has nothing yet is
with Planning (PPIC). They reproduce the business's corrected statuses and
owners on every line of the 30 Sep review file.

From the order-to-delivery requirements (September 2026 meeting notes):

* When an order/code has several PFIs, the **highest PFI number** is the PFI —
  and its date and value are that PFI's own, not the latest date across all of
  them (same-day duplicates make dates unreliable).
* **Batches** seen on the line's billing and allocation rows are listed for
  traceability only; nothing is matched at batch level.
* **Invoice → AWB** TAT is added beside the query's four TATs.
* **Alternate FG codes.** Allocation made under an alternate code (the
  AlternateCode master) for the same SO counts toward the order line, unless
  that alternate code is itself ordered on the SO. "Allocated From" lists the
  codes counted, so the number can be traced.
* What each step is called and who owns it come from ``E2EStatusRule``
  (editable; seeded from the query). Only the conditions are code.

From the real Maximum SAP Allocation file (ASSUMPTIONS.md A-16):

* **Allocated = Allocated Quantity + Maximum Allocation.** The file allocates
  first from the order's own location, then from an "Alternate Location"
  ("Maximum Allocation" is the quantity found there). Both are stock set aside
  for the line, so both count. WIP likewise adds next month's WIP.
* Which billing types are PFIs and invoices comes from E2EConfig (default
  F5 / ZBUT, the query's).
"""
from __future__ import annotations

import datetime as dt
from decimal import ROUND_HALF_UP, Decimal

from ..models import (
    AllOrder, AllocationLine, AlternateCode, BillingLine, E2CUpload, E2EConfig, E2EStatusRule, ShipmentDelivery,
)
from .lob import LobResolver
from .lob import pick as pick_lob

PLACEHOLDER_DATE = dt.date(1900, 1, 1)
CANCELLED_STATUSES = {"invoice cancel", "cancel"}
CENT = Decimal("0.01")

# step → (Status, Reason, Owner) — verbatim from the query's three CASEs. These
# are the defaults the E2EStatusRule table is seeded with; sync reads the table.
STEPS = {
    1: ("Shipment Delivered", "Valid delivered date", "NA"),
    2: ("In-Transit", "AWB issued, delivery not completed", "Logistics Team"),
    3: ("AWB Pending from Logistics", "Invoice raised, AWB not received", "Logistics Team"),
    4: ("PFI Issued ~ Dispatch Confirmation Pending", "PFI issued, no invoice yet", "BES/Sales Team"),
    5: ("TBM ~ RM not available", "Part of the quantity is TBM — order cannot be completed", "PPIC Team"),
    6: ("WIP ~ Code under manufacturing", "Code under manufacturing (WIP)", "PPIC Team"),
    7: ("Allocation Shared - Awaiting Confirmation for sharing PFI", "Stock allocated, non-subsidiary — PFI to be shared",
        "BES/Sales Team"),
    8: ("Dispatch Confirmation Pending ~ Subsidiary", "Stock allocated, subsidiary — dispatch to be confirmed",
        "BES/Sales Team"),
    9: ("Action Pending", "No PFI, invoice, allocation, WIP or TBM", "NA"),
    10: ("Action Pending", "PFI issued, nothing allocated", "NA"),
}

# What step_for() checks, in words — shown next to each editable rule.
CONDITIONS = {
    1: "Delivered date after 01-01-1900 and shipment status not Cancel / Invoice Cancel",
    2: "Shipment status contains 'Transit', or an AWB exists without a valid delivered date",
    3: "Invoice raised and no AWB yet (a dispatch date is not needed)",
    4: "PFI raised, no invoice, allocated qty > 0 — subsidiary or not",
    5: "TBM qty > 0 (no PFI or invoice yet)",
    6: "WIP qty > 0",
    7: "Allocated qty > 0, Non-Subsidiary",
    8: "Allocated qty > 0, Subsidiary",
    9: "None of the above: no PFI, invoice, dispatch, allocation, WIP or TBM",
    10: "PFI raised, no invoice, no allocated qty",
}


def load_rules():
    """step → (status, reason, owner) from the rule table, falling back to the
    query's defaults for any step the table does not have."""
    rules = dict(STEPS)
    for r in E2EStatusRule.objects.all():
        rules[r.step] = (r.status, r.reason, r.owner)
    return rules


def _k(value):
    """Join/group key: SQL Server compared these case- and trailing-space-insensitively."""
    return "" if value is None else str(value).strip().casefold()


def _d2(value):
    """TRY_CAST(x AS DECIMAL(18,2))."""
    return None if value is None else Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _add(total, value):
    """SUM() semantics: NULLs ignored; all-NULL stays NULL."""
    if value is None:
        return total
    return value if total is None else total + value


def _max(current, value):
    """MAX() semantics: NULLs ignored."""
    if value is None:
        return current
    return value if current is None or value > current else current


def _days(start, end):
    """DATEDIFF(DAY, start, end)."""
    if start is None or end is None:
        return None
    return (end - start).days


def _gt0(value):
    return value is not None and value > 0


def _fit(text, limit=255):
    """A comma-joined list for a 255-character column (None when empty)."""
    if not text:
        return None
    return text if len(text) <= limit else text[:limit - 1] + "…"


def step_for(r) -> int:
    """The agreed status rules (1 Oct 2026), first match wins.

    The furthest document decides — delivery, AWB, invoice, PFI — and before
    any document, Planning owns a line that cannot be completed (TBM, WIP).
    One status and one owner per line.

    "Action Pending" (owner NA, 30 Oct 2026): a PFI with nothing allocated
    (step 10), or a line with nothing at all — no allocation, WIP or TBM (9)."""
    status = (r["shipment_status"] or "").strip().lower()
    delivered = r["delivered_date"]
    valid_delivered = delivered is not None and delivered > PLACEHOLDER_DATE

    if valid_delivered and status not in CANCELLED_STATUSES:
        return 1
    if "transit" in status or (r["awb_number"] and not valid_delivered):
        return 2
    if r["invoice_no"] and not r["awb_number"]:
        return 3
    if r["pfi_number"]:
        return 4 if _gt0(r["allocated_qty"]) else 10
    if _gt0(r["tbm_qty"]):
        return 5
    if _gt0(r["wip_qty"]):
        return 6
    if _gt0(r["allocated_qty"]):
        return 8 if r["sub_or_non_sub"] == "Subsidiary" else 7
    return 9


# ── Source aggregation ───────────────────────────────────────────────────────
ALLOCATION_SUMS = ("allocated_quantity", "allocated_value", "wip_qty", "wip_value",
                   "month_end_available_qty", "month_end_available_value", "tbm_qty", "tbm_value")


K = E2CUpload.Kind


def _rows(model, sources, kind):
    """The active rows a report reads: one upload's when ``sources`` names it,
    else every active row (the unit tests build on bare rows)."""
    qs = model.objects.all()
    if sources is not None:
        qs = qs.filter(upload=sources.get(kind))
    return qs


def _location(code):
    text = (code or "").strip().upper()
    return "" if text in ("", "0") else text


def _allocation_by_key(sources=None):
    out = {}
    fields = ("so_number", "sap_code", "atp", "batch", "location_type_source", "alt_location",
              "alt_location_qty", "alt_location_value", "wip_next_qty", *ALLOCATION_SUMS)
    for a in _rows(AllocationLine, sources, K.ALLOCATION).values(*fields).iterator(chunk_size=5000):
        acc = out.setdefault((_k(a["so_number"]), _k(a["sap_code"])),
                             {"atp": None, "batches": set(), "codes": set(), "locations": set()})
        for f in ALLOCATION_SUMS:
            acc[f] = _add(acc.get(f), _d2(a[f]))
        # Stock found at the alternate location is allocated too; next
        # month's WIP is WIP too (module note, A-16).
        acc["allocated_quantity"] = _add(acc["allocated_quantity"], _d2(a["alt_location_qty"]))
        acc["allocated_value"] = _add(acc["allocated_value"], _d2(a["alt_location_value"]))
        acc["wip_qty"] = _add(acc["wip_qty"], _d2(a["wip_next_qty"]))
        acc["atp"] = _max(acc["atp"], a["atp"])
        if a["batch"]:
            acc["batches"].add(a["batch"])
        if a["sap_code"]:
            acc["codes"].add(a["sap_code"])
        if _gt0(a["allocated_quantity"]) and _location(a["location_type_source"]):
            acc["locations"].add(_location(a["location_type_source"]))
        if _gt0(a["alt_location_qty"]) and _location(a["alt_location"]):
            acc["locations"].add(_location(a["alt_location"]))
    return out


def _alternates_by_material():
    out = {}
    for m, alt in AlternateCode.objects.values_list("material", "alternate_code"):
        if _k(m) != _k(alt):
            out.setdefault(_k(m), set()).add(_k(alt))
    return out


def _merge_allocation(parts):
    """Combine allocation accumulators for one order line (own code + alternates)."""
    merged = {"atp": None, "batches": set(), "codes": set(), "locations": set()}
    for p in parts:
        for f in ALLOCATION_SUMS:
            merged[f] = _add(merged.get(f), p.get(f))
        merged["atp"] = _max(merged["atp"], p.get("atp"))
        merged["batches"] |= p.get("batches", set())
        merged["codes"] |= p.get("codes", set())
        merged["locations"] |= p.get("locations", set())
    return merged


def _allocated_from(material, merged):
    """Where the line's allocation sits: the codes counted when any is not the
    line's own (an alternate FG code), then the storage locations."""
    codes = sorted(merged["codes"])
    parts = []
    if any(_k(c) != _k(material) for c in codes):
        parts.append(", ".join(codes))
    if merged["locations"]:
        parts.append(", ".join(sorted(merged["locations"])))
    return "; ".join(parts)


def _alternate_claims(order_keys, allocation, alternates):
    """(SO, alternate code) → the (SO, primary code) order line its allocation
    counts toward. An alternate code that is itself ordered on the SO keeps its
    own allocation; if two ordered codes list the same alternate, the first in
    code order takes it, so no allocation is ever counted twice."""
    claims = {}
    for so_k, mat_k in sorted(order_keys):
        for alt in sorted(alternates.get(mat_k, ())):
            target = (so_k, alt)
            if target in allocation and target not in order_keys and target not in claims:
                claims[target] = (so_k, mat_k)
    return claims


def _doc_number_key(doc):
    """Order billing documents by number: numerically when they are numbers
    (SAP's are), else as text — so '90015170' > '9001517' as numbers are."""
    text = (doc or "").strip()
    return (0, int(text), "") if text.isdigit() else (1, 0, text)


def _max_doc(current, doc):
    if not doc:
        return current
    return doc if current is None or _doc_number_key(doc) > _doc_number_key(current) else current


def _billing_by_key(sources=None, pfi_types=frozenset({"F5"}), invoice_types=frozenset({"ZBUT"})):
    """PFI and invoice documents come from the PFI / invoice types only; the
    quantities count wider (30 Oct 2026): Billed Qty is every non-PFI line's
    billed qty, whatever its type — so cancellations (S1) and returns (ZRER),
    billed negative, net off. PFI Qty is the PFI's own (its lines summed),
    like its date and value: a re-issued PFI replaces the earlier one rather
    than adding to it."""
    out = {}
    wanted = {t.upper() for t in set(pfi_types) | set(invoice_types)}
    qs = _rows(BillingLine, sources, K.BILLING).values(
        "so_sto", "material", "billing_doc", "billing_type", "billing_date", "invoice_value_lc", "batch", "billed_qty")
    for b in qs.iterator(chunk_size=5000):
        acc = out.setdefault((_k(b["so_sto"]), _k(b["material"])), {
            "max_doc": None, "docs": set(), "batches": set(), "pfi_docs": {},
            "invoice_no": None, "invoice_date": None, "invoice_value": None, "billed_qty": None,
        })
        kind = (b["billing_type"] or "").strip().upper()
        if kind not in pfi_types:
            acc["billed_qty"] = _add(acc["billed_qty"], _d2(b["billed_qty"]))
        if kind not in wanted:
            continue
        doc = b["billing_doc"]
        acc["max_doc"] = _max_doc(acc["max_doc"], doc)
        acc["docs"].add(_k(doc))
        if b["batch"]:
            acc["batches"].add(b["batch"])
        if kind in pfi_types:
            # Per PFI document: its own latest date, highest line value and total qty.
            pfi = acc["pfi_docs"].setdefault(doc, {"date": None, "value": None, "qty": None})
            pfi["date"] = _max(pfi["date"], b["billing_date"])
            pfi["value"] = _max(pfi["value"], b["invoice_value_lc"])
            pfi["qty"] = _add(pfi["qty"], _d2(b["billed_qty"]))
        else:
            acc["invoice_no"] = _max_doc(acc["invoice_no"], doc)
            acc["invoice_date"] = _max(acc["invoice_date"], b["billing_date"])
            acc["invoice_value"] = _max(acc["invoice_value"], b["invoice_value_lc"])

    for acc in out.values():
        pfi_docs = acc.pop("pfi_docs")
        if pfi_docs:
            number = max(pfi_docs, key=_doc_number_key)
            acc["pfi_number"] = number
            acc["pfi_date"] = pfi_docs[number]["date"]
            acc["pfi_value"] = pfi_docs[number]["value"]
            acc["pfi_qty"] = pfi_docs[number]["qty"]
    return out


def _shipment_by_invoice(sources=None):
    out = {}
    qs = _rows(ShipmentDelivery, sources, K.SHIPMENT_DELIVERY).values(
        "invoice_no", "dispatch_date", "awb_no", "awb_date", "status", "actual_arrival")
    for s in qs.iterator(chunk_size=5000):
        acc = out.setdefault(_k(s["invoice_no"]), dict.fromkeys(
            ("dispatch_date", "awb_no", "awb_date", "status", "actual_arrival")))
        for f in acc:
            acc[f] = _max(acc[f], s[f])
    return out


# ── Report ───────────────────────────────────────────────────────────────────
def build_rows(sources=None, rules=None, config=None):
    """Compute the report as a list of dicts (E2EOrder field → value), ordered
    like the query: Step, then Order Number descending.

    ``sources`` maps upload kind → the E2CUpload to read (a session's four);
    None reads every active row. ``rules`` maps step → (status, reason,
    owner), by default the E2EStatusRule table; ``config`` is E2EConfig.

    Each row also carries ``_docs``: the billing documents behind it, which
    link shipments back to order lines (not an E2EOrder field)."""
    rules = rules or load_rules()
    config = config or E2EConfig.get()
    groups = {}
    lob_of = LobResolver()
    order_fields = ("raw", "sales_document", "material", "sold_to_name", "document_date", "sales_office_descr",
                    "ship_to_city", "description", "doc_currency",
                    "order_quantity", "delivered_qty", "pending_qty", "net_price")
    for o in _rows(AllOrder, sources, K.ALL_ORDERS).values(*order_fields).iterator(chunk_size=5000):
        key = (_k(o["sales_document"]), _k(o["material"]), _k(o["sold_to_name"]))
        g = groups.get(key)
        if g is None:
            g = groups[key] = {
                "so": o["sales_document"], "material": o["material"], "sold_to_name": o["sold_to_name"],
                "order_date": None, "region": None, "country": None, "description": None, "currency": None,
                "lobs": set(), "order_qty": None, "order_value": None,
                "delivered_qty": None, "delivered_value": None, "pending_qty": None, "pending_value": None,
            }
        g["order_date"] = _max(g["order_date"], o["document_date"])
        g["region"] = _max(g["region"], o["sales_office_descr"])
        g["country"] = _max(g["country"], o["ship_to_city"])
        g["description"] = _max(g["description"], o["description"])
        g["currency"] = _max(g["currency"], o["doc_currency"])
        g["lobs"].add(lob_of.resolve(o["raw"]))
        price = _d2(o["net_price"])
        for qty_f, total_f, value_f in (("order_quantity", "order_qty", "order_value"),
                                        ("delivered_qty", "delivered_qty", "delivered_value"),
                                        ("pending_qty", "pending_qty", "pending_value")):
            qty = _d2(o[qty_f])
            g[total_f] = _add(g[total_f], qty)
            g[value_f] = _add(g[value_f], None if qty is None or price is None else qty * price)

    allocation = _allocation_by_key(sources)
    billing = _billing_by_key(sources, config.pfi_types or {"F5"}, config.invoice_types or {"ZBUT"})
    shipments = _shipment_by_invoice(sources)
    order_keys = {(so_k, mat_k) for (so_k, mat_k, _) in groups}
    claims = _alternate_claims(order_keys, allocation, _alternates_by_material())
    claimed_by = {}
    for alt_key, line in claims.items():
        claimed_by.setdefault(line, []).append(allocation[alt_key])
    # An order line split across several sold-to names shares its SO+code
    # allocation; it is attached to each, as the query's join did.

    rows = []
    for (so_k, mat_k, _), g in groups.items():
        own = allocation.get((so_k, mat_k))
        a = _merge_allocation(([own] if own else []) + claimed_by.get((so_k, mat_k), []))
        b = billing.get((so_k, mat_k), {})
        s = dict.fromkeys(("dispatch_date", "awb_no", "awb_date", "status", "actual_arrival"))
        for doc in b.get("docs", ()):
            for f, v in shipments.get(doc, {}).items():
                s[f] = _max(s[f], v)
        lob = pick_lob(g["lobs"])

        so, mat = g["so"] or "", g["material"] or ""
        name = g["sold_to_name"] or ""
        batches = ", ".join(sorted(b.get("batches", set()) | a.get("batches", set())))
        allocated_from = _allocated_from(g["material"], a)
        r = {
            "all_orders_unique_no": f"{so}|{mat}",
            "billing_unique_no": f"{so}|{mat}|{b.get('max_doc') or ''}",
            "order_number": so,
            "order_date": g["order_date"],
            "sold_to_name": g["sold_to_name"],
            "region": g["region"],
            "country": g["country"],
            "sub_or_non_sub": "Subsidiary" if "meril" in name.lower() else "Non Subsidiary",
            "lob": lob,
            "sap_code": g["material"],
            "description": g["description"],
            "currency": g["currency"],
            "batches": _fit(batches),
            "allocated_from": _fit(allocated_from),
            "order_qty": g["order_qty"],
            "order_value": g["order_value"],
            "delivered_qty": g["delivered_qty"],
            "delivered_value": g["delivered_value"],
            "pending_qty": g["pending_qty"],
            "pending_value": g["pending_value"],
            "allocated_qty": a.get("allocated_quantity"),
            "allocated_value": a.get("allocated_value"),
            "wip_qty": a.get("wip_qty"),
            "wip_value": a.get("wip_value"),
            "month_end_available_qty": a.get("month_end_available_qty"),
            "month_end_available_value": a.get("month_end_available_value"),
            "tbm_qty": a.get("tbm_qty"),
            "tbm_value": a.get("tbm_value"),
            "atp_for_tbm": a.get("atp"),
            "pfi_number": b.get("pfi_number"),
            "pfi_date": b.get("pfi_date"),
            "pfi_value": b.get("pfi_value"),
            "pfi_qty": b.get("pfi_qty"),
            "billed_qty": b.get("billed_qty"),
            "invoice_no": b.get("invoice_no"),
            "invoice_date": b.get("invoice_date"),
            "invoice_value": b.get("invoice_value"),
            "wh_dispatch_date": s["dispatch_date"],
            "awb_number": s["awb_no"],
            "awb_date": s["awb_date"],
            "shipment_status": s["status"],
            "delivered_date": s["actual_arrival"],
        }
        r["invoice_to_wh_dispatch_tat"] = _days(r["invoice_date"], r["wh_dispatch_date"])
        r["invoice_to_awb_tat"] = _days(r["invoice_date"], r["awb_date"])
        r["dispatch_to_connection_tat"] = _days(r["wh_dispatch_date"], r["awb_date"])
        r["connection_to_delivery_tat"] = _days(r["awb_date"], r["delivered_date"])
        r["invoice_to_delivery_tat"] = _days(r["invoice_date"], r["delivered_date"])

        step = step_for(r)
        r["step"] = step
        r["status"], r["reason"], r["owner"] = rules[step]
        r["final_status"] = "Closed" if step == 1 else "Open"
        r["month"] = r["order_date"].strftime("%b-%y") if r["order_date"] else ""
        r["_docs"] = set(b.get("docs", ()))
        rows.append(r)

    rows.sort(key=lambda r: r["order_number"], reverse=True)
    rows.sort(key=lambda r: r["step"])
    return rows


def shipment_links(rows):
    """{normalized billing doc: {"lines": n, "orders": [SO, …]}} — which order
    lines each invoice (and so each shipment) belongs to."""
    links = {}
    for r in rows:
        for doc in r.get("_docs", ()):
            link = links.setdefault(doc, {"lines": 0, "orders": set()})
            link["lines"] += 1
            link["orders"].add(r["order_number"])
    return {doc: {"lines": v["lines"], "orders": sorted(v["orders"])} for doc, v in links.items()}


def invoice_key(invoice_no):
    """The key shipment_links uses for an invoice number."""
    return _k(invoice_no)


# ── Stages (the dashboard's journey strips) ──────────────────────────────────
#: The order-line journey, left to right; each stage groups E2E steps.
LINE_STAGES = [
    ("planning", "With Planning", (9, 5, 6)),
    ("allocated", "Stock allocated", (7, 8)),
    ("pfi", "PFI issued", (4, 10)),
    ("awb", "Invoiced · AWB pending", (3,)),
    ("transit", "In transit", (2,)),
    ("delivered", "Delivered", (1,)),
]
STAGE_OF_STEP = {step: key for key, _, steps in LINE_STAGES for step in steps}

SHIPMENT_STAGES = [
    ("delivered", "Delivered"),
    ("transit", "In transit"),
    ("awb", "Dispatched, AWB pending"),
    ("not_dispatched", "Not dispatched yet"),
    ("cancelled", "Invoice cancelled"),
]


def shipment_stage(s):
    """Where one shipment is, by the query's own step 1–3 conditions."""
    status = (s.status or "").strip().lower()
    delivered = s.actual_arrival is not None and s.actual_arrival > PLACEHOLDER_DATE
    if status in CANCELLED_STATUSES:
        return "cancelled"
    if delivered:
        return "delivered"
    if "transit" in status or s.awb_no:
        return "transit"
    if s.dispatch_date:
        return "awb"
    return "not_dispatched"


def tidy_status(text):
    """Merigate statuses arrive as "under clearance", "Under Clearance",
    "UNDER BOOKING" …: one spelling for display and grouping."""
    words = " ".join((text or "").split())
    return words.title() if words else ""
