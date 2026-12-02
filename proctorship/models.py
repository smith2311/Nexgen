"""Proctorship — proctor availability, collected through a personal link per proctor.

Models:
 • Proctor — the proctor master, with the token behind their personal link
 • Availability — one day a proctor has marked available, tentative or unavailable
 • Holiday — the holiday master: public holidays per country, shown greyed on the calendar
 • HolidayLoad — which country/year the holidays were already filled in for
 • Congress — major congresses, shown as markers on the calendar
 • LinkEmail — every email of a proctor's link, for the dashboard's "last sent"
 • ProctorshipRequest — a site visit that needs a proctor (the request form)
 • Offer — the request put to one proctor; a request offers proctors one at a
   time, in the admin's order, until one accepts and an admin approves
 • RequestDraft — a request form saved before it was finished, to carry on later

The masters the admin keeps on the dashboard's Masters tab (masters.py reads them):
 • ListItem — every list: the request form's (countries, Myval series, valves,
   pathologies, procedures, prior valves, access routes, complexity) and a
   proctor's expertise and programme roles
 • ProctorCountry — where proctors are based: code, time zone, other spellings
 • MerilContact — the Meril team: points of contact and clinical specialists
 • Hospital — the sites requests come from
 • RequestSettings — the reply window, test mode, who else is told

Holidays and congresses are reference markers only: a proctor can still mark
those days, so nothing here blocks a date.
"""

import os
import secrets
import uuid
from datetime import date, time

from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone

from . import countries


def new_token():
    """An unguessable token for a proctor's link (32 URL-safe characters)."""
    return secrets.token_urlsafe(24)


class Proctor(models.Model):
    """A proctor, and the personal link through which they keep their availability up to date.

    The link never expires; regenerating the token is the only way to retire
    it (a lost or forwarded link), and it stops working the moment it is
    regenerated.
    """

    name = models.CharField(max_length=200)
    # Optional: Vishesh's proctor data comes before their emails do. Unique once given (Meta).
    email = models.EmailField(blank=True, help_text="Stored lower-case; an upload updates the proctor with this email")
    # A second address of theirs (the master sheet gave two for one proctor): copied on every email to them.
    email_cc = models.EmailField("Also email", blank=True, help_text="Copied on every email to the proctor")
    phone = models.CharField(max_length=50, blank=True)
    country = models.CharField(max_length=2, blank=True, help_text="A proctor country code (ProctorCountry)")
    city = models.CharField(max_length=100, blank=True)
    hospital = models.CharField(max_length=200, blank=True)
    specialty = models.CharField(max_length=120, blank=True)
    role = models.CharField(max_length=100, blank=True, help_text="As on the master sheet, e.g. Proctor/Speaker")
    series = models.JSONField(default=list, blank=True, help_text="Codes of the Myval series they have worked with")
    expertise = models.JSONField(default=list, blank=True, help_text="Codes of their expertise (ListItem, kind skill)")
    roles = models.JSONField(default=list, blank=True, help_text="Codes of their programme roles")
    native_language = models.CharField(max_length=100, blank=True)
    other_languages = models.CharField(max_length=200, blank=True)
    meril_contacts = models.CharField(max_length=300, blank=True, help_text="Their Meril points of contact")
    # The number Meril's travel desk books them under (Xavier, 19 Nov) — on the travel desk email.
    mats_number = models.CharField("MATS number", max_length=50, blank=True,
                                   help_text="Their number with Meril's travel desk")
    notes = models.TextField(blank=True, help_text="Internal — never shown to the proctor")
    comment = models.TextField(blank=True, help_text="What the proctor wrote on their calendar page")
    is_active = models.BooleanField(default=True, help_text="An inactive proctor's link stops working")

    token = models.CharField(max_length=64, unique=True, default=new_token, editable=False)
    token_created_at = models.DateTimeField(default=timezone.now, editable=False)
    last_opened_at = models.DateTimeField(null=True, blank=True, editable=False)
    availability_updated_at = models.DateTimeField(null=True, blank=True, editable=False)
    # The quarterly "is your calendar up to date?" email (reminders.send_calendar_checks; Xavier, 5 Nov).
    calendar_check_at = models.DateTimeField(null=True, blank=True, editable=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="proctors_created"
    )

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["email"], condition=~models.Q(email=""), name="proctor_email_unique",
                                    violation_error_message="Another proctor already has this email."),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.email = (self.email or "").strip().lower()
        super().save(*args, **kwargs)

    @property
    def country_name(self):
        return countries.name(self.country) if self.country else ""

    @property
    def languages(self):
        """Every language they speak, lower-case: native first."""
        text = f"{self.native_language},{self.other_languages}".replace(";", ",").replace("/", ",")
        return [part.strip().casefold() for part in text.split(",") if part.strip()]

    def regenerate_token(self):
        """Retire the current link and issue a new one."""
        self.token = new_token()
        self.token_created_at = timezone.now()
        self.save(update_fields=["token", "token_created_at", "updated_at"])


