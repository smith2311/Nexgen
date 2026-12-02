"""Email and in-app notification for every EPCG stage transition.

Built on the same footing as visa_management.email_utils — HTML template plus
plain-text fallback, recipients resolved from Django groups with a settings
override for shared mailboxes, and SITE_URL as the single source for links.

Nothing here raises. A mail server that is down must not roll back an approval
that has already been recorded: the transition is the fact, the email is the
courtesy. Failures are logged and the audit trail still shows the transition.
"""
import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.html import strip_tags

from main.notifications import notify_email

logger = logging.getLogger(__name__)


def _site_url():
    return getattr(settings, "SITE_URL", "").rstrip("/")


def _from_email():
    return getattr(settings, "EPCG_FROM_EMAIL", settings.DEFAULT_FROM_EMAIL)


def request_url(req):
    return f"{_site_url()}{reverse('epcg:detail', args=[req.pk])}"


def gst_admin_recipients():
    """The `gst-admin` distribution list the brief names.

    No such group or setting existed, so it is defined here the way the Visa
    module defines its department list: the EPCG-GST group is the primary
    source so adding a member from User Master is enough, and
    EPCG_GST_ADMIN_EMAILS is honoured on top for the shared mailbox and for
    people without a platform account.
    """
    from django.contrib.auth import get_user_model
    from ..roles import ROLE_GROUPS, ROLE_GST

    emails = {
        e.strip().lower()
        for e in get_user_model().objects
        .filter(groups__name=ROLE_GROUPS[ROLE_GST], is_active=True)
        .values_list("email", flat=True)
        if e and e.strip()
    }
    emails.update(
        e.strip().lower()
        for e in getattr(settings, "EPCG_GST_ADMIN_EMAILS", [])
        if e and e.strip()
    )
    return sorted(emails)


def epcg_admin_recipients():
    """The EPCG Administrators, copied on every mail the module sends.

    Like gst_admin_recipients: the EPCG-Admin group is the source, so adding
    someone in User Master is enough, and EPCG_ADMIN_EMAILS adds a shared
    mailbox on top. Superusers hold every role without being in the group and
    are deliberately not copied — they did not ask for the mail.
    """
    from django.contrib.auth import get_user_model
    from ..roles import ROLE_ADMIN, ROLE_GROUPS

    emails = {
        e.strip().lower()
        for e in get_user_model().objects
        .filter(groups__name=ROLE_GROUPS[ROLE_ADMIN], is_active=True)
        .values_list("email", flat=True)
        if e and e.strip()
    }
    emails.update(
        e.strip().lower()
        for e in getattr(settings, "EPCG_ADMIN_EMAILS", [])
        if e and e.strip()
    )
    return sorted(emails)


def _copy_list(to, cc):
    """The CC line: what the transition asked for plus the EPCG Admins, with
    nobody listed twice or copied on a mail already addressed to them."""
    seen = {e.strip().lower() for e in to}
    out = []
    for email in list(cc or []) + epcg_admin_recipients():
        key = (email or "").strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(email.strip())
    return out


def _creator_email(req):
    """Best available address for whoever raised the request.

    AuditSoftDeleteModel stores the username, not the address, so this resolves
    it — and falls back to nothing rather than guessing an address format.
    """
    from django.contrib.auth import get_user_model

    if not req.created_by:
        return []
    email = (get_user_model().objects
             .filter(username=req.created_by)
             .values_list("email", flat=True)
             .first())
    return [email] if email else []


def _send(subject, template, context, to, cc=None):
    """Render and send. Logs and swallows every failure — see module docstring."""
    to = [e for e in (to or []) if e]
    if not to:
        logger.warning("EPCG mail %r had no recipients; skipped", subject)
        return False

    context = dict(context or {})
    context.setdefault("site_url", _site_url())
    try:
        cc_list = _copy_list(to, cc)
        # Same people, same link, in the NexGen bell (main/notifications.py).
        notify_email(app="epcg_license", subject=subject, to=to, cc=cc_list,
                     url=context.get("url", ""))
        html = render_to_string(f"epcg_license/email/{template}.html", context)
        msg = EmailMultiAlternatives(
            subject=subject,
            body=strip_tags(html),
            from_email=_from_email(),
            to=to,
            cc=cc_list,
        )
        msg.attach_alternative(html, "text/html")
        msg.send(fail_silently=False)
        return True
    except Exception:
        logger.exception("EPCG mail %r to %s failed", subject, to)
        return False


# ═════════════════════════════════════════════════════════════════════════════
# ONE FUNCTION PER TRANSITION
# ═════════════════════════════════════════════════════════════════════════════

def notify_hod_assigned(req, resubmission=False):
    """To the HOD named on Part A. Production is copied so they know it left."""
    what = "Corrected Part A" if resubmission else "Approval required"
    return _send(
        f"[EPCG {req.request_no}] {what} — HOD approval",
        "hod_assigned",
        {"req": req, "resubmission": resubmission, "url": request_url(req)},
        to=[req.hod_assignee_email],
        cc=_creator_email(req),
    )


