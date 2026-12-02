from django.urls import path

from . import views

app_name = "payment_tracker"

urlpatterns = [
    path("", views.home, name="home"),
    path("upload/", views.upload, name="upload"),
    path("upload/template/", views.upload_template, name="upload_template"),
    path("export/", views.export, name="export"),

    # ── masters ──────────────────────────────────────────────────────────
    path("masters/countries/", views.country_master, name="country_master"),
    path("masters/vendors/", views.vendor_master, name="vendor_master"),

    # ── module user administration (kept off the billing dashboard) ──────
    path("users/", views.payment_users, name="users"),
    path("users/add/", views.payment_users_add, name="users_add"),
    path("users/<int:user_id>/role/", views.payment_users_set_role,
         name="users_set_role"),
    path("users/<int:user_id>/revoke/", views.payment_users_revoke,
         name="users_revoke"),
    path("users/<int:user_id>/deactivate/", views.payment_users_deactivate,
         name="users_deactivate"),
]
