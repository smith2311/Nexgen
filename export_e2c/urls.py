from django.urls import path

from . import views

app_name = "e2c"

urlpatterns = [
    path("", views.home, name="home"),
    path("generate/", views.generate, name="generate"),
    path("dashboard/", views.latest, name="latest"),

    path("session/<int:pk>/", views.run_dashboard, name="run_dashboard"),
    path("session/<int:pk>/export/", views.run_export, name="run_export"),
    path("session/<int:pk>/line/<int:line_pk>/", views.run_line, name="run_line"),
    path("session/<int:pk>/drill/", views.run_drill, name="run_drill"),
    path("session/<int:pk>/summary/", views.run_summary_orders, name="run_summary_orders"),
    path("session/<int:pk>/delete/", views.run_delete, name="run_delete"),

    path("shipments/", views.live_shipments, name="live_shipments"),
    path("shipments/status/", views.live_shipments_status, name="live_shipments_status"),
    path("shipments/export/", views.live_shipments_export, name="live_shipments_export"),
    path("shipments/<int:eid>/", views.live_shipment_detail, name="live_shipment_detail"),

    path("baseline/", views.baseline_list, name="baseline_list"),
    path("baseline/run/", views.baseline_run, name="baseline_run"),
    path("baseline/<int:pk>/", views.baseline_detail, name="baseline_detail"),
    path("baseline/<int:pk>/export/", views.baseline_export, name="baseline_export"),

    path("settings/", views.settings_page, name="settings"),
    path("settings/lists/<slug:kind>/upload/", views.master_upload, name="master_upload"),
    path("settings/lists/<slug:kind>/export/", views.master_export, name="master_export"),

    path("uploads/<int:pk>/", views.upload_detail, name="upload_detail"),
    path("uploads/<int:pk>/file/", views.upload_file, name="upload_file"),
    path("uploads/<int:pk>/issues/", views.upload_issues_export, name="upload_issues_export"),
]
