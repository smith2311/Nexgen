"""Emailing proctors their personal calendar link.

Sent from the dashboard only — one proctor, or every selected proctor at once
over a single SMTP connection (a long list in the background). A first link carries
the tutorial video, attached and linked. Every attempt is logged in LinkEmail.
"""

import logging
from email.utils import formataddr, parseaddr

from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.mail import EmailMultiAlternatives, get_connection
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.urls import reverse

from main.notifications import notify_email

from .models import LinkEmail, Proctor

logger = logging.getLogger(__name__)


def env_test_recipients():
    """The test inboxes in .env (PROCTORSHIP_TEST_RECIPIENTS)."""
    from .models import RequestSettings

    return RequestSettings.addresses(settings.PROCTORSHIP_TEST_RECIPIENTS)


def test_recipients():
    """While testing, the inboxes every proctorship email goes to instead; [] when it is off — or has none, when
    nothing is sent at all (test_blocked).

    Masters → Request settings switches test mode on and off. Its inboxes are used
    when given, otherwise the ones in .env. The subject and the mail say who a test
    email was meant for.
    """
    from .models import RequestSettings

    settings_ = RequestSettings.get()
    if not settings_.test_mode:
        return []
    return RequestSettings.addresses(settings_.test_recipients) or env_test_recipients()


NO_TEST_INBOX = "Test mode is on but has no test inboxes — add them in Masters → Request settings."


def test_blocked():
    """Test mode is on with no test inbox to send to. Then nothing is sent at all — never to the real person,
    which is what an empty list of inboxes would otherwise mean (a fresh database starts in test mode)."""
    from .models import RequestSettings

    return RequestSettings.get().test_mode and not test_recipients()


def sender_domain():
    """The domain the mail service sends for: DEFAULT_FROM_EMAIL's. A sender anywhere else would be refused."""
    return parseaddr(settings.DEFAULT_FROM_EMAIL)[1].rpartition("@")[2].lower()


def as_sender(text):
    """ "Name <address>" (or a bare address) tidied up, or "" if it isn't an address on sender_domain()."""
    name, address = parseaddr(text or "")
    if "@" not in address or address.rpartition("@")[2].lower() != sender_domain():
        return ""
    return formataddr((name, address)) if name else address


def env_proctor_sender():
    """Who emails to proctors come from, as set in .env (PROCTORSHIP_FROM_EMAIL)."""
    return settings.PROCTORSHIP_FROM_EMAIL


def proctor_sender():
    """Who an email to a proctor comes from: Masters → Request settings, else .env, else DEFAULT_FROM_EMAIL.

    Only emails written to a proctor use it; the Meril team and the clinical specialist
    still hear from DEFAULT_FROM_EMAIL. A sender off the mail service's domain would make every proctor
    email fail, so it falls back to the default instead (the Masters form refuses one in the first place).
    """
    from .models import RequestSettings

    for text in (RequestSettings.get().proctor_from, env_proctor_sender()):
        if not text:
            continue
        sender = as_sender(text)
        if sender:
            return sender
        logger.warning("proctorship: %r can't send for %s — proctor emails use the default sender", text,
                       sender_domain())
    return settings.DEFAULT_FROM_EMAIL


def approvers():
    """Who approves requests and hears every answer (Vishesh): Masters → Request settings, else .env."""
    from .models import RequestSettings

    return (RequestSettings.addresses(RequestSettings.get().notify)
            or RequestSettings.addresses(settings.PROCTORSHIP_APPROVERS))


def travel_desk():
    """Meril's travel desk, who book a confirmed proctor's flights and hotel: Masters → Request settings. Empty, no
    travel email goes out (Xavier, 19 Nov)."""
    from .models import RequestSettings

    return RequestSettings.addresses(RequestSettings.get().travel_desk)


def proctor_reply_to():
    """Where a proctor's reply goes: to the sender (Vishesh) — or, if emails to proctors fall back to the default
    sender, to the first approver, so "please reply to this email" still reaches him (Vishesh, 31 Oct)."""
    return approvers()[:1] if proctor_sender() == settings.DEFAULT_FROM_EMAIL else []


def approver_contact():
    """Who a requester emails about an urgent request: the approver, named as the proctors' sender (Vishesh).
    Email only — no phone or WhatsApp, so everything stays written down (Vishesh's review, 28 Oct)."""
    from email.utils import parseaddr

    name, address = parseaddr(proctor_sender())
    return {"name": name or "the proctorship team", "first": (name or "").split(" ")[0] or "the approver",
            "email": address}


def test_recipient_text():
    """The test inboxes as one line ("a@x, b@y"), or "" when not testing — for the pages and the mails."""
    return ", ".join(test_recipients())