class Availability(models.Model):
    """One day of one proctor's calendar. A day with no row is "not marked"."""

    AVAILABLE = "available"
    TENTATIVE = "tentative"
    UNAVAILABLE = "unavailable"
    STATUS_CHOICES = [
        (AVAILABLE, "Available"),
        (TENTATIVE, "Tentative"),
        (UNAVAILABLE, "Unavailable"),
    ]
    STATUSES = (AVAILABLE, TENTATIVE, UNAVAILABLE)

    proctor = models.ForeignKey(Proctor, on_delete=models.CASCADE, related_name="availability")
    date = models.DateField()
    status = models.CharField(max_length=12, choices=STATUS_CHOICES)
    updated_at = models.DateTimeField(auto_now=True)
    changed_by = models.CharField(
        max_length=150, blank=True, help_text="Blank when the proctor set it; the username when an admin did"
    )

    class Meta:
        ordering = ["proctor", "date"]
        verbose_name_plural = "Availability"
        constraints = [
            models.UniqueConstraint(fields=["proctor", "date"], name="proctorship_one_status_per_day"),
        ]
        indexes = [models.Index(fields=["date", "status"])]

    def __str__(self):
        return f"{self.proctor} · {self.date} · {self.status}"


class Holiday(models.Model):
    """A holiday on the calendar. Blank country = every country."""

    SOURCE_CHOICES = [("auto", "Public holiday"), ("manual", "Added by hand")]

    country = models.CharField(max_length=2, blank=True, help_text="A proctor country code; blank = every country")
    date = models.DateField()
    name = models.CharField(max_length=200)
    source = models.CharField(max_length=6, choices=SOURCE_CHOICES, default="manual")
    is_active = models.BooleanField(default=True, help_text="Hidden holidays are not shown on any calendar")

    class Meta:
        ordering = ["date", "country"]
        constraints = [
            models.UniqueConstraint(fields=["country", "date"], name="proctorship_one_holiday_per_country_day"),
        ]

    def __str__(self):
        return f"{self.date} · {countries.name(self.country)} · {self.name}"

    @property
    def country_name(self):
        return countries.name(self.country)


class HolidayLoad(models.Model):
    """A country and year whose public holidays were already filled in.

    Recorded so each is filled in once: a holiday an admin hid, renamed or
    deleted afterwards is not brought back by the next calendar that opens.
    """

    country = models.CharField(max_length=2)
    year = models.PositiveSmallIntegerField()
    loaded_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["country", "year"], name="proctorship_holidays_loaded_once"),
        ]

    def __str__(self):
        return f"{self.country} {self.year}"


class Congress(models.Model):
    """A major congress, marked on every proctor's calendar for reference."""

    name = models.CharField(max_length=200)
    start_date = models.DateField()
    end_date = models.DateField()
    city = models.CharField(max_length=100, blank=True)
    country = models.CharField(max_length=2, blank=True, help_text="A proctor country code")
    website = models.URLField(blank=True)
    notes = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["start_date", "name"]
        verbose_name_plural = "Congresses"

    def __str__(self):
        return self.name

    @property
    def place(self):
        return ", ".join(p for p in (self.city, countries.name(self.country) if self.country else "") if p)


class LinkEmail(models.Model):
    """One email of a proctor's link — sent or failed."""

    proctor = models.ForeignKey(Proctor, on_delete=models.CASCADE, related_name="link_emails")
    intended_to = models.EmailField(help_text="The proctor's address")
    sent_to = models.CharField(max_length=300, help_text="Where it actually went (the test inbox while testing)")
    regenerated = models.BooleanField(default=False, help_text="Sent with a newly regenerated link")
    sent_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="proctor_link_emails"
    )
    sent_at = models.DateTimeField(auto_now_add=True)
    ok = models.BooleanField(default=True)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["-sent_at"]

    def __str__(self):
        return f"{self.proctor} · {self.sent_at:%Y-%m-%d %H:%M} · {'sent' if self.ok else 'failed'}"


