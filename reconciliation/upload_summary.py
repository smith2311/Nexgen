"""Count each incoming row once; reclassified is a subset of updated."""
from . import schema

CLASSIFICATION_FIELDS = ("ReasonRemark", "Segment", "Gstr1Section", "Health")


def update_reason(before, record):
    """Describe the change without treating refreshed audit timestamps as data."""
    reclassified = any(before.get(key) != getattr(record, key)
                       for key in CLASSIFICATION_FIELDS)
    changed = [key for key in schema.ALL_COLUMNS
               if before.get(key) != getattr(record, key)]
    if before.get("IsDeleted", False) != record.IsDeleted:
        reason = ("Marked cancelled by the uploaded source" if record.IsDeleted
                  else "Restored a previously removed record")
    elif changed:
        corrected = any(before.get(key) not in (None, "") for key in changed)
        reason = "Corrected source data" if corrected else "Completed missing source data"
    elif reclassified:
        reason = "Classification changed under the current rules"
    elif any(before.get(key) != getattr(record, key) for key in ("Presence", "MaxGap")):
        reason = "Refreshed source evidence"
    else:
        reason = None
    return reason, reclassified


def new_summary(read_summary, selected, duplicates):
    skipped_vertical = read_summary.get("skipped_vertical", 0)
    return dict(
        file_total=read_summary.get("file_total", selected + skipped_vertical),
        selected=selected, added=0, updated=0, reclassified=0, unchanged=0,
        skipped_vertical=skipped_vertical, skipped_duplicates=duplicates,
        skipped_manual=0, skipped=skipped_vertical + duplicates,
        # Rows refused at confirm because their GSTIN or document belongs to a
        # vertical outside the upload. Counted inside ``skipped``; up to
        # importer.OUT_OF_SCOPE_EXAMPLES of them are named in out_of_scope_rows.
        skipped_out_of_scope=0, out_of_scope_rows=[],
        superseded_existing=0, update_reasons={}, committed=False,
        read_job_id=read_summary.get("read_job_id"),
    )
