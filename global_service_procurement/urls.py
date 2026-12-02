"""
Global Service Procurement — URL configuration
─────────────────────────────────────────────────────────────────────────────
Mounted by core/urls.py at /gsp/, so the API sits under /gsp/api/v1/ and the
web pages under /gsp/ itself. Versioning the API path follows grocery_stock,
which does the same so a client can be pinned to v1.
"""
from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views_api, views_pages
from .lease import REGISTERS as LEASE_REGISTERS

app_name = "gsp"

router = DefaultRouter()
router.register(r"users", views_api.GspUserMasterViewSet, basename="users")
# ?module=domestic|subsidiaries on every request — one list per register.
router.register(r"categories", views_api.GspCategoryMasterViewSet,
                basename="categories")
router.register(r"vendors", views_api.GspVendorMasterViewSet, basename="vendors")
router.register(r"currencies", views_api.GspCurrencyMasterViewSet,
                basename="currencies")

api_patterns = [
    # ── Domestic Purchase ───────────────────────────────────────────────────
    path("domestic/rows/", views_api.DomesticRowsView.as_view(),
         name="domestic_rows"),
    path("domestic/rows/save/", views_api.DomesticSaveView.as_view(),
         name="domestic_save"),
    path("domestic/rows/create/", views_api.DomesticCreateView.as_view(),
         name="domestic_create"),
    # Tick-and-delete. POSTed with the grid's own query string, so
    # "all matching" means the rows the user is looking at — see _bulk_delete.
    path("domestic/rows/bulk-delete/", views_api.DomesticBulkDeleteView.as_view(),
         name="domestic_bulk_delete"),
    path("domestic/dashboard/", views_api.DomesticDashboardView.as_view(),
         name="domestic_dashboard_api"),
    path("domestic/cards/", views_api.DomesticCardsView.as_view(),
         name="domestic_cards"),
    # One configured chart panel. The dashboard calls this once per panel,
    # each with its own dimension, ordering, cap and filters.
    path("domestic/panel/", views_api.DomesticPanelView.as_view(),
         name="domestic_panel"),
    path("domestic/filters/", views_api.DomesticFiltersView.as_view(),
         name="domestic_filters"),
    path("domestic/options/", views_api.DomesticOptionsView.as_view(),
         name="domestic_options"),
    # The Coll. No. master as dropdown options. Under domestic/ because that
    # is the only register with a Coll. No. column, and both roles may read
    # it — see CollMasterOptionsView.
    path("domestic/coll-options/", views_api.CollMasterOptionsView.as_view(),
         name="coll_options"),
    path("domestic/upload/", views_api.DomesticUploadView.as_view(),
         name="domestic_upload"),
    path("domestic/upload/confirm/", views_api.DomesticUploadConfirmView.as_view(),
         name="domestic_upload_confirm"),
    path("domestic/upload/cancel/", views_api.DomesticUploadCancelView.as_view(),
         name="domestic_upload_cancel"),

    # ── Subsidiaries Purchase ───────────────────────────────────────────────
    path("subsidiaries/rows/", views_api.SubsidiariesRowsView.as_view(),
         name="subsidiaries_rows"),
    path("subsidiaries/rows/save/", views_api.SubsidiariesSaveView.as_view(),
         name="subsidiaries_save"),
    path("subsidiaries/rows/create/", views_api.SubsidiariesCreateView.as_view(),
         name="subsidiaries_create"),
    path("subsidiaries/rows/bulk-delete/",
         views_api.SubsidiariesBulkDeleteView.as_view(),
         name="subsidiaries_bulk_delete"),
    path("subsidiaries/dashboard/", views_api.SubsidiariesDashboardView.as_view(),
         name="subsidiaries_dashboard_api"),
    path("subsidiaries/cards/", views_api.SubsidiariesCardsView.as_view(),
         name="subsidiaries_cards"),
    path("subsidiaries/panel/", views_api.SubsidiariesPanelView.as_view(),
         name="subsidiaries_panel"),
    path("subsidiaries/filters/", views_api.SubsidiariesFiltersView.as_view(),
         name="subsidiaries_filters"),
    path("subsidiaries/options/", views_api.SubsidiariesOptionsView.as_view(),
         name="subsidiaries_options"),
    # Supporting documents on one row — multipart, posted after the row saves.
    path("subsidiaries/rows/<int:pk>/attachments/",
         views_api.SubsidiariesAttachmentUploadView.as_view(),
         name="subsidiaries_attach"),
    path("subsidiaries/attachments/<int:pk>/delete/",
         views_api.SubsidiariesAttachmentDeleteView.as_view(),
         name="subsidiaries_attach_delete"),
    path("subsidiaries/upload/", views_api.SubsidiariesUploadView.as_view(),
         name="subsidiaries_upload"),
    path("subsidiaries/upload/confirm/",
         views_api.SubsidiariesUploadConfirmView.as_view(),
         name="subsidiaries_upload_confirm"),
    path("subsidiaries/upload/cancel/",
         views_api.SubsidiariesUploadCancelView.as_view(),
         name="subsidiaries_upload_cancel"),

    # The rate the Add/Edit card previews: ?currency=EUR&date=2026-04-12.
    path("exchange-rate/", views_api.ExchangeRateView.as_view(),
         name="exchange_rate"),

    # ── User Master CRUD + upload (router) ──────────────────────────────────
    path("", include(router.urls)),
]

