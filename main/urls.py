from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path

from . import notification_views, views

urlpatterns = [
    # Navbar bell — one list for every app (main/notifications.py)
    path("notifications/api/", notification_views.notification_list, name="notifications_api"),
    path("notifications/api/unread_count/", notification_views.notification_unread_count,
         name="notifications_unread_count"),
    path("notifications/api/mark_read/", notification_views.notification_mark_read,
         name="notifications_mark_read"),

    # Authentication
    path("", views.SignInView.as_view(), name="login"),
    path("register/", views.register_view, name="register"),
    path("logout/", views.custom_logout, name="logout"),
    path("dashboard/", views.landing_page, name="landing_page"),
    path("profile/", views.profile_view, name="profile"),
    path("profile/update/", views.profile_update, name="profile_update"),
    path("profile/settings/", views.settings_update, name="settings_update"),
    path("profile/photo/", views.profile_avatar, name="profile_avatar"),
    path("profile/password/", views.profile_password, name="profile_password"),
    path("profile/sessions/sign-out/", views.profile_signout_others, name="profile_signout_others"),
    # SSO OAuth — safe wrapper intercepts /oauth/complete/<backend>/ first so that
    # expired/replayed one-time codes never crash the Daphne process.
    path("oauth/complete/<str:backend>/", views.safe_oauth_complete),
    path("oauth/", include("social_django.urls", namespace="social")),
    path("rs2t/", include("rs2t.urls")),
]

# Static files in development. Media isn't served here: core/urls.py serves it in every mode, and keeps
# media/private/ (patient files) out of reach — a second, unguarded route here would win in DEBUG.
if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