class ProctorshipRequest(models.Model):
    """A site visit that needs a proctor — the Proctorship Request Form, filled in by a requester or an admin.

    The requester picks up to three proctors in order of preference, or none for the approver to choose.
    Nobody is asked before an approver (Vishesh) approves — he may reorder, replace or add to them, or
    reject the request. Then `in_play` proctors are asked at the same time (offers.py): the first to answer
    Available is confirmed and the others are released; Not available or no answer by the deadline makes
    room for the next. A tentative proctor stays in play, so nobody else is asked for them — the approver
    follows up, or asks one more. An urgent request takes the same road, flagged red, and the requester
    emails him.
    """

    AWAITING_APPROVAL = "awaiting_approval"
    OFFERING = "offering"
    TENTATIVE = "tentative"
    CONFIRMED = "confirmed"
    NO_PROCTOR = "no_proctor"
    # The confirmed proctor can no longer attend (Vishesh, 31 Oct): the approver chooses whom to ask next.
    REPLACING = "replacing"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    # The first case day passed with no proctor confirmed (Xavier, 16 Nov): closed by itself, nothing more is sent.
    EXPIRED = "expired"
    STATUS_CHOICES = [
        (AWAITING_APPROVAL, "Awaiting approval"),
        (OFFERING, "Asking proctors"),
        (TENTATIVE, "Tentative — follow up"),
        (CONFIRMED, "Confirmed"),
        (NO_PROCTOR, "No proctor found"),
        (REPLACING, "Waiting for proctor"),
        (REJECTED, "Rejected"),
        (CANCELLED, "Cancelled"),
        (EXPIRED, "Expired - no proctor"),
    ]
    OPEN = (AWAITING_APPROVAL, OFFERING, TENTATIVE, NO_PROCTOR, REPLACING)
    NEEDS_APPROVER = (AWAITING_APPROVAL, TENTATIVE, NO_PROCTOR, REPLACING)  # waiting on the approver, not a proctor

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=AWAITING_APPROVAL)

    # 1 · Request identification
    request_date = models.DateField(default=timezone.localdate)
    completed_by = models.CharField(max_length=200)
    # 2 · Site and requester
    country = models.CharField(max_length=80, help_text="As named on the form — any country, not only Europe")
    city = models.CharField(max_length=100)
    hospital = models.CharField(max_length=200)
    # Several requesting physicians and Meril points of contact (Vishesh's review): the lists, and the names
    # joined for every page, email and PDF that shows them; poc_email is the first contact's.
    physician = models.CharField(max_length=500, help_text="Requesting physicians, joined")
    physicians = models.JSONField(default=list, blank=True)
    poc = models.CharField(max_length=500, help_text="Meril points of contact — the logistics owners, joined")
    poc_email = models.EmailField(blank=True)
    pocs = models.JSONField(default=list, blank=True, help_text='[{"name": …, "email": …}]')
    # 3 · Visit and device
    first_date = models.DateField(help_text="First case date — day 1 of the visit")
    last_date = models.DateField(help_text="Last case date — the same day for a one-day visit")
    start_time = models.TimeField(null=True, blank=True, help_text="Planned start on day 1")
    n_cases = models.PositiveSmallIntegerField(default=1)
    series = models.CharField(max_length=40, help_text="Myval series to be implanted")
    # 6 · Imaging and language
    language = models.CharField(max_length=120, blank=True, help_text="Preferred language for proctoring")
    # 7 · Clinical specialist
    cs_name = models.CharField(max_length=200, blank=True, help_text="Requested clinical specialist")
    cs_email = models.EmailField(blank=True)
    # 8 · Notes
    notes = models.TextField(blank=True, help_text="Anything the proctor should know before the case")
    # 1 · Urgent: the usual approval, flagged red for Vishesh, and the requester calls him.
    urgent = models.BooleanField(default=False)
    # How many proctors are asked at the same time — the approver chooses 1 to 3; a tentative one counts.
    in_play = models.PositiveSmallIntegerField(default=1)
    # A proctor the requester reached directly, who already accepted (Offer.already_accepted): why they weren't
    # asked through the platform — for the approver, in the approval email and on the request (Vishesh, 29 Oct).
    direct_reason = models.TextField(blank=True, help_text="Why the proctor who already accepted was contacted directly")
    # 6 · The CT as a link (PACS, a transfer service) instead of, or as well as, files. Shared only after acceptance.
    ct_link = models.URLField(max_length=500, blank=True)
    # What opening the link asks for. Patient data: never emailed or in the PDF, and cleared after the case
    # (followups.send_due) or once the request is rejected or cancelled.
    ct_access = models.CharField(max_length=200, blank=True, help_text="Password or access code for the CT link")
    ct_patient_dob = models.DateField(null=True, blank=True, help_text="Patient's date of birth, if the link asks")

    # Every other answer, as entered (sections 3, 4, 6 and 7), and one dict per planned case (section 5).
    details = models.JSONField(default=dict, blank=True)
    cases = models.JSONField(default=list, blank=True)

    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="proctorship_requests"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    closed_at = models.DateTimeField(null=True, blank=True, help_text="Confirmed, rejected, cancelled or expired")
    approved_at = models.DateTimeField(null=True, blank=True, help_text="When the approver let the asking start")
    approved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    rejection_note = models.TextField(blank=True, help_text="Why the approver rejected it — the requester is told")
    cancel_note = models.TextField(blank=True, help_text="Why it was cancelled — told to every proctor it reached")
    # After the visit (followups.py): the planned procedure time on the last case day, set as it is confirmed.
    follow_up_at = models.DateTimeField(null=True, blank=True,
                                        help_text="When the case summary and the proctor's feedback are asked for")
    # No clinical specialist on the request: the requester is reminded once, before the first case (reminders.py).
    cs_reminded_at = models.DateTimeField(null=True, blank=True)
    # Nobody confirmed: the approvers and the requester were told — once everyone asked said no or didn't answer, or
    # 3 days after approval at the latest (Xavier, 16 Nov). The requester hears it once (offers._step).
    no_proctor_told_at = models.DateTimeField(null=True, blank=True)
    # The request PDF was emailed as it was submitted, until Vishesh's review (28 Oct 2026): kept as a record.
    pdf_sent_to = models.CharField(max_length=500, blank=True)
    pdf_sent_at = models.DateTimeField(null=True, blank=True)
    pdf_error = models.TextField(blank=True, help_text="Why the PDF wasn't emailed")
    closed_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.reference} · {self.hospital} · {self.first_date}"

    @property
    def reference(self):
        return f"PR-{self.pk:04d}" if self.pk else "PR-new"

    @property
    def country_code(self):
        """The hospital's country as a proctor country code, "" outside the proctors' countries."""
        return countries.resolve(self.country)

    @property
    def days(self):
        return (self.last_date - self.first_date).days + 1

    @property
    def is_open(self):
        return self.status in self.OPEN

    SOON_DAYS = 7  # a first case date closer than this to the request is flagged red for Vishesh

    @property
    def days_ahead(self):
        """Days from the request being sent to its first case date."""
        sent = timezone.localtime(self.created_at).date() if self.created_at else timezone.localdate()
        return (self.first_date - sent).days

    @property
    def red_flag(self):
        """Urgent, or its first case less than SOON_DAYS days after it was sent: Vishesh sees it in red."""
        return self.urgent or self.days_ahead < self.SOON_DAYS

    @property
    def flag_label(self):
        if self.urgent:
            return "Urgent"
        return f"Case in {self.days_ahead} day{'s' if self.days_ahead != 1 else ''}" if self.red_flag else ""

    @property
    def dates_label(self):
        """"Tue 2 Dec 2026", "Tue 2 – Wed 3 Dec 2026", "Mon 30 Nov – Tue 1 Dec 2026"."""
        a, b = self.first_date, self.last_date
        if a == b:
            return f"{a:%a} {a.day} {a:%b %Y}"
        if (a.year, a.month) == (b.year, b.month):
            return f"{a:%a} {a.day} – {b:%a} {b.day} {b:%b %Y}"
        if a.year == b.year:
            return f"{a:%a} {a.day} {a:%b} – {b:%a} {b.day} {b:%b %Y}"
        return f"{a:%a} {a.day} {a:%b %Y} – {b:%a} {b.day} {b:%b %Y}"

    def needs(self):
        from . import masters

        return masters.needs(self.series, self.cases)

    def case_blocks(self):
        """Section 5, one block per planned case: [(title, [(label, value)])]."""
        blocks = []
        for i, case in enumerate(self.cases or []):
            day = case.get("date", "")
            title = f"Case {'abcdefgh'[i] if i < 8 else i + 1}"
            try:
                when = date.fromisoformat(day)
                title += f" · {when:%a} {when.day} {when:%b}"
                if self.last_date > self.first_date:
                    title += f" (day {(when - self.first_date).days + 1})"
            except (TypeError, ValueError):
                pass

            def with_free(value, free):
                return f"{value}: {free}" if value and free else value or free

            blocks.append((title, _filled([
                ("Valve", case.get("valveType")),
                ("Pathology", with_free(case.get("pathology"), case.get("pathologyFree"))),
                ("Procedure", case.get("procedureType")),
                ("Prior valve", case.get("priorValve") if case.get("priorValve") != "N/A" else ""),
                ("Access", with_free(case.get("access"), case.get("accessFree"))),
                ("Complexity", with_free(case.get("complexity"), case.get("complexityFree"))),
                ("Why non-standard", case.get("complexJust")),
                ("Annulus / reference", case.get("annulus")),
                ("Failing prosthesis", case.get("vivDetail")),
            ])))
        return blocks

    @property
    def ct_access_given(self):
        return bool(self.ct_access or self.ct_patient_dob)

    def clear_ct_access(self):
        """Forget the CT — its link, the password and the patient's date of birth, and any CT file sent before
        the CT upload went — once the case is over, or off (Vishesh's review: deleted after the case)."""
        if self.ct_access_given or self.ct_link:
            self.ct_link, self.ct_access, self.ct_patient_dob = "", "", None
            self.save(update_fields=["ct_link", "ct_access", "ct_patient_dob", "updated_at"])
        for document in self.files.filter(kind=RequestFile.CT):
            document.delete()  # the file too

    @property
    def series_label(self):
        """ "Myval Octapro Plus" — the series as the programme names it, never "Myval Myval …"."""
        series = (self.series or "").strip()
        return series if series.casefold().startswith("myval") else f"Myval {series}".strip()

    @property
    def poc_list(self):
        """[{"name", "email"}] — the Meril points of contact, from before there were several too."""
        return self.pocs or ([{"name": self.poc, "email": self.poc_email}] if self.poc else [])

    @property
    def poc_emails(self):
        return [p["email"] for p in self.poc_list if p.get("email")]

    @property
    def poc_label(self):
        """ "Lena Fischer (lena@…), Marco Rossi" — for the pages and the emails to Meril."""
        return ", ".join(f"{p['name']} ({p['email']})" if p.get("email") else p["name"] for p in self.poc_list
                         if p.get("name"))

    def case_lines(self):
        """One short line per case, for emails: "Case a · Tue 2 Dec — Aortic, AS · Native · Transfemoral"."""
        return [f"{title} — " + " · ".join(value for _, value in rows) for title, rows in self.case_blocks()]

    @property
    def new_operator(self):
        """Asked on its own since 18 Nov; before, a new site's operator was new by definition."""
        d = self.details or {}
        return d.get("new_operator") or ("Yes" if d.get("new_site") == "Yes" else "")

    def sections(self):
        """Every answer on the form but the cases and notes, as [(section, [(label, value)])]."""
        d = self.details or {}
        return [(title, rows) for title, rows in [
            ("Request", _filled([
                ("Date of request", f"{self.request_date:%d %b %Y}" if self.request_date else ""),
                ("Completed by", self.completed_by),
            ])),
            ("Site and requester", _filled([
                ("Hospital", self.hospital), ("City", self.city), ("Country", self.country),
                ("Requesting physician" + ("s" if len(self.physicians) > 1 else ""), self.physician),
                ("Meril point" + ("s" if len(self.poc_list) > 1 else "") + " of contact", self.poc_label),
            ])),
            ("Visit and device", _filled([
                ("Case dates", self.dates_label + (f" ({self.days} days)" if self.days > 1 else "")),
                ("Planned start (day 1)", f"{self.start_time:%H:%M}" if self.start_time else ""),
                ("Cases planned", str(self.n_cases)),
                ("Myval series", self.series_label),
                ("Myval series cases done to date at this hospital", d.get("cases_done")),
                ("Of those, proctored", d.get("cases_proctored")),
                ("Reason for the short notice", d.get("short_notice_reason")),
            ])),
            ("Site and operator status", _filled([
                ("New site", d.get("new_site")), ("New operator", self.new_operator),
                ("Annual TAVI volume - site", d.get("vol_site")),
                ("Annual TAVI volume - operator", d.get("vol_operator")),
                ("Technical orientation completed", d.get("orientation")),
                ("Orientation date", d.get("orientation_date")),
                ("Orientation - planned date and reason", d.get("orientation_note")),
            ])),
            ("Imaging and language", _filled([
                ("CT (DICOM) available to share", d.get("ct_available")),
                ("CT - reason and plan", d.get("ct_note")),
                ("3mensio report available", d.get("three_mensio")),
                ("Preferred language", self.language),
            ])),
            ("Proctor and clinical specialist", _filled([
                ("How was this proctor identified?", d.get("proctor_source")),
                ("Clinical specialist", self.cs_name), ("CS email", self.cs_email),
            ])),
        ] if rows]


