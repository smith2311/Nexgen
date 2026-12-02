"""Excel in and out: the proctor list, holiday and congress uploads with their templates, and the availability
export."""

import csv
import io
import re
from datetime import date, datetime

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import countries, masters, vocab
from .models import Congress, Holiday, Proctor

# Column → the headers that name it in a sheet (compared lower-case, spaces and punctuation ignored).
COLUMNS = {
    "name": ("name", "proctor", "proctorname", "fullname", "doctor", "doctorname"),
    "email": ("email", "emailaddress", "emailid", "mail"),
    "phone": ("phone", "phonenumber", "mobile", "mobilenumber", "contact", "contactnumber", "telephone"),
    "country": ("country",),
    "city": ("city", "town"),
    "hospital": ("hospital", "institution", "centre", "center", "hospitalname"),
    "specialty": ("specialty", "speciality", "specialisation", "specialization", "product", "therapy"),
    "notes": ("notes", "note", "remarks", "comments"),
    "role": ("role", "proctorrole"),
    "series": ("myvalseriesexperience", "myvalseries", "seriesexperience", "series"),
    "native_language": ("nativelanguage", "mothertongue"),
    "other_languages": ("otherlanguages", "languages", "languagesspoken"),
    "meril_contacts": ("poc", "merilpoc", "pointofcontact", "merilcontact", "merilcontacts"),
    "mats_number": ("matsnumber", "mats", "matsno", "matsnr", "matsid"),
}
# Text columns copied onto the proctor as they are.
TEXT_FIELDS = ("name", "phone", "country", "city", "hospital", "specialty", "notes", "role", "native_language",
               "other_languages", "meril_contacts", "mats_number")
FIXED_HEADERS = ["Name", "Email", "Phone", "Country", "City", "Hospital", "Specialty", "Role",
                 "Myval series experience", "Native language", "Other languages", "Meril contacts", "MATS number"]


def template_headers():
    """The template's columns: the fixed ones, then a Yes / No column per expertise and programme role."""
    return FIXED_HEADERS + [name for _, name in masters.coded("skill")] + [name for _, name in masters.coded("role")] + ["Notes"]


def _key(header):
    return "".join(ch for ch in str(header or "").casefold() if ch.isalnum())


def _rows(upload):
    """The sheet's rows as lists of cell values — .xlsx or .csv."""
    name = (upload.name or "").lower()
    if name.endswith(".csv"):
        text = upload.read().decode("utf-8-sig", errors="replace")
        return list(csv.reader(io.StringIO(text)))
    workbook = load_workbook(upload, read_only=True, data_only=True)
    return [list(row) for row in workbook.worksheets[0].iter_rows(values_only=True)]


