"""
export_e2c/services/demo.py

A small, coherent demo session — an order line for every E2E step, plus the
cases the requirements call out: two PFIs on the same day, a subsidiary order
with no PFI, an invoice split across batches, stock found only at the
alternate location, allocation under an alternate FG code, ageing lines, a
shipment for another vertical (not in the order dump) and a row Merigate marks
deleted.

The four files are written in the real layouts of media/E2C/Files — the same
header text, the allocation header on row 2, and the shipment master as a
UTF-16 HTML table saved as .xls, as Merigate exports it — so the demo runs
exactly the code real files do. ``manage.py e2c_demo_data`` generates a session
from them.

Order dates are relative to today so the ageing highlight always shows.
"""
from __future__ import annotations

import datetime as dt
from html import escape

from ..models import E2CUpload
from .exports import write_workbook

K = E2CUpload.Kind
DEMO_USER = "e2c-demo"


def _d(days_ago, today=None):
    return (today or dt.date.today()) - dt.timedelta(days=days_ago)


# (SO, material, sold-to, days ago, material group, qty, delivered, net price) — step it is built to reach
_ORDERS = [
    ("3070100001", "MSS35", "Lilawati Trading Concern", 75, "FG-IST-SK", 10, 0, 1250),   # 7 alternate location
    ("3070100002", "MECRW60", "Meril Italy Srl", 20, "FG-IRL-EC", 5, 0, 9120),           # 8 subsidiary, allocated
    ("3070100003", "MLCR80", "Medisell Rwanda Ltd", 40, "FG-IRL-LC", 8, 0, 2550),        # 4 two PFIs, allocated
    ("3070100004", "MNK-10", "Meril GmbH", 35, "FG-IST-TO", 4, 0, 1200),                 # 10 PFI, WIP, no stock
    ("3070100005", "PPMM5050", "RF Medical", 90, "FG-MES", 6, 0, 4400),                  # 6 WIP (next month)
    ("3070100006", "MFD30A", "Labmedic Safe EIRL", 15, "FG-SUT", 3, 0, 800),             # 5 TBM (Nepal)
    ("3070100007", "MCS-24", "Alpha-Med Global Ltd", 12, "FG-MCS", 2, 2, 16007.2),       # 3 AWB pending
    ("3070100008", "MCS-32", "Vingmed Vicare A/S", 9, "FG-MCS", 20, 20, 16007.2),        # 2 in transit
    ("3070100009", "MCS-29R3", "OOO Meril Medical", 30, "FG-MCS", 100, 100, 20126.7),    # 1 delivered
    ("3070100010", "MSS55", "Doc Med Comercio", 5, "FG-IST-SK", 1, 0, 1300),             # 9 nothing yet → Action Pending
    ("3070100011", "MSS35", "Lilawati Trading Concern", 50, "FG-IST-SK", 12, 0, 1250),   # 7 via alternate FG code
    ("3070100012", "MLCR60", "Meril UK Limited", 25, "FG-IRL-LC", 30, 30, 2100),         # 1 batch split
]
_COUNTRY = {"Meril Italy Srl": "Italy", "Meril GmbH": "Germany", "OOO Meril Medical": "Russian Fed.",
            "Meril UK Limited": "United Kingdom", "Vingmed Vicare A/S": "Denmark", "Alpha-Med Global Ltd": "Jamaica",
            "Lilawati Trading Concern": "Kenya", "Medisell Rwanda Ltd": "Rwanda", "RF Medical": "South Korea",
            "Doc Med Comercio": "Brazil",
            # One of the countries the Dashboard tab leaves out.
            "Labmedic Safe EIRL": "Nepal"}
#: Matl Grp Desc. per material group, as the real dump spells it; the LOB
#: Master maps them (FG-MCS's is not listed there, so those lines are Others).
_MATL_GRP_DESC = {"FG-IST-SK": "FG-IN.ST-Skin St.", "FG-IRL-EC": "FG-IN.RL-Endo Cut", "FG-IRL-LC": "FG-IN.RL-Liner Cut",
                  "FG-IST-TO": "FG-INhouse Trocar", "FG-MES": "FG-Mesh-Filaprop", "FG-SUT": "FG-NB-Nat-Filasilk",
                  "FG-MCS": "FG-RD BD-ST-TapPnt"}