def _filled(rows):
    """The rows that have an answer, values as text."""
    return [(label, str(value)) for label, value in rows if value not in (None, "")]


class Offer(models.Model):
    """The request put to one proctor. Up to the request's `in_play` offers are open (SENT or TENTATIVE) at a time.

    APPROVED is a confirmed proctor: they answered Available (or the approver recorded it for them).
    DROPPED is a confirmed proctor who then told Meril they can't attend: their days are free again.
    ACCEPTED and NOT_APPROVED belong to the old flow, where an admin approved after the proctor said yes.
    """

    QUEUED = "queued"
    SENT = "sent"
    ACCEPTED = "accepted"
    TENTATIVE = "tentative"
    DECLINED = "declined"
    EXPIRED = "expired"
    APPROVED = "approved"
    NOT_APPROVED = "not_approved"
    WITHDRAWN = "withdrawn"
    DROPPED = "dropped"  # confirmed, then told Meril they can't attend after all (Vishesh, 31 Oct)
    STATUS_CHOICES = [
        (QUEUED, "Not asked yet"),
        (SENT, "Waiting for reply"),
        (ACCEPTED, "Accepted"),
        (TENTATIVE, "Tentative"),
        (DECLINED, "Not available"),
        (EXPIRED, "No reply in time"),
        (APPROVED, "Confirmed"),
        (NOT_APPROVED, "Not approved"),
        (WITHDRAWN, "Withdrawn"),
        (DROPPED, "Can no longer attend"),
    ]
    TENTATIVE_REASONS = [
        ("hod", "Needs approval from my head of department"),
        ("time", "Needs more time"),
        ("other", "Other"),
    ]

    request = models.ForeignKey(ProctorshipRequest, on_delete=models.CASCADE, related_name="offers")
    # PROTECT: a request keeps its history of who was asked — a proctor on one can't be deleted, only deactivated
    # (Xavier, 16 Nov).
    proctor = models.ForeignKey(Proctor, on_delete=models.PROTECT, related_name="offers")
    priority = models.PositiveSmallIntegerField(help_text="1 is asked first")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=QUEUED)
    token = models.CharField(max_length=64, unique=True, default=new_token, editable=False)
    # The requester reached this proctor directly and they already accepted (Vishesh, 29 Oct): on approval they are
    # confirmed straight away, with no availability request. One per request; the reason is the request's
    # direct_reason.
    already_accepted = models.BooleanField(default=False)

    sent_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True, help_text="Passed to the next proctor after this")
    responded_at = models.DateTimeField(null=True, blank=True)
    decline_reason = models.TextField(blank=True, help_text="What the proctor wrote when declining")
    tentative_reason = models.CharField(max_length=10, choices=TENTATIVE_REASONS, blank=True)
    tentative_note = models.TextField(blank=True, help_text="What the proctor wrote with a tentative answer")
    confirm_by = models.DateField(null=True, blank=True, help_text="When a tentative proctor expects to confirm")
    # The approvers were told the confirm-by date passed with the proctor still tentative (Xavier, 5 Nov) — once.
    confirm_by_alerted_at = models.DateTimeField(null=True, blank=True)
    answered_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                                    help_text="The admin who recorded the answer on the proctor's behalf")
    decided_at = models.DateTimeField(null=True, blank=True, help_text="When an admin approved or did not")
    decided_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    admin_note = models.CharField(max_length=300, blank=True)

    sent_to = models.CharField(max_length=300, blank=True, help_text="Where the offer email went")
    email_error = models.TextField(blank=True)
    # The request cancelled: whoever was emailed it, and not since told they aren't needed, hears so.
    cancel_sent_at = models.DateTimeField(null=True, blank=True, help_text="When they were emailed it is cancelled")
    cancel_error = models.TextField(blank=True, help_text="Why the cancellation email didn't go out")

    class Meta:
        ordering = ["request", "priority"]
        constraints = [
            models.UniqueConstraint(fields=["request", "proctor"], name="proctorship_offer_once_per_proctor"),
        ]
        indexes = [models.Index(fields=["status", "expires_at"])]

    def __str__(self):
        return f"{self.request.reference} · {self.priority}. {self.proctor} · {self.status}"


