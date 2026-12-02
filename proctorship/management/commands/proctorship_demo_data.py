"""
Demo data for Proctorship: a European proctor network, their calendars and the major congresses.

    python manage.py proctorship_demo_data           # proctors, their marked days, link emails, congresses
    python manage.py proctorship_demo_data --flush   # remove the demo proctors and everything of theirs

A management command, like threepl_demo_data: it never runs on a deployment by
accident, and it can be undone. It never touches a proctor who is not a demo
one, nor a holiday.

SAFE TO RE-RUN
Proctors are keyed by email, a day is only written when it has no status yet,
the "opened" / "updated" times and the link email are only set when missing,
and a congress is skipped when one already starts that day in that country. A
second run changes nothing, and a day somebody re-marked while demoing stays
as they left it.

WHAT IT MAKES
  * twenty proctors across Europe, with emails on example.com (a reserved
    domain, so a link email can never reach anyone) — which is also how
    --flush finds them;
  * the dashboard's whole funnel: most have responded, three opened their
    link without marking anything, two were sent it and never opened it, and
    one has not been sent it yet;
  * calendars dated from the first of this month, so the demo always looks
    current. Days come in runs of the same status, as people really mark
    them; public holidays and the Christmas week are unavailable, and a few
    proctors follow the note they left (clinic days, a sabbatical, a
    congress they want kept free);
  * the major cardiology congresses of the coming year as calendar markers.
    These are real events, so --flush leaves them;
  * each proctor's expertise, Myval series and languages, so a request's
    proctor list has something to rank — only filled in where none is on file.
"""

import random
from datetime import date, timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from proctorship import holiday_loader, masters
from proctorship.availability import add_months
from proctorship.models import Availability, Congress, LinkEmail, Proctor

DEMO_DOMAIN = "example.com"

AVAILABLE, TENTATIVE, UNAVAILABLE = Availability.STATUSES

# Where a proctor is in the funnel.
RESPONDED, OPENED, SENT, NOT_SENT = "responded", "opened", "sent", "not_sent"

# Dated at run time: the sabbatical always ends early next month.
SABBATICAL = "On sabbatical until early {month}."