def import_proctors(upload, user=None):
    """Add or update proctors from an uploaded sheet. A proctor is matched by email — or, for a row without one
    (the proctor data comes before the emails do), by name; a later sheet with the emails fills them in.

    Returns {"created": n, "updated": n, "skipped": [(row number, reason)], "unknown_contacts": [names]} — the
    proctors' Meril points of contact named without an email and not on the Meril team yet: kept as written, they
    reach the confirmation email once Masters → Meril team has them.
    Blank cells never clear what is already on file.
    """
    from .models import MerilContact
    from .offers import _contact_parts

    rows = _rows(upload)
    header_at = next((i for i, row in enumerate(rows[:10]) if "name" in {_field(cell) for cell in row}), None)
    if header_at is None:
        raise ValueError("No header row with a Name column was found in the first 10 rows.")
    fields = [_field(cell) for cell in rows[header_at]]

    created = updated = 0
    skipped, contact_names = [], {}
    for number, row in enumerate(rows[header_at + 1:], start=header_at + 2):
        values = {}
        for field, cell in zip(fields, row):
            if field and field not in values:
                if isinstance(cell, float) and cell.is_integer():
                    cell = int(cell)  # a phone number Excel stored as a number
                values[field] = "" if cell is None else str(cell).strip()
        if not any(values.values()):
            continue
        # Two addresses in one cell ("a@x; b@y"): the first is theirs, the second is copied on every email.
        addresses = [a for a in re.split(r"[;,/\s]+", values.get("email", "").lower()) if a]
        email, also = (addresses + ["", ""])[:2]
        if not values.get("name"):
            skipped.append((number, "A name is needed"))
            continue
        bad = next((a for a in (email, also) if a and not _valid_email(a)), None)
        if bad:
            skipped.append((number, f"Not an email address: {bad}"))
            continue
        if values.get("country"):
            code = countries.resolve(values["country"])
            if not code:
                skipped.append((number, f"Unknown country: {values['country']}"))
                continue
            values["country"] = code

        try:
            proctor = _match(values["name"], email)
        except ValueError as exc:
            skipped.append((number, str(exc)))
            continue
        if not values.get("country") and not (proctor and proctor.country):
            skipped.append((number, "A country is needed — it decides which public holidays they see"))
            continue
        if proctor is None:
            proctor = Proctor(email=email, created_by=user if getattr(user, "pk", None) else None)
            created += 1
        else:
            proctor.email = proctor.email or email  # the email they were waiting for
            updated += 1
        if also and also != proctor.email:
            proctor.email_cc = proctor.email_cc or also
        for field in TEXT_FIELDS:
            if values.get(field):
                setattr(proctor, field, values[field][:Proctor._meta.get_field(field).max_length or 10000])
        if values.get("meril_contacts"):  # one per line in the cell, or comma-separated: kept comma-separated
            proctor.meril_contacts = ", ".join(p.lower() if "@" in p else p for p in _contact_parts(proctor))[:300]
        series = masters.parse_series(values.get("series"))
        if series:
            proctor.series = series
        proctor.expertise = _yes_no(proctor.expertise, values, "skill:", "skill")
        proctor.roles = _yes_no(proctor.roles, values, "prole:", "role")
        proctor.save()
        for part in _contact_parts(proctor):
            if "@" not in part:
                contact_names.setdefault(part.casefold(), part)
    team = {name.strip().casefold() for name in MerilContact.objects.filter(active=True).exclude(email="")
            .values_list("name", flat=True)}
    unknown = sorted((name for key, name in contact_names.items() if key not in team), key=str.casefold)
    return {"created": created, "updated": updated, "skipped": skipped, "unknown_contacts": unknown}


def _valid_email(address):
    try:
        validate_email(address)
    except ValidationError:
        return False
    return True


def _match(name, email):
    """The proctor a row is about: the one with this email; else one of this name still without an email (a row
    without an email: one of this name). None for someone new; ValueError when two share the name."""
    if email:
        found = Proctor.objects.filter(email=email).first()
        if found is not None:
            return found
    same = Proctor.objects.filter(name__iexact=name.strip())
    if email:
        same = same.filter(email="")
    same = list(same[:2])
    if len(same) > 1:
        raise ValueError(f"Two proctors are called {name.strip()} — give this one's email to tell them apart")
    return same[0] if same else None


def _field(header):
    """Which proctor field a sheet column fills — a fixed column, or the Yes / No of an expertise or role.

    An expertise or role column is known by its name, its code or its other names on
    the Masters tab, with or without "cases" ("Mitral cases" is the Mitral column).
    """
    key = _key(header)
    fixed = next((field for field, names in COLUMNS.items() if key in names), None)
    if fixed:
        return fixed
    for kind, prefix in (("skill", "skill:"), ("role", "prole:")):
        for item in masters.items(kind, active_only=False):
            names = {_key(item.name), _key(item.code), *(_key(a) for a in item.alias_list)}
            if key in names or key.removesuffix("cases") in names:
                return prefix + item.code
    return None


def _yes_no(current, values, prefix, kind):
    """A Yes adds the skill, a No takes it away, a blank cell leaves it as it was."""
    keys = set(current or [])
    for field, answer in values.items():
        if not field.startswith(prefix):
            continue
        answer = answer.strip().casefold()
        if answer in vocab.YES:
            keys.add(field[len(prefix):])
        elif answer in vocab.NO:
            keys.discard(field[len(prefix):])
    order = [item.code for item in masters.items(kind, active_only=False)]
    return sorted(keys, key=lambda code: order.index(code) if code in order else len(order))