class FollowUp(models.Model):
    """After a confirmed visit: the case summary asked of the clinical specialist, or the proctor's feedback.

    Each is emailed at the planned procedure time on the last case day with a personal link (the token) to the
    programme's form, no login needed. What comes back shows on the request.
    """

    CASE_SUMMARY = "case_summary"
    FEEDBACK = "feedback"
    KIND_CHOICES = [(CASE_SUMMARY, "Case summary"), (FEEDBACK, "Proctor feedback")]

    request = models.ForeignKey(ProctorshipRequest, on_delete=models.CASCADE, related_name="follow_ups")
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    name = models.CharField(max_length=200, blank=True, help_text="Who is asked")
    email = models.EmailField(blank=True)
    proctor = models.ForeignKey(Proctor, on_delete=models.SET_NULL, null=True, blank=True, related_name="follow_ups")
    token = models.CharField(max_length=64, unique=True, default=new_token, editable=False)

    sent_at = models.DateTimeField(null=True, blank=True, help_text="When it was last emailed")
    sent_to = models.CharField(max_length=300, blank=True)
    email_error = models.TextField(blank=True)
    answers = models.JSONField(default=dict, blank=True, help_text="Each question of the form, by its name")
    answered_at = models.DateTimeField(null=True, blank=True)
    # One reminder, never more, when the form isn't back after a few days (Xavier, 5 Nov).
    reminded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["request", "kind"]
        constraints = [models.UniqueConstraint(fields=["request", "kind"], name="proctorship_follow_up_once")]

    def __str__(self):
        return f"{self.request.reference} · {self.get_kind_display()} · {self.name}"


