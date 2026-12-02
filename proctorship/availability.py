"""Reading and writing proctor availability, and the views the dashboard draws from it.

A day a proctor has not marked has no row and reads as "not marked" — whether
an unmarked day should count as available or as tentative is still an open
business decision, so nothing here guesses: unmarked is shown as its own state.
"""

from collections import Counter, defaultdict
from datetime import date, timedelta

from django.db.models import Count, Q
from django.utils import timezone

from . import countries, holiday_loader
from .models import Availability, Congress, Holiday

STATUS_LABELS = dict(Availability.STATUS_CHOICES)
UNMARKED = "unmarked"

# How a proctor's days in a date range sum up, best first.
BUCKETS = [
    ("available", "Available"),
    ("tentative", "Tentative"),
    ("partial", "Partly available"),
    ("unavailable", "Unavailable"),
    (UNMARKED, "Not marked"),
]
BUCKET_LABELS = dict(BUCKETS)
BUCKET_ORDER = {key: i for i, (key, _) in enumerate(BUCKETS)}

CALENDAR_MONTHS = 12      # a proctor's page shows this month and the next eleven
MAX_RANGE_DAYS = 92       # the dashboard's availability grid
EDIT_GRACE_DAYS = 1       # a proctor ahead of India's clock can still mark their today


def daterange(start, end):
    day = start
    while day <= end:
        yield day
        day += timedelta(days=1)


def parse_date(text, default=None):
    try:
        return date.fromisoformat((text or "").strip())
    except ValueError:
        return default


def add_months(day, months):
    """First day of the month `months` after the month of `day`."""
    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def calendar_window(today=None):
    """First and last day a proctor's page shows: this month and the next eleven."""
    today = today or timezone.localdate()
    start = today.replace(day=1)
    return start, add_months(start, CALENDAR_MONTHS) - timedelta(days=1)


def editable_from(today=None):
    """The first day a proctor may still change — earlier days are history."""
    return (today or timezone.localdate()) - timedelta(days=EDIT_GRACE_DAYS)


# ── Reference markers ─────────────────────────────────────────────────────────
def holidays_between(start, end, codes):
    """{date: [(country code, name)]} of active holidays in these countries, plus the all-country ones."""
    holiday_loader.ensure(range(start.year, end.year + 1))
    found = defaultdict(list)
    rows = (Holiday.objects.filter(is_active=True, date__range=(start, end))
            .filter(Q(country__in=[c for c in codes if c]) | Q(country=""))
            .order_by("date", "country").values_list("date", "country", "name"))
    for day, code, name in rows:
        found[day].append((code, name))
    return found


def congresses_between(start, end):
    return list(Congress.objects.filter(start_date__lte=end, end_date__gte=start))


def congress_json(congress):
    return {
        "name": congress.name,
        "start": congress.start_date.isoformat(),
        "end": congress.end_date.isoformat(),
        "place": congress.place,
        "website": congress.website,
    }


# ── Visits a proctor has said yes to ──────────────────────────────────────────
BOOKED = "booked"


def booked_days(proctor_ids, start, end):
    """{proctor id: {date: request}} — the days of visits a proctor is confirmed for (they answered Available).

    Those days are locked on the proctor's calendar (they can't mark them any more; a change goes
    through Meril), and count as taken everywhere else.
    """
    from .models import Offer, ProctorshipRequest

    found = defaultdict(dict)
    offers = (Offer.objects.filter(proctor_id__in=list(proctor_ids), status=Offer.APPROVED,
                                   request__status=ProctorshipRequest.CONFIRMED,
                                   request__first_date__lte=end, request__last_date__gte=start)
              .select_related("request"))
    for offer in offers:
        req = offer.request
        for day in daterange(max(req.first_date, start), min(req.last_date, end)):
            found[offer.proctor_id][day] = req
    return found


def booking_label(req):
    return f"{req.reference} · {req.hospital}, {req.city}"


