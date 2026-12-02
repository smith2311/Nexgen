from django.conf import settings

from epcg_license.roles import can_open_module as can_access_epcg
from export_e2c.access import can_access_e2c
from material_rework.access import can_access_material_rework
from merilv.rbac import can_access_merilv
from payment_tracker.access import can_access as can_access_payment_tracker
from proctorship.access import can_view as can_view_proctorship
from real_estate.roles import ALL_GROUPS as REAL_ESTATE_GROUPS
from reconciliation.roles import can_access as can_access_reconciliation
from threepl_consignment.access import can_access as can_access_threepl
from vendorlink.rbac import can_access_vendorlink
from visa_management.access import can_access as can_access_visa

# Display names for Matomo's per-module reporting, keyed by URL application
# namespace (the `app_name` in each app's urls.py). Matomo was only ever told
# the page URL and title, so hits landed in one flat list with no way to see
# per-module totals; base.html now sends this as a custom dimension and as the
# first segment of the page title, which Matomo splits into a hierarchy.
#
# An app missing from this map still reports separately — the fallback
# title-cases its namespace — so a new app needs no change here.
MATOMO_MODULE_NAMES = {
    "product_scanning": "Product Scanning",
    "meritrack": "MeriTrack",
    "threepl": "3PL Consignment",
    "proctorship": "Proctorship",
    "ai_sales_agent_dashboard": "AI Sales Agent",
    "logistics": "Logistics Performance",
    "vat": "VAT Reconciliation",
    "warehouse_inspection": "Warehouse Inspection",
    "material_rework": "Material Rework",
    "billing": "Billing Dashboard",
    "payment_tracker": "Payment Tracker",
    "visa": "Visa Management",
    "pr_tracker": "PR Tracker",
    "sub": "Subsidiary Logistics",
    "vendorlink": "VendorLink",
    "gsp": "Global Service Procurement",
    "e2c": "Export E2E",
    "epcg": "EPCG License",
    "real_estate": "Real Estate",
    "rs2t": "LiveTranslate",
    # URL prefixes too, for the path fallback below — it runs whenever a URL
    # doesn't resolve (a bare app prefix that has no route of its own, a 404),
    # and these are the prefixes that don't title-case into the right name.
    "ai-sales-agent": "AI Sales Agent",
    "pr": "PR Tracker",
    "e2e": "Export E2E",
    "3pl-consignment": "3PL Consignment",
}


def _matomo_module(request):
    """Human-readable module for the current request.

    Prefers the resolved URL namespace over the path, so it stays correct if a
    URL prefix is ever changed. `resolver_match` is None on error pages and for
    templates rendered outside the request cycle, hence the guards.
    """
    match = getattr(request, "resolver_match", None)
    namespace = ""
    if match is not None:
        namespace = (getattr(match, "app_name", "") or getattr(match, "namespace", "") or "").strip()

    if namespace:
        return MATOMO_MODULE_NAMES.get(namespace, namespace.replace("_", " ").title())

    # `main` has no app_name and owns the catch-all, so everything unnamespaced
    # lands here: the portal home plus auth/oauth pages.
    first = (getattr(request, "path", "") or "").strip("/").split("/")[0]
    if not first:
        return "Home"
    return MATOMO_MODULE_NAMES.get(first, first.replace("_", " ").replace("-", " ").title())


def _matomo_enabled(request):
    """Whether this request's page should carry the tracker.

    Two gates. `settings.MATOMO_ENABLED` is the manual kill switch, and the
    request host must be one of `settings.MATOMO_HOSTS` — see the note there for
    why the host, and not DEBUG, is what separates production from everything
    else here.

    Fails closed on purpose: a host Django itself rejects, or a template rendered
    with no request at all, tracks nothing rather than reporting under a blank
    or unexpected origin.
    """
    if not settings.MATOMO_ENABLED or request is None:
        return False
    try:
        host = request.get_host()
    except Exception:  # DisallowedHost, or a request object without a host
        return False
    # get_host() keeps the port (`gpt.e-meril.in:8020`); the allowlist is names.
    return host.split(":")[0].strip().lower() in settings.MATOMO_HOSTS


