"""The worldwide congresses on every proctor's calendar: the 21 dated rows of the programme's prefill workbook
(Proctor_Calendar_Prefill_Congresses_Holidays, Congresses tab, 21 October 2026). The rows still TBC — GISE,
PCR London Valves, BCIS ACI, SEC and EACVI 2027 — go in from the Holidays & congresses tab once dated.

A congress already on the list (same name, any case) is left as the admin keeps it, so running this where
some were entered by hand adds only the missing ones. Rolling back keeps them: they may have been edited.
"""

from datetime import date

from django.db import migrations

# (name, first day, last day, city, proctor country code, website, notes)
CONGRESSES = [
    ("TCT 2026", "2026-10-31", "2026-11-03", "San Diego, USA", "",
     "https://www.crf.org/crf/news-and-events/events-calendar",
     "Tier 1 · Interventional + structural (largest US)"),
    ("AHA Scientific Sessions 2026", "2026-11-07", "2026-11-09", "Chicago, USA", "",
     "https://exhibitatsessions.org/scientific-sessions/future-meetings/",
     "Tier 2 · General cardiology"),
    ("PCR London Valves 2026", "2026-11-22", "2026-11-24", "London (ExCeL)", "GB",
     "https://www.pcronline.com/Courses/PCR-London-Valves",
     "Tier 1 · Structural heart / valves"),
    ("EACVI 2026 (ESC imaging, ex-EuroEcho)", "2026-12-03", "2026-12-05", "Milan", "IT",
     "https://www.escardio.org/events/congresses/",
     "Tier 2 · Cardiac imaging (echo/CT)"),
    ("JESFC 2027 (French Society of Cardiology)", "2027-01-13", "2027-01-15", "Paris (Palais des Congrès)", "FR",
     "https://www.sfcardio.fr/congres-detail/jesfc-2027/",
     "Tier 2 · National – France"),
    ("PCR Gulf Valves / GulfPCR-GIM 2027", "2027-01-29", "2027-01-30", "Dubai, UAE", "",
     "https://citoday.com/calendar/2027",
     "Tier 3 · Structural heart / valves"),
    ("JIM GISE 2027", "2027-02-03", "2027-02-05", "Rome (Villa Pamphili)", "IT",
     "https://jimgise2027.it/program/",
     "Tier 2 · Interventional cardiology"),
    ("PCR Tokyo Valves 2027", "2027-02-19", "2027-02-21", "Tokyo, Japan", "",
     "https://www.pcronline.com/Courses",
     "Tier 2 · Structural heart / valves"),
    ("CRT 2027", "2027-03-06", "2027-03-09", "Washington DC, USA", "",
     "https://citoday.com/calendar/2027",
     "Tier 2 · Interventional + structural"),
    ("DGK Jahrestagung 2027 (93rd)", "2027-03-31", "2027-04-03", "Mannheim (Rosengarten)", "DE",
     "https://herzmedizin.de/fuer-aerzte-und-fachpersonal/dgk/kongresse/93-dgk-jahrestagung",
     "Tier 2 · National – Germany"),
    ("ACC.27 / World Congress of Cardiology", "2027-04-10", "2027-04-12", "Houston, USA", "",
     "https://accscientificsession.acc.org/",
     "Tier 1 · General cardiology"),
    ("TCTAP 2027", "2027-04-20", "2027-04-23", "Seoul, South Korea", "",
     "https://citoday.com/calendar/2027",
     "Tier 2 · Interventional + structural (Asia)"),
    ("SCAI 2027", "2027-05-02", "2027-05-04", "Fort Lauderdale, USA", "",
     "https://citoday.com/calendar/2027",
     "Tier 3 · Interventional"),
    ("EuroPCR 2027", "2027-05-18", "2027-05-21", "Paris (Palais des Congrès)", "FR",
     "https://www.pcronline.com/Courses",
     "Tier 1 · Interventional + structural"),
    ("ESC Heart Failure 2027", "2027-05-22", "2027-05-25", "London", "GB",
     "https://www.escardio.org/events/congresses/",
     "Tier 3 · Heart failure"),
    ("New York Valves 2027 (ex-TVT)", "2027-06-23", "2027-06-25", "New York (Javits), USA", "",
     "https://www.crf.org/crf/news-and-events/events-calendar",
     "Tier 1 · Structural heart / valves"),
    ("CSI Frankfurt 2027", "2027-07-07", "2027-07-10", "Frankfurt", "DE",
     "https://www.csi-congress.org/registration",
     "Tier 1 · Structural / congenital interventions"),
    ("ESC Congress 2027", "2027-08-27", "2027-08-30", "Milan", "IT",
     "https://www.escardio.org/events/congresses/esc-congress/future-destinations/",
     "Tier 1 · General cardiology (largest EU)"),
    ("EACTS Annual Meeting 2027 (41st)", "2027-10-06", "2027-10-09", "", "",
     "https://congressagenda.com/congress/eacts-annual-meeting-2027",
     "Tier 1 · Cardiac surgery / heart team · Dates from secondary source – city TBC"),
    ("TCT 2027", "2027-10-18", "2027-10-21", "San Francisco (Moscone), USA", "",
     "https://www.crf.org/crf/news-and-events/events-calendar",
     "Tier 1 · Interventional + structural (largest US)"),
    ("AHA Scientific Sessions 2027", "2027-11-05", "2027-11-08", "Boston, USA", "",
     "https://exhibitatsessions.org/scientific-sessions/future-meetings/",
     "Tier 2 · General cardiology"),
]


def add_congresses(apps, schema_editor):
    Congress = apps.get_model("proctorship", "Congress")
    have = {name.casefold() for name in Congress.objects.values_list("name", flat=True)}
    Congress.objects.bulk_create([
        Congress(name=name, start_date=date.fromisoformat(start), end_date=date.fromisoformat(end), city=city,
                 country=country, website=website, notes=notes)
        for name, start, end, city, country, website, notes in CONGRESSES if name.casefold() not in have
    ])


class Migration(migrations.Migration):

    dependencies = [
        ("proctorship", "0014_urgent_approved_ct_access"),
    ]

    operations = [
        migrations.RunPython(add_congresses, migrations.RunPython.noop),
    ]
