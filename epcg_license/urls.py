from django.urls import path

from . import (views, views_hsn, views_part_i, views_part_ii,
               views_part_iii, views_ports, views_users, views_workflow)

app_name = "epcg"

urlpatterns = [
    # ── Module home — submodule launcher ─────────────────────────────────────
    path("", views_workflow.module_home, name="home"),

    # ── Legacy single-screen application ─────────────────────────────────────
    # Moved off "" so the module opens on the launcher like every other module
    # on the platform. The screen itself is untouched; only its address moved,
    # and it is linked from the launcher and from the requests list.
    path("applications/", views.home, name="applications"),
    path("new/", views.application_form, name="new"),
    path("<int:pk>/", views.application_form, name="edit"),
    path("<int:pk>/delete/", views.application_delete, name="delete"),

    # ── Workflow ─────────────────────────────────────────────────────────────
    # Kept under /requests/ so the legacy screen keeps its URLs while the
    # workflow is piloted; nothing that exists today changes address.
    path("requests/", views_workflow.request_list, name="requests"),
    path("requests/new/", views_workflow.request_new, name="request_new"),
    path("requests/<int:pk>/edit/", views_workflow.request_edit,
         name="request_edit"),
    path("requests/<int:pk>/", views_workflow.request_detail, name="detail"),

    path("requests/save/", views_workflow.request_save, name="request_create"),
    path("requests/pr-template.xlsx", views_workflow.pr_template,
         name="pr_template"),
    path("requests/pr-upload/", views_workflow.pr_upload, name="pr_upload"),
    path("requests/<int:pk>/save/", views_workflow.request_save,
         name="request_save"),
    path("requests/<int:pk>/part-a.pdf", views_workflow.part_a_pdf,
         name="part_a_pdf"),

    # Stage 1b — HOD approval of Part A
    path("requests/<int:pk>/hod-decision/", views_workflow.hod_decision,
         name="hod_decision"),

    # Stage 2 — Purchase
    path("requests/<int:pk>/part-b/", views_workflow.part_b_save,
         name="part_b_save"),
    path("requests/<int:pk>/part-b/po-template.xlsx",
         views_workflow.po_template, name="po_template"),
    path("requests/<int:pk>/part-b/po-upload/", views_workflow.po_upload,
         name="po_upload"),
    path("requests/<int:pk>/documents/", views_workflow.document_upload,
         name="document_upload"),
    path("requests/<int:pk>/documents/<int:doc_id>/delete/",
         views_workflow.document_delete, name="document_delete"),

    # Stage 3 — Import / GST parallel approval
    path("requests/<int:pk>/decision/", views_workflow.record_decision,
         name="record_decision"),

    # Stage 4 — GST, EPCG Part I register (picked by Indent No.). Requests
    # of one company may be merged into one application and split back.
    path("part-i/", views_part_i.part_i_register, name="part_i"),
    path("part-i/preview/", views_part_i.part_i_preview,
         name="part_i_preview"),
    path("part-i/<int:pk>/data/", views_part_i.part_i_data,
         name="part_i_data"),
    path("part-i/<int:pk>/save/", views_part_i.part_i_save,
         name="part_i_save"),
    path("part-i/<int:pk>/export.xlsx", views_part_i.part_i_export,
         name="part_i_export"),
    path("part-i/merge/", views_part_i.part_i_merge, name="part_i_merge"),
    path("part-i/<int:pk>/demerge/", views_part_i.part_i_demerge,
         name="part_i_demerge"),
    path("part-i/<int:pk>/licence-file/", views_part_i.part_i_licence_file,
         name="part_i_licence_file"),
    path("part-i/<int:pk>/licence-mail/", views_part_i.part_i_licence_mail,
         name="part_i_licence_mail"),

    # Stage 5 — Part II (Form 2): BOE per machine line and the Installation
    # Certificate, once the licence is issued.
    path("part-ii/", views_part_ii.part_ii_register, name="part_ii"),
    path("part-ii/<int:pk>/data/", views_part_ii.part_ii_data,
         name="part_ii_data"),
    path("part-ii/<int:pk>/save/", views_part_ii.part_ii_save,
         name="part_ii_save"),
    path("part-ii/<int:pk>/export.xlsx", views_part_ii.part_ii_export,
         name="part_ii_export"),

    # Stage 6 — Part III (Form 3): the export obligation — shipments against
    # the licence, actual duty saved and the licence's own status. GST only.
    path("part-iii/", views_part_iii.part_iii_register, name="part_iii"),
    path("part-iii/<int:pk>/data/", views_part_iii.part_iii_data,
         name="part_iii_data"),
    path("part-iii/<int:pk>/save/", views_part_iii.part_iii_save,
         name="part_iii_save"),
    path("part-iii/<int:pk>/export.xlsx", views_part_iii.part_iii_export,
         name="part_iii_export"),

    path("api/assignees/", views_workflow.assignee_search, name="assignee_search"),

    # ── Port Master ──────────────────────────────────────────────────────────
    path("masters/ports/", views_ports.port_master, name="port_master"),
    path("masters/ports/export.xlsx", views_ports.port_export, name="port_export"),
    path("api/ports/", views_ports.port_list_api, name="port_list_api"),
    path("api/ports/create/", views_ports.port_create_api, name="port_create_api"),
    path("api/ports/<int:pk>/update/", views_ports.port_update_api,
         name="port_update_api"),
    path("api/ports/<int:pk>/delete/", views_ports.port_delete_api,
         name="port_delete_api"),
    path("api/ports/upload/", views_ports.port_upload_api, name="port_upload_api"),
    path("api/ports/confirm/", views_ports.port_confirm_api, name="port_confirm_api"),

    # ── HSN Master — duty rates Part I fills a machine row with ───────────────
    path("masters/hsn/", views_hsn.hsn_master, name="hsn_master"),
    path("masters/hsn/export.xlsx", views_hsn.hsn_export, name="hsn_export"),
    path("api/hsn/", views_hsn.hsn_list_api, name="hsn_list_api"),
    path("api/hsn/create/", views_hsn.hsn_create_api, name="hsn_create_api"),
    path("api/hsn/<int:pk>/update/", views_hsn.hsn_update_api,
         name="hsn_update_api"),
    path("api/hsn/<int:pk>/delete/", views_hsn.hsn_delete_api,
         name="hsn_delete_api"),
    path("api/hsn/upload/", views_hsn.hsn_upload_api, name="hsn_upload_api"),
    path("api/hsn/confirm/", views_hsn.hsn_confirm_api, name="hsn_confirm_api"),
    path("api/hsn/lookup/", views_hsn.hsn_lookup_api, name="hsn_lookup_api"),

    # ── User Master — Import Department and GST Team members ─────────────────
    path("masters/users/", views_users.user_master, name="user_master"),
    path("api/users/", views_users.user_list_api, name="user_list_api"),
    path("api/users/search/", views_users.user_search_api,
         name="user_search_api"),
    path("api/users/assign/", views_users.user_assign_api,
         name="user_assign_api"),
    path("api/users/<int:pk>/roles/", views_users.user_roles_api,
         name="user_roles_api"),
]