# ── One proctor ───────────────────────────────────────────────────────────────
def calendar_data(proctor, today=None):
    """Everything a proctor's calendar page draws, as JSON-ready values."""
    today = today or timezone.localdate()
    start, end = calendar_window(today)
    marks = dict(proctor.availability.filter(date__range=(start, end)).values_list("date", "status"))
    holidays = holidays_between(start, end, [proctor.country])
    booked = booked_days([proctor.id], start, end).get(proctor.id, {})
    return {
        "today": today.isoformat(),
        "start": start.isoformat(),
        "end": end.isoformat(),
        "editableFrom": editable_from(today).isoformat(),
        "marks": {day.isoformat(): status for day, status in marks.items()},
        "holidays": {day.isoformat(): " · ".join(name for _, name in names) for day, names in holidays.items()},
        "congresses": [congress_json(c) for c in congresses_between(start, end)],
        # Visits they said yes to: shown, and locked — "contact" is who to write to for a change.
        "booked": {day.isoformat(): booking_label(req) for day, req in booked.items()},
        "contact": _contact(),
    }


def _contact():
    from email.utils import parseaddr

    from . import emails

    name, address = parseaddr(emails.proctor_sender())
    return {"name": name or "Meril", "email": address}


def apply_changes(proctor, changes, changed_by=""):
    """Set (status) or clear (None) days of a proctor's calendar; {date: status or None}."""
    clear = [day for day, status in changes.items() if status is None]
    keep = [Availability(proctor=proctor, date=day, status=status, changed_by=changed_by)
            for day, status in changes.items() if status is not None]
    if clear:
        Availability.objects.filter(proctor=proctor, date__in=clear).delete()
    if keep:
        Availability.objects.bulk_create(
            keep, update_conflicts=True, unique_fields=["proctor", "date"],
            update_fields=["status", "updated_at", "changed_by"],
        )
    proctor.availability_updated_at = timezone.now()
    proctor.save(update_fields=["availability_updated_at", "updated_at"])


def upcoming_counts(proctor, today=None):
    """{status: days} marked from today on."""
    today = today or timezone.localdate()
    counts = dict(proctor.availability.filter(date__gte=today).values_list("status").annotate(n=Count("id")))
    return {status: counts.get(status, 0) for status in Availability.STATUSES}


# ── Every proctor ─────────────────────────────────────────────────────────────
def classify(counts, total):
    """Which bucket a proctor's days in a range fall in. `counts` is {status: days}."""
    available = counts.get(Availability.AVAILABLE, 0)
    tentative = counts.get(Availability.TENTATIVE, 0)
    if total and available == total:
        return "available"
    if total and available + tentative == total:
        return "tentative"
    if available + tentative:
        return "partial"
    if counts.get(Availability.UNAVAILABLE, 0):
        return "unavailable"
    return UNMARKED


