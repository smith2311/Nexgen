"""The GST work queues in front of the Part I, Part II and Part III screens.

Each screen opens on a list of what is still to be filled rather than on an
empty picker. One row per EPCG application, so a merged one is listed once
under its group number and opens on its first member — the same rule as the
Indent dropdown (views_part_i._applications).

Each screen supplies a `classify(members)` returning (bucket, status, css):
the bucket is the tab the row sits under, the status is the pill text. The
"all" tab lists every row.
"""
from django.utils.http import urlencode

from . import part_i as part_i_service
from . import workflow


def _applications(eligible):
    """Eligible requests grouped into applications, first member first."""
    groups, order = {}, []
    for req in eligible:
        group_id = req.part_i.merge_group_id
        key = ("g", group_id) if group_id else ("r", req.pk)
        if key not in groups:
            groups[key] = None
            order.append((key, req))
    out = []
    for key, req in order:
        out.append(workflow.members_of(req) if key[0] == "g" else [req])
    return out


def _row(members, bucket, status, css):
    primary = members[0]
    part_i = primary.part_i
    group = part_i.merge_group
    pos = [po for m in members for po in m.part_i.purchase_orders.all()]
    return {
        "id": primary.pk,
        "label": group.group_no if group is not None else primary.request_no,
        "merged": group is not None,
        "request_nos": ", ".join(m.request_no for m in members),
        "indent_no": part_i_service.joined(
            m.part_i.indent_no or m.indent_no for m in members),
        "company": str(primary.company) if primary.company else "—",
        "po_no": part_i_service.joined(po.po_no for po in pos),
        "supplier": part_i_service.joined(
            (po.supplier_name_address or "").split("\n")[0] for po in pos),
        "licence_no": part_i.epcg_license_no,
        "gst_assignee": (primary.gst_assignee_name
                         or primary.gst_assignee_email or "—"),
        "updated_at": max(m.updated_at for m in members),
        "bucket": bucket,
        "status": status,
        "status_css": css,
    }


def build(eligible, classify, tabs, tab, base_url):
    """The queue for one screen.

    `tabs` is [(key, label, icon), ...] with "all" last; `tab` is the one
    asked for, falling back to the first.
    """
    rows = []
    for members in _applications(eligible):
        bucket, status, css = classify(members)
        rows.append(_row(members, bucket, status, css))

    keys = [key for key, _label, _icon in tabs]
    if tab not in keys:
        tab = keys[0]
    counts = {key: sum(1 for r in rows if key == "all" or r["bucket"] == key)
              for key in keys}
    return {
        "tab": tab,
        "tabs": [{"key": key, "label": label, "icon": icon,
                  "count": counts[key],
                  "url": f"{base_url}?{urlencode({'tab': key})}"}
                 for key, label, icon in tabs],
        "rows": [r for r in rows if tab == "all" or r["bucket"] == tab],
        "base_url": base_url,
    }
