from django.urls import path

from . import views

app_name = "revenue_reconciliation"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("runs/new/", views.run_create, name="run_create"),
    path("runs/<int:pk>/", views.run_detail, name="run_detail"),
    path("runs/<int:pk>/export/", views.run_export, name="run_export"),
    path("runs/<int:pk>/delete/", views.run_delete, name="run_delete"),
    path("templates/<str:kind>/", views.template_download, name="template"),
]