def grid(start, end, proctors, weekdays_only=False):
    """Who is available from `start` to `end`: one row per proctor, one cell per day.

    With `weekdays_only` Saturdays and Sundays still show but do not count
    towards a proctor's bucket, so "available all days" means every weekday.
    """
    proctors = list(proctors)
    days = list(daterange(start, end))
    counted = {d for d in days if not weekdays_only or d.weekday() < 5}

    marks = defaultdict(dict)
    for proctor_id, day, status in (Availability.objects
                                    .filter(proctor__in=proctors, date__range=(start, end))
                                    .values_list("proctor_id", "date", "status")):
        marks[proctor_id][day] = status

    holidays = holidays_between(start, end, {p.country for p in proctors})
    by_country = defaultdict(dict)  # {country: {date: name}}, "" for every country
    for day, names in holidays.items():
        for code, name in names:
            by_country[code][day] = name
    congresses = congresses_between(start, end)
    booked = booked_days([p.id for p in proctors], start, end)

    rows = []
    for proctor in proctors:
        own = marks.get(proctor.id, {})
        taken = booked.get(proctor.id, {})
        cells, counts = [], Counter()
        for day in days:
            status = BOOKED if day in taken else own.get(day, "")
            holiday = by_country[proctor.country].get(day) or by_country[""].get(day, "")
            label = f"Booked: {booking_label(taken[day])}" if status == BOOKED else STATUS_LABELS.get(status, "Not marked")
            cells.append({"date": day, "status": status, "label": label, "holiday": holiday, "counted": day in counted})
            if day in counted:  # a booked day is taken: it counts as unavailable for anything else
                counts[Availability.UNAVAILABLE if status == BOOKED else status or UNMARKED] += 1
        # Neighbouring days with the same status draw as one bar.
        for before, after in zip(cells, cells[1:]):
            if before["status"] == after["status"]:
                before["joins_next"] = after["joins_prev"] = True
        bucket = classify(counts, len(counted))
        rows.append({
            "proctor": proctor, "cells": cells, "bucket": bucket, "bucket_label": BUCKET_LABELS[bucket],
            "available": counts[Availability.AVAILABLE], "tentative": counts[Availability.TENTATIVE],
            "unavailable": counts[Availability.UNAVAILABLE], "unmarked": counts[UNMARKED],
        })
    rows.sort(key=lambda r: (BUCKET_ORDER[r["bucket"]], -r["available"], -r["tentative"], r["proctor"].name.casefold()))

    head = [{
        "date": day,
        "weekend": day.weekday() >= 5,
        "counted": day in counted,
        "congresses": [c.name for c in congresses if c.start_date <= day <= c.end_date],
    } for day in days]
    totals = Counter(r["bucket"] for r in rows)
    return {
        "days": head,
        "rows": rows,
        "buckets": [{"key": key, "label": label, "count": totals.get(key, 0)} for key, label in BUCKETS],
        "counted_days": len(counted),
    }


def month(year, month_no, proctors, today=None):
    """The dashboard's month calendar: per day, how many proctors marked each status."""
    today = today or timezone.localdate()
    proctors = list(proctors)
    first = date(year, month_no, 1)
    last = add_months(first, 1) - timedelta(days=1)
    grid_start = first - timedelta(days=first.weekday())
    grid_end = last + timedelta(days=6 - last.weekday())

    per_day = defaultdict(Counter)
    for day, status, n in (Availability.objects
                           .filter(proctor__in=proctors, date__range=(grid_start, grid_end))
                           .values_list("date", "status").annotate(n=Count("id"))):
        per_day[day][status] = n
    # A proctor booked for a visit that day is taken, whatever they had marked.
    booked = booked_days([p.id for p in proctors], grid_start, grid_end)
    if booked:
        was = {(pid, day): status for pid, day, status in Availability.objects
               .filter(proctor_id__in=list(booked), date__range=(grid_start, grid_end))
               .values_list("proctor_id", "date", "status")}
        for pid, days_taken in booked.items():
            for day in days_taken:
                if (pid, day) in was:
                    per_day[day][was[pid, day]] -= 1
                per_day[day][Availability.UNAVAILABLE] += 1
    holidays = holidays_between(grid_start, grid_end, {p.country for p in proctors})
    congresses = congresses_between(grid_start, grid_end)
    total = len(proctors)

    weeks, week = [], []
    for day in daterange(grid_start, grid_end):
        counts = per_day.get(day, Counter())
        marked = sum(counts.values())
        week.append({
            "date": day,
            "in_month": day.month == month_no,
            "today": day == today,
            "weekend": day.weekday() >= 5,
            "available": counts.get(Availability.AVAILABLE, 0),
            "tentative": counts.get(Availability.TENTATIVE, 0),
            "unavailable": counts.get(Availability.UNAVAILABLE, 0),
            "unmarked": max(total - marked, 0),
            # What a requester sees: one number — available, tentative or not marked (which counts as tentative).
            "open": max(total - counts.get(Availability.UNAVAILABLE, 0), 0),
            "holidays": [f"{countries.name(code)}: {name}" for code, name in holidays.get(day, [])],
            "congresses": [c.name for c in congresses if c.start_date <= day <= c.end_date],
        })
        if len(week) == 7:
            weeks.append(week)
            week = []
    return {
        "first": first,
        "prev": add_months(first, -1),
        "next": add_months(first, 1),
        "weeks": weeks,
        "total": total,
        "congresses": [c for c in congresses if c.start_date <= last and c.end_date >= first],
    }