urlpatterns = [
    # Flat under the gsp namespace — 'gsp:domestic_rows', not
    # 'gsp:api:domestic_rows'. One namespace is enough for one module.
    path("api/v1/", include(api_patterns)),

    # ── Web pages ───────────────────────────────────────────────────────────
    path("", views_pages.home, name="home"),
    path("users/", views_pages.user_master, name="user_master"),
    path("currencies/", views_pages.currency_master, name="currency_master"),

    # The two purchase groups and their masters. <module> is "domestic" or
    # "subsidiaries"; anything else is a 404 from views_pages._group.
    path("group/<str:module>/", views_pages.purchase_home, name="purchase_home"),
    path("group/<str:module>/vendors/", views_pages.vendor_master,
         name="vendor_master"),
    path("group/<str:module>/categories/", views_pages.category_master,
         name="category_master"),

    path("subsidiaries/attachments/<int:pk>/",
         views_pages.subsidiaries_attachment, name="subsidiaries_attachment"),
    path("subsidiaries/attachments/<int:pk>/preview/",
         views_pages.subsidiaries_attachment_preview,
         name="subsidiaries_attachment_preview"),
    # The rows an upload skipped, with their remarks, as Excel.
    path("upload-report/<str:token>/", views_pages.upload_report,
         name="upload_report"),

    path("domestic/", views_pages.domestic_dashboard, name="domestic_dashboard"),
    path("domestic/records/", views_pages.domestic_records, name="domestic_records"),

    path("subsidiaries/", views_pages.subsidiaries_dashboard,
         name="subsidiaries_dashboard"),
    path("subsidiaries/records/", views_pages.subsidiaries_records,
         name="subsidiaries_records"),

    # ── Downloads: blank templates and exports ──────────────────────────────
    path("users/template/", views_pages.user_master_template,
         name="user_master_template"),
    path("users/export/", views_pages.user_master_export,
         name="user_master_export"),
    path("currencies/template/", views_pages.currency_master_template,
         name="currency_master_template"),
    path("currencies/export/", views_pages.currency_master_export,
         name="currency_master_export"),
    path("domestic/template/", views_pages.domestic_template,
         name="domestic_template"),
    path("domestic/export/", views_pages.domestic_export,
         name="domestic_export"),
    path("subsidiaries/template/", views_pages.subsidiaries_template,
         name="subsidiaries_template"),
    path("subsidiaries/export/", views_pages.subsidiaries_export,
         name="subsidiaries_export"),

    # ── Lease Management ────────────────────────────────────────────────────
    path("lease/", views_pages.lease_home, name="lease_home"),
]


# ── Lease registers — one identical block per lessor ────────────────────────
#
# Names are '<key>_<what>' — 'gsp:orix_rows', 'gsp:mizzo_dashboard' — so a
# template reverses a lease URL exactly as it reverses a Domestic one. The
# API views are bound to their register here, with as_view(register=...).

_LEASE_API = [
    ("rows/", views_api.LeaseRowsView, "rows"),
    ("rows/save/", views_api.LeaseSaveView, "save"),
    ("rows/create/", views_api.LeaseCreateView, "create"),
    ("rows/bulk-delete/", views_api.LeaseBulkDeleteView, "bulk_delete"),
    ("cards/", views_api.LeaseCardsView, "cards"),
    ("panel/", views_api.LeasePanelView, "panel"),
    ("filters/", views_api.LeaseFiltersView, "filters"),
    ("upload/", views_api.LeaseUploadView, "upload"),
    ("upload/confirm/", views_api.LeaseUploadConfirmView, "upload_confirm"),
    ("upload/cancel/", views_api.LeaseUploadCancelView, "upload_cancel"),
]

_LEASE_PAGES = [
    ("", views_pages.lease_dashboard, "dashboard"),
    ("records/", views_pages.lease_records, "records"),
    ("template/", views_pages.lease_template, "template"),
    ("export/", views_pages.lease_export, "export"),
]

for _key, _register in LEASE_REGISTERS.items():
    urlpatterns += [
        path("api/v1/lease/{}/{}".format(_key, suffix),
             view.as_view(register=_register),
             name="{}_{}".format(_key, name))
        for suffix, view, name in _LEASE_API
    ]
    urlpatterns += [
        path("lease/{}/{}".format(_key, suffix), view, {"key": _key},
             name="{}_{}".format(_key, name))
        for suffix, view, name in _LEASE_PAGES
    ]