def template():
    """An empty proctor list to fill in, with the country names it accepts on a second sheet."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Proctors"
    headers = template_headers()
    sheet.append(headers)
    widths = [28, 32, 18, 18, 18, 32, 24, 18, 24, 16, 20, 30, 16]
    widths += [14] * (len(headers) - len(widths) - 1) + [30]
    for i, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(i)].width = width
    _header_style(sheet[1])
    reference = workbook.create_sheet("Countries")
    reference.append(["Country", "Code"])
    for code, label in countries.choices():
        reference.append([label, code])
    reference.column_dimensions["A"].width = 26
    _header_style(reference[1])
    return _bytes(workbook)


FILLS = {
    "available": PatternFill("solid", fgColor="BBF7D0"),
    "tentative": PatternFill("solid", fgColor="FDE68A"),
    "unavailable": PatternFill("solid", fgColor="FECACA"),
    "holiday": PatternFill("solid", fgColor="E5E7EB"),
    "booked": PatternFill("solid", fgColor="BFD7F2"),
}
SHORT = {"available": "A", "tentative": "T", "unavailable": "U", "booked": "B"}


def export_grid(data, start, end, *, contacts=True):
    """The dashboard's availability grid as a workbook: a proctor per row, a day per column. A proctor's email
    and phone only with `contacts` (admins)."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Availability"
    fixed = ["Proctor", "Country", "Hospital", *(["Email", "Phone"] if contacts else []), "Summary",
             "Available days", "Tentative days", "Unavailable days", "Not marked"]
    sheet.append(fixed + [d["date"].strftime("%a %d %b") for d in data["days"]])
    _header_style(sheet[1])
    for row in data["rows"]:
        p = row["proctor"]
        sheet.append([p.name, p.country_name, p.hospital, *([p.email, p.phone] if contacts else []), row["bucket_label"],
                      row["available"], row["tentative"], row["unavailable"], row["unmarked"]]
                     + [SHORT.get(c["status"], "") for c in row["cells"]])
        excel_row = sheet.max_row
        for offset, cell in enumerate(row["cells"]):
            fill = FILLS.get(cell["status"]) or (FILLS["holiday"] if cell["holiday"] else None)
            target = sheet.cell(row=excel_row, column=len(fixed) + 1 + offset)
            target.alignment = Alignment(horizontal="center")
            if fill:
                target.fill = fill
    for i, width in enumerate((28, 16, 28, *((30, 16) if contacts else ()), 16, 10, 10, 10, 10), start=1):
        sheet.column_dimensions[get_column_letter(i)].width = width
    for i in range(len(fixed) + 1, len(fixed) + 1 + len(data["days"])):
        sheet.column_dimensions[get_column_letter(i)].width = 11
    sheet.freeze_panes = sheet.cell(row=2, column=2)
    legend = workbook.create_sheet("Legend")
    legend.append([f"Availability {start:%d %b %Y} – {end:%d %b %Y}"])
    for key, label in (("available", "A = Available"), ("tentative", "T = Tentative"),
                       ("unavailable", "U = Unavailable"), ("booked", "B = Booked for a visit"),
                       ("holiday", "Grey = public holiday")):
        legend.append([label])
        legend.cell(row=legend.max_row, column=1).fill = FILLS[key]
    legend.append(["Blank = not marked by the proctor"])
    legend.column_dimensions["A"].width = 40
    return _bytes(workbook)


def _header_style(cells):
    for cell in cells:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0056B3")


def _bytes(workbook):
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


