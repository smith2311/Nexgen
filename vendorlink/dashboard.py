"""VendorLink Admin Console — the dashboard's data layer.

Everything the console's overview screen plots is assembled here, so the view
stays a thin render and the numbers can be tested without a request.

Three rules shape what this module will and will not produce, because the
VendorLink tables are small and uneven and a dashboard that hides that is worse
than no dashboard:

1. **Money is never summed across currencies.** Bids arrive in EUR, AED, USD and
   INR with no stored FX rate, so a single "total bid value" tile would be a
   made-up number. Costs are therefore reported per currency, each on its own
   row, and the screen says so.

2. **A section with no rows renders a sentence, not an empty chart.** An axis
   with nothing on it reads as "loading" or "broken"; a line of prose saying the
   table is empty does not. Tables that are empty module-wide (scorecards, rate
   cards) are simply left off this screen rather than given a placeholder card.

3. **Gaps in a time series are zeros, not missing points.** The month buckets run
   continuously from the first record to today, so a quiet month is visibly
   quiet rather than silently skipped.
"""

from __future__ import annotations

import datetime as _dt
from collections import Counter, defaultdict
from decimal import Decimal

from django.contrib.auth.models import User
from django.db.models import Count, Q
from django.utils import timezone

from .models import (
    Capability,
    CountrySearchEvent,
    Vendor,
    VendorBid,
    VendorRegistration,
    VendorRequest,
    ZoomMeeting,
)
from .utils import canonical_country

#: How far back "new this month" counts. Calendar months would make the tile
#: mean something different on the 1st than on the 28th.
RECENT_DAYS = 30

#: The cost columns a bid carries. Summed only within one currency.
BID_COST_FIELDS = (
    "storage_cost",
    "inbound_cost",
    "outbound_cost",
    "pick_cost",
    "packing_cost",
    "last_mile_charges",
    "manpower_charges",
)


# ── small helpers ────────────────────────────────────────────────────────────
def _month_key(value):
    return value.strftime("%Y-%m")


def _month_label(key):
    return _dt.datetime.strptime(key, "%Y-%m").strftime("%b %Y")


def _month_span(earliest, latest):
    """Every month key from ``earliest`` to ``latest`` inclusive, in order.

    Returns [] when there is nothing to span. Built by walking rather than by
    subtracting dates so a span crossing a year boundary needs no special case.
    """
    if earliest is None or latest is None:
        return []
    keys, cursor = [], _dt.date(earliest.year, earliest.month, 1)
    end = _dt.date(latest.year, latest.month, 1)
    while cursor <= end:
        keys.append(cursor.strftime("%Y-%m"))
        cursor = _dt.date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)
    return keys


def _pct(part, whole):
    """Percent of ``whole``, or 0 when there is no whole to be part of."""
    return round(part * 100 / whole, 1) if whole else 0


# ── the sections ─────────────────────────────────────────────────────────────
def _shared_counts():
    """The handful of totals several sections each need.

    Computed once and threaded through rather than recounted per section: the
    KPI row, the conversion meters and the registration card all want the same
    registration and bid totals, and counting them separately both wasted five
    round trips and made it possible for two cards on one screen to disagree
    after a concurrent write.
    """
    status_counts = {
        row["status"]: row["n"]
        for row in VendorRegistration.objects.values("status").annotate(n=Count("id"))
    }
    return {
        "vendors": Vendor.objects.filter(is_active=True).count(),
        "vendor_countries": Vendor.objects.filter(is_active=True)
                                  .values_list("country", flat=True),
        "reg_status": status_counts,
        "regs": sum(status_counts.values()),
        "requests": VendorRequest.objects.count(),
        "answered": VendorRequest.objects.annotate(n=Count("bids")).filter(n__gt=0).count(),
        "bids": VendorBid.objects.count(),
        "shortlisted": VendorBid.objects.filter(is_selected=True).count(),
    }


