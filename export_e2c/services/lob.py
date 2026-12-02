"""
export_e2c/services/lob.py

Line of Business (LOB) for an order line — agreed with the business (Nov 2026):
the LOB is looked up by the line's **Matl Grp Desc.** in the All Order Dump,
in the E2E LOB Master (Matl Grp Desc. → LOB, on the Settings page, seeded from
"Fetch LOB from All Dump - Matl Grp Desc.xlsx"). A description the master does
not list, or a blank one, is **Others**.

It replaces the earlier chain (the Billing Dashboard's LOB master, then the
allocation file's Category, then the product hierarchy), which gave one
Matl Grp Desc. several LOBs depending on which source matched first.

Descriptions are compared ignoring letter case and runs of spaces.

``refresh`` re-applies this to dashboards already generated, so a new LOB
Master shows without generating again.
"""
from __future__ import annotations

from django.db import transaction

from ..models import AllOrder, E2EOrder, E2ERun, LobMaster
from .sheet import normalize_header

OTHERS = "Others"
_MATL_GRP_DESC = normalize_header("Matl Grp Desc.")


def _k(value):
    return "" if value is None else " ".join(str(value).split()).casefold()


def matl_grp_desc(raw):
    """The Matl Grp Desc. of an All Order Dump row, from its JSON."""
    for key, value in (raw or {}).items():
        if normalize_header(key) == _MATL_GRP_DESC and value not in (None, ""):
            return str(value)
    return ""


class LobResolver:
    def __init__(self):
        self.by_desc = {_k(desc): lob for desc, lob in LobMaster.objects.values_list("matl_grp_desc", "lob")
                        if lob and lob.strip()}

    def resolve(self, raw):
        return self.by_desc.get(_k(matl_grp_desc(raw)), OTHERS)


def options():
    """Every LOB the master can give, then Others — the Dashboard's LOB choices."""
    lobs = {lob.strip() for lob in LobMaster.objects.values_list("lob", flat=True) if lob and lob.strip()}
    return sorted(lobs - {OTHERS}, key=str.casefold) + [OTHERS]


def pick(lobs):
    """One LOB for a line built from several order rows: a mapped one before Others."""
    if not lobs:
        return None
    real = sorted(lob for lob in lobs if lob and lob != OTHERS)
    return real[0] if real else OTHERS


def _lobs_by_line(upload_id, resolver):
    """(SO, material, sold-to) → the LOBs of that line's rows in one All Order Dump."""
    by_line = {}
    rows = AllOrder.objects.filter(upload=upload_id).values("sales_document", "material", "sold_to_name", "raw")
    for o in rows.iterator(chunk_size=2000):
        key = (_k(o["sales_document"]), _k(o["material"]), _k(o["sold_to_name"]))
        by_line.setdefault(key, set()).add(resolver.resolve(o["raw"]))
    return by_line


def refresh(runs=None, resolver=None):
    """Re-apply the LOB rule to stored dashboards; returns lines changed.
    Dashboards generated from the same All Order Dump read it once."""
    resolver = resolver or LobResolver()
    changed, by_upload = 0, {}
    for run in (runs if runs is not None else E2ERun.objects.all()):
        if run.orders_upload_id not in by_upload:
            by_upload[run.orders_upload_id] = _lobs_by_line(run.orders_upload_id, resolver)
        by_line = by_upload[run.orders_upload_id]
        updates = []
        for line in E2EOrder.objects.filter(run=run).only("pk", "order_number", "sap_code", "sold_to_name", "lob"):
            lob = pick(by_line.get((_k(line.order_number), _k(line.sap_code), _k(line.sold_to_name)), set()))
            if lob is not None and lob != line.lob:
                line.lob = lob
                updates.append(line)
        with transaction.atomic():
            E2EOrder.objects.bulk_update(updates, ["lob"], batch_size=2000)
        changed += len(updates)
    return changed
