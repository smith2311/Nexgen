import os
from datetime import date

from django import forms
from django.utils import timezone

from . import choices, countries, emails, masters, vocab
from .models import (Congress, Holiday, Hospital, ListItem, MerilContact, Proctor, ProctorCountry, RequestFile,
                     RequestSettings)


class CountryField(forms.ChoiceField):
    """A proctor country from the Proctor countries master; blank allowed where the model allows it."""

    def __init__(self, *, blank_label=None, **kwargs):
        self.blank_label = blank_label
        super().__init__(choices=[], **kwargs)

    def offer(self, current=""):
        options = countries.choices(include=current)
        self.choices = ([("", self.blank_label)] if self.blank_label is not None else []) + options


class ProctorForm(forms.ModelForm):
    # Needed: it decides which public holidays the proctor sees on their calendar.
    country = CountryField(blank_label="", error_messages={"required": "Choose their country — it decides "
                                                           "which public holidays they see."})
    series = forms.MultipleChoiceField(required=False)
    expertise = forms.MultipleChoiceField(required=False)
    roles = forms.MultipleChoiceField(required=False)

    class Meta:
        model = Proctor
        fields = ["name", "email", "email_cc", "phone", "country", "city", "hospital", "specialty", "role", "series",
                  "expertise", "roles", "native_language", "other_languages", "meril_contacts", "mats_number",
                  "notes", "is_active"]

    def clean_mats_number(self):
        return " ".join((self.cleaned_data.get("mats_number") or "").split())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["country"].offer(self.instance.country)
        # What a proctor can be ticked for is kept on the Masters tab; codes already on them stay valid.
        for name, kind in (("series", "series"), ("expertise", "skill"), ("roles", "role")):
            options = masters.coded(kind)
            have = {code for code, _ in options}
            options += [(code, masters.label(kind, code)) for code in getattr(self.instance, name) or [] if code not in have]
            self.fields[name].choices = options

    def clean_email(self):
        """Optional — the proctor data often comes before their emails do — and unique once given."""
        email = (self.cleaned_data.get("email") or "").strip().lower()
        if email and Proctor.objects.filter(email=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Another proctor already has this email.")
        return email

    def clean_email_cc(self):
        """Their second address, copied on every email to them — never the same as the first."""
        also = (self.cleaned_data.get("email_cc") or "").strip().lower()
        return "" if also == (self.cleaned_data.get("email") or "").strip().lower() else also


class HolidayForm(forms.ModelForm):
    country = CountryField(blank_label="All countries", required=False)

    class Meta:
        model = Holiday
        fields = ["date", "country", "name", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["country"].offer(self.instance.country)

    def validate_unique(self):
        # The unique (country, date) pair is checked in clean() with a clearer message.
        pass

    def clean(self):
        data = super().clean()
        day, country = data.get("date"), data.get("country", "")
        if day and Holiday.objects.filter(date=day, country=country).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("That country already has a holiday on that date — edit it instead.")
        return data


class CongressForm(forms.ModelForm):
    country = CountryField(blank_label="", required=False)

    class Meta:
        model = Congress
        fields = ["name", "start_date", "end_date", "city", "country", "website", "notes"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["country"].offer(self.instance.country)

    def clean(self):
        data = super().clean()
        start, end = data.get("start_date"), data.get("end_date")
        if start and end and end < start:
            raise forms.ValidationError("The congress ends before it starts.")
        return data


# ── The Proctorship Request Form ─────────────────────────────────────────────
def _choices(values):
    return [(value, value) for value in values]


# One planned case, as the form page posts it: case-<n>-<key>.
CASE_KEYS = ["date", "valveType", "pathology", "pathologyFree", "procedureType", "priorValve", "access",
             "accessFree", "complexity", "complexityFree", "complexJust", "annulus", "vivDetail"]


def filled_cases(data):
    """How many case cards a posted form (or a draft) has: case_count, or n_cases from before there was one."""
    for key in ("case_count", "n_cases"):
        try:
            return min(max(int(data.get(key) or 0), 1), vocab.MAX_CASES)
        except (TypeError, ValueError):
            continue
    return 1


# The answers of a case chosen from a list (or typed in when it isn't there).
LIST_KEYS = ["valveType", "pathology", "procedureType", "priorValve", "access", "complexity"]
# Answers kept as entered in ProctorshipRequest.details.
DETAIL_KEYS = ["cases_done", "cases_proctored", "new_site", "new_operator", "vol_site", "vol_operator",
               "orientation", "orientation_date", "orientation_note", "ct_available", "ct_note", "three_mensio",
               "short_notice_reason", "proctor_source"]


MB = 1024 * 1024
# The form's file inputs: (RequestFile kind, field name). No CT upload (Vishesh's review): a CT is too big to
# attach, so it comes as a link, with its password and the patient's date of birth when the link asks.
UPLOAD_FIELDS = [(RequestFile.THREE_MENSIO, "three_mensio_files"), (RequestFile.OTHER, "other_files")]
URGENT_DAYS = 7  # Urgent can be ticked only when the first case is less than a week after the request


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    """Several files in one input (Django's documented pattern): cleans to a list, empty files left out."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput())
        kwargs.setdefault("allow_empty_file", True)
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        files = data if isinstance(data, (list, tuple)) else [data]
        return [f for f in (super(MultipleFileField, self).clean(d, initial) for d in files if d) if f and f.size]


def too_big(total):
    return (f"These files come to {total / MB:.0f} MB — at most {vocab.UPLOAD_MAX_MB} MB can be sent at once. "
            f"Send the rest from the request's page afterwards, or share the CT another way.")


def upload_problems(kind, files):
    """What's wrong with files for a CT or a 3mensio report: a report must be a PDF, an image or a zip."""
    if kind == RequestFile.THREE_MENSIO:
        return [f"{f.name} isn't a PDF, an image or a zip." for f in files
                if os.path.splitext(f.name)[1].lower() not in vocab.REPORT_TYPES]
    return []


class RequestForm(forms.Form):
    """The request form's answers, checked the way the programme's own form checks them."""

    # The requester's own date (their browser's): never back-dated, never more than a day from ours (18 Nov).
    request_date = forms.DateField(required=False, label="Date of this request")
    completed_by = forms.CharField(max_length=200, label="Form completed by")
    # From the Countries list only (masters.country): it decides the time zone, holidays and country managers.
    country = forms.CharField(max_length=80, error_messages={"required": "Choose the country."})
    city = forms.CharField(max_length=100)
    hospital = forms.CharField(max_length=200)
    # The first requesting physician and Meril contact; more come as physician-1, poc-1 / poc_email-1 …
    physician = forms.CharField(max_length=200, label="Requesting physician")
    poc = forms.CharField(max_length=200, label="Meril point of contact")
    poc_email = forms.EmailField(required=False, label="Point of contact email")
    first_date = forms.DateField(label="First case date")
    last_date = forms.DateField(label="Last case date")
    start_time = forms.TimeField(required=False, label="Planned start time")
    n_cases = forms.IntegerField(
        min_value=1, max_value=vocab.MAX_CASES, label="Number of cases planned",
        error_messages={
            "required": f"Give the number of cases planned, from 1 to {vocab.MAX_CASES}.",
            "invalid": f"Give the number of cases planned as a whole number from 1 to {vocab.MAX_CASES}.",
            "min_value": f"Plan at least 1 case — from 1 to {vocab.MAX_CASES}.",
            "max_value": f"At most {vocab.MAX_CASES} cases can be planned for one visit.",
        })
    series = forms.CharField(max_length=40, label="Myval series to be implanted")
    cases_done = forms.IntegerField(min_value=0, label="Myval series cases done to date at this hospital")
    cases_proctored = forms.IntegerField(min_value=0, label="Of those, proctored")
    # Set from the cases done to date — 5 or fewer is a new site — and no longer asked (Vishesh, 18 Nov).
    new_site = forms.ChoiceField(choices=_choices(vocab.YES_NO), required=False, label="New site?")
    # Always asked now: an operator at a site with few cases may already have implanted (18 Nov).
    new_operator = forms.ChoiceField(choices=_choices(vocab.YES_NO), label="New operator?",
                                     error_messages={"required": "Say whether the operator is new."})
    vol_site = forms.IntegerField(min_value=0, required=False, label="Annual TAVI volume - site")
    vol_operator = forms.IntegerField(min_value=0, required=False, label="Annual TAVI volume - operator")
    orientation = forms.ChoiceField(choices=_choices(vocab.ORIENTATION), required=False,
                                    label="Technical orientation session completed?")
    orientation_date = forms.DateField(required=False, label="Date of the orientation session")
    orientation_note = forms.CharField(max_length=300, required=False,
                                       label="Orientation not yet done - planned date and reason")
    ct_available = forms.ChoiceField(choices=_choices(vocab.YES_NO_PENDING),
                                     label="CT (DICOM) available to share with the proctor?")
    ct_note = forms.CharField(max_length=300, required=False, label="CT not available - reason and plan")
    ct_link = forms.URLField(required=False, max_length=500, assume_scheme="https", label="Link to the CT",
                             error_messages={"invalid": "Give the full web address of the CT, starting https://"})
    ct_access = forms.CharField(required=False, max_length=200, label="Password or access code for the link")
    ct_patient_dob = forms.DateField(required=False, label="Patient's date of birth, if the link asks")
    other_files = MultipleFileField(required=False, label="Other documents")
    urgent = forms.BooleanField(required=False, label="Urgent")
    # Asked, and required, only when the first case is under a week after the request (Vishesh, 18 Nov).
    short_notice_reason = forms.CharField(max_length=300, required=False, label="Reason for the short notice")
    three_mensio_files = MultipleFileField(required=False, label="The 3mensio report")
    three_mensio = forms.ChoiceField(choices=_choices(vocab.YES_NO_PENDING), required=False,
                                     label="3mensio report available?")
    language = forms.CharField(max_length=120, required=False, label="Preferred language for proctoring")
    # Required (Vishesh, 13 Nov) — suggested from the list as it's typed (18 Nov), or a new name with their email.
    cs_name = forms.CharField(max_length=200, label="Clinical specialist", error_messages={
        "required": "Name the clinical specialist - start typing to pick from the list, or write a new name with their email."})
    cs_email = forms.EmailField(required=False, label="CS email")
    notes = forms.CharField(required=False, label="Notes")
    proctors = forms.CharField(required=False, label="Proctors to ask")
    # Who put the name forward, not who accepted (Vishesh, 18 Nov) — asked even when none is chosen.
    proctor_source = forms.ChoiceField(choices=_choices(vocab.PROCTOR_SOURCES), label="How was this proctor identified?",
                                       error_messages={"required": "Say how the proctor was identified."})
    # One chosen proctor the requester reached directly, who already accepted, and why (Vishesh, 29 Oct).
    accepted_proctor = forms.CharField(required=False, label="This proctor has already accepted")
    direct_reason = forms.CharField(required=False, max_length=2000,
                                    label="Why was the proctor contacted directly, not through the platform?")

    def __init__(self, *args, keep_country="", sent_on=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.keep_country = keep_country  # an edited request's country, still allowed if hidden since
        self.sent_on = sent_on  # an edited request keeps the date it was sent
        self.cases, self.physicians, self.pocs = [], [], []

    def clean_country(self):
        name = masters.country(self.cleaned_data.get("country"), keep=self.keep_country)
        if not name:
            raise forms.ValidationError("Choose the country from the list.")
        return name

    def _more(self, name):
        return (self.data.get(name) or "").strip()

    def clean_proctors(self):
        """Proctor ids in the order to ask them — active proctors only, each once. Up to three
        (vocab.MAX_PROCTORS), or none: the proctorship team then chooses (Vishesh's review)."""
        ids = list(dict.fromkeys(int(x) for x in (self.cleaned_data["proctors"] or "").split(",")
                                 if x.strip().isdigit()))
        active = set(Proctor.objects.filter(pk__in=ids, is_active=True).values_list("pk", flat=True))
        ids = [pid for pid in ids if pid in active]
        if len(ids) > vocab.MAX_PROCTORS:
            raise forms.ValidationError(f"Tick up to {vocab.MAX_PROCTORS} proctors — the proctorship team can add more.")
        return ids

    def _clean_accepted(self, data):
        """The proctor who already accepted: one of those chosen, with a reason they were contacted directly."""
        value = (data.get("accepted_proctor") or "").strip()
        data["accepted_proctor"] = None
        data["direct_reason"] = (data.get("direct_reason") or "").strip()
        if not value:
            data["direct_reason"] = ""
            return
        chosen = data.get("proctors") or []
        if not value.isdigit() or int(value) not in chosen:
            self.add_error("proctors", "The proctor who already accepted must be one of those chosen.")
            return
        data["accepted_proctor"] = int(value)
        if not data["direct_reason"]:
            self.add_error("direct_reason", "Say why the proctor was contacted directly, not through the platform.")

    def clean_language(self):
        """One language, from the list."""
        value = (self.cleaned_data.get("language") or "").strip()
        if not value:
            return ""
        known = {name.casefold(): name for name in vocab.LANGUAGES}
        if value.casefold() not in known:
            raise forms.ValidationError("Choose the language from the list.")
        return known[value.casefold()]

    def clean(self):
        data = super().clean()
        ours, posted = timezone.localdate(), data.get("request_date")
        # The date it is sent, as the requester's browser has it — an evening request from Canada isn't dated
        # tomorrow by our clock (Vishesh, 18 Nov) — but never more than a day from ours: it can't be back-dated.
        today = self.sent_on or (posted if posted and abs((posted - ours).days) <= 1 else ours)
        data["request_date"] = today
        first, last = data.get("first_date"), data.get("last_date")
        short = bool(first) and (first - today).days < URGENT_DAYS
        # Urgent only for a first case under a week away (Vishesh's review); later, the box isn't even shown.
        if data.get("urgent") and not short:
            data["urgent"] = False
        # A first case under a week away says why it's so short (Vishesh, 18 Nov).
        data["short_notice_reason"] = (data.get("short_notice_reason") or "").strip() if short else ""
        if short and not data["short_notice_reason"]:
            self.add_error("short_notice_reason", "Give the reason for the short notice.")
        self._clean_people(data)
        if data.get("cs_email") and not data.get("cs_name"):
            self.add_error("cs_name", "Give the clinical specialist's name too.")
        elif data.get("cs_name") and not data.get("cs_email") and "cs_email" not in self.errors and \
                not choices.contact_on_file(data["cs_name"]):
            # A clinical specialist not on the list comes with their email (Vishesh, 31 Oct) - and so does one on it
            # without an email yet (the tracker's names, 18 Nov).
            self.add_error("cs_email", "Give the clinical specialist's email too - it isn't on file yet.")
        self._clean_accepted(data)
        if first and last and last < first:
            self.add_error("last_date", "The last case date is before the first.")
        # A proctor unavailable, or booked elsewhere, on any visit day can't be chosen (spec v2, 2.2).
        if first and last and last >= first and data.get("proctors"):
            from . import matching

            chosen = Proctor.objects.filter(pk__in=data["proctors"])
            for c in matching.rank(first, last, proctors=chosen)["candidates"]:
                if not c["possible"]:
                    self.add_error("proctors", f"{c['name']} can't come on these dates — choose someone else.")
        done, proctored = data.get("cases_done"), data.get("cases_proctored")
        if done is not None and proctored is not None and proctored > done:
            self.add_error("cases_proctored", "Cases proctored can't be more than cases done to date.")

        # A new site is set from the cases done to date — 5 or fewer — and the operator is always asked on
        # their own: one at a site with few cases may already have implanted (Vishesh, 18 Nov).
        data["new_site"] = ("" if done is None else "Yes" if done <= vocab.NEW_SITE_MAX_CASES else "No")
        if data.get("new_site") == "Yes" or data.get("new_operator") == "Yes":
            for name in ("vol_site", "vol_operator", "orientation"):
                if data.get(name) in (None, ""):
                    self.add_error(name, "Needed for a new site or operator.")
            if data.get("orientation") in ("No", "Scheduled") and not data.get("orientation_note"):
                self.add_error("orientation_note", "Give the planned date and the reason.")
            if data.get("orientation") != "Yes":
                data["orientation_date"] = None
        else:
            for name in ("vol_site", "vol_operator", "orientation", "orientation_date", "orientation_note"):
                data[name] = None
        if data.get("ct_available") in ("No", "Pending") and not data.get("ct_note"):
            self.add_error("ct_note", "Give the reason and the plan for the CT.")
        elif data.get("ct_available") == "Yes":
            data["ct_note"] = ""
        if data.get("ct_available") != "Yes":
            data["ct_link"] = ""  # a link goes with a CT that is there
        if not data.get("ct_link"):
            data["ct_access"], data["ct_patient_dob"] = "", None  # and what opens it goes with the link

        # The CT and the 3mensio report travel with the request — only for a question answered Yes — and
        # other documents always can.
        self.uploads = []
        for kind, name in UPLOAD_FIELDS:
            if kind in RequestFile.ANSWER and data.get(RequestFile.ANSWER[kind]) != "Yes":
                continue
            files = data.get(name) or []
            for problem in upload_problems(kind, files):
                self.add_error(name, problem)
            self.uploads += [(kind, f) for f in files]
        total = sum(f.size for _, f in self.uploads)
        if total > vocab.UPLOAD_MAX_MB * MB:
            biggest = max(UPLOAD_FIELDS, key=lambda f: sum(u.size for k, u in self.uploads if k == f[0]))
            self.add_error(biggest[1], too_big(total))

        # The case cards filled in can never be more than the cases planned (and never more than MAX_CASES).
        planned = data.get("n_cases")
        filled = filled_cases(self.data)
        if planned and filled > planned:
            self.add_error("n_cases", f"{filled} cases are filled in — more than the {planned} planned. "
                                      f"Remove a case, or plan {filled}.")
        elif planned and filled < planned:
            self.add_error("n_cases", f"{planned} cases are planned but {filled} described — "
                                      f"describe each one (its valve at least), or plan {filled}.")
        self.cases = self._clean_cases(filled, first, last)
        return data

    def _clean_people(self, data):
        """Several requesting physicians and Meril points of contact: the first row, then physician-1,
        poc-1 / poc_email-1 … up to vocab.MAX_PEOPLE. Kept as lists, and joined for every page that shows them."""
        from django.core.validators import validate_email

        physicians = [data.get("physician") or ""] + [self._more(f"physician-{i}") for i in range(1, vocab.MAX_PEOPLE)]
        self.physicians = list({p.strip().casefold(): p.strip()[:200] for p in physicians if p.strip()}.values())
        pocs = [(data.get("poc") or "", data.get("poc_email") or "")]
        for i in range(1, vocab.MAX_PEOPLE):
            name, email = self._more(f"poc-{i}"), self._more(f"poc_email-{i}")
            if email:
                try:
                    validate_email(email)
                except forms.ValidationError:
                    self.add_error(None, f"Meril point of contact {i + 1}: “{email}” isn't an email address.")
                    email = ""
                if not name:
                    self.add_error(None, f"Meril point of contact {i + 1}: give their name too.")
            pocs.append((name, email))
        # A point of contact not on the list yet comes with their email, the first time (Vishesh, 13 Nov).
        for i, (name, email) in enumerate(pocs):
            if name.strip() and not email.strip() and not choices.contact_on_file(name):
                if i == 0:
                    if "poc_email" not in self.errors:
                        self.add_error("poc_email", "Give the new point of contact's email too.")
                else:
                    self.add_error(None, f"Meril point of contact {i + 1}: {name.strip()} isn't on the list yet — "
                                         f"give their email too.")
        found = {}
        for name, email in pocs:
            if name.strip():
                found.setdefault(name.strip().casefold(), {"name": name.strip()[:200], "email": email.strip()})
        self.pocs = list(found.values())
        if self.physicians:
            data["physician"] = ", ".join(self.physicians)[:500]
        if self.pocs:
            data["poc"] = ", ".join(p["name"] for p in self.pocs)[:500]
            data["poc_email"] = self.pocs[0]["email"]

    def _clean_cases(self, count, first, last):
        cases = []
        for i in range(min(count, vocab.MAX_CASES)):
            case = {key: (self.data.get(f"case-{i}-{key}") or "").strip()[:300] for key in CASE_KEYS}
            label = f"Case {'abcdefgh'[i]}"
            try:
                day = date.fromisoformat(case["date"])
            except ValueError:
                self.add_error(None, f"{label}: the case date is missing.")
            else:
                if first and last and first <= last and not first <= day <= last:
                    self.add_error(None, f"{label}: the date is outside the planned case dates.")
            if not case["valveType"]:
                self.add_error(None, f"{label}: choose the valve type.")
            # Each list also takes an answer typed in; it is kept as it is, at most 100 characters.
            for key in LIST_KEYS:
                case[key] = case[key][:100]
            # What else each answer asks for is set on its master entry ("when chosen").
            pathology = masters.behaviour("pathology", case["pathology"], case["valveType"])
            procedure = masters.behaviour("procedure", case["procedureType"])
            complexity = masters.behaviour("complexity", case["complexity"])
            if procedure == "native":
                case["priorValve"] = "N/A"
            if pathology != "details":
                case["pathologyFree"] = ""
            if complexity != "details":
                case["complexityFree"] = ""
            if not case["complexity"] or complexity in ("standard", "details"):
                case["complexJust"] = ""
            if procedure != "viv":
                case["vivDetail"] = ""
            case["accessFree"] = ""  # an access route is typed into the list itself now
            cases.append({key: value for key, value in case.items() if value})
        return cases

    def details(self):
        """The answers kept in ProctorshipRequest.details, dates as ISO strings."""
        out = {}
        for key in DETAIL_KEYS:
            value = self.cleaned_data.get(key)
            if isinstance(value, date):
                value = value.isoformat()
            if value not in (None, ""):
                out[key] = value
        return out


# ── The masters (Masters tab) ────────────────────────────────────────────────
def _emails(text, label):
    from django.core.validators import validate_email

    found = RequestSettings.addresses(text)
    for address in found:
        try:
            validate_email(address)
        except forms.ValidationError:
            raise forms.ValidationError(f"{label}: “{address}” isn't an email address.")
    return ", ".join(found)


class ListItemForm(forms.ModelForm):
    """One entry of a list: what it's called, other names, the skill it needs, what it asks next."""

    parent = forms.ChoiceField(label="Valve type", required=False)

    class Meta:
        model = ListItem
        fields = ["name", "code", "parent", "skill", "behaviour", "aliases", "active"]

    def __init__(self, *args, kind, **kwargs):
        super().__init__(*args, **kwargs)
        self.kind = kind
        if kind == ListItem.PATHOLOGY:
            valves = masters.names(ListItem.VALVE)
            if self.instance.parent and self.instance.parent not in valves:
                valves.append(self.instance.parent)
            self.fields["parent"].choices = [(v, v) for v in valves]
            self.fields["parent"].required = True
        else:
            del self.fields["parent"]
        if kind in ListItem.CASE_KINDS:
            self.fields["skill"].queryset = ListItem.objects.filter(kind=ListItem.SKILL).order_by("order", "name")
            self.fields["skill"].required = False
        else:
            del self.fields["skill"]
        allowed = ListItem.KIND_BEHAVIOURS.get(kind)
        if allowed:
            self.fields["behaviour"].choices = [("", "Nothing more")] + [
                (key, text) for key, text in ListItem.BEHAVIOURS if key in allowed]
        else:
            del self.fields["behaviour"]
        if kind not in ListItem.CODED_KINDS:
            del self.fields["code"]

    def clean_name(self):
        return " ".join(self.cleaned_data["name"].split())

    def clean(self):
        data = super().clean()
        name, parent = data.get("name"), data.get("parent", "") or ""
        if name and ListItem.objects.filter(kind=self.kind, parent=parent, name__iexact=name).exclude(
                pk=self.instance.pk).exists():
            raise forms.ValidationError(f"“{name}” is already on this list.")
        if self.kind in ListItem.CODED_KINDS:
            if self.instance.pk:  # proctors are stored by code: it never changes once saved
                data["code"] = self.instance.code
            else:
                from django.utils.text import slugify

                base = slugify(data.get("code") or name or "").replace("-", "_")[:55] or "item"
                code, n = base, 2
                while ListItem.objects.filter(kind=self.kind, code=code).exists():
                    code, n = f"{base}_{n}", n + 1
                data["code"] = code
        return data

    def save(self, commit=True, user=None):
        item = super().save(commit=False)
        item.kind = self.kind
        if "code" in self.cleaned_data:
            item.code = self.cleaned_data["code"]
        if not item.pk:
            item.source = "admin"
            item.created_by = user if getattr(user, "pk", None) else None
            last = ListItem.objects.filter(kind=self.kind, parent=item.parent).order_by("-order").first()
            item.order = (last.order if last else 0) + 10
        if commit:
            item.save()
        return item


class ProctorCountryForm(forms.ModelForm):
    class Meta:
        model = ProctorCountry
        fields = ["code", "name", "aliases", "timezone", "active"]

    def clean_code(self):
        code = self.cleaned_data["code"].strip().upper()
        if self.instance.pk:  # proctors, holidays and congresses keep the code
            return self.instance.code
        if len(code) != 2 or not code.isalpha():
            raise forms.ValidationError("Use the two-letter ISO code, e.g. DE.")
        if ProctorCountry.objects.filter(code=code).exists():
            raise forms.ValidationError(f"{code} is already a proctor country.")
        return code

    def clean_timezone(self):
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        zone = self.cleaned_data["timezone"].strip()
        try:
            ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError):
            raise forms.ValidationError(f"“{zone}” isn't a time zone — use one like Europe/Berlin.")
        return zone


class MerilContactForm(forms.ModelForm):
    class Meta:
        model = MerilContact
        fields = ["name", "email", "phone", "is_poc", "is_cs", "is_country_manager", "covers", "active"]

    def clean(self):
        data = super().clean()
        name = " ".join((data.get("name") or "").split())
        data["name"] = name
        if not (data.get("is_poc") or data.get("is_cs") or data.get("is_country_manager")):
            raise forms.ValidationError("Tick what they do: point of contact, clinical specialist, country manager.")
        if name and MerilContact.objects.filter(name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(f"{name} is already in the Meril team.")
        return data


class HospitalForm(forms.ModelForm):
    # From the Countries list only: a request from the hospital takes its country (masters.country).
    country = forms.CharField(max_length=80, required=False)

    class Meta:
        model = Hospital
        fields = ["name", "city", "country", "active"]

    def clean_country(self):
        value = (self.cleaned_data.get("country") or "").strip()
        if not value:
            return ""
        name = masters.country(value, keep=self.instance.country if self.instance.pk else "")
        if not name:
            raise forms.ValidationError("Choose the country from the list.")
        return name

    def clean(self):
        data = super().clean()
        name, city = " ".join((data.get("name") or "").split()), (data.get("city") or "").strip()
        data["name"], data["city"] = name, city
        if name and Hospital.objects.filter(name__iexact=name, city__iexact=city).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(f"{name}{f', {city}' if city else ''} is already on the list.")
        return data


class RequestSettingsForm(forms.ModelForm):
    class Meta:
        model = RequestSettings
        fields = ["reply_hours", "test_mode", "test_recipients", "notify", "proctor_from", "travel_desk",
                  "follow_up_days_after", "follow_up_send_time"]

    TIMING = ("follow_up_days_after", "follow_up_send_time")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in self.TIMING:  # left out of a post, they stay as they are
            self.fields[name].required = False

    def _kept(self, name):
        value = self.cleaned_data.get(name)
        return getattr(self.instance, name) if value is None and name not in self.data else value

    def clean_follow_up_days_after(self):
        days = self._kept("follow_up_days_after")
        if days is None or not 0 <= days <= 14:
            raise forms.ValidationError("Give between 0 (the last case day itself) and 14 days.")
        return days

    def clean_follow_up_send_time(self):
        at = self._kept("follow_up_send_time")
        if at is None:
            raise forms.ValidationError("Give the time the feedback forms go out.")
        return at

    def clean_reply_hours(self):
        hours = self.cleaned_data["reply_hours"]
        if not 1 <= hours <= 168:
            raise forms.ValidationError("Give between 1 and 168 hours (a week).")
        return hours

    def clean_test_recipients(self):
        return _emails(self.cleaned_data["test_recipients"], "Test inboxes")

    def clean_notify(self):
        return _emails(self.cleaned_data["notify"], "Approvers")

    def clean_travel_desk(self):
        return _emails(self.cleaned_data["travel_desk"], "Travel desk")

    def clean_proctor_from(self):
        """ "Name <address>" or an address, on the domain the mail service sends for; empty uses .env."""
        from django.core.validators import validate_email
        from email.utils import parseaddr

        text = " ".join((self.cleaned_data["proctor_from"] or "").split())
        if not text:
            return ""
        address = parseaddr(text)[1]
        try:
            validate_email(address)
        except forms.ValidationError:
            raise forms.ValidationError(f"“{text}” isn't an email address — write it as Name <address>.") from None
        sender = emails.as_sender(text)
        if not sender:
            raise forms.ValidationError(f"Only a {emails.sender_domain()} address can send — that's the domain "
                                        f"the mail service is set up for.")
        return sender

    def clean(self):
        data = super().clean()
        if data.get("test_mode") and not data.get("test_recipients") and not emails.env_test_recipients():
            self.add_error("test_recipients", "Test mode needs at least one inbox — here, or PROCTORSHIP_TEST_RECIPIENTS "
                                              "in .env — or switch test mode off.")
        return data
