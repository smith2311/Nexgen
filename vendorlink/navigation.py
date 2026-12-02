"""Where "Back" goes on every VendorLink screen.

The same problem Meril-V solved in ``merilv/navigation.py``, solved the same
way — see that module's docstring for the reasoning in full. In short:

* A hardcoded "back to the launcher" link skips levels. VendorLink is up to
  four deep (launcher → Bid Analytics → report → request report), so one fixed
  target is wrong almost everywhere.
* A ``history.back()`` or referrer-based button is non-deterministic: the same
  page sends you somewhere different depending on how you arrived, and nowhere
  at all on a fresh tab or after a form POST redirect.

So this maps each screen to its PARENT, and Back always walks one step up the
page hierarchy:

    /vendorlink/bids/report/request/7/  ->  /vendorlink/bids/  ->  /vendorlink/

WHY A CONTEXT PROCESSOR RATHER THAN A CONTEXT KEY
-------------------------------------------------
Meril-V renders Back from its own ``_base.html`` shell. VendorLink has no such
shell: ``templates/vendorlink/base.html`` exists but nothing extends it — all
53 screens extend the platform ``templates/base.html`` directly. And the
context those screens are built with comes from at least seven different
modules (views, commercial, admin_console, bidviews, performance, reports,
assessment), several with their own ``_ctx`` helper.

Adding the key in every one of those would mean editing every view and then
remembering to do it again for the next screen. :func:`back_link` is registered
as a template context processor instead, so it runs for every request, resolves
itself from ``request.resolver_match``, and costs nothing on a non-VendorLink
page (it returns an empty dict before doing any work).

ADDING A SCREEN
---------------
Add one line to :data:`PARENTS`. A screen that is missing from the map falls
back to the module launcher, which is never *wrong* — just less precise than a
real parent — so a new screen is never left with a dead or missing button.
"""

from __future__ import annotations

from urllib.parse import urlencode

from django.urls import NoReverseMatch, reverse

#: url_name -> (parent url_name, label shown on the button, context key holding
#: the object whose pk the parent route needs — None when the parent takes no
#: arguments, which is the usual case).
#:
#: Only screens that RENDER A PAGE appear here. The module's other ~60 routes
#: are POST actions, exports and JSON endpoints that never show a Back button.
PARENTS: dict[str, tuple[str, str, str | None]] = {
    # ── Admin Console ──────────────────────────────────────────────────
    "admin_console": ("index", "VendorLink", None),
    "admin_users": ("admin_console", "Admin Console", None),
    "admin_user_create": ("admin_users", "Users", None),
    "admin_user_detail": ("admin_users", "Users", None),
    "admin_insights": ("admin_console", "Admin Console", None),
    "admin_insights_user": ("admin_insights", "Insights", None),
    "admin_masters": ("admin_console", "Admin Console", None),
    "admin_capabilities": ("admin_masters", "Master Data", None),
    "capability_edit": ("admin_capabilities", "Capabilities", None),
    "historical_data": ("admin_console", "Admin Console", None),

    # ── Vendor Master ──────────────────────────────────────────────────
    "vm_home": ("index", "VendorLink", None),
    "vendor_list": ("vm_home", "Vendor Master", None),
    "vendor_country_kpis": ("vendor_list", "Vendor Directory", None),
    "vendor_create": ("vendor_list", "Vendor Directory", None),
    "vendor_detail": ("vendor_list", "Vendor Directory", None),
    # Editing a vendor belongs under that vendor, not under the whole list.
    "vendor_edit": ("vendor_detail", "Vendor", "vendor"),
    "capability_matrix": ("vm_home", "Vendor Master", None),
    "registration_list": ("vm_home", "Vendor Master", None),

    # ── Commercial Database ────────────────────────────────────────────
    "commercial_list": ("index", "VendorLink", None),
    "commercial_create": ("commercial_list", "Rate Cards", None),
    "commercial_detail": ("commercial_list", "Rate Cards", None),
    "commercial_edit": ("commercial_detail", "Rate Card", "card"),

    # ── Bid Analytics and its reports ──────────────────────────────────
    "bid_analytics": ("index", "VendorLink", None),
    "bid_detail": ("bid_analytics", "Bid Analytics", None),
    "bid_heatmap": ("bid_analytics", "Bid Analytics", None),
    "evaluation_detail": ("bid_analytics", "Bid Analytics", None),
    "report_monthly": ("bid_analytics", "Bid Analytics", None),
    "report_bulk": ("bid_analytics", "Bid Analytics", None),
    "report_request": ("bid_analytics", "Bid Analytics", None),
    "analytics_dashboard": ("index", "VendorLink", None),

    # ── Enquiries / requests ───────────────────────────────────────────
    "request_list": ("index", "VendorLink", None),
    "request_create": ("request_list", "My Requests", None),
    "request_detail": ("request_list", "My Requests", None),
    "request_evaluate": ("request_detail", "Request", "vendor_request"),

    # ── Performance ────────────────────────────────────────────────────
    "kpi_dashboard": ("index", "VendorLink", None),
    "kpi_record_create": ("kpi_dashboard", "KPI Dashboard", None),
    "kpi_record_edit": ("kpi_dashboard", "KPI Dashboard", None),
    "scorecard_list": ("index", "VendorLink", None),
    "scorecard_create": ("scorecard_list", "Scorecards", None),
    "scorecard_vendor_history": ("scorecard_list", "Scorecards", None),

    # ── 3PL Capability Assessment ──────────────────────────────────────
    "assessment_list": ("index", "VendorLink", None),
    "assessment_invite": ("assessment_list", "Assessments", None),
    "assessment_review": ("assessment_list", "Assessments", None),
    "assessment_promote": ("assessment_list", "Assessments", None),

    # ── AI discovery ───────────────────────────────────────────────────
    "discover": ("index", "VendorLink", None),
    "discovery_run": ("discover", "Find Vendors", None),
    "staged_vendors": ("index", "VendorLink", None),

    # ── Tier 3 / Tier 4 consoles ───────────────────────────────────────
    "t3_dashboard": ("index", "VendorLink", None),
    "t3_vendor_master": ("t3_dashboard", "Dashboard", None),
    "t3_commercial": ("t3_dashboard", "Dashboard", None),
    "t3_scorecard": ("t3_dashboard", "Dashboard", None),
    "t3_kpi": ("t3_dashboard", "Dashboard", None),
    "t4_admin": ("index", "VendorLink", None),
    "t4_request_list": ("index", "VendorLink", None),
    "t4_request_detail": ("t4_request_list", "Requests", None),
    # The assessment list, not the admin console: this screen reviews one
    # assessment, and its own in-page link already said "Back to list" (that
    # duplicate control is gone — one Back per screen, the module-wide bar).
    "t4_assessment_review": ("assessment_list", "Assessments", None),
}