def _headline(now, user_total, counts):
    """The KPI row: a current value plus a genuine 30-day delta.

    Only counts that have a creation timestamp carry a delta. Inventing one for
    a table without dates — by comparing against nothing — is how dashboards
    start lying in their first row.
    """
    since = now - _dt.timedelta(days=RECENT_DAYS)
    vendors, regs = counts["vendors"], counts["regs"]
    reqs, bids = counts["requests"], counts["bids"]

    return [
        {
            "key": "vendors", "label": "Active vendors", "value": vendors,
            "icon": "fa-building", "accent": "teal",
            "delta": Vendor.objects.filter(is_active=True, created_at__gte=since).count(),
            "foot": "%d countries" % len({
                canonical_country(c) for c in counts["vendor_countries"]
                if canonical_country(c)
            }),
        },
        {
            "key": "regs", "label": "Registrations", "value": regs,
            "icon": "fa-user-plus", "accent": "orange",
            "delta": VendorRegistration.objects.filter(submitted_at__gte=since).count(),
            "foot": "%d awaiting review" % counts["reg_status"].get(
                VendorRegistration.STATUS_PENDING, 0),
        },
        {
            "key": "requests", "label": "RFIs raised", "value": reqs,
            "icon": "fa-paper-plane", "accent": "violet",
            "delta": VendorRequest.objects.filter(created_at__gte=since).count(),
            "foot": "%d received a bid" % counts["answered"],
        },
        {
            "key": "bids", "label": "Bids received", "value": bids,
            "icon": "fa-gavel", "accent": "teal",
            "delta": VendorBid.objects.filter(submitted_at__gte=since).count(),
            "foot": "%d shortlisted" % counts["shortlisted"],
        },
        {
            "key": "users", "label": "VendorLink users", "value": user_total,
            "icon": "fa-users", "accent": "orange",
            # No delta: date_joined belongs to the platform account, not to
            # VendorLink access, so "new users" here would count people who
            # joined another module entirely.
            "delta": None,
            "foot": "%d signed in this month" % User.objects.filter(
                last_login__gte=since).count(),
        },
    ]


def _activity_series(now):
    """Monthly counts of the four things that happen in VendorLink.

    One axis, four series, all plain counts — never a second y-scale. A month
    nobody touched the module shows a zero rather than dropping out.
    """
    buckets = {
        "requests": Counter(), "regs": Counter(),
        "bids": Counter(), "vendors": Counter(),
    }
    stamps = []

    for value in VendorRequest.objects.values_list("created_at", flat=True):
        buckets["requests"][_month_key(value)] += 1
        stamps.append(value)
    for value in VendorRegistration.objects.values_list("submitted_at", flat=True):
        buckets["regs"][_month_key(value)] += 1
        stamps.append(value)
    for value in VendorBid.objects.values_list("submitted_at", flat=True):
        buckets["bids"][_month_key(value)] += 1
        stamps.append(value)
    for value in Vendor.objects.values_list("created_at", flat=True):
        buckets["vendors"][_month_key(value)] += 1
        stamps.append(value)

    if not stamps:
        return {"labels": [], "series": [], "empty": True}

    keys = _month_span(min(stamps), now)
    # A span longer than two years would squeeze the bars to slivers; keep the
    # most recent 24 months and say so on screen rather than silently cropping.
    cropped = len(keys) > 24
    if cropped:
        keys = keys[-24:]

    series = [
        {"key": "requests", "label": "RFIs raised", "slot": 1},
        {"key": "regs", "label": "Registrations", "slot": 2},
        {"key": "bids", "label": "Bids received", "slot": 3},
        {"key": "vendors", "label": "Vendors added", "slot": 4},
    ]
    for entry in series:
        entry["data"] = [buckets[entry["key"]].get(k, 0) for k in keys]
        entry["total"] = sum(entry["data"])

    labels = [_month_label(k) for k in keys]
    return {
        "labels": labels,
        "series": series,
        # The chart's accessible twin, built here rather than in the template:
        # Django cannot index a list by a loop counter, and the JS that would
        # fill the cells instead would leave the table empty with scripting off
        # — which is exactly the reader this table view exists for.
        "table": [
            {"label": label, "values": [s["data"][i] for s in series]}
            for i, label in enumerate(labels)
        ],
        "cropped": cropped,
        "empty": False,
    }


