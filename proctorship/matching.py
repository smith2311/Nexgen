"""How each proctor fits a request — the request form's proctor list, A to Z.

A proctor who can't come is greyed out and can't be chosen: they marked one of the
visit days unavailable, or another visit already has them on those days. Available
and tentative proctors can be. Choosing by specialty stays with the approver, so the
list isn't ordered by fit; each proctor still carries how they fit, as tags, and a
score out of 100:

  • expertise, 50 — the share of what the cases need that they have done
    (the Myval series, mitral, transcarotid, valve-in-valve, …; masters.needs);
  • availability, 30 — every visit day marked available; 15 when some are
    still tentative (a day they haven't marked counts as tentative);
  • country, 15 — the hospital is in their country;
  • language, 5 — they speak the preferred language.
"""

from collections import defaultdict

from . import availability as av
from . import countries, masters, vocab
from .models import Availability, Offer, Proctor, ProctorshipRequest

WEIGHTS = {"expertise": 50, "available": 30, "tentative": 15, "unknown": 0, "country": 15, "language": 5}

# Another request that holds a proctor (confirmed), or is waiting for their answer (asked, or tentative).
HOLDING = (Offer.APPROVED,)
ASKED = (Offer.SENT, Offer.TENTATIVE, Offer.ACCEPTED)
LIVE_REQUESTS = (ProctorshipRequest.OFFERING, ProctorshipRequest.TENTATIVE, ProctorshipRequest.CONFIRMED)


def sort_name(name):
    """ "Dr. Claire Dubois" sorts as "claire dubois" — with the names that have no title, not under D."""
    return " ".join(w for w in name.casefold().split() if w not in vocab.TITLES)


def language_list(text):
    """"French, English" → ["french", "english"]."""
    text = (text or "").replace(";", ",").replace("/", ",")
    return [part.strip().casefold() for part in text.split(",") if part.strip()]


def _day(d):
    return f"{d.day} {d:%b}"


def rank(first, last, *, country="", series="", language="", cases=None, exclude_request=None, proctors=None):
    """The active proctors for a visit from `first` to `last`, A to Z, each with how they fit it."""
    proctors = list(proctors if proctors is not None else Proctor.objects.filter(is_active=True))
    days = list(av.daterange(first, last)) if first and last and first <= last else []
    code = countries.resolve(country)
    wanted = masters.needs(series, cases)
    wanted_languages = language_list(language)

    marks = defaultdict(dict)
    holidays = defaultdict(list)  # {country: ["25 Dec Christmas Day"]}
    elsewhere = defaultdict(list)
    if days:  # without dates there is no availability to weigh — the rest still ranks
        for proctor_id, day, status in (Availability.objects.filter(proctor__in=proctors, date__range=(first, last))
                                        .values_list("proctor_id", "date", "status")):
            marks[proctor_id][day] = status
        for day, names in av.holidays_between(first, last, {p.country for p in proctors}).items():
            for holiday_country, name in names:
                holidays[holiday_country].append(f"{_day(day)} {name}")
        others = (Offer.objects.filter(proctor__in=proctors, status__in=HOLDING + ASKED,
                                       request__status__in=LIVE_REQUESTS,
                                       request__first_date__lte=last, request__last_date__gte=first)
                  .select_related("request"))
        if exclude_request is not None:
            others = others.exclude(request=exclude_request)
        for offer in others:
            elsewhere[offer.proctor_id].append(offer)

    ranked = [_candidate(p, days, marks[p.id], wanted, code, wanted_languages,
                         holidays[p.country] + holidays[""], elsewhere[p.id]) for p in proctors]
    ranked.sort(key=lambda c: sort_name(c["name"]))  # A to Z: the requester looks for a name
    congresses = [c.name for c in av.congresses_between(first, last)] if days else []
    site_holidays = ([f"{_day(day)}: {name}" for day, names in sorted(av.holidays_between(first, last, [code]).items())
                      for holiday_code, name in names if holiday_code == code] if days and code else [])
    return {"candidates": ranked, "needs": [label for _, _, label in wanted], "days": len(days), "congresses": congresses,
            "site_holidays": site_holidays, "site_country": countries.name(code) if code else ""}