# The wording of every email follows Xavier's rewrite, agreed 5 Nov (media/Proctorship Request Form/Proctorship
# emails - wording edited 5 Nov.docx). Emails to proctors are signed by Vishesh, with his title; the ones to Meril
# people by the programme.
SUBJECT = "Your personal availability calendar – Myval Proctorship Programme"
SUBJECT_NEW_LINK = "Your new availability calendar link – Myval Proctorship Programme"
SIGNATURE = ("Vishesh Rohatgi, MD", "Senior Therapy Development Manager – West EU, UKI and Canada",
             "Myval Proctorship Programme · Meril Life Sciences")
PROGRAMME = "Myval Proctorship Programme"


def link_base(request=None):
    """Scheme and host the links are built on.

    The public site address (settings.SITE_URL) — the links go to proctors
    outside Meril, so never an internal host name an admin happens to be
    using. A local DEBUG server uses its own host instead, so a link copied
    there opens there.
    """
    if settings.DEBUG and request is not None:
        return request.build_absolute_uri("/").rstrip("/")
    return settings.SITE_URL.rstrip("/")


def link_for(proctor, request=None, base=None):
    return (base or link_base(request)).rstrip("/") + reverse("proctorship:public_calendar", args=[proctor.token])


# The tutorial Xavier filmed (19 Nov): how to mark your availability. Attached to a proctor's first link email,
# linked from it, and shown on their calendar page. A static file, so it ships with the app.
VIDEO = "proctorship/video/proctor-calendar-how-to.mp4"
VIDEO_FILENAME = "Proctor Calendar - How to mark your availability.mp4"


def video_url(base=None):
    """The tutorial's address, or "" if this install doesn't have it."""
    return (base or link_base()).rstrip("/") + static(VIDEO) if finders.find(VIDEO) else ""


def video_bytes():
    path = finders.find(VIDEO)
    if not path:
        return None
    with open(path, "rb") as f:
        return f.read()


def addresses(proctor):
    """Where the mail actually goes — the test inboxes while testing; nowhere for a proctor with no email yet."""
    return test_recipients() or ([proctor.email] if proctor.email else [])


NO_EMAIL = "No email on file yet — add it under Edit details"


def meant_for_label(person):
    """ "Dr X <x@y>", or "Dr X (no email yet)" — who a test email was meant for."""
    return f"{person.name} <{person.email}>" if person.email else f"{person.name} (no email yet)"


def build(proctor, link, regenerated=False, *, video=None, video_link=""):
    """The email for one proctor. A first link carries the tutorial: `video` attached (its bytes), `video_link` to
    watch it online — a new link doesn't, they have it already."""
    from .offers import dear  # offers imports this module

    context = {"proctor": proctor, "link": link, "regenerated": regenerated, "dear": dear(proctor.name),
               "signature": SIGNATURE, "test_recipient": test_recipient_text(),
               "video_link": "" if regenerated else video_link, "video_attached": bool(video) and not regenerated}
    subject = SUBJECT_NEW_LINK if regenerated else SUBJECT
    if context["test_recipient"]:
        subject = f"[TEST → {meant_for_label(proctor)}] {subject}"
    message = EmailMultiAlternatives(
        subject=subject,
        body=render_to_string("proctorship/email/link.txt", context),
        from_email=proctor_sender(),
        to=addresses(proctor),
        cc=[proctor.email_cc] if proctor.email_cc and proctor.email and not test_recipients() else [],
    )
    message.attach_alternative(render_to_string("proctorship/email/link.html", context), "text/html")
    if context["video_attached"]:
        message.attach(VIDEO_FILENAME, video, "video/mp4")
    return message


def send_links(proctors, *, sent_by=None, request=None, base=None, regenerated=False):
    """Email each proctor their link. Returns (sent, failed) — failed is [(proctor, error)].

    `base`, or else `request`, is what the links are built on (link_base): a send in the background has no request."""
    sent, failed = [], []
    base = (base or link_base(request)).rstrip("/")
    if test_blocked():  # nothing goes out, and each proctor's history says why
        logger.warning("proctorship: test mode has no test inboxes — %d link email(s) not sent", len(proctors))
        for proctor in proctors:
            _log(proctor, sent_by, regenerated, error=NO_TEST_INBOX)
            failed.append((proctor, NO_TEST_INBOX))
        return sent, failed
    connection = get_connection(fail_silently=False)
    try:
        connection.open()
    except Exception as exc:  # SMTP down or misconfigured: log one failure per proctor
        logger.exception("proctorship: could not connect to the mail server")
        for proctor in proctors:
            _log(proctor, sent_by, regenerated, error=str(exc))
            failed.append((proctor, str(exc)))
        return sent, failed
    video = None if regenerated else video_bytes()
    video_link = "" if regenerated else video_url(base)
    try:
        for proctor in proctors:
            if not addresses(proctor):
                _log(proctor, sent_by, regenerated, error=NO_EMAIL)
                failed.append((proctor, NO_EMAIL))
                continue
            message = build(proctor, link_for(proctor, base=base), regenerated, video=video, video_link=video_link)
            message.connection = connection
            try:
                message.send()
            except Exception as exc:
                logger.exception("proctorship: link email to %s failed", proctor.email)
                _log(proctor, sent_by, regenerated, error=str(exc))
                failed.append((proctor, str(exc)))
            else:
                _log(proctor, sent_by, regenerated)
                sent.append(proctor)
    finally:
        connection.close()
    return sent, failed


