"""
reconciliation/activity.py — who did what, in one place.
=============================================================================
Three different things already record history, and each is better at its own
job than a generic log would be:

* **Uploads** live on ``ReconImportJob`` — the person, the file name, the
  vertical, the row counts and the outcome, from the day the module shipped.
* **Access changes** live on ``ReconAccessAudit`` — field-level before and
  after, so "who gave them upload rights" has an answer.
* **Everything else** — exports, bulk removals, rule re-runs and individual
  record edits — had nowhere to go. That is what ``ReconActivityLog`` and the
  ``log()`` below are for.

The activity dashboard reads all three and merges them, so a superadmin sees
one timeline rather than three screens.

Logging must never be the reason an action fails. ``log()`` swallows its own
errors: a lost audit line is bad, a lost export because the audit table was
locked is worse.
"""
import logging

logger = logging.getLogger(__name__)

# ── actions ─────────────────────────────────────────────────────────────────
# Dotted and past-tense, so they read as a sentence beside the actor's name
# and sort sensibly when grouped by prefix.
EXPORT_RECORDS = "export.records"
EXPORT_SUMMARY = "export.summary"
EXPORT_TRACE = "export.trace"
EXPORT_MONTH_UPLOADS = "export.month_uploads"
RECORD_CREATED = "record.created"
RECORD_EDITED = "record.edited"
RECORD_DELETED = "record.deleted"
RECORD_RESTORED = "record.restored"
RECORDS_BULK_REMOVED = "records.bulk_removed"
RULES_RERUN = "rules.rerun"
UPLOAD_CANCELLED = "upload.cancelled"
UPLOAD_DOWNLOADED = "upload.downloaded"
MASTER_BULK_UPLOAD = "masters.bulk_upload"
MASTER_BACKUP = "masters.backup"
SEZ_IMPACT = "masters.sez_impact"

#: What each action is called on screen. An action missing from here still
#: shows, as its raw name — an unlabelled line is better than a hidden one.
LABELS = {
    EXPORT_RECORDS: "Exported records",
    EXPORT_SUMMARY: "Exported filing summary",
    EXPORT_TRACE: "Exported classification trace",
    EXPORT_MONTH_UPLOADS: "Exported month-wise uploads",
    RECORD_CREATED: "Added a document",
    RECORD_EDITED: "Edited a document",
    RECORD_DELETED: "Removed a document",
    RECORD_RESTORED: "Restored a document",
    RECORDS_BULK_REMOVED: "Removed filtered documents",
    RULES_RERUN: "Re-ran reason rules",
    UPLOAD_CANCELLED: "Cancelled an upload",
    UPLOAD_DOWNLOADED: "Downloaded an uploaded file",
    MASTER_BULK_UPLOAD: "Bulk-uploaded a master",
    MASTER_BACKUP: "Downloaded a master backup",
    SEZ_IMPACT: "Ran the SEZ impact check",
}

#: Grouping for the dashboard's filter, so "show me every export" is one click.
GROUPS = {
    "export": "Exports",
    "record": "Document changes",
    "records": "Bulk changes",
    "rules": "Rule re-runs",
    "upload": "Uploads",
    "masters": "Master data",
}


def label_for(action):
    """A readable name for an action, falling back to the raw value."""
    return LABELS.get(action, action.replace(".", " ").replace("_", " ").capitalize())


def log(actor, action, *, target_type="", target_id="", **metadata):
    """Record one thing a person did. Never raises.

    ``metadata`` is whatever that action needs to explain itself later — a row
    count, a file name, the filters that were in force. Keep it small and
    JSON-safe; it is read by people, not by code.
    """
    from django.db import transaction
    from .models import ReconActivityLog
    try:
        # The savepoint is the point. Catching the exception is not enough on
        # its own: a failed statement leaves the surrounding transaction broken,
        # so the caller's next query would die of our audit line. Rolling back
        # to a savepoint keeps the failure entirely inside this function.
        with transaction.atomic():
            ReconActivityLog.objects.create(
                actor=actor if getattr(actor, "is_authenticated", False) else None,
                action=action,
                target_type=target_type or "",
                target_id=str(target_id or "")[:100],
                metadata=metadata or {},
            )
    except Exception:  # pragma: no cover - audit must not break the action
        logger.exception("Could not record reconciliation activity %r", action)
