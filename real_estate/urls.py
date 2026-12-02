from django.urls import path

from . import views, views_users

app_name = 'real_estate'

urlpatterns = [
    # ── Pages ────────────────────────────────────────────────────────────
    path('', views.home, name='home'),
    path('dashboard/', views.dashboard_page, name='dashboard'),
    path('master/', views.master_page, name='master'),
    path('payments/', views.payments_page, name='payments'),

    # ── Dashboard ────────────────────────────────────────────────────────
    path('api/dashboard/', views.dashboard_api, name='dashboard_api'),
    path('api/dashboard/export/', views.dashboard_export_api,
         name='dashboard_export'),
    path('api/portfolio/cards/',   views.portfolio_cards_api,   name='portfolio_cards'),
    path('api/portfolio/panel/',   views.portfolio_panel_api,   name='portfolio_panel'),
    path('api/portfolio/filters/', views.portfolio_filters_api, name='portfolio_filters'),

    # ── Real Estate Master ───────────────────────────────────────────────
    path('api/master/live/',            views.master_live_api,     name='master_live'),
    path('api/master/live/export/',     views.master_live_export_api,
         name='master_live_export'),
    path('api/master/list/',            views.master_list_api,     name='master_list'),
    path('api/master/create/',          views.master_create_api,   name='master_create'),
    path('api/master/detail/<int:id>/', views.master_detail_api,   name='master_detail'),
    path('api/master/update/<int:id>/', views.master_update_api,   name='master_update'),
    path('api/master/delete/<int:id>/', views.master_delete_api,   name='master_delete'),
    path('api/master/template/',        views.master_template_api, name='master_template'),
    path('api/master/upload/',          views.master_upload_api,   name='master_upload'),
    path('api/master/preview/',         views.master_preview_api,  name='master_preview'),
    path('api/master/confirm/',         views.master_confirm_api,  name='master_confirm'),
    path('api/master/export/',          views.master_export_api,   name='master_export'),

    # ── Payment Tracker ──────────────────────────────────────────────────
    path('api/payments/list/',            views.payment_list_api,        name='payment_list'),
    path('api/payments/create/',          views.payment_create_api,      name='payment_create'),
    path('api/payments/detail/<int:id>/', views.payment_detail_api,      name='payment_detail'),
    path('api/payments/update/<int:id>/', views.payment_update_api,      name='payment_update'),
    path('api/payments/delete/<int:id>/', views.payment_delete_api,      name='payment_delete'),
    path('api/payments/bulk-delete/',     views.payment_bulk_delete_api, name='payment_bulk_delete'),
    path('api/payments/template/',        views.payment_template_api,    name='payment_template'),
    path('api/payments/upload/',          views.payment_upload_api,      name='payment_upload'),
    path('api/payments/preview/',         views.payment_preview_api,     name='payment_preview'),
    path('api/payments/confirm/',         views.payment_confirm_api,     name='payment_confirm'),
    path('api/payments/export/',          views.payment_export_api,      name='payment_export'),

    # ── Shared ───────────────────────────────────────────────────────────
    path('api/vendors/', views.vendor_lookup_api, name='vendor_lookup'),
    path('api/attachments/<str:kind>/<int:id>/upload/',
         views.attachment_upload_api, name='attachment_upload'),
    path('api/attachments/<int:id>/delete/',
         views.attachment_delete_api, name='attachment_delete'),
    path('api/attachments/<int:id>/download/',
         views.attachment_download_api, name='attachment_download'),
    path('api/audit/', views.audit_api, name='audit'),

    # ── User Master (RE-Admin only) ──────────────────────────────────────
    path('users/',                   views_users.user_master,     name='user_master'),
    path('api/users/',               views_users.user_list_api,   name='user_list'),
    path('api/users/search/',        views_users.user_search_api, name='user_search'),
    path('api/users/assign/',        views_users.user_assign_api, name='user_assign'),
    path('api/users/<int:pk>/remove/', views_users.user_remove_api,
         name='user_remove'),
]