def _log(proctor, sent_by, regenerated, error=""):
    LinkEmail.objects.create(
        proctor=proctor, intended_to=proctor.email, sent_to=", ".join(addresses(proctor)),
        regenerated=regenerated, sent_by=sent_by if getattr(sent_by, "pk", None) else None,
        ok=not error, error=error[:2000],
    )


# ── Request emails: offers, confirmations, and what the approver and the team hear ───
def send(subject, template, context, *, to, cc=(), bcc=(), meant_for=None, attachments=()):
    """Render proctorship/email/<template>.txt and .html and send it. Returns (sent_to, error).

    `meant_for` is the proctor (or the clinical specialist) a mail is written to; it decides the sender.
    While testing, EVERY mail — to proctors, requesters, the team, the approver — goes to the test inboxes
    instead, copies nobody, and says at the top who it would have gone to (spec v2, 4.2).
    `bcc` are blind copies — the confirmation to everyone, who don't see each other's addresses.
    `attachments` are (filename, content, mimetype) — a feedback PDF.
    Test mode with no test inboxes sends nothing, to anyone: the error says so (NO_TEST_INBOX).
    """
    if test_blocked():
        logger.warning("proctorship: test mode has no test inboxes — the %s email was not sent", template)
        return "", NO_TEST_INBOX
    to, cc, bcc = [a for a in to if a], [a for a in cc if a], [a for a in bcc if a]
    # A proctor's second address is copied on everything written to them (Proctor.email_cc).
    also = getattr(meant_for, "email_cc", "") if isinstance(meant_for, Proctor) else ""
    if also and to and also.lower() not in {a.lower() for a in to + cc}:
        cc = [also, *cc]
    inboxes = test_recipients()
    intended = ""
    if inboxes:
        if meant_for is not None:
            intended = meant_for_label(meant_for)
            if cc:
                intended += f", copied to {', '.join(cc)}"
        else:
            intended = ", ".join(to + cc) or "nobody (no address)"
        if bcc:
            intended += f", Bcc {', '.join(bcc)}"
        subject = f"[TEST → {intended}] {subject}"
        to, cc, bcc = inboxes, [], []
    context = {"signature": SIGNATURE, "programme": PROGRAMME, **context, "test_recipient": ", ".join(inboxes),
               "meant_for": meant_for, "would_have_gone_to": intended}
    to_proctor = isinstance(meant_for, Proctor)
    # The team, the requester, the CS: the same people (after the test-mode redirect above) see it in the NexGen
    # bell too — and the Meril people copied on a proctor's email (the confirmation). Proctors are outside NexGen
    # and answer through their token pages, so they are left out.
    if not to_proctor:
        notify_email(app="proctorship", subject=subject, to=to, cc=cc, bcc=bcc,
                     url=context.get("page", ""))
    elif cc or bcc:
        notify_email(app="proctorship", subject=subject, cc=cc, bcc=bcc, url=context.get("team_page", ""))
    message = EmailMultiAlternatives(
        subject=subject,
        body=render_to_string(f"proctorship/email/{template}.txt", context),
        # A proctor hears from the proctor sender; everyone else (admins, the CS) from the default.
        from_email=proctor_sender() if to_proctor else settings.DEFAULT_FROM_EMAIL,
        to=to,
        cc=cc,
        bcc=bcc,
        reply_to=proctor_reply_to() if to_proctor else None,
    )
    message.attach_alternative(render_to_string(f"proctorship/email/{template}.html", context), "text/html")
    for filename, content, mimetype in attachments:
        message.attach(filename, content, mimetype)
    sent_to = ", ".join(to + cc + bcc)
    if not to:
        return sent_to, (f"No email on file for {meant_for.name} yet — call them, and record their answer here."
                         if isinstance(meant_for, Proctor) else "No address to send to.")
    try:
        message.send()
    except Exception as exc:
        logger.exception("proctorship: %s email to %s failed", template, sent_to)
        return sent_to, str(exc) or exc.__class__.__name__
    return sent_to, ""
