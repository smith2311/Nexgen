"""
export_e2c/services/baseline.py

Baseline check — the requirements' validation step: "compare the resulting
report against the manual Excel baseline" and "flag incorrect status
calculations with supporting calculations".

An uploaded copy of the manual E2E tracker is read (by header name, like every
upload) and matched to one stored session's lines on Order Number + SAP Code.
For each line in both it compares:

* **Status** and **Owner** — equal when the tracker's label is the rule's own
  text or one of its baseline aliases (E2EStatusRule; the tracker uses its own
  wording). Owners also compare equal ignoring a trailing "Team".
* **Quantities** — Order, Pending, Allocated, WIP, TBM (to 0.01; blank = 0).
* **Documents** — PFI Number, Invoice No, AWB Number, Delivered Date.

Every differing line carries the system's step, reason and the inputs behind
it (the "supporting calculation"), so a reviewer can see which side is wrong.
Lines only in the tracker or only in the report are listed too.
"""
from __future__ import annotations

import re
from decimal import Decimal

from ..models import BaselineCheck, E2EStatusRule
from .e2e import STEPS
from .sheet import Col, SheetError, Spec, Workbook, locate_header, read_records

MAX_STORED = 20000
TOLERANCE = Decimal("0.01")

TRACKER_SPEC = Spec(required=("order_number", "sap_code"), cols=[
    Col("order_number", "Order Number", aliases=("Sales Document", "SO Number")),
    Col("sap_code", "SAP Code", aliases=("Material",)),
    Col("status", "Status"),
    Col("owner", "Owner"),
    Col("order_qty", "Order Qty", "dec", aliases=("Order Quantity",)),
    Col("pending_qty", "Pending Qty", "dec", aliases=("Pending Quantity",)),
    Col("allocated_qty", "Allocated Qty", "dec", aliases=("Allocated Quantity",)),
    Col("wip_qty", "WIP Qty", "dec"),
    Col("tbm_qty", "TBM Qty", "dec"),
    Col("pfi_number", "PFI Number"),
    Col("invoice_no", "Invoice No.", aliases=("Invoice No", "Invoice Number")),
    Col("awb_number", "AWB Number", aliases=("AWB No",)),
    Col("delivered_date", "Delivered Date", "date"),
])

QTY_FIELDS = (("order_qty", "Order Qty"), ("pending_qty", "Pending Qty"), ("allocated_qty", "Allocated Qty"),
              ("wip_qty", "WIP Qty"), ("tbm_qty", "TBM Qty"))
DOC_FIELDS = (("pfi_number", "PFI Number"), ("invoice_no", "Invoice No"), ("awb_number", "AWB Number"))
SUPPORT_FIELDS = ("step", "reason", "sub_or_non_sub", "allocated_qty", "wip_qty", "tbm_qty", "pending_qty",
                  "pfi_number", "invoice_no", "wh_dispatch_date", "awb_number", "shipment_status",
                  "delivered_date", "allocated_from")


def norm_label(text):
    return re.sub(r"\s+", " ", str(text or "")).strip().casefold()


def norm_owner(text):
    return re.sub(r"\s+team$", "", norm_label(text))


def _key(order, code):
    return (str(order or "").strip().casefold(), str(code or "").strip().casefold())


def _aliases(text):
    return [line for line in (text or "").splitlines() if line.strip()]


def label_sets():
    """step → (accepted status labels, accepted owner labels), normalized."""
    out = {step: ({norm_label(s)}, {norm_owner(o)}) for step, (s, _, o) in STEPS.items()}
    for rule in E2EStatusRule.objects.all():
        out[rule.step] = (
            {norm_label(rule.status)} | {norm_label(a) for a in _aliases(rule.baseline_status_aliases)},
            {norm_owner(rule.owner)} | {norm_owner(a) for a in _aliases(rule.baseline_owner_aliases)},
        )
    return out


def _qty(value):
    return Decimal(value) if value is not None else Decimal("0")


def _doc(value):
    text = str(value or "").strip()
    return text[:-2] if text.endswith(".0") and text[:-2].isdigit() else text


def read_tracker(path):
    """{(order, code) key: merged tracker line}. A tracker line split across
    several rows (batches, PFIs) is merged: quantities summed, labels collected."""
    book = Workbook(path)
    try:
        sheet_name, header_idx, hm = locate_header(book, TRACKER_SPEC)
        missing = hm.missing_required(TRACKER_SPEC)
        if missing:
            raise SheetError(f"The tracker has no {' / '.join(missing)} column — cannot match lines.")
        lines, rows = {}, 0
        for excel_row, parsed, _, _ in read_records(book, sheet_name, header_idx, hm):
            if not parsed.get("order_number") or not parsed.get("sap_code"):
                continue
            rows += 1
            k = _key(parsed["order_number"], parsed["sap_code"])
            line = lines.setdefault(k, {"order_number": parsed["order_number"], "sap_code": parsed["sap_code"],
                                        "statuses": set(), "owners": set(), "rows": [], "docs": {},
                                        **{f: None for f, _ in QTY_FIELDS}, "delivered_date": None})
            line["rows"].append(excel_row)
            if parsed.get("status"):
                line["statuses"].add(parsed["status"].strip())
            if parsed.get("owner"):
                line["owners"].add(parsed["owner"].strip())
            for f, _ in QTY_FIELDS:
                if parsed.get(f) is not None:
                    line[f] = _qty(line[f]) + parsed[f]
            for f, _ in DOC_FIELDS:
                if parsed.get(f):
                    line["docs"].setdefault(f, set()).add(_doc(parsed[f]))
            if parsed.get("delivered_date"):
                current = line["delivered_date"]
                line["delivered_date"] = max(current, parsed["delivered_date"]) if current else parsed["delivered_date"]
        return lines, rows, sheet_name
    finally:
        book.close()