# ── Holidays and congresses ──────────────────────────────────────────────────
# Each upload takes our template, or the programme's prefill workbook (its Public_Holidays and Congresses tabs)
# as it is: the first sheet whose header row names the columns needed is the one read.
HOLIDAY_COLUMNS = {
    "code": ("countrycode", "code", "isocode"),
    "country": ("country", "countryname"),
    "date": ("date", "day", "holidaydate"),
    "name": ("holiday", "holidayname", "name", "description"),
}
CONGRESS_COLUMNS = {
    "name": ("congress", "congressname", "name", "event", "eventname"),
    "start_date": ("firstday", "startdate", "start", "from"),
    "end_date": ("lastday", "enddate", "end", "to"),
    "city": ("city", "place", "venue", "location"),
    "country": ("country",),
    "website": ("website", "sourceurl", "url", "link"),
    "notes": ("notes", "note", "remarks", "comments"),
    "priority": ("priority", "tier"),
    "scope": ("scope", "focus"),
    "status": ("status",),
}
HOLIDAY_HEADERS = ["Country", "Date", "Holiday"]
CONGRESS_HEADERS = ["Congress", "First day", "Last day", "City", "Country", "Website", "Notes"]
EVERY_COUNTRY = {"all", "allcountries", "everycountry", "every"}  # a holiday for every proctor, whatever their country
DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y", "%d %b %Y", "%d %B %Y")
DATE_HINT = "write it as 2027-01-31 or 31/01/2027"


def _sheets(upload):
    """Every sheet's rows (one for a .csv) — an upload, or a file's path."""
    name = str(getattr(upload, "name", upload) or "").lower()
    if name.endswith(".csv"):
        data = upload.read() if hasattr(upload, "read") else open(upload, "rb").read()
        return [list(csv.reader(io.StringIO(data.decode("utf-8-sig", errors="replace"))))]
    try:
        workbook = load_workbook(upload, read_only=True, data_only=True)
    except Exception as exc:  # not a workbook at all
        raise ValueError(f"It isn't an Excel (.xlsx) or CSV file ({exc.__class__.__name__}).") from None
    return [[list(row) for row in sheet.iter_rows(values_only=True)] for sheet in workbook.worksheets]


def _table(upload, columns, needed, what):
    """(the field of each column, the rows under the header, the first row's number) of the first sheet whose
    header row — within its first 10 rows — names every `needed` field."""
    for rows in _sheets(upload):
        for i, row in enumerate(rows[:10]):
            fields = [next((f for f, names in columns.items() if _key(cell) in names), None) for cell in row]
            if set(needed) <= set(fields):
                return fields, rows[i + 1:], i + 2
    raise ValueError(f"No header row with {what} columns was found — start from the template.")


def _values(fields, row):
    """A row as {field: text}: the first filled cell of each field, dates kept as dates."""
    values = {}
    for field, cell in zip(fields, row):
        if field and not values.get(field):
            values[field] = cell if isinstance(cell, (date, datetime)) else " ".join(str(cell or "").split())
    return values