def _capability_coverage(total):
    """How many active vendors hold each capability, as a meter list.

    One row per capability with its own whole (the active-vendor count), which
    is what a meter list is for — and what a pie of ten slices could not show.
    """
    rows = (
        Capability.objects.filter(is_active=True)
        .annotate(
            held=Count("vendors", filter=Q(vendors__is_active=True), distinct=True),
            applied=Count("registrations", distinct=True),
        )
        .order_by("-held", "label")
    )
    return {
        "total": total,
        "rows": [
            {
                "label": c.label, "icon": c.icon, "held": c.held,
                "applied": c.applied, "pct": _pct(c.held, total),
            }
            for c in rows
        ],
    }


def _registration_outcomes(shared):
    """Approved / rejected / pending — states, so they wear status colours."""
    counts = shared["reg_status"]
    total = shared["regs"]
    spec = (
        (VendorRegistration.STATUS_APPROVED, "Approved", "good", "fa-circle-check"),
        (VendorRegistration.STATUS_PENDING, "Awaiting review", "warning", "fa-clock"),
        (VendorRegistration.STATUS_REJECTED, "Rejected", "critical", "fa-circle-xmark"),
    )
    rows = [
        {
            "key": key, "label": label, "status": status, "icon": icon,
            "count": counts.get(key, 0), "pct": _pct(counts.get(key, 0), total),
        }
        for key, label, status, icon in spec
    ]
    decided = counts.get(VendorRegistration.STATUS_APPROVED, 0) + counts.get(
        VendorRegistration.STATUS_REJECTED, 0)
    return {
        "rows": rows,
        "total": total,
        "approval_rate": _pct(counts.get(VendorRegistration.STATUS_APPROVED, 0), decided),
        "decided": decided,
    }


def _conversion_rates(counts):
    """The module's three conversion ratios, each against its own whole.

    Deliberately NOT drawn as a funnel. A funnel's bars share one scale and
    narrow stage by stage, which only reads correctly when every stage counts
    the same kind of thing. Here they do not: there are 12 RFIs and 17 bids, so
    a shared scale would draw "bids" wider than "RFIs raised" and invite the
    reader to subtract one from the other. A meter list gives each ratio its own
    denominator, which is what each of these actually has.
    """
    reqs, answered = counts["requests"], counts["answered"]
    bids, chosen = counts["bids"], counts["shortlisted"]
    regs = counts["regs"]
    approved = counts["reg_status"].get(VendorRegistration.STATUS_APPROVED, 0)

    rows = [
        {
            "label": "RFIs that drew a bid", "value": answered, "whole": reqs,
            "pct": _pct(answered, reqs), "icon": "fa-paper-plane",
            "note": "%d of %d sent" % (answered, reqs),
        },
        {
            "label": "Bids shortlisted", "value": chosen, "whole": bids,
            "pct": _pct(chosen, bids), "icon": "fa-gavel",
            "note": "%d of %d received" % (chosen, bids),
        },
        {
            "label": "Registrations approved", "value": approved, "whole": regs,
            "pct": _pct(approved, regs), "icon": "fa-user-check",
            "note": "%d of %d submitted" % (approved, regs),
        },
    ]
    return {
        "rows": rows,
        # Printed as its own figure, not as a bar: it is a rate, not a share of
        # anything, so it has no meaningful 100% to sit against.
        "bids_per_rfi": round(bids / answered, 1) if answered else 0,
        "answered": answered,
    }


def _bid_currencies():
    """Bid counts and cost totals, kept strictly inside one currency each.

    There is no FX rate anywhere in the model, so the totals below are four
    separate numbers that happen to share a table — never an addition. The
    template prints each with its own code for the same reason.
    """
    rows = defaultdict(lambda: {"bids": 0, "total": Decimal("0"), "requests": set()})
    for bid in VendorBid.objects.values("currency", "vendor_request_id", *BID_COST_FIELDS):
        entry = rows[bid["currency"] or "—"]
        entry["bids"] += 1
        entry["requests"].add(bid["vendor_request_id"])
        entry["total"] += sum(
            (bid[f] or Decimal("0")) for f in BID_COST_FIELDS
        )

    out = [
        {
            "currency": code,
            "bids": data["bids"],
            "requests": len(data["requests"]),
            "total": data["total"],
            "avg": (data["total"] / data["bids"]) if data["bids"] else Decimal("0"),
        }
        for code, data in rows.items()
    ]
    out.sort(key=lambda r: (-r["bids"], r["currency"]))
    top = max((r["bids"] for r in out), default=0)
    for row in out:
        row["pct"] = _pct(row["bids"], top)
    return out