ORDERS_HEADERS = ["Item", "Sales Document", "Sales Org.", "Sales Doc. Type", "Document Date", "Material",
                  "Description", "Order quantity", "Delivered Quantity", "Pending Quantity", "Net price",
                  "Doc. Currency", "Material Group", "Matl Grp Desc.", "Sold-to Name", "Sales Office Descr.",
                  "Sold-to Country Name", "Status"]
ALLOCATION_HEADERS = ["Con", "Order No", "Document Date", "Country", "Category", "Name", "SAP Code", "Description",
                      "Location Type Source", "Pending Quantity", "Allocated Quantity", "WIP - 1 (Current Month)",
                      "WIP (Next Month)", "Alternate Location", "Maximum Allocation", "Final Allocated Quantity",
                      "Final Qty To be Manufacture", "Allocated Value_INR", "Max Value", "WIP Value_INR",
                      "Final Qty To be Manufacture Value_INR", "Batch"]
BILLING_HEADERS = ["Billing Doc.", "Billing Date", "Billing Type", "SO/STO", "Soldto-Name", "Material",
                   "Billed qty", "Invoice Value in LC", "Batch"]
SHIPMENT_HEADERS = ["EId", "Vertical", "Country", "ConsigneeName", "SONo", "InvoiceNo", "InvoiceDate", "AWBNo",
                    "AWBDate", "ETA", "ActualArrival", "Status", "IsDeleted", "DispatchDate"]


def _orders(t):
    return [[10, so, "8200", "ZBUT", _d(days, t), mat, f"Demo item {mat}", qty, delivered, qty - delivered, price,
             "USD", group, _MATL_GRP_DESC[group], name, "West Europe" if "Meril" in name else "ROW",
             _COUNTRY.get(name, "Nepal"),
             "Completed" if qty == delivered else "Not delivered"]
            for so, mat, name, days, group, qty, delivered, price in _ORDERS]


def _allocation(t):
    # SO, code, category (= LOB), location, pending, allocated, WIP now, WIP next, alt location, max allocation,
    # TBM, batch
    rows = [
        ("3070100001", "MSS35", "Mechanical Device", "FG14", 10, 0, 0, 0, "FG24", 10, 0, ""),   # alternate location
        ("3070100002", "MECRW60", "Mechanical Device", "FG02", 5, 5, 0, 0, "0", 0, 0, "ECW0021"),
        ("3070100003", "MLCR80", "Mechanical Device", "FG02", 8, 8, 0, 0, "0", 0, 0, "LCRY0087"),
        ("3070100004", "MNK-10", "Mechanical Device", "FG02", 4, 0, 4, 0, "0", 0, 0, ""),
        ("3070100005", "PPMM5050", "MESH", "FG12", 6, 0, 0, 6, "0", 0, 0, ""),
        ("3070100006", "MFD30A", "Suture", "FG12", 3, 0, 0, 0, "0", 0, 3, ""),
        ("3070100011", "MSS35-ALT", "Mechanical Device", "FG05", 12, 12, 0, 0, "0", 0, 0, "SSKY0139"),  # alt FG code
    ]
    out = []
    for so, code, category, loc, pending, alloc, wip, wip_next, alt, mx, tbm, batch in rows:
        out.append([f"{so}{code}", int(so), _d(60, t), "Nepal", category, "Demo customer", code, f"Demo item {code}", loc,
                    pending, alloc, wip, wip_next, alt, mx, alloc + mx + wip, tbm, alloc * 1000, mx * 1000,
                    (wip + wip_next) * 1000, tbm * 1000, batch])
    return out


def _billing(t):
    return [
        # Two PFIs for the same order/code on the same day: the higher number is the PFI.
        ["90015171", _d(10, t), "F5", "3070100003", "Medisell Rwanda Ltd", "MLCR80", 8, 20400, "LCRY0087"],
        ["90015180", _d(10, t), "F5", "3070100003", "Medisell Rwanda Ltd", "MLCR80", 8, 20400, "LCRY0087"],
        ["90015172", _d(8, t), "F5", "3070100004", "Meril GmbH", "MNK-10", 4, 4800, ""],
        ["8925900007", _d(6, t), "ZBUT", "3070100007", "Alpha-Med Global Ltd", "MCS-24", 2, 32014.4, ""],
        ["8925900008", _d(5, t), "ZBUT", "3070100008", "Vingmed Vicare A/S", "MCS-32", 20, 320144, ""],
        ["8925900009", _d(20, t), "ZBUT", "3070100009", "OOO Meril Medical", "MCS-29R3", 100, 2012670, ""],
        # One invoice line split across two batches.
        ["8925900012", _d(15, t), "ZBUT", "3070100012", "Meril UK Limited", "MLCR60", 20, 42000, "LCRY0101"],
        ["8925900012", _d(15, t), "ZBUT", "3070100012", "Meril UK Limited", "MLCR60", 10, 21000, "LCRY0102"],
    ]


