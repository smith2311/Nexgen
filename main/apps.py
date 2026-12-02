from django.apps import AppConfig


class MainConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "main"
    # Sign-in, the dashboard and the profile; the name the feedback form lists it under.
    verbose_name = "Dashboard & Profile"

    def ready(self):
        from . import signals  # noqa: F401  (registers the login receiver)
        from .notifications import connect_app_mirrors
        connect_app_mirrors()  # Product Scanning / MeriTrack bell rows → the shared bell