def app_settings(request):
    return {
        "APP_DEBUG": settings.DEBUG,
        "MATOMO_ENABLED": _matomo_enabled(request),
        "matomo_module": _matomo_module(request),
    }


def _gsp_master_user(user):
    """
    True when this user appears in the Global Service Procurement User Master.

    That table, not a Django group, is what makes someone a Coll. No. User, so
    the sidebar has to ask it. Delegates to the module's own roles helper so
    the link and the page guard can never disagree, and the result is cached
    on the user for the rest of the request. Wrapped in try/except for the
    same reason lp_divisions is: a template must still render before the
    module's migrations have run.
    """
    try:
        from global_service_procurement.roles import user_master_row
        return user_master_row(user) is not None
    except Exception:
        return False


def nav_access(request):
    """
    Exact-match sidebar access flags, exposed to every template as `sidebar_nav`.
    The name is long on purpose: a context variable of the same name from
    any view would replace it and empty the sidebar on that page
    (main/tests_context_names.py guards against that).

    Replaces the fragile `"<name>" in user_groups|join:","` substring checks in
    base.html. Those false-positive whenever one group name is a substring of
    another — e.g. a user in "AI Sales Dashboard" matched the bare "Sales" token
    and wrongly saw the Stock Audit (Product Scanning) link. Here group
    membership is tested by exact name, and the merillife.com domain via
    endswith. Safe for anonymous users (every flag resolves to False).
    """
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {"sidebar_nav": {}}

    is_super = user.is_superuser
    groups = set(user.groups.values_list("name", flat=True))
    is_meril = (user.email or "").endswith("@merillife.com")

    def in_groups(*names):
        return any(name in groups for name in names)

    # Warehouse Inspection: section visibility + admin-vs-inspector landing
    wi_admin = is_super or (is_meril and in_groups(
        "Warehouse Inspection Admin", "Warehouse Manager", "warehouse manager"))
    wi_any = is_super or (is_meril and in_groups(
        "Warehouse Inspection Admin", "Warehouse Inspection User",
        "Warehouse Manager", "warehouse manager"))

    nav = {
        "product_scanning": is_super or in_groups(
            "Product Scanner", "Sales", "PS Salesperson", "PS Warehouse"),
        "translator": is_super or in_groups("HR"),
        "meritrack": is_super or in_groups("MT Rep", "MT Manager", "MT Logistics"),
        # 3PL Consignment — its own group; the landing tile reads the same function.
        "threepl": can_access_threepl(user),
        # Proctorship — any of its roles (admin, team, requester); the landing tile reads the same function.
        "proctorship": can_view_proctorship(user),
        "ai_sales": is_super or in_groups("AI Sales Dashboard"),
        "logistics": is_super or in_groups(
            "Logistics Performance", "LP-Admin", "LP-Members"),
        "vat": is_super or in_groups(
            "VAT Reconciliation", "VAT-Admin", "VAT-Members"),
        "billing": is_super or in_groups(
            "Billing Dashboard", "Billing-Admin", "Billing-Members"),
        # Payment Tracker — its own groups; the landing tile reads the same function.
        "payment_tracker": can_access_payment_tracker(user),
        # Visa Management — any authenticated Meril employee (department/HOD/applicant)
        "visa": is_super or can_access_visa(user),
        "pr_tracker": is_super or in_groups("PR-Manager", "PR-Admin", "PR-Member"),
        "subsidiary": is_super or in_groups("Sub-Manager", "Sub-Member"),
        "warehouse_inspection": wi_any,
        "warehouse_inspection_admin": wi_admin,
        # Delegates to the module's own role list so the sidebar cannot drift
        # from the roles the module actually defines. It used to name two of
        # the seven here, which is why assigning MR Order Management or MR PPIC
        # produced a role with no way to navigate to it. The Meril-staff grant
        # is kept alongside so nobody who can see it today loses it.
        "material_rework": can_access_material_rework(user) or (is_meril and user.is_staff),
        # Grocery Stock — two roles. Both can open *something* in the module
        # (the Admin gets all three sections, the Manager the stock operations
        # screens), so the sidebar link is role presence; which sections open
        # is grocery_stock.roles.
        "grocery": is_super or in_groups("Grocery-Admin", "Grocery-Manager"),
        # GST Reconciliation — the module checks capabilities and verticals.
        "reconciliation": can_access_reconciliation(user),
        # Real Estate — any of its three roles (RE-Admin, -Manager, -Viewer);
        # which actions each may take inside is real_estate.roles' decision.
        "real_estate": is_super or in_groups(*REAL_ESTATE_GROUPS),
        # EPCG License — the module's own rule, which the landing tile reads too.
        "epcg": can_access_epcg(user),
        # Global Service Procurement — GSP-Admin sees the whole module; a
        # Coll. No. User is identified by their e-mail appearing in the GSP
        # User Master, not by a group, so the sidebar falls back to that
        # lookup only when the group check has already failed.
        "gsp": is_super or in_groups("GSP-Admin") or _gsp_master_user(user),
        # VendorLink and Meril-V delegate to their own rbac helpers so the
        # sidebar link and the landing tile can never disagree — main.views
        # gates the tiles on these same two functions.
        "vendorlink": can_access_vendorlink(user),
        "merilv": can_access_merilv(user),
        # Export E2E — the landing tile reads the same function.
        "e2c": can_access_e2c(user),
    }
    return {"sidebar_nav": nav}