# (name, phone, country, city, hospital, specialty, internal notes, their comment,
#  stage, months marked ahead, weights for available / tentative / unavailable)
ROSTER = [
    ("Dr. Lukas Becker", "+49 89 5550 1201", "DE", "Munich", "University Heart Centre Munich",
     "Interventional cardiology", "Myval-trained 2025 · DE/EN",
     "Happy to travel anywhere in DACH at short notice.", RESPONDED, 6, (8, 1, 1)),
    ("Dr. Anna Schneider", "+49 40 5550 2210", "DE", "Hamburg", "Hanseatic Cardiovascular Clinic",
     "Structural heart / TAVI", "Senior proctor — 40+ Myval cases", "", RESPONDED, 5, (6, 2, 2)),
    ("Dr. Felix Wagner", "+49 341 555 0318", "DE", "Leipzig", "Saxony Heart Institute",
     "Interventional cardiology", "",
     "Cath lab days are Tue–Thu; Mondays and Fridays I'm in clinic.", RESPONDED, 4, (9, 0, 1)),
    ("Dr. Giulia Romano", "+39 02 5550 4412", "IT", "Milan", "Lombardy Cardiac Centre",
     "Structural heart / TAVI", "IT/EN · also covers Ticino", "", RESPONDED, 6, (5, 2, 3)),
    ("Dr. Marco Esposito", "+39 081 555 0921", "IT", "Naples", "Southern Italy Heart Hospital",
     "Interventional cardiology", "",
     "Most dates depend on my hospital rota — I'll confirm two weeks ahead.", RESPONDED, 4, (2, 5, 3)),
    ("Dr. Claire Dubois", "+33 4 55 50 13 07", "FR", "Lyon", "Rhône Valley Cardiology Institute",
     "Interventional cardiology", "FR/EN", "", RESPONDED, 5, (9, 0, 1)),
    ("Dr. Julien Moreau", "+33 1 55 50 22 84", "FR", "Paris", "Paris West Heart Centre",
     "Cardiac surgery", "", SABBATICAL, RESPONDED, 4, (6, 2, 2)),
    ("Dr. Lucía Fernández", "+34 91 555 0476", "ES", "Madrid", "Madrid Central Cardiovascular Hospital",
     "Structural heart / TAVI", "ES/EN/PT", "", RESPONDED, 6, (5, 1, 3)),
    ("Dr. Javier Morales", "+34 96 555 0139", "ES", "Valencia", "Mediterranean Heart Clinic",
     "Interventional cardiology", "", "", OPENED, 0, None),
    ("Dr. Oliver Bennett", "+44 20 5550 0186", "GB", "London", "Thames Cardiac Centre",
     "Interventional cardiology", "Lead UK proctor",
     "Please avoid PCR London Valves week.", RESPONDED, 6, (6, 1, 3)),
    ("Dr. Emily Carter", "+44 161 555 0942", "GB", "Manchester", "Northern Heart Institute",
     "Structural heart / TAVI", "", "", RESPONDED, 3, (5, 2, 3)),
    ("Dr. Sander de Vries", "+31 10 555 0233", "NL", "Rotterdam", "Maas Heart Centre",
     "Interventional cardiology", "NL/EN/DE", "", RESPONDED, 5, (5, 0, 5)),
    ("Dr. Pieter Janssens", "+32 9 555 03 71", "BE", "Ghent", "Flanders Cardiovascular Centre",
     "Cardiac surgery", "", "", SENT, 0, None),
    ("Dr. Katarzyna Nowak", "+48 22 555 0817", "PL", "Warsaw", "Vistula Heart Hospital",
     "Interventional cardiology", "PL/EN", "", RESPONDED, 4, (9, 0, 1)),
    ("Dr. Tiago Ferreira", "+351 21 555 0628", "PT", "Lisbon", "Tagus Cardiology Centre",
     "Structural heart / TAVI", "", "", OPENED, 0, None),
    ("Dr. Martina Keller", "+41 44 555 03 19", "CH", "Zurich", "Lake Zurich Heart Clinic",
     "Interventional cardiology", "DE/FR/EN", "", RESPONDED, 6, (5, 2, 3)),
    ("Dr. Stefan Huber", "+43 1 555 0447", "AT", "Vienna", "Danube Cardiovascular Institute",
     "Interventional cardiology", "", "", SENT, 0, None),
    ("Dr. Erik Lindqvist", "+46 31 555 0662", "SE", "Gothenburg", "West Coast Heart Centre",
     "Structural heart / TAVI", "", "", RESPONDED, 5, (3, 3, 4)),
    ("Dr. Eleni Papadopoulou", "+30 21 0555 0391", "GR", "Athens", "Attica Heart Hospital",
     "Interventional cardiology", "", "", OPENED, 0, None),
    ("Dr. Ciarán Murphy", "+353 1 555 0758", "IE", "Dublin", "Liffey Cardiac Centre",
     "Interventional cardiology", "Joined the network Oct 2026", "", NOT_SENT, 0, None),
]