def compare(tracker_lines, system_rows, labels):
    """Pure comparison (no database) — returns (differences, counts)."""
    system = {}
    for r in system_rows:
        system.setdefault(_key(r["order_number"], r["sap_code"]), r)

    results, matched = [], 0
    for k, t in tracker_lines.items():
        s = system.get(k)
        if s is None:
            results.append({"kind": "missing_in_system", "order_number": t["order_number"], "sap_code": t["sap_code"],
                            "differences": ["Not in the session's report (is it in the All Order Dump?)"],
                            "tracker_status": ", ".join(sorted(t["statuses"])), "rows": t["rows"][:10]})
            continue
        diffs = []
        ok_status, ok_owner = labels.get(s["step"], (set(), set()))
        if t["statuses"] and not any(norm_label(x) in ok_status for x in t["statuses"]):
            diffs.append(f"Status: tracker “{' / '.join(sorted(t['statuses']))}” — system “{s['status']}”")
        if t["owners"] and not any(norm_owner(x) in ok_owner for x in t["owners"]):
            diffs.append(f"Owner: tracker “{' / '.join(sorted(t['owners']))}” — system “{s['owner']}”")
        for f, label in QTY_FIELDS:
            if t[f] is not None and abs(_qty(t[f]) - _qty(s.get(f))) > TOLERANCE:
                diffs.append(f"{label}: tracker {t[f].normalize():f} — system {_qty(s.get(f)).normalize():f}")
        for f, label in DOC_FIELDS:
            tracker_docs = t["docs"].get(f)
            if tracker_docs and _doc(s.get(f)) not in tracker_docs:
                diffs.append(f"{label}: tracker {', '.join(sorted(tracker_docs))} — system {s.get(f) or 'blank'}")
        if t["delivered_date"] and t["delivered_date"] != s.get("delivered_date"):
            diffs.append(f"Delivered Date: tracker {t['delivered_date']:%d-%b-%Y} — system "
                         f"{s['delivered_date'].strftime('%d-%b-%Y') if s.get('delivered_date') else 'blank'}")
        if diffs:
            results.append({"kind": "different", "order_number": t["order_number"], "sap_code": t["sap_code"],
                            "differences": diffs, "tracker_status": ", ".join(sorted(t["statuses"])),
                            "system_status": s["status"], "system_owner": s["owner"], "rows": t["rows"][:10],
                            "support": {f: _json(s.get(f)) for f in SUPPORT_FIELDS}})
        else:
            matched += 1

    only_system = [k for k in system if k not in tracker_lines]
    for k in only_system:
        s = system[k]
        results.append({"kind": "missing_in_file", "order_number": s["order_number"], "sap_code": s["sap_code"],
                        "differences": ["In the session's report but not in the tracker"],
                        "system_status": s["status"], "system_owner": s["owner"]})
    counts = {
        "compared": len(tracker_lines) - sum(1 for r in results if r["kind"] == "missing_in_system"),
        "matched": matched,
        "mismatched": sum(1 for r in results if r["kind"] == "different"),
        "missing_in_system": sum(1 for r in results if r["kind"] == "missing_in_system"),
        "missing_in_file": len(only_system),
    }
    return results, counts


def _json(value):
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def run(check: BaselineCheck, session) -> BaselineCheck:
    """Compare ``check.file`` with the lines of ``session`` (an E2ERun)."""
    try:
        lines, rows, sheet = read_tracker(check.file.path)
    except SheetError as exc:
        check.message = str(exc)
        check.save()
        return check
    fields = {"order_number", "sap_code", "status", "owner", *SUPPORT_FIELDS, *(f for f, _ in QTY_FIELDS)}
    system_rows = list(session.lines.values(*fields))
    results, counts = compare(lines, system_rows, label_sets())
    check.baseline_rows = rows
    for k, v in counts.items():
        setattr(check, k, v)
    check.run = session
    check.snapshot_owner = session.created_by or ""
    check.snapshot_at = session.created_at
    check.results = results[:MAX_STORED]
    check.message = (
        f"Read {rows} tracker row(s) from sheet '{sheet}' as {len(lines)} order line(s). "
        f"{counts['matched']} match the report, {counts['mismatched']} differ, "
        f"{counts['missing_in_system']} are only in the tracker, {counts['missing_in_file']} only in the report."
        + (f" Showing the first {MAX_STORED} differences." if len(results) > MAX_STORED else "")
    )
    check.save()
    return check
