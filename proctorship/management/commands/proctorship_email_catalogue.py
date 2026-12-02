"""Every email the proctorship flow sends, as it reads today — one document to review the wording with (Vishesh's
review, 28 Oct: Manas sends Xavier every template; Xavier rewrites them, Vishesh approves, Manas updates).

    python manage.py proctorship_email_catalogue --out /tmp/catalogue

It plays the whole flow — and the variants whose wording differs (urgent, no answer in time, a skipped proctor…) —
on sample people inside a transaction that is rolled back, with the in-memory mail backend: nothing is saved and
nothing is sent. What the app fills in reads as [square brackets]. Each email is written down in the order it goes,
with when it goes and to whom: proctorship_emails.pdf, .txt, and .json (for the Word version to edit).
"""

import io
import json
import os
import re
from datetime import date, time, timedelta
from email.utils import parseaddr

from django.contrib.auth.models import Group, User
from django.core import mail
from django.core.management.base import BaseCommand
from django.db import transaction
from django.template.loader import render_to_string
from django.test.utils import override_settings
from django.utils import timezone

from proctorship import emails, followups, offers, reminders, updates
from proctorship.models import FollowUp, MerilContact, Offer, Proctor, ProctorshipRequest, RequestSettings

Request = ProctorshipRequest
DAY = date.today() + timedelta(days=40)

# What each email is, by its template (proctorship/email/<name>.txt and .html).
NAMES = {
    "link": "Calendar link — to a proctor",
    "to_approve": "Request to approve — to the approvers",
    "submitted": "Request received — to the requester",
    "approved": "Request approved — to the requester",
    "offer": "Proctoring request — to each proctor asked",
    "tentative": "A proctor is tentative — to the approvers",
    "answered": "A proctor can't come — to the approvers",
    "confirmed": "Confirmation — to the proctor, everyone involved in copy",
    "stand_down": "Thank you, no longer needed — to a proctor",
    "case_update": "New case information — to the proctor",
    "case_update_team": "Case information added — to the approvers / requester",
    "follow_up_case_summary": "Feedback form — to the clinical specialist",
    "follow_up_feedback": "Feedback form — to the proctor",
    "follow_up_received": "Feedback received — to the approvers",
    "cancelled": "Visit cancelled — to a proctor",
    "cs_reminder": "Please add the clinical specialist — to the requester",
    "rejected": "Request not approved — to the requester",
    "admin_no_proctor": "No proctor found — to the approvers",
    "still_looking": "Still looking for a proctor — to the requester",
    "proctor_dropped": "Proctor cancelled — to that proctor",
    "dropped": "Proctor cancelled — to everyone else involved",
    "follow_up_feedback_reminder": "Feedback reminder — to the proctor",
    "follow_up_case_summary_reminder": "Feedback reminder — to the clinical specialist",
    "calendar_check": "Calendar check — to each proctor",
    "tentative_overdue": "Tentative proctor: confirm-by date passed — to the approvers",
    "cs_replaced": "Clinical specialist replaced — to the former clinical specialist",
    "travel_desk": "Flights and hotel — to the travel desk (booking, change, cancellation)",
}