def _country_footprint():
    """One row per country: vendors, registrations, RFIs and searches.

    A table rather than a chart because this is four measures across up to a
    dozen named places — past about seven colour classes a chart stops being
    readable and a table starts being the honest answer. Names are canonicalised
    first so "india" and "India" are one row.
    """
    tally = defaultdict(lambda: {"vendors": 0, "regs": 0, "requests": 0, "searches": 0})

    for country in Vendor.objects.filter(is_active=True).values_list("country", flat=True):
        name = canonical_country(country)
        if name:
            tally[name]["vendors"] += 1
    for country in VendorRegistration.objects.values_list("country", flat=True):
        name = canonical_country(country)
        if name:
            tally[name]["regs"] += 1
    for country in VendorRequest.objects.values_list("country", flat=True):
        name = canonical_country(country)
        if name:
            tally[name]["requests"] += 1
    for country in CountrySearchEvent.objects.values_list("country", flat=True):
        name = canonical_country(country)
        if name:
            tally[name]["searches"] += 1

    rows = [dict(country=name, **data) for name, data in tally.items()]
    for row in rows:
        row["activity"] = row["vendors"] + row["regs"] + row["requests"]
    # Sorted by total activity, not by vendor count: the busiest country in
    # this dataset (Germany — nine RFIs) has no onboarded vendor at all, and a
    # vendors-first sort pushed it below places with one quiet vendor.
    rows.sort(key=lambda r: (-r["activity"], -r["vendors"], r["country"]))
    top = max((r["activity"] for r in rows), default=0)
    for row in rows:
        row["pct"] = _pct(row["activity"], top)
    return rows


def _recent(now, limit=8):
    """A merged, newest-first feed of the things that just happened."""
    feed = []
    for reg in VendorRegistration.objects.order_by("-submitted_at")[:limit]:
        feed.append({
            "when": reg.submitted_at, "icon": "fa-user-plus", "accent": "orange",
            "title": "%s registered" % reg.vendor_name,
            "detail": "%s · %s" % (reg.country or "—", reg.get_status_display()),
        })
    for req in VendorRequest.objects.select_related("raised_by").order_by("-created_at")[:limit]:
        feed.append({
            "when": req.created_at, "icon": "fa-paper-plane", "accent": "violet",
            "title": req.subject,
            "detail": "RFI to %s · %d recipient%s" % (
                req.country or "—", req.recipient_count,
                "" if req.recipient_count == 1 else "s"),
        })
    for bid in VendorBid.objects.select_related("vendor_request").order_by("-submitted_at")[:limit]:
        feed.append({
            "when": bid.submitted_at, "icon": "fa-gavel", "accent": "teal",
            "title": "Bid #%d on %s" % (
                bid.bid_number,
                bid.vendor_request.subject if bid.vendor_request else "an RFI"),
            "detail": "%s · %s" % (bid.currency, bid.get_status_display()),
        })
    for meeting in ZoomMeeting.objects.order_by("-created_at")[:limit]:
        feed.append({
            "when": meeting.created_at, "icon": "fa-video", "accent": "teal",
            "title": meeting.topic,
            "detail": "Meeting · %s" % meeting.get_status_display(),
        })

    feed.sort(key=lambda row: row["when"], reverse=True)
    return feed[:limit]


# ── entry point ──────────────────────────────────────────────────────────────
def overview(user_total):
    """Everything the console dashboard renders, in one dict.

    ``user_total`` is passed in rather than recomputed: the console already
    builds the VendorLink user queryset to split portal from staff accounts, and
    counting it twice would mean two different definitions of "user" on one
    screen.
    """
    now = timezone.now()
    counts = _shared_counts()
    return {
        "kpis": _headline(now, user_total, counts),
        "activity": _activity_series(now),
        "capabilities": _capability_coverage(counts["vendors"]),
        "registrations": _registration_outcomes(counts),
        "conversion": _conversion_rates(counts),
        "currencies": _bid_currencies(),
        "countries": _country_footprint(),
        "recent": _recent(now),
        "generated_at": now,
    }