def _request_file_path(instance, filename):
    """private/proctorship/<request>/<random>.<ext> — core/urls.py never serves media/private/, and the
    name can't be guessed; the files leave only through views_requests.request_file, to signed-in admins."""
    ext = os.path.splitext(filename)[1].lower()[:12]
    return f"private/proctorship/{instance.request_id}/{uuid.uuid4().hex}{ext}"


class RequestUpdate(models.Model):
    """Something added to a request after it was sent — a note, files, or both — by its requester or the team
    (updates.py). The proctor holding the request is emailed, and the approver copied. The visit itself — its
    procedure, its proctor — isn't changed this way: that goes through the approver."""

    request = models.ForeignKey(ProctorshipRequest, on_delete=models.CASCADE, related_name="updates")
    note = models.TextField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    emailed_to = models.CharField(max_length=300, blank=True, help_text="The proctor told about it, if any")
    email_error = models.TextField(blank=True)

    class Meta:
        ordering = ["created_at", "pk"]

    def __str__(self):
        return f"{self.request.reference} · update {self.created_at:%Y-%m-%d %H:%M}"


class RequestFile(models.Model):
    """A file sent with a request: the CT (DICOM) for the proctor, the 3mensio report, or any other document
    for the case. Patient data."""

    CT = "ct"
    THREE_MENSIO = "3mensio"
    OTHER = "other"
    KIND_CHOICES = [(CT, "CT (DICOM)"), (THREE_MENSIO, "3mensio report"), (OTHER, "Other documents")]
    ANSWER = {CT: "ct_available", THREE_MENSIO: "three_mensio"}  # the form's question each answers (not OTHER)

    request = models.ForeignKey(ProctorshipRequest, on_delete=models.CASCADE, related_name="files")
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    file = models.FileField(upload_to=_request_file_path, max_length=300)
    name = models.CharField(max_length=255, help_text="As it was uploaded")
    size = models.PositiveBigIntegerField(default=0)
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    uploaded_at = models.DateTimeField(auto_now_add=True)
    update = models.ForeignKey(RequestUpdate, on_delete=models.SET_NULL, null=True, blank=True, related_name="files",
                               help_text="Added after the request was sent, with this update")

    class Meta:
        ordering = ["kind", "uploaded_at", "pk"]

    def __str__(self):
        return f"{self.request.reference} · {self.get_kind_display()} · {self.name}"

    @classmethod
    def store(cls, req, kind, upload, user=None, update=None):
        return cls.objects.create(request=req, kind=kind, file=upload, name=os.path.basename(upload.name)[:255],
                                  size=upload.size, uploaded_by=user if getattr(user, "pk", None) else None,
                                  update=update)

    def delete(self, *args, **kwargs):
        storage, path = self.file.storage, self.file.name
        result = super().delete(*args, **kwargs)
        if path:
            storage.delete(path)
        return result