#: Screens that must NOT show a Back button.
#:
#: The public registration flow and the external assessment form are reached by
#: a tokened link from an email, by people with no account and no module behind
#: them. "Back to VendorLink" there would offer a door they cannot open — the
#: login wall — and on ``register_success`` it would invite a double submission.
#: The vendor portal is a vendor's own home; it has no parent inside the module.
#: Screens an external vendor can open whose PARENTS entry they cannot. The
#: vendor-facing list is rbac.VENDOR_ALLOWED_URL_NAMES; anything outside it
#: answers a vendor 403, so Back has to go somewhere else for them.
VENDOR_PARENTS: dict[str, tuple[str, str, str | None]] = {
    "bid_detail": ("request_list", "My Requests", None),
}

NO_BACK: frozenset[str] = frozenset({
    "index",  # The module homepage does not need a Back button.
    "vendor_register",
    "register_success",
    "assessment_fill",
    "vendor_change_password",
})

#: Query parameters to carry from a screen up to its parent.
#:
#: Only for parents whose state would otherwise be lost. The per-user insights
#: page is reached from a window-scoped list ("last 30 days"); going back to a
#: bare /admin/insights/ would silently reset that window, so the hand-rolled
#: link this replaced carried ?days= and so does this.
QUERY_CARRY: dict[str, tuple[str, ...]] = {
    "admin_insights_user": ("days",),
}

#: Screens reached from more than one place, keyed by a ``?from=`` value the
#: linking page adds. Compare is opened from Bid Analytics and from a request's
#: commercial report; from the report, Back must return to that report, not
#: drop the reader on Bid Analytics. Whitelisted names only, never a URL taken
#: from the query string, so ``?from=`` cannot become an open redirect.
FROM_PARENTS: dict[str, dict[str, tuple[str, str, str | None]]] = {
    "bid_heatmap": {"report": ("report_request", "Report", "pk")},
}


def back_link(request):
    """Context processor: ``vl_back`` for any VendorLink page.

    Returns ``{}`` for everything else, so the one template hook that renders
    it stays dark on every other module's screens.
    """
    match = getattr(request, "resolver_match", None)
    if match is None or match.app_name != "vendorlink":
        return {}

    name = match.url_name or ""
    if name in NO_BACK:
        return {}

    parent, label, pk_key = PARENTS.get(
        name,
        # Unmapped screen: one step to the launcher. Less precise than a real
        # parent, never dead — a new page gets a working button for free.
        ("index", "VendorLink", None),
    )
    alt = FROM_PARENTS.get(name, {}).get(request.GET.get("from", ""))
    if alt:
        parent, label, pk_key = alt
    # A few screens are shared with external vendors, whose parent is a page
    # they are allowed to open. A vendor's own bid page pointed at Bid
    # Analytics, which the vendor fence answers 403 to: the button led straight
    # to Access Denied. Back must never aim somewhere its reader cannot go.
    if name in VENDOR_PARENTS:
        # Imported here, not at module level: this runs as a context processor
        # on every request, and rbac pulls in models.
        from .rbac import VENDOR_ALLOWED_URL_NAMES, is_vendor_user

        user = getattr(request, "user", None)
        if parent not in VENDOR_ALLOWED_URL_NAMES and user is not None and is_vendor_user(user):
            parent, label, pk_key = VENDOR_PARENTS[name]

    args = []
    if pk_key:
        # The parent needs a pk this view was called with. resolver_match
        # carries the current view's own kwargs, which is where that pk lives
        # for every case in the map above (vendor_edit's ?pk is the vendor's,
        # commercial_edit's is the card's). Falling through to no-args is
        # deliberate: a wrong-arity reverse() would 500 the page over a
        # navigation button.
        pk = match.kwargs.get("pk")
        if pk is not None:
            args = [pk]

    try:
        url = reverse(f"vendorlink:{parent}", args=args)
    except NoReverseMatch:
        try:
            url = reverse(f"vendorlink:{parent}")
        except NoReverseMatch:
            return {}

    carried = urlencode([
        (key, value)
        for key in QUERY_CARRY.get(name, ())
        for value in request.GET.getlist(key)
        if value
    ])
    if carried:
        url = f"{url}?{carried}"

    return {"vl_back": {"url": url, "label": label}}
