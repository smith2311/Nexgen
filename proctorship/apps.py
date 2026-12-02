from django.apps import AppConfig


class ProctorshipConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "proctorship"
    verbose_name = "Proctorship"

    def ready(self):
        from . import masters, scheduler

        masters.connect()   # a master saved on the Masters tab shows on the next page
        scheduler.start()   # requests move on by themselves when a proctor doesn't answer in time