class RequestDraft(models.Model):
    """A request form saved before it was finished. Its owner carries on with it later, or deletes it.

    `data` is the form as it stood — every field as posted, nothing checked — so
    a half-filled form saves as it is. Sending it as a request deletes the draft.
    """

    data = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name="proctorship_drafts")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"Draft {self.pk}: {self.title}"

    @property
    def title(self):
        hospital, city = self.data.get("hospital", "").strip(), self.data.get("city", "").strip()
        return ", ".join(p for p in (hospital, city) if p) or "Untitled draft"

    @property
    def first_date(self):
        try:
            return date.fromisoformat(self.data.get("first_date", ""))
        except ValueError:
            return None

    @property
    def last_date(self):
        try:
            return date.fromisoformat(self.data.get("last_date", ""))
        except ValueError:
            return None

    @property
    def case_count(self):
        return len({key.split("-")[1] for key in self.data if key.startswith("case-") and key.endswith("-valveType")
                     and self.data[key]})

    @property
    def proctor_count(self):
        return len([p for p in self.data.get("proctors", "").split(",") if p.strip().isdigit()])


# ── The masters ──────────────────────────────────────────────────────────────
class ListItem(models.Model):
    """One entry of a list the admin keeps: the request form's lists, and a proctor's expertise.

    A case answer (valve, pathology, procedure, access, complexity) can say which
    proctor skill it needs — that is what ranks the proctors — and what else the
    form should ask when it is chosen. Series, skills and roles carry a code: the
    key stored on each proctor, which stays put when the name is changed.
    """

    COUNTRY, SERIES, VALVE, PATHOLOGY = "country", "series", "valve", "pathology"
    PROCEDURE, PRIOR_VALVE, ACCESS, COMPLEXITY = "procedure", "prior_valve", "access", "complexity"
    SKILL, ROLE = "skill", "role"
    KINDS = [
        (COUNTRY, "Countries"), (SERIES, "Myval series"), (VALVE, "Valve types"), (PATHOLOGY, "Pathologies"),
        (PROCEDURE, "Procedures"), (PRIOR_VALVE, "Prior valves"), (ACCESS, "Access routes"),
        (COMPLEXITY, "Complexity tags"), (SKILL, "Expertise"), (ROLE, "Programme roles"),
    ]
    CASE_KINDS = (VALVE, PATHOLOGY, PROCEDURE, ACCESS, COMPLEXITY)  # can need a proctor skill
    CODED_KINDS = (SERIES, SKILL, ROLE)                              # stored on proctors by code

    BEHAVIOURS = [
        ("", "Nothing more"),
        ("details", "Asks to describe it"),
        ("native", "Native — no prior valve"),
        ("viv", "Asks for the failing prosthesis"),
        ("standard", "Standard — no reason needed"),
        ("sizing", "Asks for the annulus size"),
    ]
    KIND_BEHAVIOURS = {PATHOLOGY: ("details",), PROCEDURE: ("native", "viv"),
                       COMPLEXITY: ("standard", "details", "sizing")}

    SOURCES = [("seed", "Programme form"), ("admin", "Added on Masters"), ("request", "Typed on a request")]

    kind = models.CharField(max_length=20, choices=KINDS)
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=60, blank=True, help_text="Series, expertise and roles: the key kept on proctors")
    parent = models.CharField(max_length=100, blank=True, help_text="A pathology: the valve type it belongs to")
    skill = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                              limit_choices_to={"kind": SKILL}, help_text="The expertise a proctor needs for it")
    behaviour = models.CharField(max_length=20, choices=BEHAVIOURS, blank=True)
    aliases = models.CharField(max_length=300, blank=True,
                               help_text="Other names for it, comma-separated — how a sheet or a request may write it")
    active = models.BooleanField(default=True, help_text="Hidden entries aren't offered; what used them keeps them")
    order = models.PositiveIntegerField(default=0)
    source = models.CharField(max_length=10, choices=SOURCES, default="admin")
    # Typed on a request (Vishesh's review): used on that request straight away, offered on the form only once an
    # admin approves it (Masters → Waiting for approval). Inactive until then.
    needs_approval = models.BooleanField(default=False)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["kind", "parent", "order", "name"]
        constraints = [
            models.UniqueConstraint(fields=["kind", "parent", "name"], name="proctorship_list_item_once"),
            models.UniqueConstraint(fields=["kind", "code"], condition=~models.Q(code=""),
                                    name="proctorship_list_item_code_once"),
        ]

    def __str__(self):
        return f"{self.get_kind_display()}: {self.name}{f' ({self.parent})' if self.parent else ''}"

    @property
    def alias_list(self):
        return [a.strip() for a in self.aliases.split(",") if a.strip()]


