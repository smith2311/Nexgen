"""
reconciliation/urls.py — mounted by core/urls.py at /reconciliation/.

Three pages and the endpoints behind them. Reads are GET, writes are POST; the
grid, the upload and the edit drawer are the only callers, so the shapes are
kept close to what those screens need rather than generalised into a REST API
nothing would consume.
"""
from django.urls import path

from . import views

app_name = "reconciliation"

urlpatterns = [
    # ── pages ────────────────────────────────────────────────────────────────
    path("", views.landing, name="landing"),
    path("records/", views.records, name="records"),
    path("month-uploads/", views.month_upload_view, name="month_upload_view"),
    path("month-uploads/export/", views.export_month_uploads,
         name="export_month_uploads"),
    path("runs/<int:pk>/", views.monthly_run_detail, name="monthly_run_detail"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("billing-types/", views.billing_types, name="billing_types"),
    path("billing-types/bulk-template/", views.billing_type_bulk_template,
         name="billing_type_bulk_template"),
    path("billing-types/bulk-upload/", views.billing_type_bulk_upload,
         name="billing_type_bulk_upload"),
    path("sales-types/", views.sales_types, name="sales_types"),
    path("sales-types/bulk-template/", views.sales_type_bulk_template,
         name="sales_type_bulk_template"),
    path("sales-types/bulk-upload/", views.sales_type_bulk_upload,
         name="sales_type_bulk_upload"),
    path("sales-types/sez-impact/", views.sez_impact_check, name="sez_impact_check"),
    path("reason-rules/", views.reason_rules, name="reason_rules"),
    path("reason-rules/bulk-template/", views.reason_rule_bulk_template,
         name="reason_rule_bulk_template"),
    path("reason-rules/bulk-upload/", views.reason_rule_bulk_upload,
         name="reason_rule_bulk_upload"),
    path("activity/", views.activity_log, name="activity_log"),
    path("activity/download/<int:pk>/", views.activity_download,
         name="activity_download"),
    path("master-data/", views.master_data, name="master_data"),
    path("master-data/backup/<slug:key>/", views.master_backup_download,
         name="master_backup"),
    path("master-data/verticals/", views.verticals, name="verticals"),
    path("master-data/verticals/add/", views.vertical_save, name="vertical_create"),
    path("master-data/verticals/<int:pk>/save/", views.vertical_save,
         name="vertical_save"),
    path("master-data/verticals/<int:pk>/toggle/", views.vertical_toggle,
         name="vertical_toggle"),
    path("master-data/verticals/<int:pk>/delete/", views.vertical_delete,
         name="vertical_delete"),
    # State-wise GSTINs hang off a vertical: one registration per state.
    path("master-data/verticals/gstins/add/", views.vertical_gstin_save,
         {"pk": None}, name="vertical_gstin_create"),
    path("master-data/verticals/gstins/<int:pk>/save/", views.vertical_gstin_save,
         name="vertical_gstin_save"),
    path("master-data/verticals/gstins/<int:pk>/delete/",
         views.vertical_gstin_delete, name="vertical_gstin_delete"),
    path("master-data/verticals/bulk-template/", views.vertical_bulk_template,
         name="vertical_bulk_template"),
    path("master-data/verticals/bulk-upload/", views.vertical_bulk_upload,
         name="vertical_bulk_upload"),

    # ── the grid ─────────────────────────────────────────────────────────────
    path("api/records/", views.records_data, name="records_data"),
    path("api/filters/", views.filter_options, name="filter_options"),

    # ── pivot cell drill-down (how a GST/EINV/EWB total is made up) ─────────
    path("api/pivot-cell/", views.pivot_cell, name="pivot_cell"),
    path("export/pivot-cell/", views.pivot_cell_export,
         name="pivot_cell_export"),

    # ── one record ───────────────────────────────────────────────────────────
    path("api/record/new/", views.record_create, name="record_create"),
    path("api/record/<int:pk>/", views.record_detail, name="record_detail"),
    path("api/record/<int:pk>/document/", views.record_document, name="record_document"),
    path("api/record/<int:pk>/save/", views.record_save, name="record_save"),
    path("api/record/<int:pk>/delete/", views.record_delete, name="record_delete"),
    path("api/record/<int:pk>/restore/", views.record_restore, name="record_restore"),
    path("api/records/remove-filtered/", views.remove_filtered, name="remove_filtered"),

    # ── upload and import ────────────────────────────────────────────────────
    path("api/upload/", views.upload, name="upload"),
    path("api/upload/chunk/", views.upload_chunk, name="upload_chunk"),
    path("api/job/<int:pk>/", views.job_status, name="job_status"),
    path("api/job/<int:pk>/preview/", views.preview, name="preview"),
    path("api/job/<int:pk>/preview/full/", views.preview_full, name="preview_full"),
    path("api/job/<int:pk>/confirm/", views.confirm_import, name="confirm_import"),
    path("api/job/<int:pk>/cancel/", views.cancel_upload, name="cancel_upload"),
    path("api/rerun-rules/", views.rerun_rules, name="rerun_rules"),

    # ── exports, each with a look-before-you-download preview ────────────────
    path("export/options/", views.export_options, name="export_options"),
    path("export/records/preview/", views.export_records_preview,
         name="export_records_preview"),
    path("export/records/", views.export_records, name="export_records"),
    path("export/summary/preview/", views.export_summary_preview,
         name="export_summary_preview"),
    path("export/summary/", views.export_summary, name="export_summary"),
    path("export/classification-trace/", views.export_classification_trace,
         name="export_classification_trace"),
    # Background exports: start, watch, cancel, fetch the finished file.
    path("api/exports/start/", views.export_start, name="export_start"),
    path("api/exports/<int:pk>/", views.export_status, name="export_status"),
    path("api/exports/<int:pk>/cancel/", views.export_cancel, name="export_cancel"),
    path("export/file/<int:pk>/", views.export_download, name="export_download"),
    path("api/jobs/active/", views.jobs_active, name="jobs_active"),

    # ── masters ──────────────────────────────────────────────────────────────
    path("api/billing-type/new/", views.billing_type_save, {"pk": None},
         name="billing_type_create"),
    path("api/billing-type/<int:pk>/", views.billing_type_save, name="billing_type_save"),
    path("api/billing-type/<int:pk>/delete/", views.billing_type_delete,
         name="billing_type_delete"),
    path("api/sales-type/new/", views.sales_type_save, {"pk": None},
         name="sales_type_create"),
    path("api/sales-type/<int:pk>/", views.sales_type_save, name="sales_type_save"),

    # Portal-authored reason rules — admin-only.
    path("api/reason-rule/new/", views.reason_rule_save, {"pk": None},
         name="reason_rule_create"),
    path("api/reason-rule/<int:pk>/", views.reason_rule_save,
         name="reason_rule_save"),
    path("api/reason-rule/<int:pk>/delete/", views.reason_rule_delete,
         name="reason_rule_delete"),

    # ── module user administration ───────────────────────────────────────────
    # Plain form POSTs — no XHR — so the actions still work with scripts off.
    path("users/", views.recon_users, name="recon_users"),
    path("users/add/", views.recon_users_add, name="recon_users_add"),
    path("users/bulk-template/", views.recon_users_bulk_template,
         name="recon_users_bulk_template"),
    path("users/bulk-upload/", views.recon_users_bulk_upload,
         name="recon_users_bulk_upload"),
    path("users/<int:pk>/role/", views.recon_users_set_role, name="recon_users_set_role"),
    path("users/<int:pk>/access/", views.recon_users_update_access,
         name="recon_users_update_access"),
    path("users/<int:pk>/revoke/", views.recon_users_revoke, name="recon_users_revoke"),
    path("users/<int:pk>/restore/", views.recon_users_restore, name="recon_users_restore"),
    path("users/assign-vertical/", views.recon_users_bulk_assign,
         name="recon_users_bulk_assign"),
    path("users/remove-selected/", views.recon_users_bulk_revoke,
         name="recon_users_bulk_revoke"),
    path("users/<int:pk>/deactivate/", views.recon_users_deactivate,
         name="recon_users_deactivate"),
]