def notify_purchase_assigned(req):
    """Sent once the HOD approves. Production is copied so they can see the
    approval landed."""
    return _send(
        f"[EPCG {req.request_no}] Action required — complete Part B",
        "purchase_assigned",
        {"req": req, "url": request_url(req)},
        to=[req.purchase_assignee_email],
        cc=_creator_email(req),
    )


def notify_part_a_rectification(req, by_label, remark):
    """Back to the Production member who filled Part A. The HOD is copied: a
    corrected Part A comes back to them for approval."""
    return _send(
        f"[EPCG {req.request_no}] Part A rectification requested by {by_label}",
        "part_a_rectification",
        {"req": req, "by_label": by_label, "remark": remark,
         "url": request_url(req)},
        to=_creator_email(req),
        cc=[req.hod_assignee_email],
    )


def notify_parallel_approvers(req):
    """Both named reviewers, with the gst-admin list copied as the brief asks."""
    return _send(
        f"[EPCG {req.request_no}] Approval required",
        "parallel_approvers",
        {"req": req, "url": request_url(req)},
        to=[req.import_assignee_email, req.gst_assignee_email],
        cc=gst_admin_recipients(),
    )


def notify_rectification(req, role, remark):
    """Back to Purchase. Production is copied so the delay is visible to them."""
    from ..roles import ROLE_LABELS

    return _send(
        f"[EPCG {req.request_no}] Rectification requested "
        f"(round {req.rectification_round})",
        "rectification",
        {"req": req, "role_label": ROLE_LABELS.get(role, role),
         "remark": remark, "url": request_url(req)},
        to=[req.purchase_assignee_email],
        cc=_creator_email(req),
    )


def notify_rejected_final(req, remark):
    # An HOD rejection before the request ever reached Purchase concerns only
    # Production and the HOD; Purchase and GST never saw it.
    if req.hod_approved_at:
        to = _creator_email(req) + [req.purchase_assignee_email]
        cc = gst_admin_recipients()
    else:
        to = _creator_email(req)
        cc = [req.hod_assignee_email]
    return _send(
        f"[EPCG {req.request_no}] Rejected",
        "rejected_final",
        {"req": req, "remark": remark, "url": request_url(req)},
        to=to,
        cc=cc,
    )


def notify_part_i_ready(req):
    return _send(
        f"[EPCG {req.request_no}] Approved — Part I ready to file",
        "part_i_ready",
        {"req": req, "url": request_url(req)},
        to=[req.gst_assignee_email],
        cc=gst_admin_recipients(),
    )


def licence_mail_defaults(members, part_i):
    """The subject and message the Send Mail popup opens with — a default
    the GST user may edit before sending."""
    numbers = ", ".join(m.request_no for m in members)
    group = part_i.merge_group
    label = group.group_no if group is not None else numbers
    subject = f"[EPCG {label}] EPCG Licence {part_i.epcg_license_no}"
    dated = (f" dated {part_i.epcg_license_date:%d %b %Y}"
             if part_i.epcg_license_date else "")
    message = (
        "Dear Sir/Madam,\n\n"
        f"Please find attached EPCG Licence No. {part_i.epcg_license_no}{dated}"
        f" issued against {label}.\n\n"
        "Regards,\nGST Team"
    )
    return {"subject": subject, "message": message}


def send_licence_document(members, part_i, to, cc, subject, message, user=None):
    """The licence document, attached, to the addresses the GST user typed.

    Unlike the transition mails the caller needs to know whether it went —
    the user is waiting on the popup — so this returns False on failure
    rather than only logging it.
    """
    context = {
        "part_i": part_i,
        "requests": members,
        "message": message,
        "sender": (getattr(user, "get_full_name", lambda: "")()
                   or getattr(user, "email", "")),
        "url": request_url(members[0]),
        "site_url": _site_url(),
    }
    try:
        html = render_to_string("epcg_license/email/licence_document.html",
                                context)
        msg = EmailMultiAlternatives(
            subject=subject,
            body=strip_tags(html),
            from_email=_from_email(),
            to=to,
            cc=_copy_list(to, cc),
            reply_to=[user.email] if getattr(user, "email", "") else None,
        )
        msg.attach_alternative(html, "text/html")
        with part_i.license_file.open("rb") as fh:
            msg.attach(part_i.license_file_name or "licence", fh.read())
        msg.send(fail_silently=False)
        return True
    except Exception:
        logger.exception("EPCG licence mail %r to %s failed", subject, to)
        return False


def notify_completed(req):
    register = getattr(req, "license_register", None)
    return _send(
        f"[EPCG {req.request_no}] Licence registered",
        "completed",
        {"req": req, "register": register, "url": request_url(req)},
        to=_creator_email(req) + [req.purchase_assignee_email],
        cc=gst_admin_recipients(),
    )
