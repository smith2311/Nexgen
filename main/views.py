import logging
from datetime import date

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout, login, update_session_auth_hash
from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core import signing
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

logger = logging.getLogger(__name__)

from meritrack.rbac import get_meritrack_home_url
from product_scanning.rbac import get_product_scanning_home_url
from warehouse_inspection.views import is_warehouse_user, is_warehouse_admin
from material_rework.access import can_access_material_rework
from vendorlink.rbac import can_access_vendorlink
from merilv.rbac import can_access_merilv
from export_e2c.access import can_access_e2c
from payment_tracker.access import can_access as can_access_payment_tracker
from proctorship.access import can_access as can_access_proctorship
from proctorship.access import can_view as can_view_proctorship
from threepl_consignment.access import can_access as can_access_threepl
# Global Service Procurement decides access from its own User Master as well
# as from a group, so the tile asks the module rather than listing groups here.
from global_service_procurement.roles import can_open_module as can_access_gsp
from epcg_license.roles import can_open_module as can_access_epcg
from real_estate.roles import can_open_module as can_access_real_estate
from visa_management.access import can_access as can_access_visa

from .forms import AvatarForm, PreferencesForm, ProfileDetailsForm
from .models import UserProfile
from .signals import DASHBOARD_INTRO_SESSION_KEY, intro_due
from .utils import invalidate_user_sessions

PS_GROUPS = {"Sales", "Product Scanner", "PS Salesperson", "PS Warehouse", "PS Viewer"}
MT_GROUPS = {"MT Rep", "MT Manager", "MT Logistics"}
PR_GROUPS = {"PR-Manager", "PR-Admin", "PR-Member"}
SUB_GROUPS = {"Sub-Manager", "Sub-Member"}
# The module's two roles. Both may read at least one section, so the tile
# appears for either; which sections open is grocery_stock.roles, and write
# permission is enforced per-endpoint by GroceryRolePermission.
GROCERY_GROUPS = {"Grocery-Admin", "Grocery-Manager"}

RECON_GROUPS = {"Recon-Admin", "Recon-User"}

# A tile shows the "New" badge for its first NEW_BADGE_DAYS days in production,
# counted from the date it first reached main. Keyed by the tile's name; a tile
# that is renamed or added must be listed here to get the badge at all.
NEW_BADGE_DAYS = 30
APP_LAUNCH_DATES = {
    "Realtime Speech-to-Text Translator": date(2026, 1, 13),
    "MeriTrack": date(2026, 3, 16),
    "AI Sales Hub": date(2026, 3, 21),
    "SA Product Scanning": date(2026, 5, 10),
    "Warehouse Inspection": date(2026, 6, 6),
    "Material Rework": date(2026, 6, 6),
    "Logistics Performance": date(2026, 7, 6),
    "VAT Reconciliation": date(2026, 7, 6),
    "Export Billing Dashboard": date(2026, 7, 6),
    "PR Tracker": date(2026, 7, 30),
    "Visa Management": date(2026, 7, 30),
    "Logistics Cost": date(2026, 7, 30),
    "Grocery Stock Management": date(2026, 8, 12),
    "VendorLink": date(2026, 8, 12),
    "Meril-V": date(2026, 8, 12),
    "Export E2E": date(2026, 10, 1),
    "3 Way Reconciliation": date(2026, 10, 1),
    "Global Service Procurement": date(2026, 10, 3),
    "3PL Consignment": date(2026, 10, 9),
    "Proctorship": date(2026, 10, 14),
}


def _is_new_app(name, today):
    launched = APP_LAUNCH_DATES.get(name)
    return launched is not None and (today - launched).days < NEW_BADGE_DAYS
# No VISA_GROUPS: the Visa Management tile is gated on the employee's email
# domain (visa_management.access: the Zoho sign-in domains), not group membership,
# matching the sidebar nav in templates/base.html.
# Every Meril employee is a visa applicant by default — see
# visa_management.decorators._visa_role().


