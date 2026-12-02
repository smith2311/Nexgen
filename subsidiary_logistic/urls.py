from django.urls import path
from . import views, views_users

app_name = "sub"

urlpatterns = [
    path("",                    views.home,              name="home"),
    path("dashboard/",          views.dashboard,         name="dashboard"),
    path("api/dashboard/",      views.dashboard_api,     name="dashboard_api"),
    path("dashboard/export/",   views.dashboard_export,  name="dashboard_export"),
    # Records — browse, correct and remove uploaded rows
    path("records/",                  views.records,                   name="records"),
    path("api/records/",              views.records_api,               name="records_api"),
    path("api/records/<int:pk>/update/",
         views.records_update_api,                                   name="records_update"),
    path("api/records/delete/",       views.records_delete_api,        name="records_delete"),
    path("api/records/restore/",      views.records_restore_api,       name="records_restore"),
    path("api/records/delete-batch/", views.records_delete_batch_api,  name="records_delete_batch"),

    path("upload/",             views.upload,            name="upload"),
    path("upload/preview/",     views.upload_preview,    name="upload_preview"),
    path("template/download/",  views.template_download, name="template_download"),

    # User Master — Admin (Sub-Manager) / Viewer (Sub-Member)
    path("masters/users/",            views_users.user_master,     name="user_master"),
    path("api/users/",                views_users.user_list_api,   name="user_list_api"),
    path("api/users/search/",         views_users.user_search_api, name="user_search_api"),
    path("api/users/assign/",         views_users.user_assign_api, name="user_assign_api"),
    path("api/users/<int:pk>/role/",  views_users.user_role_api,   name="user_role_api"),
]
