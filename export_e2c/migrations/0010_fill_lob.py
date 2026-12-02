"""
Fill Line of Business (LOB) on dashboards already generated.

LOB was blank because it came only from the E2E LOB Master, which nobody had
filled. As agreed with the business it now follows the Billing Dashboard's LOB
criteria first (its master, by material code, group, prefix or product
hierarchy), and only where they find nothing the session's allocation file
(its Category is the LOB) — services/lob.py. Generating the same files again
is refused, so this re-applies the rule to stored lines.

The rule is frozen here (a migration must not import code that later
changes); services/lob.py is the live copy.
"""
from django.db import migrations

UNCLASSIFIED = "Unclassified"


def _k(value):
    return "" if value is None else str(value).strip().casefold()


def _norm(header):
    return "".join(ch for ch in str(header or "").lower().replace("%", "percent") if ch.isalnum())


def _ph(raw):
    found = {}
    for key, value in (raw or {}).items():
        n = _norm(key)
        if n in ("phlevel01desc", "phlevel02desc") and n not in found and value not in (None, ""):
            found[n] = str(value).strip()
    return found.get("phlevel01desc", ""), found.get("phlevel02desc", "")


def forwards(apps, schema_editor):
    LobMap = apps.get_model("billing_dashboard", "LobMap")
    AllOrder = apps.get_model("export_e2c", "AllOrder")
    AllocationLine = apps.get_model("export_e2c", "AllocationLine")
    Order = apps.get_model("export_e2c", "E2EOrder")
    Run = apps.get_model("export_e2c", "E2ERun")

    code, mgroup, ph, prefix = {}, {}, {}, []
    for key_type, value, lob in LobMap.objects.filter(is_deleted=False, is_active=True) \
            .values_list("key_type", "key_value", "lob"):
        key = _k(value)
        if key_type == "MATERIAL_CODE":
            code[key] = lob
        elif key_type == "MATERIAL_GROUP":
            mgroup[key] = lob
        elif key_type == "MATERIAL_PREFIX":
            prefix.append((key, lob))
        else:
            ph[key] = lob
    prefix.sort(key=lambda kv: len(kv[0]), reverse=True)

    alloc_line, alloc_code = {}, {}

    def resolve(material, material_group, raw, order):
        g, c = _k(material_group), _k(material)
        if c in code:
            return code[c]
        if g in mgroup:
            return mgroup[g]
        for p, lob in prefix:
            if p and c.startswith(p):
                return lob
        ph1, ph2 = _ph(raw)
        if ph1 and _k(ph1) in ph:
            return ph[_k(ph1)]
        if (_k(order), c) in alloc_line:
            return alloc_line[(_k(order), c)]
        if c in alloc_code:
            return alloc_code[c]
        return ph2 or ph1 or UNCLASSIFIED

    for run in Run.objects.all():
        alloc_line.clear()
        alloc_code.clear()
        for so, sap, category in AllocationLine.objects.filter(upload_id=run.allocation_upload_id, is_deleted=False) \
                .values_list("so_number", "sap_code", "category"):
            category = (category or "").strip()
            if category:
                alloc_line.setdefault((_k(so), _k(sap)), category)
                alloc_code.setdefault(_k(sap), category)
        by_line = {}
        rows = AllOrder.objects.filter(upload_id=run.orders_upload_id, is_deleted=False).values(
            "sales_document", "material", "sold_to_name", "material_group", "raw")
        for o in rows.iterator(chunk_size=2000):
            key = (_k(o["sales_document"]), _k(o["material"]), _k(o["sold_to_name"]))
            by_line.setdefault(key, set()).add(
                resolve(o["material"], o["material_group"], o["raw"], o["sales_document"]))
        updates = []
        for line in Order.objects.filter(run=run).only("pk", "order_number", "sap_code", "sold_to_name", "lob"):
            lobs = by_line.get((_k(line.order_number), _k(line.sap_code), _k(line.sold_to_name)), set())
            real = sorted(lob for lob in lobs if lob and lob != UNCLASSIFIED)
            lob = real[0] if real else (UNCLASSIFIED if lobs else None)
            if lob is not None and lob != line.lob:
                line.lob = lob
                updates.append(line)
        Order.objects.bulk_update(updates, ["lob"], batch_size=2000)


class Migration(migrations.Migration):

    dependencies = [
        ("export_e2c", "0009_agreed_status_rules"),
        ("billing_dashboard", "0006_per_upload_snapshot_key"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
