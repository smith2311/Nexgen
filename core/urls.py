import posixpath

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.http import Http404
from django.urls import include, path, re_path
from django.views.generic import RedirectView
from django.views.static import serve as _serve_media

from product_scanning.views_frontend import feedback_inbox, feedback_portal

# Admin branding — picked up by templates/admin/base_site.html and the browser tab.
admin.site.site_header = "NexGen Administration"
admin.site.site_title = "NexGen Admin"
admin.site.index_title = "Data administration"

urlpatterns = [
    path("admin/", admin.site.urls),

    # ── Platform-wide Feedback (accessible from all apps) ──────────────────
    path("feedback/", feedback_portal, name="feedback_portal_global"),
    path("feedback/inbox/", feedback_inbox, name="feedback_inbox_global"),

    path("product_scanning/", include("product_scanning.urls")),
    path("meritrack/", include("meritrack.urls")),
    path("3pl-consignment/", include("threepl_consignment.urls", namespace="threepl")),
    path("proctorship/", include("proctorship.urls", namespace="proctorship")),
    path("ai-sales-agent/", include("ai_sales_agent_dashboard.urls", namespace="ai_sales_agent_dashboard")),
    path("logistics/", include("logistics_performance.urls", namespace="logistics")),
    path("vat/", include("vat_reconciliation.urls", namespace="vat")),
    path("warehouse-inspection/", include("warehouse_inspection.urls", namespace="warehouse_inspection")),
    path("material-rework/", include("material_rework.urls", namespace="material_rework")),
    path("billing/", include("billing_dashboard.urls", namespace="billing")),
    path("payment-tracker/", include("payment_tracker.urls", namespace="payment_tracker")),
    path("visa/", include("visa_management.urls", namespace="visa")),
    path("pr/", include("pr_tracker.urls", namespace="pr_tracker")),
    path("sub/", include("subsidiary_logistic.urls", namespace="sub")),
    path("grocery/", include("grocery_stock.urls", namespace="grocery_stock")),
    path("gsp/", include("global_service_procurement.urls", namespace="gsp")),
    path("epcg/", include("epcg_license.urls", namespace="epcg")),
    path("vendorlink/", include("vendorlink.urls", namespace="vendorlink")),
    path("meril-v/", include("merilv.urls", namespace="merilv")),
    path("real-estate/", include("real_estate.urls", namespace="real_estate")),
    path("e2e/", include("export_e2c.urls", namespace="e2c")),
    path("reconciliation/", include("reconciliation.urls", namespace="reconciliation")),
    # Export E2E used to live at /e2c/ — old links and bookmarks still land on the same page.
    re_path(r"^e2c/(?P<rest>.*)$", RedirectView.as_view(url="/e2e/%(rest)s", query_string=True)),
    path("", include("main.urls")),  # Catch-all - must be last
]

# Static files — WhiteNoise middleware handles this in production (DEBUG=False).
# The static() call below is a no-op in production but keeps dev working too.
urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)

# Media files (user uploads) — django.conf.urls.static.static() returns [] when
# DEBUG=False, so we use re_path + serve directly to ensure /media/ is always routed.
# There is no nginx in this deployment; Django serves uploads itself.
def _serve_public_media(request, path, document_root=None):
    """Serve an upload by its address — except media/private/, which holds files only their own app's
    views hand out (a proctorship request's CT scans, say). The path is normalised first, so
    media/x/../private/… can't slip past."""
    clean = posixpath.normpath(path).lstrip("/")
    if clean == "private" or clean.startswith("private/"):
        raise Http404
    # Real Estate attachments (leases, invoices) uploaded before they moved
    # under private/ — served only through real_estate's download view.
    if clean == "real_estate" or clean.startswith("real_estate/"):
        raise Http404
    return _serve_media(request, path, document_root=document_root)


urlpatterns += [
    re_path(
        r"^media/(?P<path>.*)$",
        _serve_public_media,
        {"document_root": settings.MEDIA_ROOT},
    ),
]
