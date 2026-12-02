from django.urls import path

from . import views_admin as admin
from . import views_masters as masters
from . import views_public as public
from . import views_requests as requests

app_name = "proctorship"

urlpatterns = [
    # The proctor's personal link — no login.
    path("p/<str:token>/", public.calendar, name="public_calendar"),
    path("p/<str:token>/save/", public.save, name="public_save"),
    # A request offered to one proctor — the Yes / No buttons of the offer email.
    path("o/<str:token>/", public.offer, name="offer"),
    path("o/<str:token>/answer/", public.offer_answer, name="offer_answer"),
    path("o/<str:token>/files/<int:file_id>/", public.offer_file, name="offer_file"),
    # After the visit: the clinical specialist's case summary, or the proctor's feedback.
    path("f/<str:token>/", public.follow_up, name="follow_up"),
    path("f/<str:token>/pdf/", public.follow_up_pdf, name="follow_up_pdf"),

    # The dashboard — Proctorship group.
    path("", admin.dashboard, name="dashboard"),
    path("guide/", admin.guide, name="guide"),
    path("export/", admin.export, name="export"),
    path("proctors/save/", admin.proctor_save, name="proctor_save"),
    path("proctors/email/", admin.proctor_email, name="proctor_email"),
    path("proctors/import/", admin.proctor_import, name="proctor_import"),
    path("proctors/template/", admin.proctor_template, name="proctor_template"),
    path("proctors/<int:pk>/toggle/", admin.proctor_toggle, name="proctor_toggle"),
    path("proctors/<int:pk>/delete/", admin.proctor_delete, name="proctor_delete"),  # an inactive one; superusers
    path("proctors/<int:pk>/regenerate/", admin.proctor_regenerate, name="proctor_regenerate"),
    path("proctors/<int:pk>/emails/", admin.proctor_emails, name="proctor_emails"),
    path("holidays/save/", admin.holiday_save, name="holiday_save"),
    path("holidays/reload/", admin.holiday_reload, name="holiday_reload"),
    path("holidays/<int:pk>/toggle/", admin.holiday_toggle, name="holiday_toggle"),
    path("holidays/<int:pk>/delete/", admin.holiday_delete, name="holiday_delete"),
    path("holidays/import/", admin.holiday_import, name="holiday_import"),
    path("holidays/template/", admin.holiday_template, name="holiday_template"),
    path("congresses/save/", admin.congress_save, name="congress_save"),
    path("congresses/import/", admin.congress_import, name="congress_import"),
    path("congresses/template/", admin.congress_template, name="congress_template"),
    path("congresses/<int:pk>/delete/", admin.congress_delete, name="congress_delete"),
    path("requests/new/", requests.request_new, name="request_new"),
    # A requester's own requests (sales reps and clinical specialists).
    path("requests/mine/", requests.my_requests, name="my_requests"),
    path("requests/mine/<int:pk>/", requests.my_request, name="my_request"),
    path("requests/rank/", requests.request_rank, name="request_rank"),
    path("requests/drafts/<int:pk>/delete/", requests.draft_delete, name="draft_delete"),
    path("requests/<int:pk>/", requests.request_detail, name="request_detail"),
    path("requests/<int:pk>/pdf/", requests.request_pdf, name="request_pdf"),
    path("requests/<int:pk>/follow-ups/<int:follow_up_id>/pdf/", requests.follow_up_pdf, name="follow_up_pdf_team"),
    path("requests/<int:pk>/files/add/", requests.request_files_add, name="request_files_add"),
    path("requests/<int:pk>/add/", requests.request_update, name="request_update"),
    path("requests/<int:pk>/edit/", requests.request_edit, name="request_edit"),
    path("requests/<int:pk>/clinical-specialist/", requests.request_cs, name="request_cs"),
    path("requests/<int:pk>/files/<int:file_id>/", requests.request_file, name="request_file"),
    path("requests/<int:pk>/files/<int:file_id>/delete/", requests.request_file_delete, name="request_file_delete"),
    # Superusers only; before request_action, which would take "delete" for an action.
    path("requests/<int:pk>/delete/", requests.request_delete, name="request_delete"),
    path("requests/<int:pk>/<str:action>/", requests.request_action, name="request_action"),
    # The Masters tab: lists, countries, the Meril team, hospitals, request settings.
    path("masters/settings/save/", masters.save_settings, name="master_settings"),
    path("masters/people/", masters.people_save, name="master_people"),
    path("masters/pending/<str:kind>/<int:pk>/", masters.pending_decide, name="master_pending"),
    path("masters/<str:master>/upload/", masters.upload, name="master_upload"),
    path("masters/<str:master>/template/", masters.template, name="master_template"),
    path("masters/item/<int:pk>/move/<str:direction>/", masters.move, name="master_move"),
    path("masters/<str:model>/save/", masters.save, name="master_save"),
    path("masters/<str:model>/<int:pk>/toggle/", masters.toggle, name="master_toggle"),
    path("masters/<str:model>/<int:pk>/delete/", masters.delete, name="master_delete"),
]
