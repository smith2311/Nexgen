"""
main/notifications.py — the one navbar bell, for every NexGen app.
=============================================================================
Any app that needs to tell a person something calls::

    from main.notifications import notify

    notify(app="pr_tracker", title="PR-1042 needs your approval",
           message="Raised by Asha for Rs 4,20,000", url=reverse(...),
           users=[approver])                      # and/or groups=["PR Approver"]

Recipients are resolved here, not by the caller: ``users`` (User objects, ids
or a queryset) plus everyone active in ``groups``, de-duplicated. Inactive
accounts never receive anything.

``notify`` never raises. A notification is a side effect of the real action —
an approval, a submission, a reminder — and must not be able to roll that
action back. It runs in its own savepoint, so a failure here leaves the
caller's transaction intact, and is logged instead.

Reading side: the bell (templates/base.html) calls the three JSON endpoints in
``main.views`` — list, unread count, mark read. It only shows entries from apps
the person can still open, using each app's own access check (see
``visible_apps``), so someone moved out of an app's group stops seeing its
entries without anything being deleted.
"""
import logging
from functools import reduce
from operator import or_
from types import SimpleNamespace

from django.db import transaction
from django.db.models import Q

logger = logging.getLogger(__name__)


# ── which app is which ───────────────────────────────────────────────────────
#
# app label → (name shown on the bell entry, Font Awesome icon, sidebar_nav key).
# Names and icons are the landing tiles' own (main/views.py landing_page), so
# an entry reads exactly like the tile it belongs to. The third value is the
# key in core.context_processors.nav_access that says whether this person may
# open the app; ``None`` means everyone signed in may (the platform-wide
# feedback inbox).
APPS = {
    "product_scanning": ("SA Product Scanning", "fa-qrcode", "product_scanning"),
    "meritrack": ("MeriTrack", "fa-heartbeat", "meritrack"),
    "threepl_consignment": ("3PL Consignment", "fa-truck-loading", "threepl"),
    "proctorship": ("Proctorship", "fa-user-md", "proctorship"),
    "warehouse_inspection": ("Warehouse Inspection", "fa-warehouse", "warehouse_inspection"),
    "material_rework": ("Material Rework", "fa-recycle", "material_rework"),
    "ai_sales_agent_dashboard": ("AI Sales Hub", "fa-robot", "ai_sales"),
    "logistics_performance": ("Logistics Performance", "fa-shipping-fast", "logistics"),
    "vat_reconciliation": ("VAT Reconciliation", "fa-receipt", "vat"),
    "billing_dashboard": ("Export Billing Dashboard", "fa-file-invoice-dollar", "billing"),
    "payment_tracker": ("Payment Tracker", "fa-money-check-dollar", "payment_tracker"),
    "export_e2c": ("Export E2E", "fa-earth-asia", "e2c"),
    "pr_tracker": ("PR Tracker", "fa-file-invoice", "pr_tracker"),
    "visa_management": ("Visa Management", "fa-passport", "visa"),
    "subsidiary_logistic": ("Logistics Cost", "fa-truck-ramp-box", "subsidiary"),
    "grocery_stock": ("Grocery Stock Management", "fa-basket-shopping", "grocery"),
    "global_service_procurement": ("Global Service Procurement", "fa-handshake", "gsp"),
    "epcg_license": ("EPCG License", "fa-file-signature", "epcg"),
    "vendorlink": ("VendorLink", "fa-cubes", "vendorlink"),
    "merilv": ("Meril-V", "fa-boxes-packing", "merilv"),
    "reconciliation": ("3 Way Reconciliation", "fa-scale-balanced", "reconciliation"),
    "real_estate": ("Real Estate", "fa-building", "real_estate"),
    "rs2t": ("Realtime Speech-to-Text Translator", "fa-microphone-alt", "translator"),
    "feedback": ("Feedback", "fa-comment-dots", None),
}


def app_meta(app):
    """``(label, icon)`` for a bell entry; unknown apps fall back gracefully."""
    label, icon, _ = APPS.get(app, (app.replace("_", " ").title(), "fa-bell", None))
    return label, icon


def visible_apps(user):
    """The app labels whose bell entries ``user`` may see right now.

    The same exact-match access flags the sidebar uses
    (core.context_processors.nav_access), so the bell can never show an entry
    from an app whose link the person does not have. Leaving an app's group
    hides its entries; nothing is deleted, and re-joining brings them back.
    """
    from core.context_processors import nav_access

    nav = nav_access(SimpleNamespace(user=user)).get("sidebar_nav", {})
    return [app for app, (_, _, key) in APPS.items() if key is None or nav.get(key)]


# ── writing ──────────────────────────────────────────────────────────────────