def lp_divisions(request):
    """
    Make the Division master available to EVERY template as `lp_divisions`,
    so dropdowns / filter pills can be rendered with a loop instead of hard-coded
    options. Sourced from DivisionMaster (non-deleted, distinct division names).
    Wrapped in try/except so pages still load if the table is missing
    (e.g. before migrations run).
    """
    try:
        from logistics_performance.models import DivisionMaster
        seen, divisions = set(), []
        for name in (DivisionMaster.objects
                     .filter(is_deleted=False).filter(code=101)
                     .order_by("division")
                     .values_list("division", flat=True)):
            if name and name not in seen:
                seen.add(name)
                divisions.append({
                    "code": name,
                    "label": name,
                    "badge_class": "badge-muted",
                })
    except Exception:
        divisions = []
    return {"lp_divisions": divisions}


def lp_masters(request):
    """
    Expose the logistics master lists (zones, modes, states, couriers) to every
    template as `lp_masters`, so advanced-filter dropdowns can be populated
    dynamically from the masters. Wrapped in try/except so pages still load if a
    table is missing (e.g. before migrations run).
    """
    out = {"zones": [], "modes": [], "states": [], "couriers": []}
    try:
        from logistics_performance.models import (
            ZoneMaster, ModeMaster, StateMaster, CourierMaster,
        )
        out["zones"]  = list(ZoneMaster.objects.order_by("zone").values_list("zone", flat=True))
        out["modes"]  = list(ModeMaster.objects.order_by("mode").values_list("mode", flat=True))
        out["states"] = list(StateMaster.objects.order_by("state").values_list("state", flat=True))
        out["couriers"] = [
            {"code": c["courier_code"], "name": c["courier_name"]}
            for c in CourierMaster.objects.order_by("courier_name")
                                  .values("courier_code", "courier_name")
        ]
    except Exception:
        pass
    return {"lp_masters": out}


#: URL namespaces where the floating Feedback button is suppressed.
#:
#: These are dense operational screens that already own the bottom-right
#: corner — the scanner console's status rail, VendorLink's own chrome — so a
#: fixed z-index-1200 pill sits on top of the controls rather than beside them.
#: Feedback stays one click away in the sidebar on every page.
#:
#: A named list because base.html would otherwise spell this out as a chain of
#: `namespace != "..."` comparisons, which is the shape that quietly goes stale
#: when a module is added.
#:
FEEDBACK_FAB_EXCLUDED = frozenset({"vendorlink", "merilv", "material_rework"})


def feedback_fab(request):
    """Whether the floating Feedback button should render on this page.

    Exposed as the list rather than a boolean so base.html's `not in` test
    reads as the rule it is.
    """
    return {"FEEDBACK_FAB_EXCLUDED": FEEDBACK_FAB_EXCLUDED}