# Signing out plays the post-login whirlpool in reverse order of pages: it
# says goodbye on the sign-in page and opens onto the login card, as signing
# in opens onto the dashboard. The session is flushed and its cookie deleted
# on the way out, so the name to say goodbye to travels in a cookie of its
# own: signed, so it can't be forged into the page, and short-lived, so the
# whirlpool plays only on the sign-in page reached straight from signing out.
SIGNED_OUT_COOKIE = "nexgen_signed_out"
SIGNED_OUT_WINDOW_SECONDS = 60


def _signed_out_name(request):
    """The name the sign-in page says goodbye to, or "" when the visit isn't straight from signing out."""
    token = request.COOKIES.get(SIGNED_OUT_COOKIE)
    if not token:
        return ""
    try:
        return signing.loads(token, salt=SIGNED_OUT_COOKIE, max_age=SIGNED_OUT_WINDOW_SECONDS)
    except signing.BadSignature:  # tampered with, or expired
        return ""


class SignInView(auth_views.LoginView):
    """The sign-in page. Reached straight from signing out, it plays the whirlpool once (custom_logout)."""

    template_name = "main/login.html"

    def get(self, request, *args, **kwargs):
        self.signed_out_name = _signed_out_name(request)
        response = super().get(request, *args, **kwargs)
        if SIGNED_OUT_COOKIE in request.COOKIES:
            response.delete_cookie(SIGNED_OUT_COOKIE, samesite="Lax")  # once: a refresh doesn't replay it
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["signed_out_name"] = getattr(self, "signed_out_name", "")
        return context