def _resolve_recipients(users, groups, emails):
    # Imported here, not at the top: many apps' mail modules import this one,
    # and some of those load before the app registry is ready.
    from django.contrib.auth import get_user_model

    User = get_user_model()
    ids = set()
    for user in users or ():
        if user is None:
            continue
        ids.add(user if isinstance(user, int) else user.pk)
    queryset = User.objects.filter(is_active=True)
    if groups:
        ids.update(queryset.filter(groups__name__in=list(groups)).values_list("pk", flat=True))
    addresses = {(e or "").strip().lower() for e in (emails or ()) if e and "@" in e}
    if addresses:
        # Most apps only know their recipients by address (department masters,
        # assignees typed as e-mails). A NexGen account with that address gets
        # the entry; an outside address (a vendor's, a proctor's) simply matches
        # nobody, which is right — they have no bell to show it in.
        match = reduce(or_, (Q(email__iexact=a) for a in addresses))
        ids.update(queryset.filter(match).values_list("pk", flat=True))
    if not ids:
        return []
    return list(queryset.filter(pk__in=ids).values_list("pk", flat=True))


def notify(*, app, title, message="", url="", users=(), groups=(), emails=(), dedupe_key=""):
    """Add one bell entry per recipient. Returns how many were created.

    Recipients: ``users`` (User objects or ids), everyone active in ``groups``,
    and any active account whose address is in ``emails`` — de-duplicated.

    ``dedupe_key`` — for reminders that run on a schedule: when set, a person
    who already has an entry with the same ``app`` + ``dedupe_key`` is skipped,
    so a daily "3 shipments overdue" job notifies once, not every morning.
    """
    from .models import Notification

    try:
        with transaction.atomic():
            recipient_ids = _resolve_recipients(users, groups, emails)
            if dedupe_key and recipient_ids:
                already = set(Notification.objects.filter(
                    recipient_id__in=recipient_ids, app=app, dedupe_key=dedupe_key,
                ).values_list("recipient_id", flat=True))
                recipient_ids = [pk for pk in recipient_ids if pk not in already]
            Notification.objects.bulk_create([
                Notification(recipient_id=pk, app=app, title=title[:255],
                             message=message or "", url=(url or "")[:500],
                             dedupe_key=dedupe_key[:120])
                for pk in recipient_ids
            ])
            return len(recipient_ids)
    except Exception:
        logger.exception("notify(app=%r, title=%r) failed; the action itself is unaffected",
                         app, title)
        return 0


def site_path(url):
    """``https://nexgen.e-meril.in/pr/12/`` → ``/pr/12/``. The bell links within
    the site it is on; e-mails carry absolute links for the mail client."""
    from urllib.parse import urlsplit

    if not url:
        return ""
    parts = urlsplit(str(url))
    if not parts.path.startswith("/"):
        return ""
    return (parts.path + (f"?{parts.query}" if parts.query else "")
            + (f"#{parts.fragment}" if parts.fragment else ""))


def notify_email(*, app, subject, to=(), cc=(), bcc=(), url="", message="", dedupe_key=""):
    """Put an e-mail an app is sending into the bell of every recipient who has
    a NexGen account.

    This is how most apps reach the bell: each already decides, by its own
    roles, groups and assignments, who must hear about an event — and already
    applies its own test-mode redirects to that list — so the bell follows the
    same list instead of keeping a second copy of every app's rules. Called just
    before the mail is sent, it never raises (see ``notify``).
    """
    return notify(app=app, title=subject, message=message, url=site_path(url),
                  emails=[*to, *cc, *bcc], dedupe_key=dedupe_key)


# ── apps that kept a notification table of their own ───────────────────────
#
# Product Scanning and MeriTrack wrote bell entries into their own tables
# before this module existed, and both still expose them through their own
# APIs. Rather than edit every call site, each new row in those tables is
# mirrored here as it is saved, so their existing code reaches the shared bell
# unchanged. ``mirror_url`` is also what migration 0006 uses to backfill the
# rows that were already there.

def _reverse(name, *args):
    from django.urls import NoReverseMatch, reverse
    try:
        return reverse(name, args=args)
    except NoReverseMatch:
        return ""


def mirror_url(app, row):
    """Where a Product Scanning / MeriTrack notification row should link to."""
    session_key = getattr(getattr(row, "session", None), "session_key", None)
    if app == "product_scanning":
        if session_key:
            return _reverse("product_scanning:session_detail", session_key)
        return "/product_scanning/"
    category = getattr(row, "category", "") or ""
    if category.startswith("expiry"):
        return _reverse("meritrack:expiry_alerts")
    if category == "order_update":
        return _reverse("meritrack:orders")
    if category == "transfer_closed":
        return (_reverse("meritrack:transfer_detail", session_key) if session_key
                else _reverse("meritrack:transfer_dashboard"))
    if session_key:
        return _reverse("meritrack:session_detail", session_key)
    return "/meritrack/"


def _mirror(app):
    def receiver(sender, instance, created, raw=False, **kwargs):
        if not created or raw:
            return
        notify(app=app, title=instance.title, message=instance.message,
               url=mirror_url(app, instance), users=[instance.recipient_id])
    return receiver


_MIRRORS = {}


def connect_app_mirrors():
    """Called once from ``MainConfig.ready``."""
    from django.db.models.signals import post_save

    from meritrack.models import Notification as MeriTrackNotification
    from product_scanning.models import Notification as ScanningNotification

    for app, model in (("product_scanning", ScanningNotification),
                       ("meritrack", MeriTrackNotification)):
        # Kept in a module-level dict: signals hold receivers weakly.
        _MIRRORS[app] = _mirror(app)
        post_save.connect(_MIRRORS[app], sender=model,
                          dispatch_uid=f"main.notifications.mirror.{app}")