def _candidate(proctor, days, marks, wanted, code, wanted_languages, holidays, elsewhere):
    statuses = [marks.get(day, Availability.TENTATIVE) for day in days]  # not marked counts as tentative
    unavailable = [day for day, status in zip(days, statuses) if status == Availability.UNAVAILABLE]
    holding = [o for o in elsewhere if o.status in HOLDING]
    asked = [o for o in elsewhere if o.status in ASKED]

    # One word for the whole visit — the worst day (Vishesh's review): any day unavailable (or booked) makes it
    # Unavailable; else any tentative day Tentative; Available only when every day is. "detail" says more, for
    # the proctorship team.
    if not days:
        availability = {"key": "unknown", "label": "Set the case dates", "detail": ""}
    elif holding:
        other = holding[0].request
        availability = {"key": "booked", "label": "Unavailable", "detail": f"Booked: {other.reference}, {other.hospital}"}
    elif unavailable:
        shown = ", ".join(_day(d) for d in unavailable[:3]) + ("…" if len(unavailable) > 3 else "")
        availability = {"key": "unavailable", "label": "Unavailable", "detail": f"Unavailable {shown}"}
    elif all(status == Availability.AVAILABLE for status in statuses):
        availability = {"key": "available", "label": "Available",
                        "detail": f"Available all {len(days)} days" if len(days) > 1 else ""}
    else:
        sure = sum(status == Availability.AVAILABLE for status in statuses)
        availability = {"key": "tentative", "label": "Tentative",
                        "detail": f"{sure} of {len(days)} days available" if sure else ""}
    possible = availability["key"] in ("available", "tentative", "unknown")

    skills = set(proctor.expertise or []) | {f"series:{key}" for key in proctor.series or []}
    have = [label for kind, key, label in wanted if (f"series:{key}" if kind == "series" else key) in skills]
    missing = [label for kind, key, label in wanted if label not in have]
    share = len(have) / len(wanted) if wanted else 1
    on_file = bool(proctor.expertise or proctor.series)

    same_country = bool(code) and proctor.country == code
    speaks = [lang for lang in wanted_languages if lang in proctor.languages]

    score = (WEIGHTS["expertise"] * share
             + (WEIGHTS[availability["key"]] if possible else 0)
             + (WEIGHTS["country"] if same_country else 0)
             + (WEIGHTS["language"] if speaks else 0))
    return {
        "id": proctor.id,
        "name": proctor.name,
        "country": proctor.country_name,
        "hospital": proctor.hospital,
        "city": proctor.city,
        "possible": possible,
        "has_email": bool(proctor.email),  # without one, the approver calls them
        "score": round(score),
        "availability": availability,
        "expertise": {"have": have, "missing": missing, "total": len(wanted), "on_file": on_file},
        "same_country": same_country,
        "languages": [lang.capitalize() for lang in speaks],
        "asked_elsewhere": ", ".join(f"{o.request.reference} ({o.request.hospital})" for o in asked),
        "holidays": holidays,
        "specialty": specialty_label(proctor.specialty),
    }


def specialty_label(text):
    """ "Interventional cardiologist" or "Surgeon" — the only specialty shown next to a name (Vishesh's review)."""
    text = (text or "").casefold()
    if "surg" in text:
        return "Surgeon"
    if "interven" in text or "cardiol" in text:
        return "Interventional cardiologist"
    return ""


REQUESTER_KEYS = ("id", "name", "country", "hospital", "city", "possible", "specialty", "taken")


def for_requester(candidate):
    """What a requester sees of a proctor: the name, where they work, one word for the dates and their specialty —
    no expertise, ranking or other requests (matching stays the proctorship team's; Vishesh's review)."""
    shown = {key: candidate[key] for key in REQUESTER_KEYS if key in candidate}
    key = candidate["availability"]["key"]
    shown["availability"] = {"key": "unavailable" if key == "booked" else key,
                             "label": candidate["availability"]["label"], "detail": ""}
    return shown