# (name, start, end, city, country, website)
CONGRESSES = [
    ("PCR London Valves 2026", date(2026, 11, 22), date(2026, 11, 24), "London (ExCeL)", "GB",
     "https://www.pcronline.com/Courses/PCR-London-Valves"),
    ("EACVI 2026 (ESC imaging, ex-EuroEcho)", date(2026, 12, 3), date(2026, 12, 5), "Milan", "IT",
     "https://www.escardio.org/events/congresses/"),
    ("JESFC 2027 (French Society of Cardiology)", date(2027, 1, 13), date(2027, 1, 15),
     "Paris (Palais des Congrès)", "FR", "https://www.sfcardio.fr/congres-detail/jesfc-2027/"),
    ("JIM GISE 2027", date(2027, 2, 3), date(2027, 2, 5), "Rome (Villa Pamphili)", "IT",
     "https://jimgise2027.it/program/"),
    ("DGK Jahrestagung 2027 (93rd)", date(2027, 3, 31), date(2027, 4, 3), "Mannheim (Rosengarten)", "DE",
     "https://herzmedizin.de/fuer-aerzte-und-fachpersonal/dgk/kongresse/93-dgk-jahrestagung"),
    ("EuroPCR 2027", date(2027, 5, 18), date(2027, 5, 21), "Paris (Palais des Congrès)", "FR",
     "https://www.pcronline.com/Courses"),
    ("ESC Heart Failure 2027", date(2027, 5, 22), date(2027, 5, 25), "London", "GB",
     "https://www.escardio.org/events/congresses/"),
    ("CSI Frankfurt 2027", date(2027, 7, 7), date(2027, 7, 10), "Frankfurt", "DE",
     "https://www.csi-congress.org/registration"),
    ("ESC Congress 2027", date(2027, 8, 27), date(2027, 8, 30), "Milan", "IT",
     "https://www.escardio.org/events/congresses/esc-congress/future-destinations/"),
    ("EACTS Annual Meeting 2027 (41st)", date(2027, 10, 6), date(2027, 10, 9), "", "",
     "https://congressagenda.com/congress/eacts-annual-meeting-2027"),
]


# A demo proctor's languages and how likely they are to have done each kind of case.
LANGUAGES = {"DE": "German", "IT": "Italian", "FR": "French", "ES": "Spanish", "GB": "English", "NL": "Dutch",
             "BE": "Dutch, French", "PL": "Polish", "PT": "Portuguese", "CH": "German, French", "AT": "German",
             "SE": "Swedish", "GR": "Greek", "IE": "English"}
SKILL_ODDS = {"transfemoral": 1, "valve_in_valve": .6, "bicuspid": .6, "ar": .5, "transcarotid": .5,
              "transsubclavian": .5, "alternative_access": .35, "mitral": .4, "tricuspid": .3, "pulmonary": .2,
              "leaflet_modification": .3, "mitral_repair": .2}


def _profile(email, country):
    """Expertise, series, languages and roles for one demo proctor — the same on every run."""
    rng = random.Random(f"expertise:{email}")
    series = {"octacor", "octapro"} if rng.random() < .7 else {"octapro"}
    if rng.random() < .35:
        series.add("octapro_plus")
    if rng.random() < .3:
        series.add("myval1")
    native = LANGUAGES.get(country, "English")
    other = [] if "English" in native else ["English"]
    if rng.random() < .3:
        other.append(rng.choice([lang for lang in ("French", "German", "Spanish", "Italian") if lang not in native]))
    roles = [key for key, _ in masters.coded("role") if rng.random() < .3]
    return {
        "expertise": [key for key, _ in masters.coded("skill") if rng.random() < SKILL_ODDS.get(key, 0)],
        "series": [key for key, _ in masters.coded("series") if key in series],
        "native_language": native, "other_languages": ", ".join(other), "roles": roles,
        "role": "Proctor/Speaker" if "speaker" in roles else "Proctor",
    }


def _email(name):
    import unicodedata

    plain = unicodedata.normalize("NFKD", name.removeprefix("Dr. ")).encode("ascii", "ignore").decode().lower()
    first, *rest = plain.split()
    return f"{first}.{''.join(rest)}@{DEMO_DOMAIN}"


def _is_christmas(day):
    return (day.month == 12 and day.day >= 24) or (day.month == 1 and day.day == 1)


def _days(start, end):
    day = start
    while day <= end:
        yield day
        day += timedelta(days=1)


def _calendar(email, comment, start, end, weights, holidays, free):
    """{date: status} for one proctor — runs of a status, as people mark them, from a seed that never changes."""
    rng = random.Random(email)
    sabbatical_until = add_months(start, 1) + timedelta(days=7) if "sabbatical" in comment else None
    marks, status, left = {}, None, 0
    for day in _days(start, end):
        if left == 0:
            status = rng.choices((AVAILABLE, TENTATIVE, UNAVAILABLE), weights=weights)[0]
            left = rng.randint(2, 6) if status == UNAVAILABLE else rng.randint(3, 10)
        left -= 1
        if sabbatical_until and day < sabbatical_until:
            marks[day] = UNAVAILABLE
        elif day in holidays or _is_christmas(day) or day in free:
            marks[day] = UNAVAILABLE
        elif day.weekday() >= 5:
            marks[day] = UNAVAILABLE if rng.random() < 0.7 else status
        elif "Tue–Thu" in comment:
            marks[day] = AVAILABLE if day.weekday() in (1, 2, 3) else UNAVAILABLE
        else:
            marks[day] = status
    return marks