@login_required
@never_cache
def custom_logout(request):
    """
    Custom logout view that clears all session data
    and forces re-authentication, then sends the user to the
    sign-in page, which says goodbye with the whirlpool.
    """
    name = request.user.first_name or request.user.username

    # Clear all session data
    request.session.flush()

    # Log out the user
    logout(request)

    # Clear Zoho social auth session data
    if "social_auth_state" in request.session:
        del request.session["social_auth_state"]

    response = redirect("login")

    # Set cache-busting headers to prevent browser caching
    response["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
    response["Pragma"] = "no-cache"
    response["Expires"] = "0"
    response["X-Frame-Options"] = "DENY"

    # Clear cookies to ensure complete logout from Zoho
    response.delete_cookie("sessionid", path="/")
    response.delete_cookie("csrftoken", path="/")

    response.set_cookie(
        SIGNED_OUT_COOKIE,
        signing.dumps(name, salt=SIGNED_OUT_COOKIE),  # URL-safe base64: any name fits in a header
        max_age=SIGNED_OUT_WINDOW_SECONDS,
        secure=settings.SESSION_COOKIE_SECURE,
        httponly=True,
        samesite="Lax",
    )

    return response


_ALLOWED_DOMAINS = {'merillife.com', 'meril.com', 'meril.in', 'merillife.in'}


def register_view(request):
    """Self-service registration — creates a Django auth user directly (no SSO required)."""
    if request.user.is_authenticated:
        return redirect('landing_page')

    error = None
    form_data = {}

    if request.method == 'POST':
        first_name   = request.POST.get('first_name', '').strip()
        last_name    = request.POST.get('last_name', '').strip()
        email        = request.POST.get('email', '').strip().lower()
        password     = request.POST.get('password', '')
        password2    = request.POST.get('password2', '')
        form_data    = {'first_name': first_name, 'last_name': last_name, 'email': email}

        domain = email.split('@')[-1] if '@' in email else ''

        if not all([first_name, last_name, email, password, password2]):
            error = 'All fields are required.'
        elif domain not in _ALLOWED_DOMAINS:
            error = 'Registration is restricted to Meril email addresses (@merillife.com, @meril.com, etc.).'
        elif len(password) < 8:
            error = 'Password must be at least 8 characters.'
        elif password != password2:
            error = 'Passwords do not match.'
        elif User.objects.filter(email__iexact=email).exists():
            error = 'An account with this email already exists. Please log in instead.'
        else:
            username = email.split('@')[0]
            base     = username
            counter  = 1
            while User.objects.filter(username=username).exists():
                username = f'{base}{counter}'
                counter += 1

            user = User.objects.create_user(
                username=username,
                email=email,
                password=password,
                first_name=first_name,
                last_name=last_name,
            )
            login(request, user, backend='main.backends.UsernameOrEmailBackend')
            messages.success(request, f'Welcome, {first_name}! Your account has been created.')
            return redirect('landing_page')

    return render(request, 'main/register.html', {'error': error, 'form_data': form_data})


@login_required
@never_cache
def landing_page(request):
    """
    Landing page after SSO login.
    Displays applications available to the user based on their role/permissions.
    """

    user = request.user
    applications = []  # ← Start with empty list

    # Helper: is_staff should only grant full access to superusers.
    # Non-superuser staff in restricted groups (e.g. "Product Scanner") should
    # only see the apps their groups allow.
    is_full_admin = user.is_superuser

    # Speech & Language AI
    if user.groups.filter(name="HR").exists() or is_full_admin:
        applications.append(
            {
                "name": "Realtime Speech-to-Text Translator",
                "description": "Realtime speech to text translation for multiple languages",
                "url": "/rs2t/",
                "icon": "fas fa-microphone-alt",
                "color": "blue",
                "stats": [
                    {"icon": "fas fa-wave-square", "text": "Live Translation"},
                ],
            }
        )

    # SA Product Scanning
    if user.groups.filter(name__in=PS_GROUPS).exists() or is_full_admin:
        ps_url = get_product_scanning_home_url(user)
        applications.append(
            {
                "name": "SA Product Scanning",
                "description": "QR code scanning for South Africa hospital product utilization and stock audit tracking",
                "url": ps_url,
                "icon": "fas fa-qrcode",
                "color": "purple",
                "stats": [
                    {"icon": "fas fa-mobile-alt", "text": "Mobile Scanning"},
                    {"icon": "fas fa-hospital-user", "text": "Hospital Tracking"},
                    {"icon": "fas fa-calendar-times", "text": "Expiry Tracking"},
                ],
            }
        )

    # MeriTrack — Consignment & Inventory Tracking
    if user.groups.filter(name__in=MT_GROUPS).exists() or is_full_admin:
        mt_url = get_meritrack_home_url(user)
        applications.append(
            {
                "name": "MeriTrack",
                "description": "Consignment inventory tracking, SAP posting analytics, and hospital stock management",
                "url": mt_url,
                "icon": "fas fa-heartbeat",
                "color": "teal",
                "stats": [
                    {"icon": "fas fa-hospital", "text": "Hospital Inventory"},
                    {"icon": "fas fa-barcode", "text": "Barcode Scanning"},
                    {"icon": "fas fa-chart-bar", "text": "SAP Analytics"},
                ],
            }
        )

    # 3PL Consignment — consigned stock the 3PL ships to hospitals. Was a
    # MeriTrack tab; gated on the same function as its sidebar link.
    if can_access_threepl(user):
        applications.append(
            {
                "name": "3PL Consignment",
                "description": "3PL shipments to hospitals by country, delivery-note documents, "
                               "surgery use, stock, expiry and ageing",
                "url": reverse("threepl:home"),
                "icon": "fas fa-truck-loading",
                "color": "indigo",
                "stats": [
                    {"icon": "fas fa-file-upload", "text": "3PL Reports"},
                    {"icon": "fas fa-procedures", "text": "Surgery Use"},
                    {"icon": "fas fa-tasks", "text": "Document Tracker"},
                ],
            }
        )

    # Proctorship — proctor availability, collected through each proctor's
    # personal link. Gated on the same function as its sidebar link.
    if can_access_proctorship(user):
        applications.append(
            {
                "name": "Proctorship",
                "description": "Proctor availability calendar — personal links, who is free on which dates, "
                               "holidays and congresses",
                "url": reverse("proctorship:dashboard"),
                "icon": "fas fa-user-md",
                "color": "teal",
                "stats": [
                    {"icon": "fas fa-calendar-check", "text": "Availability"},
                    {"icon": "fas fa-link", "text": "Personal Links"},
                    {"icon": "fas fa-globe-europe", "text": "Europe"},
                ],
            }
        )
    elif can_view_proctorship(user):
        # A requester (sales rep or clinical specialist): who's available, the proctors, and their own requests.
        applications.append(
            {
                "name": "Proctorship",
                "description": "See who's available, view the proctors, and request a proctor for a Myval visit",
                "url": reverse("proctorship:dashboard"),
                "icon": "fas fa-user-md",
                "color": "teal",
                "stats": [
                    {"icon": "fas fa-calendar-check", "text": "Who's available"},
                    {"icon": "fas fa-file-medical", "text": "New request"},
                    {"icon": "fas fa-tasks", "text": "Your requests"},
                ],
            }
        )

    # Warehouse Inspection
    if is_warehouse_user(user):
        _wi_url = (
            reverse('warehouse_inspection:dashboard')
            if is_warehouse_admin(user)
            else reverse('warehouse_inspection:inspection_form')
        )
        applications.append({
            'name': 'Warehouse Inspection',
            'description': 'Warehouse condition management, inspection checklists, and compliance tracking',
            'url': _wi_url,
            'icon': 'fas fa-warehouse',
            'color': 'green',
            'stats': [
                {'icon': 'fas fa-clipboard-check', 'text': 'Inspections'},
                {'icon': 'fas fa-list-check', 'text': 'Checklists'},
                {'icon': 'fas fa-chart-bar', 'text': 'Reports'},
            ]
        })

    # Material Rework
    # Same source as the sidebar — this list had four of the seven roles and
    # the two disagreed about who the module was for.
    if can_access_material_rework(user) or is_full_admin:
        applications.append({
            'name': 'Material Rework',
            'description': 'Upload, approve and track material rework through the complete workflow',
            'url': reverse('material_rework:dashboard'),
            'icon': 'fas fa-recycle',
            'color': 'blue',
            'stats': [
                {'icon': 'fas fa-upload', 'text': 'Upload Batches'},
                {'icon': 'fas fa-clipboard-check', 'text': 'HOD Approval'},
                {'icon': 'fas fa-chart-bar', 'text': 'Full Report'},
            ]
        })

    # AI Sales Hub
    if user.groups.filter(name="AI Sales Dashboard").exists() or is_full_admin:
        applications.append(
            {
                "name": "AI Sales Hub",
                "description": "AI-powered lead generation, call intelligence, and follow-up automation",
                "url": reverse("ai_sales_agent_dashboard:dashboard_home"),
                "icon": "fas fa-robot",
                "color": "cyan",
                "stats": [
                    {"icon": "fas fa-bullseye", "text": "Lead Generation"},
                    {"icon": "fas fa-phone-volume", "text": "Call Intelligence"},
                    {"icon": "fas fa-file-signature", "text": "Follow-up Drafting"},
                ],
            }
        )

    # Logistics Performance
    if user.groups.filter(name__in=['Logistics Performance', 'LP-Admin', 'LP-Members']).exists() or is_full_admin:
        applications.append({
            'name': 'Logistics Performance',
            'description': 'Track shipment performance, manage location master, and monitor delivery TAT metrics',
            'url': '/logistics/',
            'icon': 'fas fa-shipping-fast',
            'color': 'blue',
            'stats': [
                {'icon': 'fas fa-map-marker-alt', 'text': 'Location Master'},
                {'icon': 'fas fa-tags', 'text': 'Sales Type Master'},
                {'icon': 'fas fa-clock', 'text': 'TAT Tracking'},
            ],
        })

    # VAT Reconciliation
    if user.groups.filter(name__in=['VAT Reconciliation', 'VAT-Admin', 'VAT-Members']).exists() or is_full_admin:
        applications.append({
            'name': 'VAT Reconciliation',
            'description': 'Reconcile VAT on invoices, manage country & rate masters, and CHA email mappings',
            'url': '/vat/',
            'icon': 'fas fa-receipt',
            'color': 'purple',
            'stats': [
                {'icon': 'fas fa-file-invoice', 'text': 'Invoice Upload'},
                {'icon': 'fas fa-percent', 'text': 'VAT Rate Master'},
                {'icon': 'fas fa-globe', 'text': 'Country Master'},
            ],
        })

    # Export Billing Dashboard
    if user.groups.filter(name__in=['Billing Dashboard', 'Billing-Admin', 'Billing-Members']).exists() or is_full_admin:
        applications.append({
            'name': 'Export Billing Dashboard',
            'description': 'Upload SAP billing dumps and analyse billing by subsidiary, country, region, LOB and month',
            'url': '/billing/',
            'icon': 'fas fa-file-invoice-dollar',
            'color': 'teal',
            'stats': [
                {'icon': 'fas fa-cloud-upload-alt', 'text': 'Dump Upload'},
                {'icon': 'fas fa-globe', 'text': 'Country / Region'},
                {'icon': 'fas fa-chart-line', 'text': 'Monthly Trend'},
            ],
        })

    # Payment Tracker — gated on the same function as the sidebar link
    if can_access_payment_tracker(user):
        applications.append({
            'name': 'Payment Tracker',
            'description': 'Upload payment details and review paid and pending bills by country and month',
            'url': '/payment-tracker/',
            'icon': 'fas fa-money-check-dollar',
            'color': 'blue',
            'stats': [
                {'icon': 'fas fa-cloud-upload-alt', 'text': 'Payment Upload'},
                {'icon': 'fas fa-table', 'text': 'Bill-Level Details'},
                {'icon': 'fas fa-hourglass-half', 'text': 'Paid / Pending'},
            ],
        })

    # Export E2E — gated on the same function as the sidebar link
    if can_access_e2c(user):
        applications.append({
            'name': 'Export E2E',
            'description': 'Track every export order from allocation, PFI and invoice to dispatch and delivery',
            'url': reverse('e2c:home'),
            'icon': 'fas fa-earth-asia',
            'color': 'indigo',
            'stats': [
                {'icon': 'fas fa-route', 'text': 'E2E Dashboard'},
                {'icon': 'fas fa-user-clock', 'text': 'Owner & Ageing'},
                {'icon': 'fas fa-stopwatch', 'text': 'TATs'},
            ],
        })

    # PR Tracker
    if user.groups.filter(name__in=PR_GROUPS).exists() or is_full_admin:
        applications.append({
            'name': 'PR Tracker',
            'description': 'Assign, track, and close Purchase Requests with ageing and TAT visibility',
            'url': reverse('pr_tracker:home'),
            'icon': 'fas fa-file-invoice',
            'color': 'teal',
            'stats': [
                {'icon': 'fas fa-gauge-high', 'text': 'Dashboard'},
                {'icon': 'fas fa-clock', 'text': 'Ageing / TAT'},
                {'icon': 'fas fa-hashtag', 'text': 'Tracking Master'},
            ],
        })

    # Visa Management — any authenticated Meril employee can apply (matches sidebar nav)
    if can_access_visa(user) or is_full_admin:
        applications.append({
            'name': 'Visa Management',
            'description': 'Submit, approve, and issue business visa invitation letters',
            'url': reverse('visa:home'),
            'icon': 'fas fa-passport',
            'color': 'blue',
            'stats': [
                {'icon': 'fas fa-user-check', 'text': 'HOD Approval'},
                {'icon': 'fas fa-file-alt', 'text': 'Letter Templates'},
                {'icon': 'fas fa-stamp', 'text': 'Issue & Track'},
            ],
        })

    # Logistics Cost (Subsidiary)
    if user.groups.filter(name__in=SUB_GROUPS).exists() or is_full_admin:
        applications.append({
            'name': 'Logistics Cost',
            'description': 'Upload and analyse subsidiary logistics cost entries',
            'url': reverse('sub:home'),
            'icon': 'fas fa-truck-ramp-box',
            'color': 'green',
            'stats': [
                {'icon': 'fas fa-cloud-upload-alt', 'text': 'Upload'},
                {'icon': 'fas fa-gauge-high', 'text': 'Dashboard'},
                {'icon': 'fas fa-coins', 'text': 'Cost Analysis'},
            ],
        })

    # Grocery Stock & Cost Management — either grocery role (Admin, Manager)
    if user.groups.filter(name__in=GROCERY_GROUPS).exists() or is_full_admin:
        applications.append({
            'name': 'Grocery Stock Management',
            'description': 'Grocery item masters, suppliers, warehouses and bin locations, '
                           'with stock and cost management to follow',
            'url': reverse('grocery_stock:home'),
            'icon': 'fas fa-basket-shopping',
            'color': 'teal',
            'stats': [
                {'icon': 'fas fa-box-open', 'text': 'Item Master'},
                {'icon': 'fas fa-truck-field', 'text': 'Suppliers'},
                {'icon': 'fas fa-warehouse', 'text': 'Warehouses'},
            ],
        })

    # Global Service Procurement — GSP-Admin, or anyone listed in the module's
    # own User Master (which is what makes someone a Coll. No. User).
    if can_access_gsp(user):
        applications.append({
            'name': 'Global Service Procurement',
            'description': 'Domestic and subsidiaries purchase registers with order '
                           'value and negotiation savings, and the Coll. No. user master',
            'url': reverse('gsp:home'),
            'icon': 'fas fa-handshake',
            'color': 'blue',
            'badge': 'new',
            'stats': [
                {'icon': 'fas fa-cloud-upload-alt', 'text': 'Excel Upload'},
                {'icon': 'fas fa-gauge-high', 'text': 'Savings Dashboard'},
                {'icon': 'fas fa-users-gear', 'text': 'User Master'},
            ],
        })

    # EPCG License — any EPCG role; which cards open inside is epcg_license.roles.
    if can_access_epcg(user):
        applications.append({
            'name': 'EPCG License',
            'description': 'Capital goods imports, duty saved and export obligation tracking',
            'url': reverse('epcg:home'),
            'icon': 'fas fa-file-signature',
            'color': 'orange',
            'badge': 'new',
            'stats': [
                {'icon': 'fas fa-gears', 'text': 'Capital Goods'},
                {'icon': 'fas fa-calculator', 'text': 'Duty Saved'},
                {'icon': 'fas fa-ship', 'text': 'Export Obligation'},
            ],
        })

    # VendorLink — 3PL Vendor Database & Innovation Platform
    if can_access_vendorlink(user):
        applications.append({
            'name': 'VendorLink',
            'description': '3PL Vendor Database & Innovation Platform — Vendor Master, commercials, capabilities and analytics',
            'url': reverse('vendorlink:index'),
            'icon': 'fas fa-cubes',
            'color': 'purple',
            'stats': [
                {'icon': 'fas fa-truck-field', 'text': 'Vendor Master'},
                {'icon': 'fas fa-globe', 'text': 'Country Insights'},
                {'icon': 'fas fa-shield-halved', 'text': 'Capability Matrix'},
            ],
        })

    # Meril-V — warehouse validation & outbound operations
    if can_access_merilv(user):
        applications.append({
            'name': 'Meril-V',
            'description': 'Barcode stock validation, outbound dispatch scanning, and master data',
            'url': reverse('merilv:index'),
            'icon': 'fas fa-boxes-packing',
            'color': 'teal',
            'stats': [
                {'icon': 'fas fa-clipboard-check', 'text': 'Stock Validation'},
                {'icon': 'fas fa-truck-fast', 'text': 'Outbound Scanning'},
                {'icon': 'fas fa-barcode', 'text': 'Barcode Extractor'},
            ],
        })

    # 3 Way Reconciliation — either Recon role (Admin, Member)
    if user.groups.filter(name__in=RECON_GROUPS).exists() or is_full_admin:
        applications.append({
            'name': '3 Way Reconciliation',
            'description': 'Reconcile GSTR-1, E-Invoice and E-Way Bill document by '
                           'document, with reason remarks and a filing summary',
            'url': reverse('reconciliation:records'),
            'icon': 'fas fa-scale-balanced',
            'color': 'blue',
            'stats': [
                {'icon': 'fas fa-cloud-arrow-up', 'text': 'Import export'},
                {'icon': 'fas fa-triangle-exclamation', 'text': 'Exceptions'},
                {'icon': 'fas fa-chart-column', 'text': 'Filing Summary'},
            ],
        })

    # Real Estate — any RE role; which sections open inside is real_estate.roles.
    if can_access_real_estate(user):
        applications.append({
            'name': 'Real Estate',
            'description': 'Property portfolio, lease commitments and rent payment '
                           'tracking across every Meril subsidiary',
            'url': reverse('real_estate:home'),
            'icon': 'fas fa-building',
            'color': 'teal',
            'stats': [
                {'icon': 'fas fa-gauge-high', 'text': 'Dashboard'},
                {'icon': 'fas fa-city', 'text': 'Real Estate Master'},
                {'icon': 'fas fa-file-invoice-dollar', 'text': 'Payment Tracker'},
            ],
        })

    # System Admin (only for superusers)
    if is_full_admin:
        applications.append(
            {
                "name": "System Admin",
                "description": "User management, system configuration, and logs",
                "url": "/admin/",
                "icon": "fas fa-cog",
                "color": "red",
                "stats": [
                    {"icon": "fas fa-shield-alt", "text": "Secure"},
                ],
            }
        )

    # Alphabetical by the name on the tile, like the sidebar (main/tests_app_order.py),
    # so a new app needs no thought about where it goes.
    applications.sort(key=lambda app: app["name"].casefold())

    today = timezone.localdate()
    for app in applications:
        if _is_new_app(app["name"], today):
            app["badge"] = "new"

    # One-shot post-login intro, for a sign-in that lands here straight away (main/signals.py);
    # ?intro=1 replays it for previewing.
    play_intro = intro_due(request.session.pop(DASHBOARD_INTRO_SESSION_KEY, None))
    play_intro = play_intro or request.GET.get("intro") == "1"

    context = {
        "applications": applications,
        "play_intro": play_intro,
    }

    return render(request, "main/landing_page.html", context)


def _get_or_create_profile(user):
    profile, _ = UserProfile.objects.get_or_create(user=user)
    return profile


# The profile page's tabs. ?tab=notifications is an old address: notifications now sit under Preferences.
PROFILE_TABS = ("profile", "settings", "security")
_PROFILE_TAB_ALIASES = {"notifications": "settings"}


def _profile_tab(name):
    name = _PROFILE_TAB_ALIASES.get(name, name)
    return name if name in PROFILE_TABS else "profile"


def _profile_url(tab):
    return reverse("profile") + f"?tab={tab}"


def _render_profile(request, tab="profile", status=200, **forms):
    """The profile page; a form handed in (bound, with its errors) replaces the blank one."""
    user = request.user
    profile = _get_or_create_profile(user)
    is_sso = user.social_auth.exists()
    context = {
        "profile": profile,
        "active_tab": _profile_tab(tab),
        "is_sso": is_sso,
        "details_form": forms.get("details_form")
        or ProfileDetailsForm(instance=profile, user=user, names_editable=not is_sso),
        "preferences_form": forms.get("preferences_form") or PreferencesForm(instance=profile),
        "avatar_form": forms.get("avatar_form"),
        # Only an account with a password of its own can change it here; SSO passwords live in Zoho.
        "password_form": forms.get("password_form")
        or (PasswordChangeForm(user) if user.has_usable_password() else None),
    }
    return render(request, "main/profile.html", context, status=status)


@login_required
@never_cache
def profile_view(request):
    return _render_profile(request, request.GET.get("tab", "profile"))


@login_required
@never_cache
@require_http_methods(["POST"])
def profile_update(request):
    profile = _get_or_create_profile(request.user)
    form = ProfileDetailsForm(
        request.POST, instance=profile, user=request.user, names_editable=not request.user.social_auth.exists()
    )
    if not form.is_valid():
        return _render_profile(request, "profile", status=400, details_form=form)
    form.save()
    messages.success(request, "Your details are saved.")
    return redirect(_profile_url("profile"))


@login_required
@never_cache
@require_http_methods(["POST"])
def profile_avatar(request):
    """Upload a new photo, or remove the current one (remove=1)."""
    profile = _get_or_create_profile(request.user)
    if request.POST.get("remove"):
        if profile.avatar:
            profile.avatar.delete(save=False)
            profile.avatar = None
            profile.save(update_fields=["avatar", "updated_at"])
            messages.success(request, "Your photo is removed.")
        return redirect(_profile_url("profile"))

    form = AvatarForm(request.POST, request.FILES)
    if not form.is_valid():
        return _render_profile(request, "profile", status=400, avatar_form=form)
    if profile.avatar:
        profile.avatar.delete(save=False)
    profile.avatar = form.cleaned_data["avatar"]
    profile.save(update_fields=["avatar", "updated_at"])
    messages.success(request, "Your photo is updated.")
    return redirect(_profile_url("profile"))


@login_required
@never_cache
@require_http_methods(["POST"])
def settings_update(request):
    profile = _get_or_create_profile(request.user)
    form = PreferencesForm(request.POST, instance=profile)
    if not form.is_valid():
        return _render_profile(request, "settings", status=400, preferences_form=form)
    form.save()
    messages.success(request, "Your preferences are saved.")
    return redirect(_profile_url("settings"))


@login_required
@never_cache
@require_http_methods(["POST"])
def profile_password(request):
    """Change the password of an account that has one (not an SSO-only account)."""
    if not request.user.has_usable_password():
        messages.error(request, "Your password is managed by Zoho, not here.")
        return redirect(_profile_url("security"))
    form = PasswordChangeForm(request.user, request.POST)
    if not form.is_valid():
        return _render_profile(request, "security", status=400, password_form=form)
    user = form.save()
    # The new password signs out every other session; this one stays signed in.
    update_session_auth_hash(request, user)
    profile = _get_or_create_profile(user)
    if profile.force_password_change:
        profile.force_password_change = False
        profile.save(update_fields=["force_password_change", "updated_at"])
    messages.success(request, "Your password is changed. Other devices have been signed out.")
    return redirect(_profile_url("security"))


@login_required
@never_cache
@require_http_methods(["POST"])
def profile_signout_others(request):
    """Sign out of every session but this one: a lost phone, a shared computer."""
    removed = invalidate_user_sessions(request.user, keep_session_key=request.session.session_key)
    if removed:
        messages.success(request, f"Signed out of {removed} other session{'s' if removed != 1 else ''}.")
    else:
        messages.success(request, "You weren't signed in anywhere else.")
    return redirect(_profile_url("security"))


def safe_oauth_complete(request, backend, *args, **kwargs):
    """
    Wraps social-auth's OAuth complete view with broad exception handling.

    When a user opens an email link then presses browser Back, the browser
    replays the OAuth callback URL with an already-consumed one-time code.
    Zoho rejects it, social-core raises an exception that SocialAuthExceptionMiddleware
    does NOT catch (it only handles SocialAuthBaseException subclasses), and the
    unhandled exception crashes the single Daphne worker — taking SSO down for
    every user.  This wrapper ensures any exception redirects cleanly to login.
    """
    from social_django.views import complete as _social_auth_complete

    try:
        return _social_auth_complete(request, backend, *args, **kwargs)
    except Exception as exc:
        logger.exception("OAuth complete failed for backend=%s: %s", backend, exc)
        messages.error(request, "Sign-in failed or the login link has expired. Please try again.")
        return redirect("/")