class ProctorCountry(models.Model):
    """A country proctors can be based in. Its code decides its public holidays (the holidays library)."""

    code = models.CharField(max_length=2, unique=True, help_text="ISO 3166 code, e.g. DE")
    name = models.CharField(max_length=80)
    aliases = models.CharField(max_length=300, blank=True,
                               help_text="Other spellings a sheet or a request may use, comma-separated")
    timezone = models.CharField(max_length=60, help_text="Where a proctor there reads their reply-by time")
    active = models.BooleanField(default=True, help_text="Hidden countries aren't offered for new proctors")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "proctor countries"

    def __str__(self):
        return f"{self.name} ({self.code})"

    @property
    def alias_list(self):
        return [a.strip() for a in self.aliases.split(",") if a.strip()]


class MerilContact(models.Model):
    """Someone in the Meril team a request names: a point of contact, a clinical specialist, or both."""

    name = models.CharField(max_length=200)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=50, blank=True)
    is_poc = models.BooleanField("Point of contact", default=False)
    is_cs = models.BooleanField("Clinical specialist", default=False)
    # Told when a proctor is confirmed for a visit in a country they look after ("please book hotel and flights").
    is_country_manager = models.BooleanField("Country manager", default=False)
    covers = models.CharField(max_length=200, blank=True, help_text="Countries or regions they look after")
    active = models.BooleanField(default=True)
    source = models.CharField(max_length=10, choices=ListItem.SOURCES, default="admin")
    needs_approval = models.BooleanField(default=False)  # typed on a request; offered once approved
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Meril contact"

    def __str__(self):
        return self.name


class Hospital(models.Model):
    """A site requests come from — picking it on the form fills in its city and country."""

    name = models.CharField(max_length=200)
    city = models.CharField(max_length=100, blank=True)
    country = models.CharField(max_length=80, blank=True, help_text="As the request form names it")
    active = models.BooleanField(default=True)
    source = models.CharField(max_length=10, choices=ListItem.SOURCES, default="admin")
    needs_approval = models.BooleanField(default=False)  # typed on a request; offered once approved
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "city"]
        constraints = [models.UniqueConstraint(fields=["name", "city"], name="proctorship_hospital_once")]

    def __str__(self):
        return f"{self.name}, {self.city}" if self.city else self.name


class RequestSettings(models.Model):
    """How requests behave — one row, kept on the Masters tab."""

    reply_hours = models.PositiveSmallIntegerField(default=24, help_text="How long a proctor has to answer")
    test_mode = models.BooleanField(default=True, help_text="Send every email meant for a proctor to the test inboxes")
    test_recipients = models.CharField(max_length=500, blank=True,
                                       help_text="Test inboxes, comma-separated; empty uses PROCTORSHIP_TEST_RECIPIENTS in .env")
    notify = models.CharField(max_length=500, blank=True,
                              help_text="The approvers (Vishesh): they approve every request and hear every answer; "
                                        "empty uses PROCTORSHIP_APPROVERS in .env")
    proctor_from = models.CharField(max_length=254, blank=True,
                                    help_text="Who emails to proctors come from, as Name <address>; "
                                              "empty uses PROCTORSHIP_FROM_EMAIL in .env")
    # Meril's travel desk books the confirmed proctor's flights and hotel: they get their own email, logistics only —
    # never the case details — and an update when the visit changes or is cancelled (Xavier, 19 Nov).
    travel_desk = models.CharField(max_length=500, blank=True,
                                   help_text="Who books the proctor's flights and hotel, comma-separated; "
                                             "empty sends no travel email")
    # After the visit (followups.due_at): the case feedback and the proctor feedback go out the day after the last
    # case day, at 09:00 at the hospital — Vishesh's review of 28 Oct 2026 (a visit on 20 and 23 Nov → 24 Nov).
    follow_up_days_after = models.PositiveSmallIntegerField(
        default=1, help_text="Days after the last case day that the feedback forms go out")
    follow_up_send_time = models.TimeField(default=time(9), help_text="The time they go out, at the hospital")
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    class Meta:
        verbose_name = "request settings"
        verbose_name_plural = "request settings"

    def __str__(self):
        return "Request settings"

    @classmethod
    def get(cls):
        return cls.objects.order_by("pk").first() or cls.objects.create()

    @staticmethod
    def addresses(text):
        return [a.strip() for a in (text or "").replace(";", ",").split(",") if a.strip()]