def sheet_date(value):
    """A date from a cell: an Excel date, or text such as 2027-01-31, 31/01/2027 or 31 Jan 2027. None if not one."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text[:10] if fmt == "%Y-%m-%d" else text, fmt).date()
        except ValueError:
            continue
    return None


def import_holidays(upload):
    """Add holidays from a sheet: a country (a proctor country's name or code, or "All countries"), a date and
    a name on each row. There is one holiday per country and day: a day already on the list takes the sheet's
    name and stays shown or hidden as it was.

    Returns {"created": n, "updated": n, "unchanged": n, "skipped": [(row number, reason)]}.
    """
    fields, rows, first = _table(upload, HOLIDAY_COLUMNS, ("date", "name"), "Date and Holiday")
    if not {"code", "country"} & set(fields):
        raise ValueError("No Country column was found — start from the template.")
    created = updated = unchanged = 0
    skipped = []
    for number, row in enumerate(rows, start=first):
        values = _values(fields, row)
        if not any(values.values()):
            continue
        day, name = sheet_date(values.get("date")), str(values.get("name") or "")[:200]
        place = str(values.get("code") or values.get("country") or "")
        if not day:
            skipped.append((number, f"no date — {DATE_HINT}"))
            continue
        if not name:
            skipped.append((number, "the holiday has no name"))
            continue
        if not place:
            skipped.append((number, "no country — write All countries for a holiday everywhere"))
            continue
        code = "" if _key(place) in EVERY_COUNTRY else countries.resolve(place)
        if code == "" and _key(place) not in EVERY_COUNTRY:
            skipped.append((number, f"{place} isn't a proctor country (Masters → Proctor countries)"))
            continue
        holiday = Holiday.objects.filter(country=code, date=day).first()
        if holiday is None:
            Holiday.objects.create(country=code, date=day, name=name, source="manual")
            created += 1
        elif holiday.name != name:
            holiday.name = name
            holiday.save(update_fields=["name"])
            updated += 1
        else:
            unchanged += 1
    return {"created": created, "updated": updated, "unchanged": unchanged, "skipped": skipped}


def congress_fields(values, start, end):
    """The Congress fields of a dated row. A country outside the proctor countries stays with the city."""
    city, country_name = str(values.get("city") or ""), str(values.get("country") or "")
    code = countries.resolve(country_name)
    if not code and country_name and country_name.upper() != "TBC":
        city = f"{city}, {country_name}" if city else country_name
    status = str(values.get("status") or "")
    notes = " · ".join(p for p in (str(values.get("notes") or ""), str(values.get("priority") or ""),
                                   str(values.get("scope") or ""), status if status.lower() != "confirmed" else "") if p)
    return {"name": str(values["name"])[:200], "start_date": start, "end_date": end, "city": city[:100],
            "country": code, "website": str(values.get("website") or "")[:200], "notes": notes[:300]}


def import_congresses(upload, *, update=False):
    """Add the congresses of a sheet: a name and its first and last day on each row (a one-day congress can
    leave the last day empty). A row without dates yet (TBC) waits. A congress already on the list — the same
    name — keeps its dates, place and link unless `update`; its notes are always the admin's.

    Returns {"added": [names], "updated": [names], "kept": [why], "waiting": [names], "skipped": [(row, reason)]}.
    """
    fields, rows, first = _table(upload, CONGRESS_COLUMNS, ("name", "start_date"), "Congress and First day")
    result = {"added": [], "updated": [], "kept": [], "waiting": [], "skipped": []}
    for number, row in enumerate(rows, start=first):
        values = _values(fields, row)
        if not values.get("name"):
            if any(values.values()):
                result["skipped"].append((number, "the congress has no name"))
            continue
        name = str(values["name"])
        start = sheet_date(values.get("start_date"))
        end = sheet_date(values.get("end_date")) or start
        if not start:
            if values.get("start_date") and "TBC" not in str(values["start_date"]).upper():
                result["skipped"].append((number, f"{name}: the first day isn't a date — {DATE_HINT}"))
            else:
                result["waiting"].append(name)
            continue
        if end < start:
            result["skipped"].append((number, f"{name}: the last day is before the first"))
            continue
        data = congress_fields(values, start, end)
        existing = Congress.objects.filter(name__iexact=data["name"]).first()
        if existing is None:
            Congress.objects.create(**data)
            result["added"].append(data["name"])
            continue
        if (existing.start_date, existing.end_date) == (start, end):
            continue
        if update:
            for key in ("start_date", "end_date", "city", "country", "website"):
                setattr(existing, key, data[key])
            existing.save()
            result["updated"].append(data["name"])
        else:
            result["kept"].append(f"{data['name']} (list: {existing.start_date}–{existing.end_date}, "
                                  f"sheet: {start}–{end})")
    return result


def _reference_template(title, headers, widths, date_columns, how, country_rows=None):
    """A template: the sheet to fill in, the countries it accepts, and how to fill it in. The countries are the
    proctor countries (name, code), unless `country_rows` gives others — a hospital's come from the request form's
    Countries list."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = title
    sheet.append(headers)
    _header_style(sheet[1])
    for i, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(i)].width = width
    for column in date_columns:  # typed dates stay dates
        for row in range(2, 501):
            sheet.cell(row=row, column=column).number_format = "yyyy-mm-dd"
    sheet.freeze_panes = "A2"
    reference = workbook.create_sheet("Countries")
    if country_rows is None:
        reference.append(["Country", "Code"])
        country_rows = [[label, code] for code, label in countries.choices()]
    else:
        reference.append(["Country"])
    for row in country_rows:
        reference.append(list(row))
    reference.column_dimensions["A"].width = 26
    _header_style(reference[1])
    notes = workbook.create_sheet("How to fill it in")
    for line in how:
        notes.append([line])
    notes.column_dimensions["A"].width = 110
    notes["A1"].font = Font(bold=True)
    return _bytes(workbook)