def _shipments(t):
    def d(days):
        return f"{_d(days, t):%d/%m/%Y} 00:00:00" if days is not None else ""
    # EId, vertical, country, consignee, SO, invoice, invoice date, AWB, AWB date, ETA, arrival, status,
    # deleted, dispatch
    return [
        [1, "MEPL", "Jamaica", "Alpha-Med Global Ltd", "3070100007", "8925900007", d(6), "", "", d(-2), "",
         "Under booking", "False", d(4)],
        [2, "MEPL", "Denmark", "Vingmed Vicare A/S", "3070100008", "8925900008", d(5), "157-02489045", d(3), d(1),
         "", "In-Transit", "False", d(4)],
        [3, "MEPL", "Russia", "OOO Meril Medical", "3070100009", "8925900009", d(20), "312-90409045", d(18), d(15),
         d(14), "Delivered", "False", d(19)],
        [4, "MEPL", "United Kingdom", "Meril UK Limited", "3070100012", "8925900012", d(15), "176-11223344", d(13),
         d(10), d(9), "delivered", "False", d(14)],
        # Another vertical's shipment: visible on the Shipments tab, not tied to any order line here.
        [5, "MLSPL", "Kenya", "Demo Life Sciences Buyer", "838499", "3126200999", d(3), "", "", d(-5), "",
         "Under Clearance", "False", d(2)],
        # Deleted in Merigate: left out on upload.
        [6, "MEPL", "Nepal", "Doc Med Comercio", "3070100010", "8925900010", d(2), "", "", "", "", "Under booking",
         "True", ""],
    ]


def html_table_xls(headers, rows):
    """An HTML table as Merigate writes it: UTF-16 with a byte-order mark."""
    def tr(cells):
        return "<tr>" + "".join(f"<td>{escape(str(c))}</td>" for c in cells) + "</tr>"
    body = tr(headers) + "".join(tr(r) for r in rows)
    return ('<table cellspacing="0" rules="all" border="1" style="border-collapse:collapse;">'
            + body + "</table>").encode("utf-16")


def files(today=None):
    """{kind: (file name, bytes)} — the four session files."""
    t = today
    allocation = write_workbook("Sheet1", ALLOCATION_HEADERS, _allocation(t)).getvalue()
    return {
        K.ALL_ORDERS: ("All Order Dump.XLSX", write_workbook("Sheet1", ORDERS_HEADERS, _orders(t)).getvalue()),
        K.ALLOCATION: ("Maximum SAP Allocation.xlsx", _preamble_row(allocation)),
        K.BILLING: ("Billing for Automation.XLSX", write_workbook("Sheet1", BILLING_HEADERS, _billing(t)).getvalue()),
        K.SHIPMENT_DELIVERY: ("Export_Shipment_Master.xls", html_table_xls(SHIPMENT_HEADERS, _shipments(t))),
    }


def _preamble_row(content):
    """The real allocation file has an empty first row above its header."""
    from io import BytesIO

    import openpyxl
    wb = openpyxl.load_workbook(BytesIO(content))
    wb.active.insert_rows(1)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


#: The reference lists the demo loads. Not the LOB Master: an upload replaces
#: that whole list, so a demo one would wipe the real mapping.
DEMO_MASTER_KINDS = [K.ALTERNATE_CODE]


def master_rows(kind):
    if kind == K.ALTERNATE_CODE:
        return [{"FG Code": "MSS35", "Alternate FG Code": "MSS35-ALT", "Note": "Demo: stock held under MSS35-ALT"}]
    return []


def master_workbook(kind):
    data = master_rows(kind)
    headers = list(data[0])
    return write_workbook("Sheet1", headers, ([r[h] for h in headers] for r in data)).getvalue()