class Command(BaseCommand):
    help = "Write every proctorship email, as it reads now, to one PDF (and .txt, .json) for reviewing the wording."

    def add_arguments(self, parser):
        parser.add_argument("--out", default=".", help="The folder to write proctorship_emails.pdf, .txt and .json into")

    def handle(self, *args, out, **options):
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            mail.outbox = []
            entries, self.fill = [], {}
            sent_with = {}  # id(message) → template
            send = emails.send

            def recording(subject, template, context, **kwargs):
                before = len(mail.outbox)
                result = send(subject, template, context, **kwargs)
                for message in mail.outbox[before:]:
                    sent_with[id(message)] = template
                return result
            emails.send = recording
            try:
                with transaction.atomic():
                    self._play(entries)
                    transaction.set_rollback(True)  # nothing of the sample is kept
            finally:
                emails.send = send
            for e in entries:
                e["template"] = sent_with.get(id(e["message"]), "link")
        os.makedirs(out, exist_ok=True)
        rows = [self._row(n, e) for n, e in enumerate(entries, start=1)]
        with open(os.path.join(out, "proctorship_emails.json"), "w", encoding="utf-8") as f:
            json.dump({"written": f"{timezone.localtime():%d %b %Y, %H:%M}", "emails": rows}, f, ensure_ascii=False,
                      indent=1)
        with open(os.path.join(out, "proctorship_emails.txt"), "w", encoding="utf-8") as f:
            f.write(self._text(rows))
        with open(os.path.join(out, "proctorship_emails.pdf"), "wb") as f:
            f.write(self._pdf(rows))
        self.stdout.write(self.style.SUCCESS(f"{len(rows)} emails written to {out}"))

    # ── The flow, on sample people ───────────────────────────────────────────────
    def _play(self, entries):
        RequestSettings.get()
        RequestSettings.objects.update(test_mode=False, notify="[Approver] <approver@example.com>", proctor_from="",
                                       travel_desk="travel.desk@example.com")
        requester = User.objects.create_user("catalogue_requester", "requester@example.com", first_name="[Requester]")
        requester.groups.add(Group.objects.get_or_create(name="Proctorship requesters")[0])
        MerilContact.objects.create(name="[Proctor's Meril contact]", email="contact@example.com", is_poc=True)
        MerilContact.objects.create(name="[Country manager]", email="cm@example.com", is_country_manager=True,
                                    covers="France, Germany")
        a, b, c, d = (Proctor.objects.create(name=f"Dr [Proctor-{x}]", email=f"proctor.{x.lower()}@example.com",
                                             country=country, meril_contacts="[Proctor's Meril contact]")
                      for x, country in (("A", "DE"), ("B", "FR"), ("C", "FR"), ("D", "FR")))
        seen = []

        def note(when, who, variant=""):
            for message in mail.outbox[len(seen):]:
                entries.append({"when": when, "who": who, "variant": variant, "message": message})
            seen.extend(mail.outbox[len(seen):])

        def drop():  # emails already shown above: not again
            del mail.outbox[len(seen):]

        emails.send_links([a])
        note("When a proctor is sent their personal calendar link", "The proctor")
        emails.send_links([a], regenerated=True)
        note("When a proctor is sent a new link (the old one stops working)", "The proctor", "New link")

        req = self._request(requester)
        offers.submit(req, [a.pk, b.pk, c.pk])
        note("When a request is sent", "The approvers; and the requester (their receipt)")
        urgent = self._request(requester, urgent=True)
        offers.submit(urgent, [])
        note("When an urgent request is sent (first case under 7 days away), with no proctor chosen",
             "The approvers; and the requester", "Urgent, no proctor chosen")

        offers.approve(req.pk, None, in_play=2)
        for o in req.offers.all():
            self.fill[offers.local_deadline(o)] = "[answer-by date and time]"
        note("When the request is approved — here with two proctors asked at the same time",
             "The requester; then each proctor asked, with their Meril points of contact in copy")
        offers.respond(Offer.objects.get(request=req, proctor=a).token, "tentative", tentative_reason="hod",
                       reason="[the proctor's note]", confirm_by=DAY - timedelta(days=14))
        self.fill[f"{DAY - timedelta(days=14):%A %-d %B}"] = "[confirm-by date]"
        note("When a proctor answers Tentative", "The approvers only")
        reminders.tell_still_tentative(Offer.objects.get(request=req, proctor=a))
        note("The morning after a tentative proctor's own confirm-by date, if they are still tentative",
             "The approvers only")
        offers.respond(Offer.objects.get(request=req, proctor=b).token, "not_available", reason="[the proctor's reason]")
        note("When a proctor answers Not available — the next proctor is asked",
             "The approvers only; then the next proctor (their Meril points of contact in copy)")
        req.refresh_from_db()
        updates.add(req, requester, "[The requester's note — e.g. the patient's annulus perimeter is 92 mm]", [])
        note("When the requester adds information before a proctor confirms",
             "The proctors being asked; the approvers", "Before confirmation")
        offers.respond(Offer.objects.get(request=req, proctor=c).token, "available")
        note("When a proctor answers Available and the visit is confirmed",
             "One email: the proctor, with everyone involved in copy — requester, sales rep, clinical specialist, "
             "country managers, the proctor's Meril contacts, approvers; a separate one to the travel desk, logistics "
             "only, with the proctor's Meril contacts, the requester and both countries' managers in copy; and a "
             "thank-you to any other proctor still asked or tentative")
        req.refresh_from_db()
        updates.add(req, requester, "[The requester's note]", [])
        note("When information is added after confirmation", "The confirmed proctor; the approvers")
        req.start_time = time(8)
        req.save(update_fields=["start_time"])
        updates.record_changes(req, None, [updates.Change("Start time on day 1", "08:30", "08:00")])
        offers.tell_travel_change(req, ["Start time on day 1: 08:00"])
        note("When an admin edits the request", "The confirmed proctor (dates, times, hospital, cases, documents "
             "only); the requester; the travel desk, when the dates, start time or hospital changed", "A change")
        former = (req.cs_name, req.cs_email)
        req.cs_name, req.cs_email = "[new clinical specialist]", "newcs@example.com"
        req.save(update_fields=["cs_name", "cs_email"])
        offers.tell_new_cs(req)
        offers.tell_former_cs(req, *former)
        note("When the clinical specialist is replaced on a confirmed visit",
             "The new clinical specialist (the confirmation); the former one")

        followups.start(req.pk)
        note("The day after the last case day: the feedback forms",
             "The clinical specialist (case feedback); the proctor (proctor feedback)")
        for fu in req.follow_ups.order_by("kind"):
            followups.remind(fu)
        note("3 days after a feedback form, if it isn't back — once",
             "The clinical specialist, the requester in copy; the proctor")
        fu = req.follow_ups.get(kind=FollowUp.FEEDBACK)
        followups.submit(fu, {"version": 2, "deployment": "Yes", "core": "Yes", "cs_support": "Yes",
                              "went_well": "[their answer]"})
        note("When a feedback form is sent back", "The approvers only, with its PDF")
        offers.cancel(req.pk, None, note="[the reason given when cancelling]")
        note("When a confirmed visit is cancelled", "The confirmed proctor, the requester and the proctor's Meril "
             "contacts in copy; the travel desk", "To the confirmed proctor")

        skipped = self._request(requester)
        offers.submit(skipped, [a.pk, d.pk, b.pk])
        drop()
        offers.approve(skipped.pk, None)
        drop()
        offers.skip(skipped.pk, None, Offer.objects.get(request=skipped, proctor=a).pk)
        note("When the approver skips a proctor who was being asked", "That proctor; then the next proctor",
             "Skipped — nobody confirmed yet")
        offers.respond(Offer.objects.get(request=skipped, proctor=d).token, "tentative", tentative_reason="hod")
        drop()
        offers.ask_more(skipped.pk, None)
        drop()
        offers.cancel(skipped.pk, None, note="[the reason given when cancelling]")
        note("When a visit is cancelled while proctors are still asked or tentative",
             "Each proctor still holding the days — not those who said no or didn't answer",
             "Tentative; still being asked")

        accepted = self._request(requester)
        accepted.direct_reason = "[why the requester contacted the proctor directly]"
        accepted.save(update_fields=["direct_reason"])
        offers.submit(accepted, [d.pk, a.pk], accepted=d.pk)
        del mail.outbox[len(seen) + 1:]  # the approvers' email only: the requester's receipt reads as above
        note("When a request is sent with a proctor who has already accepted (the requester reached them directly)",
             "The approvers", "A proctor already accepted")
        offers.approve(accepted.pk, None)
        drop()  # the confirmation, as above — nobody is asked
        offers.drop(accepted.pk, None, Offer.objects.get(request=accepted, proctor=d).pk,
                    "[why they can't attend — kept on the request]")
        note("When the confirmed proctor can no longer attend and the approver cancels them",
             "The proctor, the requester and their Meril contacts in copy; then everyone who had the confirmation; "
             "the travel desk", "They told us")
        ours = self._request(requester)
        ours.direct_reason = "[why the requester contacted the proctor directly]"
        ours.save(update_fields=["direct_reason"])
        offers.submit(ours, [d.pk], accepted=d.pk)
        drop()
        offers.approve(ours.pk, None)
        drop()
        offers.drop(ours.pk, None, Offer.objects.get(request=ours, proctor=d).pk,
                    "[why we replaced them — kept on the request]", ours=True)
        note("When the approver cancels the confirmed proctor by our own decision",
             "The proctor, the requester and their Meril contacts in copy; then everyone who had the confirmation; "
             "the travel desk", "Our decision")

        emails.send_links([b])
        drop()
        Proctor.objects.filter(pk=b.pk).update(availability_updated_at=timezone.now())
        b.refresh_from_db()
        reminders.check_calendar(b)
        self.fill[f"{timezone.localdate():%-d %B %Y}"] = "[last updated date]"
        note("Every 3 months — the first Monday of January, April, July and October", "Each proctor")

        nobody = self._request(requester, cs=False)
        reminders.remind_cs(nobody)
        note("3 days before the first case (1 day for a late request), while no clinical specialist is named",
             "The requester")

        rejected = self._request(requester)
        offers.submit(rejected, [a.pk])
        drop()
        offers.reject(rejected.pk, None, "[the approver's comment]")
        note("When a request is rejected", "The requester")

        running_out = self._request(requester)
        offers.submit(running_out, [a.pk])
        drop()
        offers.approve(running_out.pk, None)
        drop()
        offer = Offer.objects.get(request=running_out)
        offers.advance(running_out.pk, now=offer.expires_at)  # this sample only — no other request moves
        note("When a proctor doesn't answer in time, and nobody is left to ask",
             "The approvers (every answer); the requester (still looking — no proctor names)", "No answer in time")

        waiting = self._request(requester)
        offers.submit(waiting, [a.pk])
        drop()
        offers.approve(waiting.pk, None)
        drop()
        offers.respond(Offer.objects.get(request=waiting).token, "tentative", tentative_reason="time")
        drop()
        waiting.refresh_from_db()
        offers.advance(waiting.pk, now=waiting.approved_at + offers.NO_PROCTOR_AFTER)
        note("3 days after approval with no proctor confirmed yet, while proctors are still asked or tentative "
             "(Xavier, 16 Nov) — once", "The approvers (every answer so far); the requester (still looking), "
             "unless already told", "3 days after approval")

    def _request(self, requester, *, cs=True, urgent=False):
        first = timezone.localdate() + timedelta(days=3) if urgent else DAY
        req = Request.objects.create(
            completed_by="[Requester]", country="France", city="[City]", hospital="[Hospital]",
            physician="Dr [Requesting physician]", physicians=["Dr [Requesting physician]"], poc="[Sales rep]",
            poc_email="sales@example.com", pocs=[{"name": "[Sales rep]", "email": "sales@example.com"}],
            first_date=first, last_date=first + timedelta(days=1), start_time=time(8, 30), n_cases=2, series="Octapro Plus", language="French",
            cs_name="[Clinical specialist]" if cs else "", cs_email="cs@example.com" if cs else "", urgent=urgent,
            cases=[{"date": first.isoformat(), "valveType": "Aortic", "access": "Transfemoral"}], created_by=requester,
            details={"ct_available": "Yes"})
        self.fill[req.dates_label] = "[case dates]"
        for day in offers.case_dates(req):
            self.fill[day] = "[case date]"
        return req

    # ── Writing it down ──────────────────────────────────────────────────────────
    def _filled(self, text):
        """The sample's values as what the app fills in: [case dates], [link], [PR-number]…"""
        for value, label in sorted(self.fill.items(), key=lambda pair: -len(pair[0])):
            if value:
                text = text.replace(value, label)
        text = re.sub(r"https?://\S+", "[link]", text)
        return re.sub(r"PR-\d{4}", "[PR-number]", text)

    def _row(self, n, e):
        m = e["message"]
        addresses = " · ".join(f"{label}: {', '.join(found)}" for label, found in
                               (("To", m.to), ("Cc", m.cc), ("Bcc", m.bcc)) if found)
        return {"n": n, "template": e["template"], "name": NAMES.get(e["template"], e["template"]),
                "variant": e["variant"], "when": e["when"], "who": e["who"],
                "sender": parseaddr(m.from_email)[0] or m.from_email, "addresses": addresses,
                "subject": self._filled(m.subject),
                "body": self._filled(m.body.strip()) + "".join(f"\n\n[Attached: {a[0]}]" for a in m.attachments
                                                                if isinstance(a, tuple))}

    @staticmethod
    def _text(rows):
        lines = ["Proctorship — every email, in the order it goes",
                 "What the app fills in reads as [square brackets]; dates in the examples are samples.", ""]
        for r in rows:
            lines += ["=" * 78, f"{r['n']}. {r['name']}" + (f" ({r['variant']})" if r["variant"] else ""),
                      f"When: {r['when']}", f"Goes to: {r['who']}", f"From: {r['sender']} · {r['addresses']}",
                      f"Subject: {r['subject']}", "", r["body"], ""]
        return "\n".join(lines)

    @staticmethod
    def _pdf(rows):
        from xhtml2pdf import pisa

        html = render_to_string("proctorship/email_catalogue.html", {"entries": rows, "written": timezone.localtime()})
        out = io.BytesIO()
        result = pisa.CreatePDF(html, dest=out, encoding="utf-8")
        if result.err:
            raise RuntimeError("The PDF could not be made.")
        return out.getvalue()
