from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("product_scanning", "0033_scanningsession_submission_notified_at"),
    ]

    operations = [
        migrations.AlterField(
            model_name="auditlog",
            name="action",
            field=models.CharField(
                choices=[
                    ("session_started", "Session Started"),
                    ("session_completed", "Session Completed"),
                    ("session_force_completed", "Session Force Completed"),
                    ("session_terminated", "Session Terminated"),
                    ("session_deleted", "Session Deleted"),
                    ("session_rejected", "Session Rejected"),
                    ("product_scanned", "Product Scanned"),
                    ("product_removed", "Product Removed"),
                    ("attachment_uploaded", "Attachment Uploaded"),
                    ("session_exported", "Session Exported"),
                    ("scan_deleted", "Scan Deleted"),
                    ("session_on_hold", "Session Put On Hold"),
                    ("session_resumed", "Session Resumed from Hold"),
                ],
                max_length=50,
            ),
        ),
    ]
