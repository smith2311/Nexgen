from django.apps import AppConfig


class ReconciliationConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "reconciliation"
    verbose_name = "3 Way Reconciliation"

    def ready(self):
        # Invalidate the portal-rules cache whenever a rule is saved or deleted,
        # so an admin's edit takes effect on the next classify without a restart.
        from django.db.models.signals import post_save, post_delete

        from . import classify
        from .models import ReconReasonRule

        def _invalidate(sender, **kwargs):
            classify._invalidate_reason_rules_cache()

        post_save.connect(_invalidate, sender=ReconReasonRule,
                          dispatch_uid="recon-reason-rules-cache-save")
        post_delete.connect(_invalidate, sender=ReconReasonRule,
                            dispatch_uid="recon-reason-rules-cache-delete")