def holiday_template():
    return _reference_template("Holidays", HOLIDAY_HEADERS, (26, 14, 44), (2,), [
        "Holidays — one row per holiday",
        "Country: a proctor country's name or code (see the Countries sheet), or All countries for a holiday everywhere.",
        "Date: an Excel date, or text such as 2027-01-31 or 31/01/2027.",
        "Holiday: its name, as proctors will see it.",
        "There is one holiday per country and day: a day already on the list takes the name in the sheet.",
        "Public holidays fill in by themselves; this is for regional or company days, or corrections.",
    ])


def congress_template():
    return _reference_template("Congresses", CONGRESS_HEADERS, (36, 13, 13, 22, 20, 40, 36), (2, 3), [
        "Congresses — one row per congress",
        "Congress: its name, e.g. EuroPCR 2027. A congress already on the list is matched by its name.",
        "First day and Last day: Excel dates, or text such as 2027-05-18. A one-day congress can leave Last day empty.",
        "A row whose dates are still TBC is skipped — upload it again once they're known.",
        "City and Country: where it's held. Any country will do; one outside the proctor countries is kept with the city.",
        "Website and Notes: optional.",
        "A congress already on the list keeps its dates unless 'Update the dates' is ticked when uploading.",
    ])


# ── Hospitals and the Meril team (Masters) ───────────────────────────────────
# A Salesforce export works as it is: "Account Name", "Billing City" and "Billing Country" are read too.
HOSPITAL_COLUMNS = {
    "name": ("hospital", "hospitalname", "name", "account", "accountname", "site", "sitename"),
    "city": ("city", "billingcity", "town"),
    "country": ("country", "billingcountry"),
}
HOSPITAL_HEADERS = ["Hospital", "City", "Country"]
TEAM_COLUMNS = {
    "name": ("name", "fullname", "employee", "employeename", "person"),
    "email": ("email", "emailaddress", "mail", "workemail"),
    "country": ("country", "countries", "looksafter", "covers", "region"),
    "role": ("role", "roles", "function", "jobtitle", "title", "position"),
    "is_poc": ("pointofcontact", "poc", "salesrep", "merilpointofcontact"),
    "is_cs": ("clinicalspecialist", "cs", "specialist"),
    "is_country_manager": ("countrymanager", "cm", "manager"),
}
TEAM_HEADERS = ["Name", "Email", "Country", "Point of contact", "Clinical specialist", "Country manager"]


def import_hospitals(upload):
    """Add hospitals from a sheet — Hospital, City, Country. One already on the list (the same name and city) is
    kept, and approved if it was waiting; a country it lacks is filled in. One on the list by name only, with no
    city yet (the tracker's 73, 0028), gets the sheet's city and country — it isn't added twice (Xavier, 19 Nov).
    Returns {"created", "filled in", "approved", "unchanged", "skipped"}."""
    from .models import Hospital

    fields, rows, first = _table(upload, HOSPITAL_COLUMNS, ("name",), "Hospital")
    result = {"created": 0, "filled in": 0, "approved": 0, "unchanged": 0, "skipped": []}
    for n, row in enumerate(rows, start=first):
        v = _values(fields, row)
        name = (v.get("name") or "")[:200]
        if not name:
            if any(str(cell or "").strip() for cell in row):
                result["skipped"].append((n, "no hospital name"))
            continue
        city, typed = (v.get("city") or "")[:100], (v.get("country") or "").strip()
        country = masters.country(typed)  # the Countries list's name: it times a request's emails
        if typed and not country:
            result["skipped"].append((n, f"{name}: “{typed}” isn't on the Countries list"))
            continue
        found = Hospital.objects.filter(name__iexact=name, city__iexact=city).first()
        named = None if found or not city else Hospital.objects.filter(name__iexact=name, city="").first()
        if named is not None:  # on the list without a city yet: this is where it is
            named.city, named.country = city, named.country or country
            if named.needs_approval:
                named.needs_approval, named.active = False, True
            named.save(update_fields=["city", "country", "needs_approval", "active", "updated_at"])
            result["filled in"] += 1
        elif found is None:
            Hospital.objects.create(name=name, city=city, country=country, source="admin")
            result["created"] += 1
        elif found.needs_approval:
            found.needs_approval, found.active = False, True
            found.country = found.country or country
            found.save(update_fields=["needs_approval", "active", "country", "updated_at"])
            result["approved"] += 1
        elif country and not found.country:
            found.country = country
            found.save(update_fields=["country", "updated_at"])
            result["filled in"] += 1
        else:
            result["unchanged"] += 1
    return result