class Command(BaseCommand):
    help = "Demo proctors, their calendars, link emails and the coming congresses (--flush removes the proctors)."

    def add_arguments(self, parser):
        parser.add_argument("--flush", action="store_true", help="Remove the demo proctors and everything of theirs")

    def handle(self, *args, **options):
        if options["flush"]:
            gone, by_model = Proctor.objects.filter(email__endswith="@" + DEMO_DOMAIN).delete()
            self.stdout.write(self.style.SUCCESS(f"Removed {gone} demo rows: {by_model}"))
            return
        with transaction.atomic():
            congresses = self._congresses()
            proctors, days, emails = self._proctors()
        self.stdout.write(self.style.SUCCESS(
            f"Proctorship demo: {proctors} proctors, {days} days marked, {emails} link emails, "
            f"{congresses} congresses added."))

    def _congresses(self):
        added = 0
        for name, start, end, city, country, website in CONGRESSES:
            if Congress.objects.filter(start_date=start, country=country).exists():
                continue
            Congress.objects.create(name=name, start_date=start, end_date=end, city=city,
                                    country=country, website=website)
            added += 1
        return added

    def _proctors(self):
        now = timezone.now()
        start = timezone.localdate().replace(day=1)
        london_valves = next(c for c in CONGRESSES if c[0].startswith("PCR London Valves"))
        days_added = emails_added = 0
        for i, (name, phone, country, city, hospital, specialty, notes, comment,
                stage, months, weights) in enumerate(ROSTER):
            email = _email(name)
            if comment == SABBATICAL:
                comment = SABBATICAL.format(month=f"{add_months(start, 1):%B}")
            proctor, _ = Proctor.objects.update_or_create(email=email, defaults={
                "name": name, "phone": phone, "country": country, "city": city, "hospital": hospital,
                "specialty": specialty, "notes": notes, "comment": comment, "is_active": True,
            })
            if not (proctor.expertise or proctor.series or proctor.native_language):
                Proctor.objects.filter(pk=proctor.pk).update(**_profile(email, country))
            # Spread over the last three weeks, so the dashboard's dates differ.
            sent_at = now - timedelta(days=14 + i % 8, hours=i)
            opened_at = sent_at + timedelta(days=1 + i % 3)
            if stage != NOT_SENT and not proctor.link_emails.exists():
                LinkEmail.objects.create(proctor=proctor, intended_to=email, sent_to=email)
                LinkEmail.objects.filter(proctor=proctor).update(sent_at=sent_at)
                emails_added += 1
            touched = {}
            if stage in (RESPONDED, OPENED) and not proctor.last_opened_at:
                touched["last_opened_at"] = opened_at
            if stage == RESPONDED and not proctor.availability_updated_at:
                touched["availability_updated_at"] = opened_at
            if touched:
                Proctor.objects.filter(pk=proctor.pk).update(**touched)
            if not months:
                continue
            end = add_months(start, months) - timedelta(days=1)
            holidays = set()
            for year in range(start.year, end.year + 1):
                holidays.update(holiday_loader.public_holidays(country, year))
            free = set()
            if "London Valves" in comment:
                free.update(_days(london_valves[1], london_valves[2]))
            marks = _calendar(email, comment, start, end, weights, holidays, free)
            have = set(proctor.availability.filter(date__range=(start, end)).values_list("date", flat=True))
            new = [Availability(proctor=proctor, date=day, status=status)
                   for day, status in marks.items() if day not in have]
            Availability.objects.bulk_create(new, ignore_conflicts=True)
            days_added += len(new)
        return len(ROSTER), days_added, emails_added