def _yes(value):
    return str(value or "").strip().casefold() in vocab.YES


def import_team(upload):
    """Add the Meril team from a sheet — Name, Email, Country, and what each does: Point of contact, Clinical
    specialist, Country manager (Yes / No columns, or a Role column naming them). Matched by email, then name;
    what the sheet ticks is added, the rest kept. Returns {"created", "updated", "skipped"}."""
    from .models import MerilContact

    fields, rows, first = _table(upload, TEAM_COLUMNS, ("name",), "Name")
    result = {"created": 0, "updated": 0, "skipped": []}
    for n, row in enumerate(rows, start=first):
        v = _values(fields, row)
        name = (v.get("name") or "")[:200]
        if not name:
            if any(str(cell or "").strip() for cell in row):
                result["skipped"].append((n, "no name"))
            continue
        email = (v.get("email") or "").strip()
        if email:
            try:
                validate_email(email)
            except ValidationError:
                result["skipped"].append((n, f"“{email}” isn't an email address"))
                continue
        role = (v.get("role") or "").casefold()
        roles = {
            "is_poc": _yes(v.get("is_poc")) or any(w in role for w in ("sales", "point of contact", "poc", "account")),
            "is_cs": _yes(v.get("is_cs")) or "clinical" in role or "specialist" in role,
            "is_country_manager": _yes(v.get("is_country_manager")) or "country manager" in role,
        }
        found = ((MerilContact.objects.filter(email__iexact=email).first() if email else None)
                 or MerilContact.objects.filter(name__iexact=name).first())
        covers = (v.get("country") or "")[:200]
        if found is None:
            MerilContact.objects.create(name=name, email=email, covers=covers, source="admin", **roles)
            result["created"] += 1
            continue
        for flag, on in roles.items():
            if on:
                setattr(found, flag, True)
        found.email = found.email or email
        found.covers = found.covers or covers
        if found.needs_approval:
            found.needs_approval, found.active = False, True
        found.save()
        result["updated"] += 1
    return result


def hospital_template():
    return _reference_template("Hospitals", HOSPITAL_HEADERS, (44, 22, 22), (), [
        "Hospitals — one row per hospital",
        "Hospital: its full name, as the request form offers it. City: where it is. Country: as the Countries list "
        "names it — a row with another country is skipped.",
        "A hospital already on the list (the same name and city) is kept as it is; one waiting for approval is approved.",
        "A hospital on the list with no city yet (the same name) takes the city and country from the sheet.",
        "A Salesforce export works as it is: Account Name, Billing City and Billing Country are read too.",
    ], country_rows=[[name] for name in masters.country_options()])


def team_template():
    return _reference_template("Meril team", TEAM_HEADERS, (28, 34, 22, 18, 20, 18), (), [
        "The Meril team — one row per person",
        "Name and Email: as the request form suggests them; their email fills in when they're picked.",
        "Country: the country (or countries, comma-separated) they look after — what a country manager is told about.",
        "Point of contact, Clinical specialist, Country manager: Yes for what they do (a Role column naming it works too).",
        "Someone already on the list (the same email, else the same name) keeps what they had and gains what's ticked.",
    ])
